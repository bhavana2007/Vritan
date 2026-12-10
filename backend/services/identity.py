from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import with_loader_criteria

from identity_models import FirebaseSubject, Identity, IdentityCredential, IdentityRole, IdentitySession, ProfessionalAddress, RoleDraft
from models import User
from org_models import Branch, Organization, OrganizationMembership
from security import ACCESS_TOKEN_EXPIRE_DAYS, InvalidTokenError, create_access_token, decode_access_token
from settings import hosted


ROLES = {"patient", "doctor", "hospital_admin", "branch_admin", "pharmacist", "lab_tech", "government_authority"}
ENROLLMENT_PATHS = {"/register", "/register-doctor", "/register-hospital", "/register-pharmacy",
                    "/register-gov-authority", "/register-lab", "/account/branch-invitation", "/correct-verification-email"}


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def uid_key(uid):
    # Firebase UIDs are case-sensitive, even when the MariaDB collation is not.
    return sha256(uid.encode()).hexdigest()


def commit_identity(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This identity, contact, or role is already registered. Sign in and try again.") from None


def identity_for_user(db, user):
    if user.role not in ROLES:
        raise HTTPException(403, "This account cannot manage stakeholder roles")
    # Serialize lazy upgrades of a legacy workspace across concurrent sign-ins.
    db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    role = db.scalar(select(IdentityRole).where(IdentityRole.user_id == user.id).with_for_update())
    if role:
        return db.get(Identity, role.identity_id)
    identity = Identity()
    db.add(identity)
    db.flush()
    db.add(IdentityRole(user_id=user.id, identity_id=identity.id, role=user.role))
    if user.email and user.role != "patient" and db.get(ProfessionalAddress, user.email) is None:
        db.add(ProfessionalAddress(email=user.email, user_id=user.id))
    db.flush()
    return identity


def require_identity(db, identity_id, *, lock=False):
    query = select(Identity).where(Identity.id == identity_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    identity = db.scalar(query)
    if not identity or identity.suspended:
        raise HTTPException(403, "This sign-in identity is unavailable")
    return identity


def create_session(db, identity):
    require_identity(db, identity.id)
    session = IdentitySession(id=token_urlsafe(32), identity_id=identity.id,
                              expires_at=utc_now() + (timedelta(hours=2) if hosted() else timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)))
    db.add(session)
    commit_identity(db)
    return session


def account_token(session, *, sign_in_method=None):
    return session_token(session, -session.identity_id, "account", sign_in_method=sign_in_method)


def session_token(session, user_id, role, *, organization_id=None, branch_id=None, sign_in_method=None):
    return create_access_token(user_id=user_id, role=role, email=None, mobile=None, is_verified=role != "account",
                               session_id=session.id, expires_at=session.expires_at.replace(tzinfo=timezone.utc),
                               organization_id=organization_id, branch_id=branch_id, sign_in_method=sign_in_method)


def require_session(db, claims, *, workspace=False):
    sid = claims.get("sid")
    session = db.get(IdentitySession, sid) if isinstance(sid, str) and sid else None
    if not session or session.revoked or session.expires_at <= utc_now():
        raise HTTPException(401, "Sign in again to refresh access")
    require_identity(db, session.identity_id)
    if workspace:
        role = db.get(IdentityRole, int(claims["sub"]))
        if not role or role.identity_id != session.identity_id or role.role != claims.get("role"):
            raise HTTPException(403, "Workspace access unavailable")
    elif claims.get("role") != "account" or int(claims["sub"]) != -session.identity_id:
        raise HTTPException(403, "An account session is required")
    return session


def bearer_claims(authorization):
    header = authorization or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "Sign in to continue")
    try:
        claims = decode_access_token(token.strip())
        int(claims["sub"])
    except (InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(401, "Invalid or expired sign-in session") from None
    return claims


def enrollment_identity(db, authorization, role):
    if not authorization:
        return None
    claims = bearer_claims(authorization)
    session = require_session(db, claims)
    db.info["registration_sign_in_method"] = claims.get("sign_in_method")
    identity = require_identity(db, session.identity_id, lock=True)
    if db.query(IdentityRole).filter_by(identity_id=identity.id, role=role).first():
        raise HTTPException(409, "You already have an application or workspace for this role")
    return identity


def attach_role(db, identity, user, *, applicant=None):
    if user.email and user.role != "patient":
        existing_addr = db.get(ProfessionalAddress, user.email)
        if existing_addr is None:
            db.add(ProfessionalAddress(email=user.email, user_id=user.id))
        elif identity is not None:
            owner_role = db.get(IdentityRole, existing_addr.user_id)
            if not owner_role or owner_role.identity_id != identity.id:
                raise HTTPException(409, "This email is already linked to another account.")
        else:
            raise HTTPException(409, "An account already exists for this email.")
    if user.role not in {"patient", "branch_admin"}:
        record_registration_submission(db, user, method="conventional" if identity is None else None, applicant=applicant)
    if identity is None:
        return
    db.add(IdentityRole(user_id=user.id, identity_id=identity.id, role=user.role))
    draft = db.get(RoleDraft, (identity.id, user.role))
    if draft:
        db.delete(draft)


def record_registration_submission(db, user, *, method=None, applicant=None):
    import json
    from org_models import AuditLog

    method = db.info.get("registration_sign_in_method") or method
    event = f"registration_submitted_{method}" if method in {"google", "phone", "conventional"} else "registration_submitted"
    db.add(AuditLog(event_type=event, entity_type="registration_account", entity_id=str(user.id),
                    user_id=user.id, action=json.dumps({"applicant": applicant} if applicant else {}), status="SUCCESS"))


def find_credential(db, provider, project, uid):
    return db.query(IdentityCredential).filter_by(provider=provider, project=project, uid=uid_key(uid)).one_or_none()


def bind_credential(db, identity, provider, project, uid, address):
    key = uid_key(uid)
    existing = db.get(IdentityCredential, (identity.id, provider))
    if existing:
        if (existing.project, existing.uid, existing.address) == (project, key, address):
            return existing
        raise HTTPException(409, "A different credential is already linked to this account")
    subject = db.get(FirebaseSubject, (project, key))
    claimed = db.query(IdentityCredential).filter_by(address=address).first()
    if (subject and subject.identity_id != identity.id) or claimed:
        raise HTTPException(409, "This credential is already linked to an account")
    if not subject:
        db.add(FirebaseSubject(project=project, uid=key, identity_id=identity.id))
        db.flush()
    linked = IdentityCredential(identity_id=identity.id, provider=provider, project=project, uid=key, address=address)
    db.add(linked)
    return linked


def revoke_user_sessions(db, user_id):
    role = db.get(IdentityRole, user_id)
    if role:
        db.execute(update(IdentitySession).where(IdentitySession.identity_id == role.identity_id).values(revoked=True))


def eligible_memberships(db, user):
    member_role = {"hospital_admin": "admin", "branch_admin": "branch_admin"}.get(user.role)
    if not member_role:
        return []
    if user.role == "branch_admin" and (user.verification_status or "").upper() != "APPROVED":
        return []
    memberships = db.query(OrganizationMembership).join(
        Organization, Organization.id == OrganizationMembership.organization_id,
    ).outerjoin(Branch, Branch.id == OrganizationMembership.branch_id).filter(
        OrganizationMembership.user_id == user.id, OrganizationMembership.role == member_role,
        OrganizationMembership.status == "ACTIVE", OrganizationMembership.is_deleted.is_(False),
        Organization.is_active.is_(True), Organization.is_deleted.is_(False),
        Organization.verification_status.in_(("APPROVED", "VERIFIED")),
    )
    if member_role == "branch_admin":
        memberships = memberships.filter(
            Organization.status == "ACTIVE", Branch.organization_id == Organization.id,
            Branch.is_active.is_(True), Branch.is_deleted.is_(False), Branch.status == "ACTIVE",
        )
    else:
        memberships = memberships.filter(OrganizationMembership.branch_id.is_(None))
    return memberships.order_by(OrganizationMembership.id).all()


def membership_scope(db, user, organization_id=None, branch_id=None):
    memberships = eligible_memberships(db, user)
    if user.role not in {"hospital_admin", "branch_admin"}:
        if organization_id is not None or branch_id is not None:
            raise HTTPException(403, "This workspace has no organization scope")
        return None
    for membership in memberships:
        if (organization_id is None or membership.organization_id == organization_id) and (
                branch_id is None or membership.branch_id == branch_id):
            return membership
    raise HTTPException(403, "No active membership matches this workspace")


def authorized_branch_memberships(db, user):
    """Return the approved branch assignments in the active token's workspace, if selected."""
    if user.role != "branch_admin":
        return []
    scope = db.info.get("account_membership_scope")
    return [member for member in eligible_memberships(db, user)
            if not scope or scope[0] != user.id or scope[1] == member.id]


def limit_membership_reads(execute_state):
    """Limit the actor's own memberships to the selected workspace on subsequent queries."""
    scope = execute_state.session.info.get("account_membership_scope")
    if not scope or not execute_state.is_select:
        return
    user_id, membership_id = scope
    execute_state.statement = execute_state.statement.options(with_loader_criteria(
        OrganizationMembership,
        lambda membership: (membership.user_id != user_id) | (membership.id == membership_id),
        include_aliases=True,
    ))
