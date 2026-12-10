import json
import re
from hmac import compare_digest

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from firebase_config import verify_firebase_google_token
from identity_models import Identity, IdentityCredential, IdentityRole, RoleDraft, RoleEvidence
from models import Doctor, EmailVerificationToken, GovernmentAuthority, Laboratory, LabTechnician, Patient, User
from org_models import Branch, InvitationStatus, Organization, OrganizationInvitation, OrganizationMembership, StaffRole
from pharmacy_models import Pharmacy
from schemas import GoogleLoginRequest, UserLogin, UserPublic
from services.audit_service import log_privacy_event
from services.governance import require_enabled_user
from services.identity import (
    ROLES, account_token, bearer_claims, bind_credential, commit_identity, create_session, eligible_memberships,
    find_credential, identity_for_user, membership_scope, require_identity, require_session, session_token, utc_now,
)
from settings import app_environment, configured_values


router = APIRouter(prefix="/account", tags=["Account"])


class WorkspaceRequest(BaseModel):
    role: str
    organization_id: int | None = Field(None, gt=0)
    branch_id: int | None = Field(None, gt=0)


class GoogleEntry(GoogleLoginRequest):
    enroll: bool = False


class PhoneLink(BaseModel):
    mobile: str = Field(max_length=32)
    firebase_id_token: str = Field(max_length=8192)


class DraftBody(BaseModel):
    fields: dict[str, str | bool | int | None]


class BranchInvitation(BaseModel):
    token: SecretStr
    mobile: str | None = Field(None, max_length=32)
    firebase_id_token: str | None = Field(None, max_length=8192)


DRAFT_FIELDS = {
    "patient": set("fullName dob gender mobile bloodGroup pinCode locState district mandal city municipality urbanRural consentTerms consentPrivacy consentStorage consentAnalytics consentResearch consentMarketing".split()),
    "doctor": set("name fullName email phone hospital hospitalVritanId specialization secondarySpecialization yearsOfExperience experience qualification registrationCouncil languagesSpoken clinicAddress clinicPinCode clinicState clinicDistrict clinicMandal clinicCity consultationModes practiceType clinicName medicalLicenseNumber licenseNumber".split()),
    "hospital_admin": set("name legalName orgType regNumber gstNumber nabhStatus nablStatus yearEstablished website country state district city mandal pincode address latitude longitude adminName adminDesignation adminEmail adminPhone acceptDeclaration".split()),
    "pharmacist": set("email pharmacyName pharmacyLicense pharmacyAddress fullName phone".split()),
    "government_authority": set("email agencyName jurisdictionLevel jurisdictionRegion officerName designation phone".split()),
    "lab_tech": set("email labName labLicense labAddress techName techEmployeeId phone".split()),
}


def current_account(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    claims = bearer_claims(authorization)
    session = require_session(db, claims)
    db.info["account_sign_in_method"] = claims.get("sign_in_method")
    return session


def google_claims(token):
    try:
        claims = verify_firebase_google_token(token)
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from None
    except ValueError as error:
        raise HTTPException(401, str(error)) from None
    project, uid, email = (str(claims.get(field) or "").strip() for field in ("aud", "uid", "email"))
    if not project or len(project) > 128 or not uid or len(uid) > 128 or not email or len(email) > 255:
        raise HTTPException(401, "Invalid Google identity claims")
    name = str(claims.get("name") or "").strip()[:100]
    return project, uid, email.lower(), name


def workspace_response(db, account, user, membership=None, *, sign_in_method=None):
    from routers.auth import _public_user

    public = _public_user(user, db)
    if membership:
        public.organization_id = membership.organization_id
        public.organization_vritan_id = membership.organization.vritan_id or ""
        public.name = public.hospital = membership.organization.name
        public.branch_id = membership.branch_id
        public.branch_name = membership.branch.name if membership.branch else None
        if user.role == "hospital_admin":
            public.verification_status = "APPROVED"
    return {"access_token": session_token(account, user.id, user.role,
                                           organization_id=membership.organization_id if membership else None,
                                           branch_id=membership.branch_id if membership else None,
                                           sign_in_method=sign_in_method),
            "account_token": account_token(account, sign_in_method=sign_in_method), "user": public}


def account_response(account, identity, *, sign_in_method=None):
    token = account_token(account, sign_in_method=sign_in_method)
    return {"access_token": token, "account_token": token,
            "user": UserPublic(id=-identity.id, role="account", name=identity.name or "Vritan account")}


def role_state(db, user):
    from routers.auth import _stakeholder_status

    state, active = _stakeholder_status(db, user)
    try:
        require_enabled_user(db, user.id)
    except HTTPException:
        return "SUSPENDED", []
    workspaces = eligible_memberships(db, user) if state == "APPROVED" and active else []
    if state == "APPROVED" and (not active or user.role in {"hospital_admin", "branch_admin"} and not workspaces):
        state = "INACTIVE"
    return state, workspaces


@router.post("/session")
def upgrade_session(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    from routers.auth import _enforce_stakeholder_account_status

    claims = bearer_claims(authorization)
    if claims.get("role") not in ROLES:
        raise HTTPException(403, "A stakeholder sign-in is required")
    user = db.get(User, int(claims["sub"]))
    require_enabled_user(db, int(claims["sub"]), claims)
    _enforce_stakeholder_account_status(db, user, "", audit=False)
    if claims.get("sid"):
        return {"account_token": account_token(require_session(db, claims, workspace=True),
                                               sign_in_method=claims.get("sign_in_method"))}
    return {"account_token": account_token(create_session(db, identity_for_user(db, user)))}


@router.post("/password")
def account_password(payload: UserLogin, db: Session = Depends(get_db)):
    from routers.auth import _authenticate_identity_or_user

    user, identity = _authenticate_identity_or_user(db, payload.identifier, payload.password)
    require_enabled_user(db, user.id)
    return account_response(create_session(db, identity), identity, sign_in_method="conventional")


def password_owner(db, identity_id, *, lock=False):
    query = db.query(User).join(IdentityRole, User.id == IdentityRole.user_id).filter(
        IdentityRole.identity_id == identity_id, User.password.is_not(None), User.role != "patient",
    ).order_by(User.id)
    if lock:
        query = query.populate_existing().with_for_update()
    return query.first()


@router.get("/password-details")
def password_details(account=Depends(current_account), db: Session = Depends(get_db)):
    user = password_owner(db, account.identity_id)
    if user:
        identifier = user.email or (user.doctor.email if user.doctor else None) or user.vritan_id
        return {"identifier": identifier}
    return {"identifier": None}


class PasswordChange(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=1024)
    new_password: SecretStr = Field(min_length=8, max_length=128)


@router.post("/change-password")
def change_account_password(payload: PasswordChange, account=Depends(current_account), db: Session = Depends(get_db)):
    from routers.auth import _password_matches
    from security import hash_password
    from identity_models import IdentitySession

    user = password_owner(db, account.identity_id, lock=True)
    if not user:
        raise HTTPException(400, "This account signs in with Google or a verified phone.")
    require_enabled_user(db, user.id)
    if not _password_matches(payload.current_password.get_secret_value(), user.password):
        raise HTTPException(400, "Incorrect current password.")
    user.password = hash_password(payload.new_password.get_secret_value())
    db.query(EmailVerificationToken).filter(
        EmailVerificationToken.user_id == user.id, EmailVerificationToken.is_used.is_(False),
        EmailVerificationToken.token_type.in_(("PWD_RESET", "PASSWORD_SETUP")),
    ).update({"is_used": True}, synchronize_session=False)
    db.query(IdentitySession).filter(
        IdentitySession.identity_id == account.identity_id, IdentitySession.id != account.id,
    ).update({"revoked": True}, synchronize_session=False)
    db.commit()
    return {"message": "Password changed successfully."}


@router.post("/google")
def account_google(payload: GoogleEntry, db: Session = Depends(get_db), request: Request = None):
    from routers.auth import _resolve_password_login_user

    project, uid, email, name = google_claims(payload.firebase_id_token)
    linked = find_credential(db, "google", project, uid)
    if linked:
        identity = require_identity(db, linked.identity_id)
    else:
        user = _resolve_password_login_user(db, email)
        legacy_uid_owner = db.query(User).filter(User.firebase_uid == uid).first()
        if user and user.role in ROLES - {"patient"} and user.firebase_uid == uid:
            # Existing provider bindings can be imported. Email alone never authorizes an import.
            identity = identity_for_user(db, user)
            require_identity(db, identity.id, lock=True)
        elif user or legacy_uid_owner or db.query(Patient.id).filter(Patient.firebase_uid == uid).first():
            raise HTTPException(409, "Sign in to your existing Vritan account and link Google from Account")
        elif not payload.enroll:
            raise HTTPException(404, "No account is linked to this Google sign-in")
        else:
            if app_environment() == "staging":
                code = request.headers.get("X-Staging-Code", "").encode() if request else b""
                if not any(compare_digest(code, allowed.encode()) for allowed in configured_values("STAGING_ENROLLMENT_CODES")):
                    raise HTTPException(403, "An approved staging access code is required")
            identity = Identity(name=name or None)
            db.add(identity)
            db.flush()
        try:
            bind_credential(db, identity, "google", project, uid, email)
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "This Google sign-in is already linked") from None
        if name and not identity.name:
            identity.name = name
    account = create_session(db, identity)
    if payload.expected_role:
        from routers.auth import _STAKEHOLDER_GOOGLE_ROLE_MAP

        allowed = _STAKEHOLDER_GOOGLE_ROLE_MAP.get(payload.expected_role, {payload.expected_role})
        users = db.query(User).join(IdentityRole, IdentityRole.user_id == User.id).filter(
            IdentityRole.identity_id == identity.id, IdentityRole.role.in_(allowed)).order_by(User.id).all()
        for user in users:
            state, memberships = role_state(db, user)
            if state == "APPROVED":
                return workspace_response(db, account, user, memberships[0] if memberships else None, sign_in_method="google")
    return account_response(account, identity, sign_in_method="google")


@router.post("/link/google")
def link_google(payload: GoogleLoginRequest, account=Depends(current_account), db: Session = Depends(get_db)):
    from routers.auth import _resolve_password_login_user

    project, uid, email, name = google_claims(payload.firebase_id_token)
    identity = require_identity(db, account.identity_id, lock=True)
    if not db.query(IdentityRole.user_id).filter_by(identity_id=identity.id).first():
        raise HTTPException(403, "Complete a registration before adding another sign-in")
    owners = db.query(User).outerjoin(Patient).filter((User.firebase_uid == uid) | (Patient.firebase_uid == uid)).all()
    email_owner = _resolve_password_login_user(db, email)
    if email_owner:
        owners.append(email_owner)
    for user in owners:
        role = db.get(IdentityRole, user.id)
        if not role or role.identity_id != identity.id:
            raise HTTPException(409, "This Google identity conflicts with another existing account")
    try:
        bind_credential(db, identity, "google", project, uid, email)
        if name and not identity.name:
            identity.name = name
        commit_identity(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This Google sign-in is already linked") from None
    return {"linked": True}


class GoogleUnlinkRequest(BaseModel):
    password: SecretStr | None = Field(default=None, min_length=1, max_length=1024)
    firebase_id_token: str | None = Field(default=None, min_length=1)


@router.post("/unlink/google")
def unlink_google(payload: GoogleUnlinkRequest, account=Depends(current_account), db: Session = Depends(get_db)):
    from identity_models import FirebaseSubject
    from routers.auth import _password_matches
    from services.identity import uid_key

    identity = require_identity(db, account.identity_id, lock=True)
    google_cred = db.get(IdentityCredential, (identity.id, "google"))
    if not google_cred:
        raise HTTPException(404, "No Google sign-in is linked to this account.")

    owner = password_owner(db, identity.id, lock=True)
    phone_cred = db.get(IdentityCredential, (identity.id, "phone"))
    if not owner and not phone_cred:
        raise HTTPException(409, "Add a password or verified phone sign-in method before unlinking Google.")

    if owner:
        secret = payload.password.get_secret_value() if payload.password else ""
        if not secret or not _password_matches(secret, owner.password):
            raise HTTPException(401, "Enter your current account password to unlink Google sign-in.")
    else:
        if not payload.firebase_id_token:
            raise HTTPException(401, "Reauthenticate with your linked Google account before unlinking.")
        project, uid, _, _ = google_claims(payload.firebase_id_token)
        if (project, uid_key(uid)) != (google_cred.project, google_cred.uid):
            raise HTTPException(403, "Reauthenticate with the same linked Google account.")

    proj, key = google_cred.project, google_cred.uid
    db.delete(google_cred)
    db.flush()
    other_same = db.query(IdentityCredential).filter_by(identity_id=identity.id, project=proj, uid=key).first()
    if not other_same:
        subject = db.get(FirebaseSubject, (proj, key))
        if subject and subject.identity_id == identity.id:
            db.delete(subject)
    commit_identity(db)
    return {"linked": False}


@router.post("/link/phone")
def link_phone(payload: PhoneLink, account=Depends(current_account), db: Session = Depends(get_db)):
    from routers.auth import _commit_phone_exchange, _unspent_phone_exchange, verified_phone_claims

    uid, phone, project = verified_phone_claims(payload.firebase_id_token, payload.mobile)
    identity = require_identity(db, account.identity_id, lock=True)
    fingerprint = _unspent_phone_exchange(db, payload.firebase_id_token)
    bind_account_phone(db, identity, uid, phone, project)
    _commit_phone_exchange(db, None, fingerprint)
    return {"linked": True}


def bind_account_phone(db, identity, uid, phone, project):
    from routers.auth import _patient_phone_variants

    variants = _patient_phone_variants(phone)
    owners = db.query(User).outerjoin(Patient).filter(
        User.phone_number.in_(variants) | (User.firebase_uid == uid) |
        Patient.mobile.in_(variants) | (Patient.firebase_uid == uid)).all()
    for owner in owners:
        role = db.get(IdentityRole, owner.id)
        if not role or role.identity_id != identity.id:
            raise HTTPException(409, "This phone conflicts with another existing account")
    try:
        bind_credential(db, identity, "phone", project, uid, phone)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This phone is already linked") from None


@router.get("/roles")
def roles(account=Depends(current_account), db: Session = Depends(get_db)):
    identity = require_identity(db, account.identity_id)
    credentials = {item.provider: item.address for item in db.query(IdentityCredential).filter_by(identity_id=identity.id)}
    drafts = [row.role for row in db.query(RoleDraft).filter_by(identity_id=identity.id)]
    result = []
    primary_email = credentials.get("google")
    for user in db.query(User).join(IdentityRole, User.id == IdentityRole.user_id).filter(IdentityRole.identity_id == identity.id):
        state, workspaces = role_state(db, user)
        role_email = user.email or (user.doctor.email if user.doctor else None)
        if not primary_email and role_email:
            primary_email = role_email
        result.append({"role": user.role, "status": state, "email": role_email,
                       "workspaces": [{"organization_id": item.organization_id, "branch_id": item.branch_id,
                                       "organization": item.organization.name, "branch": item.branch.name if item.branch else None}
                                      for item in workspaces]})
    return {"name": identity.name, "email": credentials.get("google"), "primary_email": primary_email,
            "phone": credentials.get("phone"), "has_password": bool(password_owner(db, identity.id)),
            "roles": result, "drafts": drafts}


@router.post("/branch-invitation")
def claim_branch_invitation(payload: BranchInvitation, account=Depends(current_account), db: Session = Depends(get_db)):
    from services.identity import attach_role
    from routers.auth import _commit_phone_exchange, _normalized_patient_phone, _unspent_phone_exchange, verified_phone_claims

    identity = require_identity(db, account.identity_id, lock=True)
    record = db.query(EmailVerificationToken).filter_by(token=payload.token.get_secret_value().strip(),
                                                        token_type="PASSWORD_SETUP", is_used=False).with_for_update().first()
    if not record or record.expires_at <= utc_now():
        raise HTTPException(400, "The branch setup link is invalid or expired")
    user = db.get(User, record.user_id)
    if not user or user.role != "branch_admin" or (user.verification_status or "").upper() != "APPROVED":
        raise HTTPException(403, "This is not an approved branch administrator invitation")
    require_enabled_user(db, user.id)
    membership = membership_scope(db, user)
    phone = db.get(IdentityCredential, (identity.id, "phone"))
    try:
        assigned_phone = _normalized_patient_phone(membership.branch.admin_mobile or user.phone_number)
    except ValueError:
        raise HTTPException(422, "The branch invitation has no verifiable phone") from None
    if db.get(IdentityRole, user.id) or db.query(IdentityRole).filter_by(identity_id=identity.id, role="branch_admin").first():
        raise HTTPException(409, "This branch invitation or role is already linked")
    attach_role(db, identity, user)
    if not phone or phone.address != assigned_phone:
        uid, verified_phone, project = verified_phone_claims(payload.firebase_id_token, payload.mobile)
        if verified_phone != assigned_phone:
            raise HTTPException(422, "Verify the phone assigned to this branch administrator invitation")
        fingerprint = _unspent_phone_exchange(db, payload.firebase_id_token)
        db.flush()
        bind_account_phone(db, identity, uid, verified_phone, project)
    else:
        fingerprint = None
    record.is_used = True
    log_privacy_event(db, actor_id=user.id, actor_role=user.role, resource="stakeholder_account", resource_id=user.id,
                      action="branch_invitation_claimed", commit=False)
    if fingerprint:
        _commit_phone_exchange(db, user.id, fingerprint)
    else:
        commit_identity(db)
    return {"status": "APPROVED"}


@router.post("/switch")
def switch_workspace(payload: WorkspaceRequest, account=Depends(current_account), db: Session = Depends(get_db)):
    from routers.auth import _enforce_stakeholder_account_status

    role = db.query(IdentityRole).filter_by(identity_id=account.identity_id, role=payload.role).first()
    if not role or payload.role not in ROLES:
        raise HTTPException(403, "You do not have this workspace")
    user = db.get(User, role.user_id)
    require_enabled_user(db, user.id)
    _enforce_stakeholder_account_status(db, user, "", audit=False)
    membership = membership_scope(db, user, payload.organization_id, payload.branch_id)
    log_privacy_event(db, actor_id=user.id, actor_role=user.role, resource="stakeholder_account",
                      resource_id=user.id, action="workspace_switched")
    return workspace_response(db, account, user, membership, sign_in_method=db.info.get("account_sign_in_method"))


def doctor_invitation_query(db, account):
    from sqlalchemy import func
    from routers.auth import _enforce_stakeholder_account_status

    role = db.query(IdentityRole).filter_by(identity_id=account.identity_id, role="doctor").one_or_none()
    if not role:
        raise HTTPException(403, "An approved doctor workspace is required")
    doctor = db.get(User, role.user_id)
    require_enabled_user(db, doctor.id)
    _enforce_stakeholder_account_status(db, doctor, "", audit=False)
    email = (doctor.doctor.email or "").strip().lower()
    matches = (OrganizationInvitation.invited_user_id == doctor.id) | (
        OrganizationInvitation.invited_user_id.is_(None) & (func.lower(OrganizationInvitation.email) == email)
    )
    query = db.query(OrganizationInvitation).filter(
        matches, OrganizationInvitation.role == StaffRole.DOCTOR, OrganizationInvitation.is_deleted.is_(False),
        OrganizationInvitation.expires_at > utc_now(), OrganizationInvitation.status == InvitationStatus.PENDING,
    )
    return doctor, query


@router.get("/doctor-invitations")
def doctor_invitations(account=Depends(current_account), db: Session = Depends(get_db)):
    _, query = doctor_invitation_query(db, account)
    return [{"id": row.id, "organization": row.organization.name, "branch": row.branch.name}
            for row in query.order_by(OrganizationInvitation.id.desc()).limit(50)]


@router.post("/doctor-invitations/{invitation_id}/{decision}")
def decide_doctor_invitation(invitation_id: int, decision: str, account=Depends(current_account), db: Session = Depends(get_db)):
    from services.doctor_affiliation_service import activate_affiliation_records, is_org_and_branch_active

    if decision not in {"accept", "decline"}:
        raise HTTPException(422, "Choose accept or decline")
    doctor, query = doctor_invitation_query(db, account)
    invitation = query.filter_by(id=invitation_id).with_for_update().one_or_none()
    if not invitation:
        raise HTTPException(404, "This invitation is unavailable")
    if decision == "accept":
        if not is_org_and_branch_active(invitation.organization, invitation.branch):
            raise HTTPException(403, "The hospital or branch is inactive")
        activate_affiliation_records(db, org=invitation.organization, branch=invitation.branch, doctor_user_id=doctor.id,
                                     department_id=invitation.department_id, designation=invitation.designation,
                                     employment_type=invitation.employment_type, actor_id=doctor.id)
        invitation.status = InvitationStatus.ACCEPTED
        invitation.accepted_at = utc_now()
    else:
        invitation.status = InvitationStatus.DECLINED
        invitation.declined_at = utc_now()
    invitation.invited_user_id = doctor.id
    log_privacy_event(db, actor_id=doctor.id, actor_role="doctor", resource="organization_invitation",
                      resource_id=invitation.id, organization_id=invitation.organization_id,
                      action=f"invitation_{decision}", commit=False)
    db.commit()
    return {"status": invitation.status.value}


@router.post("/logout", status_code=204)
def logout(account=Depends(current_account), db: Session = Depends(get_db)):
    account.revoked = True
    db.commit()


@router.get("/drafts/{role}")
def get_draft(role: str, account=Depends(current_account), db: Session = Depends(get_db)):
    if role not in DRAFT_FIELDS:
        raise HTTPException(404, "Draft role not supported")
    draft = db.get(RoleDraft, (account.identity_id, role))
    return {"fields": json.loads(draft.fields) if draft else {}}


@router.put("/drafts/{role}")
def save_draft(role: str, payload: DraftBody, account=Depends(current_account), db: Session = Depends(get_db)):
    from org_models import AuditLog

    if role not in DRAFT_FIELDS:
        raise HTTPException(404, "Draft role not supported")
    if not payload.fields.keys() <= DRAFT_FIELDS[role] or any(len(str(value)) > 1000 for value in payload.fields.values()):
        raise HTTPException(422, "Draft contains unsupported fields or values")
    require_identity(db, account.identity_id, lock=True)
    if db.query(IdentityRole).filter_by(identity_id=account.identity_id, role=role).first():
        raise HTTPException(409, "This application has already been submitted")
    db.merge(RoleDraft(identity_id=account.identity_id, role=role, fields=json.dumps(payload.fields)))
    db.add(AuditLog(event_type=f"registration_draft_saved_{role}", entity_type="registration_draft",
                    entity_id=str(account.identity_id), action="{}", status="SUCCESS"))
    commit_identity(db)
    return {"saved": True}


def application_target(db, user):
    if user.role == "doctor":
        return db.get(Doctor, user.id)
    if user.role == "pharmacist":
        return db.query(Pharmacy).filter_by(user_id=user.id).first()
    if user.role == "government_authority":
        return db.query(GovernmentAuthority).filter_by(user_id=user.id).first()
    if user.role == "lab_tech":
        tech = db.query(LabTechnician).filter_by(user_id=user.id).first()
        return db.get(Laboratory, tech.laboratory_id) if tech else None
    if user.role in {"hospital_admin", "branch_admin"}:
        member_role = "admin" if user.role == "hospital_admin" else "branch_admin"
        membership = db.query(OrganizationMembership).filter_by(user_id=user.id, role=member_role, is_deleted=False).first()
        if membership:
            return db.get(Organization, membership.organization_id) if member_role == "admin" else db.get(Branch, membership.branch_id)
    return None


def latest_application_evidence(db, kind, target_id):
    roles = {"doctor": "doctor", "pharmacy": "pharmacist", "government": "government_authority",
             "lab": "lab_tech", "hospital": "hospital_admin", "branch": "branch_admin"}
    role = roles.get(kind)
    if not role:
        return None
    if kind == "doctor":
        users = db.query(User.id).filter(User.id == target_id)
    elif kind == "pharmacy":
        users = db.query(Pharmacy.user_id).filter(Pharmacy.id == target_id)
    elif kind == "government":
        users = db.query(GovernmentAuthority.user_id).filter(GovernmentAuthority.id == target_id)
    elif kind == "lab":
        users = db.query(LabTechnician.user_id).filter(LabTechnician.laboratory_id == target_id)
    else:
        scope = OrganizationMembership.organization_id if kind == "hospital" else OrganizationMembership.branch_id
        member_role = "admin" if kind == "hospital" else "branch_admin"
        users = db.query(OrganizationMembership.user_id).filter(scope == target_id, OrganizationMembership.role == member_role,
                                                                 OrganizationMembership.is_deleted.is_(False))
    return db.query(RoleEvidence.reference).join(IdentityRole, IdentityRole.identity_id == RoleEvidence.identity_id).filter(
        IdentityRole.user_id.in_(users.statement), IdentityRole.role == role, RoleEvidence.role == role,
    ).order_by(RoleEvidence.id.desc()).limit(1).scalar()


@router.post("/roles/{role}/evidence")
def upload_evidence(role: str, document: UploadFile = File(...), account=Depends(current_account), db: Session = Depends(get_db)):
    from routers.auth import _safe_upload_extension
    from services.private_files import discard_upload, store_upload
    from services.stakeholder_notices import KIND_FOR_ROLE, enqueue

    if role not in ROLES - {"patient"}:
        raise HTTPException(404, "Role cannot submit professional evidence")
    identity = require_identity(db, account.identity_id, lock=True)
    link = db.query(IdentityRole).filter_by(identity_id=identity.id, role=role).first()
    user = db.get(User, link.user_id) if link else None
    target = application_target(db, user) if user else None
    if user:
        if user.verification_status != "RESUBMISSION_REQUIRED" or not target or target.verification_status != "RESUBMISSION_REQUIRED":
            raise HTTPException(409, "This role is not open for resubmission")
    elif role not in {"pharmacist", "government_authority"}:
        raise HTTPException(422, "Attach evidence when submitting this role's application")
    elif db.query(RoleEvidence.id).filter_by(identity_id=identity.id, role=role).first():
        raise HTTPException(409, "Evidence is already saved for this application")

    reference = store_upload(document.file, _safe_upload_extension(document.filename), "verification_documents")
    try:
        db.add(RoleEvidence(identity_id=identity.id, role=role, reference=reference))
        if user:
            user.verification_status = target.verification_status = "PENDING_ADMIN_APPROVAL"
            event = log_privacy_event(db, actor_id=user.id, actor_role=role, resource="stakeholder_verification",
                                      resource_id=user.id, action="application_resubmitted", commit=False)
            db.flush()
            enqueue(db, kind=KIND_FOR_ROLE[role], target=target, user=user, event="resubmission_received",
                    audit_id=event.id, decision_at=event.created_at)
        commit_identity(db)
    except HTTPException:
        discard_upload(reference, "verification_documents")
        raise
    return {"status": "PENDING_ADMIN_APPROVAL" if user else "DRAFT"}


@router.get("/notifications")
def account_notifications(account=Depends(current_account), db: Session = Depends(get_db)):
    from services.stakeholder_notices import account_notices

    return {"notifications": account_notices(db, account.identity_id)}
