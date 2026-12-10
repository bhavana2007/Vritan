"""Shared governance policy. Medical access still uses the existing consent gates."""

import json

from fastapi import Depends, Header, HTTPException, WebSocketException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased
from starlette.requests import HTTPConnection

from database import get_db
from models import Admin, Doctor, GovernmentAuthority, Laboratory, User
from org_models import AuditLog, Branch, Organization
from pharmacy_models import Pharmacy
from security import InvalidTokenError, decode_access_token
from identity_models import IdentityRole
from services.identity import ENROLLMENT_PATHS, limit_membership_reads, membership_scope, require_identity, require_session
from services.audit_service import log_privacy_event


VERIFICATION_TARGETS = {
    "doctor": (Doctor, Doctor.user_id, Doctor.full_name, Doctor.vritan_id),
    "hospital": (Organization, Organization.id, Organization.name, Organization.vritan_id),
    "branch": (Branch, Branch.id, Branch.name, Branch.branch_uid),
    "pharmacy": (Pharmacy, Pharmacy.id, Pharmacy.name, Pharmacy.vritan_id),
    "lab": (Laboratory, Laboratory.id, Laboratory.name, Laboratory.vritan_id),
    "government": (GovernmentAuthority, GovernmentAuthority.id, GovernmentAuthority.agency_name, GovernmentAuthority.vritan_id),
}
VERIFICATION_STATES = {
    "PENDING": ("PENDING", "PENDING_ADMIN_APPROVAL", "PENDING_ADMIN_VERIFICATION", "PENDING_APPROVAL"),
    "UNDER_REVIEW": ("UNDER_REVIEW",),
    "APPROVED": ("APPROVED", "VERIFIED"),
    "REJECTED": ("REJECTED",),
    "RESUBMISSION_REQUIRED": ("RESUBMISSION_REQUIRED",),
    "SUSPENDED": ("SUSPENDED",),
    "REVOKED": ("REVOKED",),
}
REASONS = {
    "START_REVIEW": ("application_received", "resubmission_received"),
    "APPROVE": ("eligibility_verified",),
    "REJECT": ("eligibility_failed", "documents_invalid"),
    "REQUEST_RESUBMISSION": (
        "documents_missing", "documents_need_correction", "professional_licence_required",
        "authorization_letter_required", "identity_evidence_needs_correction", "registration_details_need_correction",
    ),
    "SUSPEND": ("policy_violation", "account_security", "credential_expired"),
    "REACTIVATE": ("issue_resolved", "credential_reverified"),
    "REVOKE": ("eligibility_lost", "credential_revoked"),
}
TRANSITIONS = {
    "START_REVIEW": ({"PENDING", "RESUBMISSION_REQUIRED", "REJECTED"}, "UNDER_REVIEW"),
    "APPROVE": ({"PENDING", "UNDER_REVIEW"}, "APPROVED"),
    "REJECT": ({"PENDING", "UNDER_REVIEW"}, "REJECTED"),
    "REQUEST_RESUBMISSION": ({"PENDING", "UNDER_REVIEW", "REJECTED"}, "RESUBMISSION_REQUIRED"),
    "SUSPEND": ({"APPROVED"}, "SUSPENDED"),
    "REACTIVATE": ({"SUSPENDED"}, "APPROVED"),
    "REVOKE": ({"APPROVED", "SUSPENDED"}, "REVOKED"),
}
ACCOUNT_EVENTS = ("governance_account_suspended", "governance_account_reactivated")
ADMIN_PASSWORD_RESET_EVENT = "administrator_password_reset"
ADMIN_LOGIN_EMAIL_CHANGE_EVENT = "administrator_login_email_changed"


def verification_state(value):
    normalized = (value or "").upper()
    return next((key for key, aliases in VERIFICATION_STATES.items() if normalized in aliases), normalized or "UNSPECIFIED")


def verification_choices(value):
    state = verification_state(value)
    return {action: REASONS[action] for action, (sources, _) in TRANSITIONS.items() if state in sources}


def account_event():
    event = aliased(AuditLog)
    return (
        select(event.event_type)
        .where(event.user_id == User.id, event.entity_type == "stakeholder_account", event.event_type.in_(ACCOUNT_EVENTS),
               event.status == "SUCCESS")
        .order_by(event.id.desc()).limit(1).correlate(User).scalar_subquery()
    )


def governance_hold():
    return func.coalesce(account_event() == ACCOUNT_EVENTS[0], False)


def account_suspended():
    return or_(governance_hold(), func.coalesce(func.upper(User.verification_status) == "SUSPENDED", False))


def latest_account_decision(db: Session, account_id: int, *, administrator: bool = False):
    scope = (AuditLog.entity_type == "administrator_account", AuditLog.entity_id == str(account_id)) if administrator else (
        AuditLog.entity_type == "stakeholder_account", AuditLog.user_id == account_id,
    )
    events = (*ACCOUNT_EVENTS, ADMIN_PASSWORD_RESET_EVENT, ADMIN_LOGIN_EMAIL_CHANGE_EVENT) if administrator else ACCOUNT_EVENTS
    return db.execute(
        select(AuditLog.event_type, AuditLog.action)
        .where(*scope, AuditLog.event_type.in_(events), AuditLog.status == "SUCCESS")
        .order_by(AuditLog.id.desc()).limit(1),
    ).first()


def require_fresh_session(claims, decision):
    if decision is None:
        return
    try:
        cutoff = json.loads(decision.action).get("session_cutoff_us")
        if type(cutoff) is not int:
            return
        issued = claims.get("session_issued_us")
        if type(issued) is not int:
            issued = int(claims["iat"]) * 1_000_000
    except (AttributeError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Sign in again to refresh access") from None
    if issued <= cutoff:
        raise HTTPException(status_code=401, detail="Sign in again to refresh access")


def require_enabled_user(db: Session, user_id: int, claims=None):
    current = db.execute(select(User.role, User.verification_status).where(User.id == user_id)).first()
    if current is None or (claims is not None and current.role != claims.get("role")):
        raise HTTPException(status_code=401, detail="Sign in again to refresh access")
    decision = latest_account_decision(db, user_id)
    if (current.verification_status or "").upper() == "SUSPENDED" or (decision and decision.event_type == ACCOUNT_EVENTS[0]):
        raise HTTPException(status_code=403, detail="Account suspended by governance")
    if claims is not None:
        if (current.verification_status or "").upper() in {"REJECTED", "REVOKED", "RESUBMISSION_REQUIRED"}:
            raise HTTPException(403, "Workspace access is restricted by governance")
        require_fresh_session(claims, decision)
        if claims.get("sid"):
            require_session(db, claims, workspace=True)
        else:
            link = db.get(IdentityRole, user_id)
            if link:
                require_identity(db, link.identity_id)


def enforce_governance_access(connection: HTTPConnection, db: Session = Depends(get_db)):
    header = connection.headers.get("authorization", "")
    token = header.partition(" ")[2].strip() if header.lower().startswith("bearer ") else ""
    if connection.scope["type"] == "websocket":
        offered = [item.strip() for header in connection.headers.getlist("sec-websocket-protocol") for item in header.split(",")]
        if len(offered) == 2 and offered[0] == "vritan.voice":
            token = offered[1]
    if not token:
        return
    try:
        claims = decode_access_token(token)
        user_id = int(claims["sub"])
    except (InvalidTokenError, KeyError, TypeError, ValueError):
        return  # The endpoint handles its normal authentication failure.
    try:
        if claims.get("role") == "admin":
            administrator = db.get(Admin, user_id)
            if administrator is None or not administrator.is_active:
                raise HTTPException(status_code=401, detail="Admin account not found or inactive")
            require_fresh_session(claims, latest_account_decision(db, user_id, administrator=True))
        elif claims.get("role") == "account":
            path = connection.url.path.rstrip("/")
            if connection.scope["type"] != "http" or not path.startswith("/account/") and path not in ENROLLMENT_PATHS:
                raise HTTPException(403, "Select an authorized workspace first")
            require_session(db, claims)
        else:
            require_enabled_user(db, user_id, claims)
            if claims.get("sid"):
                from sqlalchemy import event
                from routers.auth import _enforce_stakeholder_account_status

                user = db.get(User, user_id)
                _enforce_stakeholder_account_status(db, user, "", audit=False)
                membership = membership_scope(db, user, claims.get("organization_id"), claims.get("branch_id"))
                if membership:
                    if (claims.get("organization_id"), claims.get("branch_id")) != (membership.organization_id, membership.branch_id):
                        raise HTTPException(403, "Switch to an active organization workspace")
                    db.info["account_membership_scope"] = (user_id, membership.id)
                    if not event.contains(db, "do_orm_execute", limit_membership_reads):
                        event.listen(db, "do_orm_execute", limit_membership_reads)
    except HTTPException:
        if connection.scope["type"] == "websocket":
            raise WebSocketException(code=1008) from None
        raise


def require_current_admin(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Admin:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )

    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = decode_access_token(token)
        admin_id = int(payload.get("sub", ""))
    except (InvalidTokenError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from None

    if payload.get("role") != "admin":
        actor = db.get(User, admin_id)
        if actor and actor.role == payload.get("role"):
            log_privacy_event(db, actor_id=actor.id, actor_role=actor.role, resource="governance_access",
                              resource_id=actor.id, action="authorization_admin_denied", outcome="DENIED")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )

    admin = db.query(Admin).filter(Admin.id == admin_id).first()
    if not admin or not admin.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin account not found or inactive",
        )
    require_fresh_session(payload, latest_account_decision(db, admin_id, administrator=True))
    return admin
