"""Transactional applicant notifications and a retryable, lease-based SMTP outbox."""

import asyncio
from datetime import datetime, timedelta
import json
import logging

from fastapi import HTTPException
from sqlalchemy import LargeBinary, cast, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import SessionLocal
from identity_models import IdentityCredential, IdentityRole
from models import EmailVerificationToken, LabTechnician, Patient, User
from notification_models import Notification, StakeholderMailAttempt, StakeholderNotice
from org_models import AuditLog, Branch, OrganizationMembership
from services import email_service
from services.identity import utc_now
from services.notice_templates import COPY, notice_summary, render_notice, utc_iso
from services.registrations import ROLES, _recorded_mail, registration_row


log = logging.getLogger(__name__)
KIND_FOR_ROLE = {role: kind for kind, role in ROLES.items()}
DECISION_EVENTS = {
    "START_REVIEW": "under_review", "APPROVE": "approved", "REJECT": "rejected",
    "REQUEST_RESUBMISSION": "resubmission_requested", "SUSPEND": "suspended",
    "REACTIVATE": "reinstated", "REVOKE": "revoked",
}
DECISION_STATES = {
    "under_review": "UNDER_REVIEW", "approved": "APPROVED", "rejected": "REJECTED",
    "resubmission_requested": "RESUBMISSION_REQUIRED", "suspended": "SUSPENDED",
    "reinstated": "APPROVED", "revoked": "REVOKED",
}
BLOCKED = {"unauthorized_recipient", "reserved_recipient"}
BEFORE_POLICY = {"policy_unavailable", "recipient_changed", "template_unavailable"}
RETRY_CODES = {"quota_unavailable", "policy_unavailable", "email_budget_exhausted", "recipient_rate_limited", "network_failure"}
KNOWN_CODES = BLOCKED | BEFORE_POLICY | RETRY_CODES | {
    "accepted", "captured", "transport_unavailable", "authentication_failed", "provider_rejection",
    "smtp_protocol_failure", "smtp_outcome_unknown", "worker_lease_expired",
}
MAX_ATTEMPTS = 3
LEASE = timedelta(minutes=3)
RESEND_COOLDOWN = timedelta(seconds=60)


def application_for_user(db, user):
    from routers.account import application_target

    if user.role == "patient":
        return db.scalar(select(Patient).where(Patient.user_id == user.id, Patient.is_primary.is_(True)).limit(1))
    return application_target(db, user)


def _linked_google(db, user_id):
    return db.scalar(select(IdentityCredential.address).join(
        IdentityRole, IdentityRole.identity_id == IdentityCredential.identity_id,
    ).where(IdentityRole.user_id == user_id, IdentityCredential.provider == "google"))


def _branch_user(db, branch):
    candidates = db.scalars(select(User).join(OrganizationMembership, OrganizationMembership.user_id == User.id).where(
        OrganizationMembership.branch_id == branch.id, OrganizationMembership.organization_id == branch.organization_id,
        OrganizationMembership.is_deleted.is_(False), func.lower(OrganizationMembership.role) == "branch_admin",
        User.role == "branch_admin",
    ).order_by(User.id))
    return next((candidate for candidate in candidates if (candidate.email or "").lower() == (branch.admin_email or "").lower()), None)


def _template_data(db, kind, target, user, applicant_name=None):
    recipient = user.email if user else None
    applicant = applicant_name
    public_id = getattr(target, "vritan_id", None) or (user.vritan_id if user else None)
    if kind == "patient":
        # A patient contact address is only eligible if the unified Google linkage verified it.
        recipient = _linked_google(db, user.id) if user else None
        applicant = applicant or getattr(target, "full_name", None)
        public_id = getattr(target, "patient_uid", None)
    elif kind == "doctor":
        recipient = recipient or getattr(target, "email", None)
        applicant = applicant or getattr(target, "full_name", None)
    elif kind == "hospital":
        recipient = recipient or getattr(target, "representative_email", None) or getattr(target, "email", None)
        applicant = applicant or getattr(target, "representative_name", None)
    elif kind == "branch":
        recipient = getattr(target, "admin_email", None)
        applicant = applicant or getattr(target, "admin_name", None)
        public_id = public_id or getattr(target, "branch_uid", None)
    elif kind == "pharmacy":
        recipient = recipient or getattr(target, "official_email", None)
        applicant = applicant or getattr(target, "registered_pharmacist_name", None) or getattr(target, "owner_name", None)
    elif kind == "lab" and user:
        tech = db.scalar(select(LabTechnician).where(LabTechnician.user_id == user.id))
        if tech:
            recipient = recipient or tech.email
            applicant = applicant or tech.full_name
    elif kind == "government":
        recipient = recipient or getattr(target, "official_email", None)
        applicant = applicant or getattr(target, "authorized_officer_name", None)
    return (recipient.strip().lower() if recipient else None), applicant, public_id


def enqueue(db, *, event, kind, target=None, user=None, audit_id=None, reason=None, applicant_name=None,
            setup_token_id=None, decision_at=None, event_key=None, test_recipient=None, test_reference=None):
    """Insert a single notice in the caller's transaction, without making a network request."""
    if kind == "branch" and target is not None and user is None:
        user = _branch_user(db, target)
    db.flush()
    target_id = (target.user_id if kind == "doctor" else target.id) if target is not None else None
    role = ROLES[kind]
    key = event_key or (f"audit:{audit_id}:{role}:{user.id if user else 0}" if audit_id else f"{event}:{kind}:{target_id}")
    existing = db.scalar(select(StakeholderNotice).where(StakeholderNotice.event_key == key))
    if existing:
        return existing
    recipient, applicant, public_id = _template_data(db, kind, target, user, applicant_name)
    if test_recipient:
        recipient, applicant, public_id = test_recipient, "Example applicant", test_reference
    now = utc_now()
    notice = StakeholderNotice(
        event_key=key, event=event, kind=kind, application_id=target_id, user_id=user.id if user else None,
        stakeholder_role=role, recipient=recipient, applicant_name=applicant, public_id=public_id,
        decision_at=decision_at or now, reason_code=reason, setup_token_id=setup_token_id,
        email_status="queued" if recipient else "no_recipient",
        # Give a registration's time-sensitive OTP the first opportunity to use the existing quota.
        next_attempt_at=(now + timedelta(seconds=20 if event == "submitted" else 0)) if recipient else None,
        is_test=bool(test_recipient),
    )
    connection = db.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")
    try:
        with db.begin_nested():
            db.add(notice)
            db.flush()
    except IntegrityError:
        existing = db.scalar(select(StakeholderNotice).where(StakeholderNotice.event_key == key).with_for_update())
        if existing is None:
            raise
        return existing
    if user and not notice.is_test:
        summary = notice_summary(notice)
        role_text = summary["role_label"]
        reference = f" ({public_id})" if public_id else ""
        body = " ".join(filter(None, (f"{role_text}{reference}.", summary["reason"], summary["next_steps"])))
        db.add(Notification(
            user_id=user.id, recipient_user_id=user.id, recipient_role=role,
            title=COPY[event].title, message=body, category="Admin", source_module="registration",
            entity_uid=public_id or (str(target_id) if target_id else None), action_url="/account",
            channels_supported=["in-app", "email"] if recipient else ["in-app"],
        ))
    return notice


def enqueue_for_user(db, user, event, *, account_scope=False, **kwargs):
    kind = KIND_FOR_ROLE.get(user.role)
    if kind is None:
        return None
    db.flush()
    target = application_for_user(db, user)
    if target is None and "audit_id" not in kwargs:
        return None
    if account_scope:
        kwargs["event_key"] = f"account-audit:{kwargs['audit_id']}:{user.id}"
    return enqueue(db, kind=kind, target=target, user=user, event=event, **kwargs)


def _current_recipient(db, notice):
    if notice.is_test:
        return notice.recipient
    user = db.get(User, notice.user_id) if notice.user_id else None
    if notice.kind == "branch":
        target = db.get(Branch, notice.application_id) if notice.application_id else None
        if target is None or target.is_deleted:
            return None
    elif notice.application_id is not None and notice.kind != "patient":
        from services.governance import VERIFICATION_TARGETS

        model, key = VERIFICATION_TARGETS[notice.kind][:2]
        target = db.scalar(select(model).where(key == notice.application_id))
        if target is None or getattr(target, "is_deleted", False):
            return None
    else:
        target = application_for_user(db, user) if user else None
    return _template_data(db, notice.kind, target, user)[0]


def _claim(factory, notice_id):
    now = utc_now()
    with factory.begin() as db:
        claimed = db.execute(update(StakeholderNotice).where(
            StakeholderNotice.id == notice_id, StakeholderNotice.email_status == "queued",
            StakeholderNotice.next_attempt_at <= now,
        ).values(email_status="sending", claim_until=now + LEASE, last_attempt_at=now,
                 attempt_count=StakeholderNotice.attempt_count + 1, cycle_attempts=StakeholderNotice.cycle_attempts + 1))
        if claimed.rowcount != 1:
            return None
        number = db.get(StakeholderNotice, notice_id).attempt_count
        db.add(StakeholderMailAttempt(notice_id=notice_id, number=number, attempted_at=now,
                                     recipient_policy="not_checked", smtp_status="pending"))
        return number


def _deliver(factory, notice_id, number):
    with factory() as db:
        notice = db.get(StakeholderNotice, notice_id)
        if not notice or _current_recipient(db, notice) != notice.recipient:
            return email_service.EmailDelivery("recipient_changed")
        setup = db.get(EmailVerificationToken, notice.setup_token_id) if notice.setup_token_id else None
        setup_token = (setup.token if setup and setup.token_type == "PASSWORD_SETUP" and setup.user_id == notice.user_id
                       and setup.email.lower() == notice.recipient and not setup.is_used and setup.expires_at > utc_now() else None)
        try:
            message = render_notice(notice, setup_token=setup_token)
        except ValueError:
            return email_service.EmailDelivery("template_unavailable")
        recipient, is_test = notice.recipient, notice.is_test
    return email_service._send_email(
        recipient, message["subject"], message["html"], plain_text=message["plain_text"],
        message_id=f"<vritan-notice-{notice_id}-{number}@notifications.vritan>",
        test_probe=is_test, require_delivery=is_test,
    )


def _finish(factory, notice_id, number, result):
    code = result.code if result.code in KNOWN_CODES else "smtp_outcome_unknown"
    with factory.begin() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.execute(update(StakeholderNotice).where(
                StakeholderNotice.id == notice_id, StakeholderNotice.email_status == "sending",
                StakeholderNotice.attempt_count == number,
            ).values(email_status=StakeholderNotice.email_status))
        notice = db.scalar(select(StakeholderNotice).where(
            StakeholderNotice.id == notice_id, StakeholderNotice.email_status == "sending",
            StakeholderNotice.attempt_count == number,
        ).with_for_update())
        if notice is None:
            return
        attempt = db.scalar(select(StakeholderMailAttempt).where(
            StakeholderMailAttempt.notice_id == notice_id, StakeholderMailAttempt.number == number,
        ))
        notice.claim_until = None
        notice.next_attempt_at = None
        attempt.recipient_policy = ("blocked" if code in BLOCKED else "not_checked" if code in BEFORE_POLICY
                                    else "unknown" if code in {"smtp_outcome_unknown", "worker_lease_expired"} else "authorized")
        attempt.failure_reason = None if code in {"accepted", "captured"} else code
        if code in {"accepted", "captured"}:
            attempt.smtp_status = notice.email_status = code
        elif code in {"smtp_outcome_unknown", "worker_lease_expired"}:
            attempt.smtp_status = notice.email_status = "unknown"
        else:
            attempt.smtp_status = "not_attempted" if code in BLOCKED | BEFORE_POLICY | {
                "email_budget_exhausted", "recipient_rate_limited", "quota_unavailable", "transport_unavailable",
            } else "not_accepted"
            if not notice.is_test and (code in RETRY_CODES or result.retryable) and notice.cycle_attempts < MAX_ATTEMPTS:
                delay = max(result.retry_after or 0, 60 * (2 ** (notice.cycle_attempts - 1)))
                notice.email_status = "queued"
                notice.next_attempt_at = utc_now() + timedelta(seconds=delay)
            else:
                notice.email_status = "blocked" if code in BLOCKED else "failed"


def dispatch_notice(notice_id, factory=SessionLocal):
    number = _claim(factory, notice_id)
    if number is None:
        return None
    try:
        result = _deliver(factory, notice_id, number)
    except Exception:
        # A crash or interrupted provider call cannot establish non-delivery.
        log.warning("Notification transport outcome could not be determined")
        result = email_service.EmailDelivery("smtp_outcome_unknown")
    _finish(factory, notice_id, number, result)
    return result


def dispatch_committed(db, notice_id):
    """Best-effort immediate dispatch. The committed worker queue remains authoritative."""
    from sqlalchemy.orm import sessionmaker

    try:
        return dispatch_notice(notice_id, sessionmaker(db.get_bind()))
    except Exception:
        log.warning("Immediate decision email dispatch did not complete")
        return None


def process_due(factory=SessionLocal, *, limit=6):
    now = utc_now()
    with factory.begin() as db:
        stale = db.execute(select(StakeholderNotice.id, StakeholderNotice.attempt_count).where(
            StakeholderNotice.email_status == "sending", StakeholderNotice.claim_until <= now,
        ).limit(limit)).all()
        due = db.scalars(select(StakeholderNotice.id).where(
            StakeholderNotice.email_status == "queued", StakeholderNotice.next_attempt_at <= now,
        ).order_by(StakeholderNotice.next_attempt_at, StakeholderNotice.id).limit(limit)).all()
    for identifier, number in stale:
        _finish(factory, identifier, number, email_service.EmailDelivery("worker_lease_expired"))
    for identifier in due:
        dispatch_notice(identifier, factory)


async def run_worker(stop):
    while not stop.is_set():
        try:
            await asyncio.to_thread(process_due)
        except Exception:
            log.warning("Stakeholder notification worker will retry polling")
        try:
            await asyncio.wait_for(stop.wait(), timeout=5)
        except TimeoutError:
            pass


def attempt_summary(attempt):
    return {"number": attempt.number, "attempted_at": utc_iso(attempt.attempted_at),
            "recipient_policy": attempt.recipient_policy, "smtp_status": attempt.smtp_status,
            "failure_reason": attempt.failure_reason, "inbox_confirmed_at": utc_iso(attempt.inbox_confirmed_at)}


def notice_history(notice, attempts):
    return {**notice_summary(notice), "recipient": notice.recipient, "email_status": notice.email_status,
            "retry_count": max(0, notice.attempt_count - 1), "next_attempt_at": utc_iso(notice.next_attempt_at),
            "attempts": [attempt_summary(item) for item in attempts],
            "can_resend": bool(notice.recipient and notice.email_status in {"accepted", "captured", "blocked", "failed"})}


def queue_resend(db, notice):
    if notice.is_test or not notice.recipient or _current_recipient(db, notice) != notice.recipient:
        raise HTTPException(409, "The current registered recipient does not match this notification.")
    if notice.email_status not in {"accepted", "captured", "blocked", "failed"}:
        raise HTTPException(409, "The notification is already queued, in flight, or its delivery outcome is uncertain.")
    now = utc_now()
    since = notice.last_attempt_at or notice.decision_at
    if now - since < RESEND_COOLDOWN:
        raise HTTPException(429, "Wait before resending this notification.",
                            headers={"Retry-After": str(int((RESEND_COOLDOWN - (now - since)).total_seconds()) + 1)})
    result = db.execute(update(StakeholderNotice).where(
        StakeholderNotice.id == notice.id, StakeholderNotice.email_status.in_(("accepted", "captured", "blocked", "failed")),
        StakeholderNotice.last_attempt_at == notice.last_attempt_at,
    ).values(email_status="queued", cycle_attempts=0, next_attempt_at=now))
    if result.rowcount != 1:
        raise HTTPException(409, "This notification is already queued, in flight, or its delivery outcome is uncertain.")


def account_notices(db, identity_id):
    users = select(IdentityRole.user_id).where(IdentityRole.identity_id == identity_id)
    linked_branches = select(OrganizationMembership.branch_id).join(
        IdentityRole, IdentityRole.user_id == OrganizationMembership.user_id,
    ).where(IdentityRole.identity_id == identity_id, IdentityRole.role == "branch_admin",
            func.lower(OrganizationMembership.role) == "branch_admin", OrganizationMembership.is_deleted.is_(False))
    google = db.get(IdentityCredential, (identity_id, "google"))
    branch_access = [StakeholderNotice.application_id.in_(linked_branches)]
    if google:
        branch_access.append(cast(func.lower(StakeholderNotice.recipient), LargeBinary) == google.address.lower().encode("utf-8"))
    notices = db.scalars(select(StakeholderNotice).where(
        StakeholderNotice.is_test.is_(False),
        or_(StakeholderNotice.user_id.in_(users),
            (StakeholderNotice.kind == "branch") & StakeholderNotice.user_id.is_(None) & or_(*branch_access)),
    ).order_by(StakeholderNotice.decision_at.desc(), StakeholderNotice.id.desc()).limit(50))
    return [notice_summary(notice) for notice in notices]


def _historical(db, row):
    kind, target_id = row["kind"], row["id"]
    names = {f"verification_{kind}_{action.lower()}": event for action, event in DECISION_EVENTS.items()}
    audits = db.scalars(select(AuditLog).where(
        AuditLog.entity_id == str(target_id), AuditLog.status.in_(("SUCCESS", "FAILED")),
        or_(
            (AuditLog.entity_type == "stakeholder_verification") & AuditLog.event_type.in_(names)
            & (AuditLog.status == "SUCCESS"),
            (AuditLog.entity_type == f"registration_{kind}") & (AuditLog.event_type == "registration_email_delivery"),
        ),
    ).order_by(AuditLog.id.desc()).limit(300)).all()
    result = []
    for entry in reversed(audits):
        if entry.event_type in names:
            try:
                reason = json.loads(entry.action).get("reason")
            except (ValueError, TypeError, AttributeError):
                reason = None
            result.append((
                StakeholderNotice(
                    id=entry.id, event=names[entry.event_type], kind=kind, application_id=target_id,
                    stakeholder_role=row["role"], user_id=row["user_id"], public_id=row["public_id"],
                    recipient=row["email"], applicant_name=row["applicant"], decision_at=entry.created_at,
                    reason_code=reason if isinstance(reason, str) else None,
                ), [],
            ))
            continue
        if result and (attempt := _recorded_mail(entry)):
            notice, attempts = result[-1]
            if attempt["purpose"] not in {"approval", "rejection", "application_status"}:
                continue
            if (attempt["purpose"], notice.event) in {("approval", "approved"), ("rejection", "rejected")} or (
                attempt["purpose"] == "application_status" and notice.event not in {"approved", "rejected", "under_review"}
            ):
                notice.recipient = attempt["recipient"]
                attempts.append({"number": len(attempts) + 1, "attempted_at": utc_iso(attempt["attempted_at"]),
                                 "recipient_policy": attempt["authorization"], "smtp_status": attempt["smtp"],
                                 "failure_reason": attempt["failure_reason"], "inbox_confirmed_at": None})
    return result


def _historical_history(notice, attempts, latest_decision_id, state):
    return {**notice_summary(notice), "id": f"legacy-{notice.id}", "recipient": notice.recipient,
            "email_status": attempts[-1]["smtp_status"] if attempts else "not_recorded",
            "retry_count": max(0, len(attempts) - 1), "next_attempt_at": None, "attempts": attempts,
            "can_resend": bool(notice.recipient and latest_decision_id == notice.id and DECISION_STATES.get(notice.event) == state)}


def _application_scope(row):
    return (StakeholderNotice.kind == row["kind"]) & StakeholderNotice.is_test.is_(False) & or_(
        StakeholderNotice.application_id == row["id"],
        (StakeholderNotice.user_id == row["user_id"]) & StakeholderNotice.user_id.is_not(None)
        & StakeholderNotice.event_key.startswith("account-audit:", autoescape=True),
    )


def application_notices(db, kind, target_id):
    row = registration_row(db, kind, target_id)
    scope = _application_scope(row)
    notices = db.scalars(select(StakeholderNotice).where(scope).order_by(StakeholderNotice.id.desc()).limit(100)).all()
    attempts = db.scalars(select(StakeholderMailAttempt).where(
        StakeholderMailAttempt.notice_id.in_([notice.id for notice in notices]),
    ).order_by(StakeholderMailAttempt.number)).all()
    by_notice = {}
    for attempt in attempts:
        by_notice.setdefault(attempt.notice_id, []).append(attempt)
    history = [notice_history(notice, by_notice.get(notice.id, [])) for notice in notices]
    durable_sources = {key.split(":")[1] for key in db.scalars(select(StakeholderNotice.event_key).where(scope))
                       if key.startswith(("audit:", "legacy-audit:"))}
    legacy = _historical(db, row)
    latest = legacy[-1][0].id if legacy else None
    history.extend(_historical_history(notice, attempts, latest, row["state"]) for notice, attempts in legacy
                   if str(notice.id) not in durable_sources)
    return sorted(history, key=lambda item: item["decision_at"], reverse=True)


def _notice_selection(db, kind, target_id, reference):
    row = registration_row(db, kind, target_id)
    if reference.isascii() and reference.isdecimal() and len(reference) <= 10:
        notice = db.scalar(select(StakeholderNotice).where(
            StakeholderNotice.id == int(reference), _application_scope(row),
        ))
        if notice:
            return row, notice, None, True
    else:
        legacy_id = reference.removeprefix("legacy-")
        if reference.startswith("legacy-") and legacy_id.isascii() and legacy_id.isdecimal() and len(legacy_id) <= 10:
            legacy = _historical(db, row)
            for notice, attempts in legacy:
                if notice.id == int(legacy_id):
                    return row, notice, attempts, notice.id == legacy[-1][0].id
    raise HTTPException(404, "Notification not found for this application.")


def preview_notification(db, kind, target_id, reference):
    _, notice, _, _ = _notice_selection(db, kind, target_id, reference)
    return render_notice(notice)


def resend_notification(db, kind, target_id, reference):
    row, notice, historic_attempts, latest = _notice_selection(db, kind, target_id, reference)
    if historic_attempts is None:
        queue_resend(db, notice)
        return notice.id
    if (not latest or DECISION_STATES.get(notice.event) != row["state"] or not notice.recipient
            or (row["email"] or "").lower() != notice.recipient.lower()):
        raise HTTPException(409, "The current application and recipient must match the decision being resent.")
    last_time = (datetime_from_iso(historic_attempts[-1]["attempted_at"]) if historic_attempts else notice.decision_at)
    if utc_now() - last_time < RESEND_COOLDOWN:
        raise HTTPException(429, "Wait before resending this notification.", headers={"Retry-After": "60"})
    user = db.get(User, row["user_id"]) if row["user_id"] else None
    target = application_for_user(db, user) if user and kind == "patient" else _target(db, kind, target_id)
    key = f"legacy-audit:{notice.id}"
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(AuditLog).where(AuditLog.id == notice.id).values(status=AuditLog.status))
    else:
        db.scalar(select(AuditLog.id).where(AuditLog.id == notice.id).with_for_update())
    existing = db.scalar(select(StakeholderNotice).where(StakeholderNotice.event_key == key))
    if existing:
        queue_resend(db, existing)
        return existing.id
    durable = enqueue(db, kind=kind, target=target, user=user, event=notice.event, event_key=key,
                      reason=notice.reason_code, decision_at=notice.decision_at, applicant_name=notice.applicant_name)
    if durable.recipient != notice.recipient.lower():
        raise HTTPException(409, "The current application recipient does not match this decision.")
    for attempt in historic_attempts:
        db.add(StakeholderMailAttempt(
            notice_id=durable.id, number=attempt["number"], attempted_at=datetime_from_iso(attempt["attempted_at"]),
            recipient_policy=attempt["recipient_policy"], smtp_status=attempt["smtp_status"],
            failure_reason=attempt["failure_reason"],
        ))
    durable.attempt_count = len(historic_attempts)
    durable.last_attempt_at = last_time
    return durable.id


def datetime_from_iso(value):
    return datetime.fromisoformat(value).replace(tzinfo=None)


def _target(db, kind, target_id):
    from services.governance import VERIFICATION_TARGETS

    model, key = VERIFICATION_TARGETS[kind][:2]
    return db.scalar(select(model).where(key == target_id))
