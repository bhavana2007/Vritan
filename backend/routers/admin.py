"""Dedicated admin authentication and protected admin endpoints."""
import os
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from database import get_db
from models import Admin, Doctor
from schemas import (
    AdminDoctorPublic,
    AdminLoginRequest,
    AdminProfile,
    GoogleLoginRequest,
    LoginResponse,
    UserPublic,
)
from pydantic import BaseModel, SecretStr
from security import create_access_token, session_time_us, verify_password
from services.audit_service import log_privacy_event
from services.governance import require_current_admin

router = APIRouter(prefix="/admin", tags=["admin"])


def _public_admin(admin: Admin) -> UserPublic:
    return UserPublic(
        id=admin.id,
        role="admin",
        name="Admin",
        email=admin.email,
        is_verified=bool(admin.is_active),
        patient_uid="",
        mobile="",
        hospital="",
        verification_status="approved",
    )


@router.post("/login", response_model=LoginResponse)
def admin_login(credentials: AdminLoginRequest, db: Session = Depends(get_db)):
    import re
    issued = session_time_us()
    identifier = credentials.identifier
    # Strip markdown if accidentally pasted (e.g., [email](mailto:email))
    match = re.search(r'\[(.*?)\]\(.*?\)', identifier)
    if match:
        identifier = match.group(1)
        
    email = str(identifier).strip().lower().replace("mailto:", "")
    admin = db.query(Admin).filter(Admin.email == email).first()

    if (
        not admin
        or not admin.is_active
        or not verify_password(credentials.password, admin.password)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin credentials",
        )

    token = create_access_token(
        user_id=admin.id,
        role="admin",
        email=admin.email,
        mobile=None,
        is_verified=True,
        session_issued_us=issued,
    )
    return LoginResponse(access_token=token, user=_public_admin(admin))


@router.post("/login/google", response_model=LoginResponse)
def admin_google_login(
    payload: GoogleLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    """Sign in an active administrator using their explicitly linked Google account."""
    from identity_models import AdminGoogleCredential
    from routers.account import google_claims
    from services.identity import uid_key

    response.headers["Cache-Control"] = "no-store"
    project, uid, email, _ = google_claims(payload.firebase_id_token)
    credential = db.query(AdminGoogleCredential).filter_by(project=project, uid=uid_key(uid)).one_or_none()
    admin = db.get(Admin, credential.admin_id) if credential else None
    if not admin or admin.email.lower() != email:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sign in with your administrator password and link Google first.",
        )
    if not admin.is_active:
        log_privacy_event(
            db,
            actor_id=admin.id,
            actor_role="admin",
            resource="administrator_account",
            resource_id=admin.id,
            action="google_login",
            outcome="DENIED",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator account is inactive.",
        )

    log_privacy_event(
        db,
        actor_id=admin.id,
        actor_role="admin",
        resource="administrator_account",
        resource_id=admin.id,
        action="google_login",
    )
    token = create_access_token(
        user_id=admin.id,
        role="admin",
        email=admin.email,
        mobile=None,
        is_verified=True,
    )
    return LoginResponse(access_token=token, user=_public_admin(admin))


class AdminGoogleLink(GoogleLoginRequest):
    password: SecretStr


class AdminGoogleUnlink(BaseModel):
    password: SecretStr


@router.get("/google/status")
def admin_google_status(
    current_admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    from identity_models import AdminGoogleCredential

    credential = db.get(AdminGoogleCredential, current_admin.id)
    return {
        "linked": credential is not None,
        "email": current_admin.email if credential is not None else None,
        "has_password": bool(current_admin.password),
    }


@router.post("/google/link")
def link_admin_google(payload: AdminGoogleLink,
                      current_admin: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from identity_models import AdminGoogleCredential
    from routers.account import google_claims
    from services.identity import commit_identity, uid_key

    if not verify_password(payload.password.get_secret_value(), current_admin.password):
        raise HTTPException(401, "Invalid administrator password")
    project, uid, email, _ = google_claims(payload.firebase_id_token)
    if email != current_admin.email.lower():
        raise HTTPException(403, "Use the Google account for your administrator email")
    existing = db.get(AdminGoogleCredential, current_admin.id)
    if existing and (existing.project, existing.uid) != (project, uid_key(uid)):
        raise HTTPException(409, "A different Google account is already linked")
    if not existing:
        db.add(AdminGoogleCredential(admin_id=current_admin.id, project=project, uid=uid_key(uid)))
        log_privacy_event(db, actor_id=current_admin.id, actor_role="admin", resource="administrator_account",
                          resource_id=current_admin.id, action="google_linked", commit=False)
        commit_identity(db)
    return {"linked": True}


@router.post("/google/unlink")
def unlink_admin_google(
    payload: AdminGoogleUnlink,
    current_admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    from identity_models import AdminGoogleCredential
    from services.identity import commit_identity

    if not current_admin.password:
        raise HTTPException(409, "Set an administrator password before unlinking Google sign-in.")
    if not verify_password(payload.password.get_secret_value(), current_admin.password):
        raise HTTPException(401, "Invalid administrator password")
    credential = db.get(AdminGoogleCredential, current_admin.id)
    if not credential:
        raise HTTPException(404, "No Google account is linked to this administrator account.")
    db.delete(credential)
    log_privacy_event(
        db,
        actor_id=current_admin.id,
        actor_role="admin",
        resource="administrator_account",
        resource_id=current_admin.id,
        action="google_unlinked",
        commit=False,
    )
    commit_identity(db)
    return {"linked": False}


@router.get("/profile", response_model=AdminProfile)
def admin_profile(current_admin: Admin = Depends(require_current_admin)):
    return current_admin


@router.get("/doctors", response_model=list[AdminDoctorPublic])
def admin_doctors(
    status_filter: str = Query(default="pending", alias="status"),
    current_admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    del current_admin
    query = db.query(Doctor)
    
    if status_filter == "pending":
        query = query.filter(Doctor.verification_status.in_(["PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"]))
    elif status_filter != "all":
        query = query.filter(Doctor.verification_status == status_filter)
        
    return query.order_by(Doctor.created_at.desc(), Doctor.user_id.desc()).all()


@router.post("/doctors/{doctor_user_id}/approve", response_model=AdminDoctorPublic)
def admin_approve_doctor(doctor_user_id: int, payload: dict, current_admin: Admin = Depends(require_current_admin),
                         db: Session = Depends(get_db)):
    admin_organization_action("doctor", doctor_user_id, {"action": "APPROVE", "reason": payload.get("reason")}, current_admin, db)
    return db.query(Doctor).filter_by(user_id=doctor_user_id).one()


@router.post("/doctors/{doctor_user_id}/reject", response_model=AdminDoctorPublic)
def admin_reject_doctor(doctor_user_id: int, payload: dict, current_admin: Admin = Depends(require_current_admin),
                        db: Session = Depends(get_db)):
    admin_organization_action("doctor", doctor_user_id, {"action": "REJECT", "reason": payload.get("reason")}, current_admin, db)
    return db.query(Doctor).filter_by(user_id=doctor_user_id).one()


@router.get("/organizations/pending")
def admin_pending_organizations(
    current_admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    """Fetch all pending stakeholder organization applications for verification."""
    from org_models import HospitalDocument, Organization
    from pharmacy_models import Pharmacy
    from models import GovernmentAuthority, Doctor

    hospitals = db.query(Organization).filter(Organization.verification_status.in_(["PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"])).all()
    pharmacies = db.query(Pharmacy).filter(Pharmacy.verification_status.in_(["PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"])).all()
    gov_authorities = db.query(GovernmentAuthority).filter(GovernmentAuthority.verification_status.in_(["PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"])).all()
    doctors = db.query(Doctor).filter(Doctor.verification_status.in_(["PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"])).all()
    from org_models import Branch
    branches = db.query(Branch).filter(Branch.verification_status.in_(["PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"])).all()

    hospital_documents = {}
    if hospitals:
        documents = db.query(HospitalDocument).filter(HospitalDocument.organization_id.in_([h.id for h in hospitals])).all()
        for document in documents:
            hospital_documents.setdefault(document.organization_id, []).append(
                {"id": document.id, "type": document.document_type}
            )

    return {
        "hospitals": [
            {
                "id": h.id,
                "name": h.name,
                "email": h.official_email or h.email,
                "vritan_id": h.vritan_id,
                "status": h.verification_status,
                "reg_number": h.registration_number,
                "type": h.organization_type,
                "verification_documents": hospital_documents.get(h.id, []),
                "docs": {
                    "reg_cert": h.reg_cert_url,
                    "nabh_cert": h.nabh_cert_url,
                    "gst_doc": h.gst_doc_url,
                    "pan_doc": h.pan_doc_url,
                    "hospital_license": h.hospital_license_url
                }
            } for h in hospitals
        ],
        "pharmacies": [
            {
                "id": p.id,
                "name": p.name,
                "email": p.official_email,
                "vritan_id": p.vritan_id,
                "status": p.verification_status,
                "drug_license": p.drug_license_number,
                "docs": {
                    "drug_license": p.drug_license_doc_url,
                    "gst_doc": p.gst_doc_url,
                    "owner_id": p.owner_id_doc_url,
                    "pharmacist_license": p.pharmacist_license_doc_url,
                    "store_image": p.store_image_url
                }
            } for p in pharmacies
        ],
        "government_authorities": [
            {
                "id": g.id,
                "agency_name": g.agency_name,
                "email": g.official_email,
                "vritan_id": g.vritan_id,
                "status": g.verification_status,
                "jurisdiction": f"{g.jurisdiction_level} - {g.jurisdiction_region}",
                "officer": g.authorized_officer_name,
                "docs": {
                    "gov_id_card": g.gov_id_card_url,
                    "authorization_letter": g.gov_authorization_letter_url,
                    "digital_signature": g.digital_signature_cert_url
                }
            } for g in gov_authorities
        ],
        "doctors": [
            {
                "id": d.user_id,
                "name": d.full_name,
                "email": d.email,
                "vritan_id": d.vritan_id,
                "status": d.verification_status,
                "license": d.medical_license_number,
                "hospital": d.hospital,
                "docs": {
                    "verification_doc": d.verification_document_url
                }
            } for d in doctors
        ],
        "branches": [
            {
                "id": b.id,
                "name": b.name,
                "email": b.email,
                "vritan_id": b.branch_uid,
                "status": b.verification_status,
                "organization_name": b.organization.name if b.organization else "Unknown",
                "docs": {}
            } for b in branches
        ]
    }



@router.post("/organizations/{org_type}/{org_id}/action")
def admin_organization_action(
    org_type: str,
    org_id: int,
    payload: dict,
    current_admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    from datetime import datetime, timedelta, timezone
    from secrets import token_hex, token_urlsafe
    from models import EmailVerificationToken, LabTechnician, User
    from org_models import AuditLog, Branch, HospitalVerificationHistory, Organization, OrganizationMembership
    from identity_models import IdentityRole
    from services.governance import ACCOUNT_EVENTS, REASONS, TRANSITIONS, VERIFICATION_TARGETS, latest_account_decision, verification_state
    from services.registrations import applicant_verification_pending
    from services.stakeholder_notices import DECISION_EVENTS, dispatch_committed, enqueue
    from security import hash_password

    kind = "lab" if org_type == "laboratory" else org_type
    action = payload.get("action")
    reason = payload.get("reason")
    if not isinstance(action, str) or action not in TRANSITIONS:
        raise HTTPException(status_code=422, detail="Unsupported verification action")
    if reason not in REASONS[action]:
        raise HTTPException(status_code=422, detail="Select a reason for the verification action")
    if kind not in VERIFICATION_TARGETS:
        raise HTTPException(status_code=404, detail="Verification record not found")
    active_admin = db.query(Admin.is_active).filter(Admin.id == current_admin.id).with_for_update().scalar()
    if not active_admin:
        raise HTTPException(status_code=403, detail="Administrator account is inactive")

    model, key, _, _ = VERIFICATION_TARGETS[kind]
    if db.get_bind().dialect.name == "sqlite":
        from sqlalchemy import update

        db.execute(update(model).where(key == org_id).values(verification_status=model.verification_status))
    query = db.query(model).filter(key == org_id)
    if kind in {"hospital", "branch"}:
        query = query.filter(model.is_deleted.is_(False))
    target = query.with_for_update().populate_existing().first()
    if target is None:
        raise HTTPException(status_code=404, detail="Verification record not found")
    current = verification_state(target.verification_status)
    permitted, next_state = TRANSITIONS[action]
    if current not in permitted:
        raise HTTPException(status_code=409, detail="Transition is not permitted from the current state")
    if action == "REACTIVATE" and not db.query(AuditLog.id).filter_by(
        entity_type="stakeholder_verification", entity_id=str(org_id),
        event_type=f"verification_{kind}_suspend", status="SUCCESS",
    ).first():
        raise HTTPException(status_code=409, detail="Historical suspension requires an eligibility review")

    user = None
    technician = None
    needs_branch_setup = False
    recipient = getattr(target, "official_email", None) or getattr(target, "email", None)
    if kind in {"doctor", "pharmacy", "government"}:
        expected_role = {"doctor": "doctor", "pharmacy": "pharmacist", "government": "government_authority"}[kind]
        user = db.query(User).filter(User.id == target.user_id, User.role == expected_role).first()
    elif kind == "hospital":
        user = db.query(User).join(OrganizationMembership, OrganizationMembership.user_id == User.id).filter(
            OrganizationMembership.organization_id == org_id, OrganizationMembership.is_deleted.is_(False),
            func.lower(OrganizationMembership.role) == "admin", User.role == "hospital_admin",
        ).order_by(User.id).first()
    elif kind == "lab":
        technician = db.query(LabTechnician).filter_by(laboratory_id=org_id).order_by(LabTechnician.id).first()
        if technician:
            user = db.query(User).filter(User.id == technician.user_id, User.role == "lab_tech").first()
            recipient = technician.email
    elif kind == "branch":
        recipient = (target.admin_email or "").strip().lower()
        memberships = db.query(OrganizationMembership).filter(
            OrganizationMembership.organization_id == target.organization_id, OrganizationMembership.branch_id == org_id,
            OrganizationMembership.is_deleted.is_(False), func.lower(OrganizationMembership.role) == "branch_admin",
        )
        user = db.query(User).join(OrganizationMembership, OrganizationMembership.user_id == User.id).filter(
            OrganizationMembership.id.in_(memberships.with_entities(OrganizationMembership.id)),
            User.role == "branch_admin", func.lower(User.email) == recipient,
        ).first()
        if action in {"APPROVE", "REACTIVATE"}:
            parent = db.query(Organization).filter_by(id=target.organization_id, is_deleted=False).with_for_update().first()
            if (not target.email_verified or not recipient or not parent or not parent.is_active or parent.status != "ACTIVE"
                    or verification_state(parent.verification_status) != "APPROVED"):
                raise HTTPException(status_code=409, detail="Branch email and parent hospital must be verified")
        if action == "APPROVE":
            candidates = db.query(User).filter(func.lower(User.email) == recipient).with_for_update().all()
            if candidates:
                candidate = candidates[0]
                if len(candidates) != 1 or candidate.role != "branch_admin" or candidate.verification_status in {
                    "SUSPENDED", "REVOKED", "REJECTED", "RESUBMISSION_REQUIRED",
                } or db.query(OrganizationMembership.id).filter(
                    OrganizationMembership.user_id == candidate.id, OrganizationMembership.is_deleted.is_(False),
                    (OrganizationMembership.branch_id.is_(None) | (OrganizationMembership.organization_id != target.organization_id)),
                ).first():
                    raise HTTPException(status_code=409, detail="Branch administrator email belongs to another account or scope")
                user = candidate
                if memberships.filter_by(user_id=user.id, status="ACTIVE").first() is None:
                    if memberships.filter_by(user_id=user.id).first() is not None:
                        raise HTTPException(status_code=409, detail="The branch administrator assignment is inactive")
                needs_branch_setup = (user.verification_status or "").upper() != "APPROVED"
            if user is None:
                user = User(email=recipient, role="branch_admin",
                            password=hash_password(token_urlsafe(24)), vritan_id=f"VR-BA-{token_hex(8).upper()}")
                db.add(user)
                db.flush()
                log_privacy_event(db, actor_id=current_admin.id, actor_role="admin", resource="stakeholder_account",
                                  resource_id=user.id, action="account_created", subject_user_id=user.id, commit=False)
                needs_branch_setup = True
            if memberships.filter_by(user_id=user.id, status="ACTIVE").first() is None:
                db.add(OrganizationMembership(user_id=user.id, organization_id=target.organization_id,
                                              branch_id=org_id, role="branch_admin", status="ACTIVE"))
    if action in {"APPROVE", "REACTIVATE"} and user is None and not (kind == "branch" and action == "REACTIVATE"):
        raise HTTPException(status_code=409, detail="A linked stakeholder account is required")
    if action in {"APPROVE", "REACTIVATE"}:
        if kind != "branch" and user and applicant_verification_pending(db, user):
            raise HTTPException(409, "The applicant must complete required email and phone verification before approval.")

    previous = target.verification_status
    target.verification_status = next_state
    if next_state in {"APPROVED", "REJECTED", "SUSPENDED", "REVOKED"}:
        active = next_state == "APPROVED"
        for field in ("is_active", "is_verified", "super_admin_approved"):
            if hasattr(target, field):
                setattr(target, field, active)
        if hasattr(target, "status"):
            target.status = "ACTIVE" if active else next_state
        if technician:
            technician.is_active = active
        if action == "APPROVE" and hasattr(target, "vritan_id") and not target.vritan_id:
            prefix = {"doctor": "DOC", "hospital": "HOSP", "pharmacy": "PHAR", "government": "GOV", "lab": "LAB"}[kind]
            target.vritan_id = f"VR-{prefix}-{token_hex(4).upper()}"
    if kind == "branch" and action == "APPROVE":
        target.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    if user and (kind != "branch" or action == "APPROVE"):
        user.verification_status = next_state
    elif user and action == "REACTIVATE" and verification_state(user.verification_status) == "SUSPENDED":
        # Older branch suspensions also set the nominated administrator's user status.
        decision = latest_account_decision(db, user.id)
        if decision is None or decision.event_type != ACCOUNT_EVENTS[0]:
            user.verification_status = "APPROVED"
    if kind == "doctor" and next_state == "APPROVED":
        from services.doctor_affiliation_service import activate_pending_affiliations_for_doctor

        db.flush()
        activate_pending_affiliations_for_doctor(db, user.id)
    if kind == "hospital":
        db.add(HospitalVerificationHistory(organization_id=org_id, from_status=previous or "UNSPECIFIED",
                                          to_status=next_state, admin_notes=reason, updated_by_admin_id=current_admin.id))
    decision = log_privacy_event(db, actor_id=current_admin.id, actor_role="admin", resource="stakeholder_verification",
                                 resource_id=org_id, action=f"verification_{kind}_{action.lower()}", reason=reason,
                                 previous=current, current=next_state, commit=False)

    setup = None
    uses_account_sign_in = bool(user and db.get(IdentityRole, user.id))
    if user and kind != "branch" and user.email:
        recipient = user.email
    if action == "APPROVE" and recipient and not uses_account_sign_in and (kind != "branch" or needs_branch_setup):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        db.query(EmailVerificationToken).filter_by(user_id=user.id, token_type="PASSWORD_SETUP", is_used=False).update(
            {EmailVerificationToken.is_used: True}, synchronize_session=False)
        setup = EmailVerificationToken(token=token_urlsafe(48), user_id=user.id, email=recipient,
                                       expires_at=now + timedelta(hours=24), is_used=False, token_type="PASSWORD_SETUP")
        db.add(setup)
    db.flush()
    notice = enqueue(db, kind=kind, target=target, user=user, event=DECISION_EVENTS[action], audit_id=decision.id,
                     reason=reason, setup_token_id=setup.id if setup else None, decision_at=decision.created_at)
    notice_id = notice.id
    response = {"org_type": kind, "vritan_id": getattr(target, "vritan_id", None), "status": next_state, "email_sent": None}
    db.commit()

    # The worker or the immediate path can claim this committed notice, never both.
    delivered = dispatch_committed(db, notice_id)
    if delivered is not None:
        from services.otp_service import delivery_response

        response.update(delivery_response(delivered))
    return response


@router.get("/audit-logs")
def admin_audit_logs(
    current_admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    """Fetch system audit logs for administrative verification tracking."""
    from org_models import AuditLog
    logs = db.query(AuditLog).order_by(AuditLog.id.desc()).limit(100).all()
    from routers.admin_governance import public_audit
    return [public_audit(entry) for entry in logs]


@router.get("/verification-document/{entity_type}/{entity_id}")
def admin_get_verification_document(
    entity_type: str,
    entity_id: int,
    current_admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    """Retrieve approved onboarding evidence from its private upload directory."""
    from models import Laboratory
    from org_models import HospitalDocument
    from routers.account import latest_application_evidence
    from services.private_files import DOCUMENT_TYPES, private_file, resolve_upload, validate_stored_signature
    sources = {
        "doctor": (Doctor.verification_document_url, Doctor.user_id, "verification_documents"),
        "doctor_identity": (Doctor.identity_proof_url, Doctor.user_id, "verification_documents"),
        "lab": (Laboratory.verification_document_url, Laboratory.id, "verification_documents"),
        "hospital": (HospitalDocument.document_url, HospitalDocument.id, "hospital_documents"),
    }
    if entity_type.startswith("registration:"):
        from services.registrations import evidence_reference

        _, kind, field = entity_type.split(":", 2) if entity_type.count(":") == 2 else ("", "", "")
        file_path, directory = evidence_reference(db, kind, entity_id, field)
        action_type = kind
    elif entity_type.startswith("account_"):
        file_path = latest_application_evidence(db, entity_type.removeprefix("account_"), entity_id)
        directory = "verification_documents"
        action_type = entity_type
    elif entity_type in sources:
        reference, key, directory = sources[entity_type]
        file_path = db.query(reference).filter(key == entity_id).scalar()
        action_type = entity_type
    else:
        raise HTTPException(status_code=404, detail="Verification document not found")
    if not file_path:
        raise HTTPException(status_code=404, detail="Verification document not found")
    path = resolve_upload(file_path, directory)
    extension = path.suffix.lower()
    if extension not in DOCUMENT_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported verification document type")
    validate_stored_signature(path)
    log_privacy_event(db, actor_id=current_admin.id, actor_role="admin",
                      resource="stakeholder_verification", resource_id=entity_id,
                      action=f"verification_{action_type}_document_read")
    return private_file(path, attachment=True)


from routers.admin_governance import router as governance_router

router.include_router(governance_router)
