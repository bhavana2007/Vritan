# backend/services/otp_service.py

import secrets
import hashlib
import hmac
import inspect
import math
import re
import datetime
import json
import logging
from fastapi import HTTPException
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import Doctor, EmailVerificationToken, GovernmentAuthority, Laboratory, LabTechnician, User, VerificationState
from org_models import AuditLog, Branch, Organization, OrganizationMembership
from pharmacy_models import Pharmacy
from security import JWT_SECRET_KEY
from services.identity import utc_now
from services.email_service import EmailDelivery, send_otp_email


def log_security_event(db: Session, user_id: int | None, email: str, event_type: str, result_status: str, details: str = ""):
    """Keep compatibility with onboarding callers while recording only labels and internal IDs."""
    del email, details
    try:
        account = db.get(User, user_id) if user_id is not None else None
        db.add(AuditLog(
            user_id=user_id,
            event_type=event_type,
            entity_type="USER",
            entity_id=str(user_id) if user_id is not None else "unknown",
            action=json.dumps({"actor_id": user_id, "actor_role": account.role if account else None}),
            status=result_status,
        ))
        db.commit()
    except Exception:
        db.rollback()
        logging.getLogger(__name__).warning("Could not persist a security audit event")


PENDING_EMAIL = VerificationState.PENDING_EMAIL_VERIFICATION.value
PENDING_APPROVAL = VerificationState.PENDING_ADMIN_APPROVAL.value
DELIVERY_ERROR = "We could not send a verification code. Check your email address or try again later."
MAX_ATTEMPTS = 5
_ROLE_ALIASES = {
    "doctor": "doctor",
    "hospital": "hospital_admin",
    "hospital_admin": "hospital_admin",
    "branch": "branch_admin",
    "branch_admin": "branch_admin",
    "pharmacy": "pharmacist",
    "pharmacist": "pharmacist",
    "lab": "lab_tech",
    "laboratory": "lab_tech",
    "lab_tech": "lab_tech",
    "government": "government_authority",
    "government_authority": "government_authority",
}


def normalize_application_role(role: str | None) -> str | None:
    raw = (role or "").strip().lower()
    if not raw:
        return None
    normalized = _ROLE_ALIASES.get(raw)
    if not normalized:
        raise HTTPException(422, "Unsupported stakeholder role.")
    return normalized


def _email_otp_purpose(user: User) -> str:
    return f"OTP:{user.role}:{user.id}"


def _send_otp_for_user(role: str):
    def _sender(email: str, code: str):
        try:
            supports_role = "role" in inspect.signature(send_otp_email).parameters
        except (TypeError, ValueError):
            supports_role = False
        if supports_role:
            return send_otp_email(email, code, role=role)
        return send_otp_email(email, code)
    return _sender


def lock_user(db, *, user_id=None, email=None):
    condition = User.id == user_id if user_id is not None else func.lower(User.email) == email
    if db.get_bind().dialect.name == "sqlite":
        # SQLite ignores FOR UPDATE. Take its write lock before reading code state.
        db.execute(update(User).where(condition).values(id=User.id).execution_options(synchronize_session=False))
    return db.query(User).filter(condition).populate_existing().with_for_update().first()


def delivery_error(delivery, fallback=DELIVERY_ERROR):
    if not isinstance(delivery, EmailDelivery):
        return HTTPException(503, fallback)
    if delivery.retry_after:
        return HTTPException(429, delivery.message, headers={"Retry-After": str(delivery.retry_after)})
    status = {"unauthorized_recipient": 403, "reserved_recipient": 422}.get(delivery.code, 503)
    return HTTPException(status, delivery.message)


def delivery_response(delivery) -> dict:
    if isinstance(delivery, EmailDelivery) and delivery.code == "captured":
        return {"email_sent": False, "email_status": "sandbox_captured",
                "email_error": "The message was captured in the email sandbox.", "email_error_code": None,
                "retry_after": None}
    sent = bool(delivery)
    retry_after = delivery.retry_after if isinstance(delivery, EmailDelivery) else None
    email_status = "sent" if sent else ("quota_exhausted" if retry_after else "delivery_failed")
    return {
        "email_sent": sent,
        "email_status": email_status,
        "email_error": None if sent else delivery_error(delivery).detail,
        "email_error_code": delivery.code if isinstance(delivery, EmailDelivery) and not sent else None,
        "retry_after": retry_after,
    }


def _resolve_pending_user(db: Session, email: str, *, role: str | None = None, account_authorization: str | None = None) -> User:
    from identity_models import IdentityRole
    from services.identity import bearer_claims, require_session

    email_clean = (email or "").strip().lower()
    normalized_role = normalize_application_role(role)
    query = db.query(User).filter(
        func.lower(User.email) == email_clean,
        User.verification_status == PENDING_EMAIL,
        User.role != "patient",
    )
    if account_authorization:
        session = require_session(db, bearer_claims(account_authorization))
        query = query.join(IdentityRole, IdentityRole.user_id == User.id).filter(
            IdentityRole.identity_id == session.identity_id
        )
    if normalized_role:
        query = query.filter(User.role == normalized_role)
    candidates = [user for user in query.order_by(User.id.desc()) if user.email.lower() == email_clean]
    if not candidates:
        raise HTTPException(400, "No pending email verification for this address.")
    if len(candidates) > 1:
        raise HTTPException(
            409,
            "Multiple pending applications exist for this email. Sign in at Account or specify which role to verify.",
        )
    user = lock_user(db, user_id=candidates[0].id)
    if not user or (user.email or "").lower() != email_clean or user.verification_status != PENDING_EMAIL:
        raise HTTPException(400, "No pending email verification for this address.")
    return user


def _token_hash(code, salt, *, purpose=None):
    material = f"email-otp:{purpose}:{salt}:{code}" if purpose else f"email-otp:{salt}:{code}"
    return hmac.new(JWT_SECRET_KEY.encode(), material.encode(), hashlib.sha256).hexdigest()


def _matches_code(token, code, *, purpose=None):
    salt, separator, rest = token.partition(":")
    if not separator:
        return hmac.compare_digest(token, hashlib.sha256(code.encode()).hexdigest())
    if rest.startswith("v2:"):
        digest = rest[3:]
        return bool(purpose) and hmac.compare_digest(digest, _token_hash(code, salt, purpose=purpose))
    return hmac.compare_digest(rest, _token_hash(code, salt))


def _tokens(db, user_id, purpose):
    query = db.query(EmailVerificationToken).filter_by(user_id=user_id)
    if purpose.startswith(("BRANCH_OTP:", "BRANCH_ADMIN_OTP:")):
        return query.filter(EmailVerificationToken.token_type.like(purpose.partition(":")[0] + ":%"))
    if purpose.startswith("OTP:"):
        return query.filter(EmailVerificationToken.token_type.in_((purpose, "OTP")))
    return query.filter_by(token_type=purpose)


def issue_email_code(db, user, email, purpose, send, *, require_pending=False):
    """Reserve a code under the user row lock and activate it only after transport acceptance."""
    now = utc_now()
    tokens = _tokens(db, user.id, purpose)
    hour_start = now - datetime.timedelta(hours=1)
    recent = tokens.filter(EmailVerificationToken.created_at >= hour_start).order_by(
        EmailVerificationToken.created_at.desc(), EmailVerificationToken.id.desc(),
    ).limit(4).with_for_update().all()
    if recent:
        wait_seconds = 60 - (now - recent[0].created_at).total_seconds()
        if wait_seconds > 0:
            delay = math.ceil(wait_seconds)
            raise HTTPException(429, f"Wait {delay} seconds before requesting another code.", headers={"Retry-After": str(delay)})
        if len(recent) >= 4:
            delay = max(1, math.ceil((recent[-1].created_at - hour_start).total_seconds()))
            raise HTTPException(429, "Code request limit reached. Try again later.", headers={"Retry-After": str(delay)})

    code = f"{secrets.randbelow(1000000):06d}"
    salt = secrets.token_hex(16)
    record = EmailVerificationToken(
        token=f"{salt}:v2:{_token_hash(code, salt, purpose=purpose)}", user_id=user.id, email=email, token_type=purpose,
        expires_at=now + datetime.timedelta(minutes=10), created_at=now, is_used=True, attempt_count=0,
    )
    db.add(record)
    db.flush()
    record_id, user_id = record.id, user.id
    db.commit()

    delivery = send(email, code)
    current = lock_user(db, user_id=user_id)
    latest = _tokens(db, user_id, purpose).order_by(
        EmailVerificationToken.created_at.desc(), EmailVerificationToken.id.desc(),
    ).populate_existing().with_for_update().first()
    sent = bool(delivery and current and latest and latest.id == record_id
                and (not require_pending or (current.email == email and current.verification_status == PENDING_EMAIL)))
    if sent:
        invalidate = db.query(EmailVerificationToken).filter(
            EmailVerificationToken.user_id == user_id,
            EmailVerificationToken.id != record_id,
            EmailVerificationToken.is_used.is_(False),
        )
        if purpose.startswith("OTP:"):
            invalidate = invalidate.filter(EmailVerificationToken.token_type.in_((purpose, "OTP")))
        else:
            invalidate = invalidate.filter(EmailVerificationToken.token_type == purpose)
        invalidate.update({"is_used": True}, synchronize_session=False)
        latest.is_used = False
    from services.registrations import record_mail

    if purpose.startswith("OTP:"):
        record_mail(db, recipient=email, result=delivery, purpose="registration_verification", attempted_at=now, user_id=user_id)
    elif purpose.startswith(("BRANCH_OTP:", "BRANCH_ADMIN_OTP:")):
        phase, _, branch_id = purpose.partition(":")
        record_mail(db, recipient=email, result=delivery, kind="branch", target_id=int(branch_id), user_id=user_id, attempted_at=now,
                    purpose="branch_owner_verification" if phase == "BRANCH_OTP" else "branch_applicant_verification")
    db.commit()
    log_security_event(db, user_id, email, "OTP_EMAIL_SENT", "SUCCESS" if sent else "FAILED")
    if delivery and not sent:
        return EmailDelivery("verification_changed")
    return delivery


def verify_email_code(db, user, email, purpose, code, *, consume=True):
    """Check a code under the same user lock as issuance and update attempts atomically."""
    if not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(400, "Enter a 6-digit verification code.")
    query = db.query(EmailVerificationToken).filter_by(user_id=user.id, email=email, is_used=False)
    if purpose.startswith("OTP:"):
        query = query.filter(EmailVerificationToken.token_type.in_((purpose, "OTP")))
    else:
        query = query.filter_by(token_type=purpose)
    record = query.order_by(EmailVerificationToken.id.desc()).with_for_update().first()
    if not record:
        raise HTTPException(400, "No active code. Request a new code.")
    if record.expires_at <= utc_now() or record.attempt_count >= MAX_ATTEMPTS:
        record.is_used = True
        db.commit()
        raise HTTPException(400, "This code expired or reached its attempt limit. Request a new code.")
    if not _matches_code(record.token, code, purpose=purpose):
        record.attempt_count += 1
        if record.attempt_count >= MAX_ATTEMPTS:
            record.is_used = True
        db.commit()
        raise HTTPException(400, "Invalid verification code.")
    if consume:
        record.is_used = True


def _application_rows(db, user, email):
    """Locate only records belonging to the user and this pending application."""
    if user.role == "doctor":
        doctor = db.query(Doctor).filter_by(user_id=user.id, email=email).first()
        return [(doctor, ("email",))] if doctor else []
    if user.role == "pharmacist":
        pharmacy = db.query(Pharmacy).filter_by(user_id=user.id, official_email=email).first()
        return [(pharmacy, ("official_email",))] if pharmacy else []
    if user.role == "government_authority":
        authority = db.query(GovernmentAuthority).filter_by(user_id=user.id, official_email=email).first()
        return [(authority, ("official_email",))] if authority else []
    if user.role == "lab_tech":
        technician = db.query(LabTechnician).filter_by(user_id=user.id, email=email).first()
        if technician:
            return [(technician, ("email",)), (db.get(Laboratory, technician.laboratory_id), ())]
    if user.role == "hospital_admin":
        organizations = db.query(Organization).join(OrganizationMembership).filter(
            OrganizationMembership.user_id == user.id, OrganizationMembership.role == "admin",
            Organization.email == email, Organization.verification_status == PENDING_EMAIL,
        ).all()
        rows = [(org, ("email", "official_email", "representative_email")) for org in organizations]
        for org in organizations:
            rows.extend((branch, ("email",)) for branch in db.query(Branch).filter_by(
                organization_id=org.id, is_default=True, email=email,
            ))
        return rows
    return []


def generate_verification_otp_with_status(db: Session, user_id: int, email: str) -> dict:
    user = lock_user(db, user_id=user_id)
    email = email.strip().lower()
    try:
        delivery = (user and user.email == email and user.verification_status == PENDING_EMAIL
                    and issue_email_code(db, user, email, _email_otp_purpose(user),
                                         _send_otp_for_user(user.role), require_pending=True))
    except HTTPException as exc:
        if exc.status_code != 429:
            raise
        response = {"email_sent": False, "email_status": "quota_exhausted", "email_error": exc.detail, "email_error_code": "otp_rate_limited",
                    "retry_after": int(exc.headers["Retry-After"])}
    else:
        response = delivery_response(delivery)
    return {**response, "reason": response["email_error"]}


def verify_verification_otp(
    db: Session,
    email: str,
    otp: str,
    *,
    role: str | None = None,
    account_authorization: str | None = None,
) -> dict:
    email = (email or "").strip().lower()
    user = _resolve_pending_user(db, email, role=role, account_authorization=account_authorization)
    verify_email_code(db, user, email, _email_otp_purpose(user), otp.strip())
    user.verification_status = PENDING_APPROVAL
    for row, _ in _application_rows(db, user, email):
        if getattr(row, "verification_status", None) == PENDING_EMAIL:
            row.verification_status = PENDING_APPROVAL
    db.add(AuditLog(user_id=user.id, event_type="OTP_VERIFIED", entity_type="USER", entity_id=str(user.id),
                    action=json.dumps({"actor_id": user.id, "actor_role": user.role}), status="SUCCESS"))
    from services.stakeholder_notices import enqueue_for_user

    enqueue_for_user(db, user, "email_verified")
    db.commit()
    return {"message": "Email verified successfully. Your application is awaiting administrator review.", "status": PENDING_APPROVAL, "role": user.role}


def resend_verification_otp(
    db: Session,
    email: str,
    *,
    role: str | None = None,
    account_authorization: str | None = None,
) -> dict:
    email = (email or "").strip().lower()
    user = _resolve_pending_user(db, email, role=role, account_authorization=account_authorization)
    return resend_locked_registration(db, user)


def resend_locked_registration(db, user):
    if user.verification_status != PENDING_EMAIL or not user.email or user.role == "patient":
        raise HTTPException(409, "This registration is not awaiting a verification email.")
    email = user.email
    delivery = issue_email_code(db, user, email, _email_otp_purpose(user), _send_otp_for_user(user.role), require_pending=True)
    if not delivery:
        raise delivery_error(delivery)
    return {"message": "A new verification code was sent to your email.", "email_sent": True, "role": user.role}


def correct_verification_email(db, email, new_email, password, account_authorization, *, role=None):
    from identity_models import IdentityCredential, IdentityRole, ProfessionalAddress
    from routers.account import password_owner
    from routers.auth import _password_matches, _validate_role_email_ownership
    from services.email_service import _is_synthetic_email
    from services.governance import require_enabled_user
    from services.identity import bearer_claims, require_session

    email = (email or "").strip().lower()
    new_email = (new_email or "").strip().lower()
    user = _resolve_pending_user(db, email, role=role, account_authorization=account_authorization)
    require_enabled_user(db, user.id)
    role_link = db.get(IdentityRole, user.id)
    if account_authorization:
        account = require_session(db, bearer_claims(account_authorization))
        authorized = role_link and role_link.identity_id == account.identity_id
    else:
        owner = password_owner(db, role_link.identity_id) if (role_link and not user.password) else user
        authorized = bool(password and owner and owner.password and _password_matches(password, owner.password))
    if not authorized:
        raise HTTPException(403, "Could not authorize this pending registration.")
    if new_email == email or _is_synthetic_email(new_email) or _is_synthetic_email(email):
        raise HTTPException(422, "Enter a different deliverable email address.")
    claimed = db.query(IdentityCredential).filter_by(address=new_email).first()
    if claimed and (not role_link or claimed.identity_id != role_link.identity_id):
        raise HTTPException(409, "That email address is unavailable.")
    identity_obj = db.get(User, user.id)
    del identity_obj
    if role_link:
        from identity_models import Identity
        ident = db.get(Identity, role_link.identity_id)
    else:
        ident = None
    _validate_role_email_ownership(db, ident, new_email, user.role)
    try:
        for row, fields in _application_rows(db, user, email):
            for field in fields:
                if getattr(row, field) == email:
                    setattr(row, field, new_email)
        user.email = new_email
        old_address = db.get(ProfessionalAddress, email)
        if old_address and old_address.user_id == user.id:
            other_same = None
            if role_link:
                other_same = db.query(User).join(IdentityRole, IdentityRole.user_id == User.id).filter(
                    IdentityRole.identity_id == role_link.identity_id,
                    User.id != user.id,
                    func.lower(User.email) == email,
                ).first()
            if other_same:
                old_address.user_id = other_same.id
            else:
                db.delete(old_address)
                db.flush()
        if db.get(ProfessionalAddress, new_email) is None:
            db.add(ProfessionalAddress(email=new_email, user_id=user.id))
        purpose = _email_otp_purpose(user)
        db.query(EmailVerificationToken).filter(
            EmailVerificationToken.user_id == user.id,
            EmailVerificationToken.email == email,
            EmailVerificationToken.is_used.is_(False),
            EmailVerificationToken.token_type.in_((purpose, "OTP")),
        ).update({"is_used": True}, synchronize_session=False)
        # Keep the same request limits across address changes and retain the corrected address on delivery failure.
        delivery = issue_email_code(db, user, new_email, purpose, _send_otp_for_user(user.role), require_pending=True)
    except HTTPException as exc:
        if exc.status_code != 429:
            raise
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "That email address is unavailable.") from None
        return {"email": new_email, "email_sent": False, "email_error": exc.detail, "email_error_code": "otp_rate_limited",
                "retry_after": int(exc.headers["Retry-After"])}
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "That email address is unavailable.") from None
    return {"email": new_email, **delivery_response(delivery)}


def request_application_status_otp(db: Session, org: Organization, owner_user: User, email: str):
    """Issue a bounded 6-digit OTP to prove email ownership before application status disclosure."""
    email_clean = (email or "").strip().lower()
    locked_user = lock_user(db, user_id=owner_user.id)
    if not locked_user:
        return None
    purpose = f"APP_STATUS:{org.id}"
    return issue_email_code(
        db,
        locked_user,
        email_clean,
        purpose,
        _send_otp_for_user(locked_user.role),
        require_pending=False,
    )


def verify_application_status_otp(db: Session, org: Organization, owner_user: User, email: str, otp: str) -> None:
    """Verify and consume an application-status email OTP under user row lock."""
    email_clean = (email or "").strip().lower()
    locked_user = lock_user(db, user_id=owner_user.id)
    if not locked_user:
        raise HTTPException(400, "No active code. Request a new code.")
    verify_email_code(db, locked_user, email_clean, f"APP_STATUS:{org.id}", (otp or "").strip(), consume=True)
    db.add(AuditLog(
        user_id=locked_user.id,
        organization_id=org.id,
        event_type="APPLICATION_STATUS_OTP_VERIFIED",
        entity_type="ORGANIZATION",
        entity_id=str(org.id),
        action=json.dumps({"actor_id": locked_user.id, "actor_role": locked_user.role}),
        status="SUCCESS",
    ))
    db.commit()
