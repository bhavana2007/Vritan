from settings import local_debug
from fastapi import APIRouter, Depends, status, HTTPException, Query, UploadFile, File, Form, BackgroundTasks
from sqlalchemy import func, inspect, or_
from sqlalchemy.orm import Session
import secrets
import hashlib
import os
import uuid
from pathlib import Path
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from pydantic import BaseModel

from database import get_db
from lab_models import DiagnosticAssignment, LabOrder
from models import User, Doctor, LabTechnician
from security import get_current_user
from org_models import (
    Organization, Branch, Department, OrganizationMembership, 
    BranchDoctorAffiliation, HospitalDocument, OrganizationInvitation,
    InvitationStatus, EmploymentType, StaffRole, OrganizationEmployeeAssignment, BranchDocument
)
from schemas.response_schema import APIResponse, success_response, error_response
from utils.middleware import get_current_request_id
from services.audit_service import AuditService, log_privacy_event
from services.identity import authorized_branch_memberships
from repositories.audit_repo import AuditRepository

router = APIRouter(prefix="/api/v1/organizations", tags=["Organizations"])

# -----------------
# Helper Resolver & Auth Checkers
# -----------------
def resolve_org(org_id: str, db: Session) -> Organization:
    """
    Resolves an organization by its numeric ID or its public VR-HOSP-XXXXXXXX vritan_id.
    """
    if org_id.isdigit():
        org = db.query(Organization).filter(Organization.id == int(org_id)).first()
        if org:
            return org
    org = db.query(Organization).filter(Organization.vritan_id == org_id).first()
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Organization not found with identifier '{org_id}'"
        )
    return org

def verify_admin_access(org: Organization, user: User, db: Session, *, branch_id: int | None = None):
    """
    Verifies that the user has administrator access to the organization.
    """
    # Allow Super Admin bypass
    if user.role == "admin":
        return True
    if user.role != "hospital_admin":
        raise HTTPException(403, "Open the hospital administrator workspace")
    if (
        (user.verification_status or "").upper() not in ("APPROVED", "VERIFIED")
        or org.is_deleted
        or not org.is_active
        or (org.verification_status or "").upper() not in ("APPROVED", "VERIFIED")
    ):
        raise HTTPException(status_code=403, detail="Organization or administrator account is not approved")
    
    memberships = db.query(OrganizationMembership).filter(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.user_id == user.id,
        OrganizationMembership.role == "admin",
        OrganizationMembership.status == "ACTIVE",
        OrganizationMembership.is_deleted.is_(False),
    )
    if branch_id is not None:
        memberships = memberships.filter(or_(
            OrganizationMembership.branch_id.is_(None), OrganizationMembership.branch_id == branch_id,
        ))
    if not memberships.first():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: You are not an administrator of this organization."
        )

def verify_member_access(org: Organization, user: User, db: Session, *, organization_wide=False):
    """
    Verifies that the user is a member of the organization (doctor, admin, etc.)
    """
    if user.role == "admin":
        return True
    if (
        (user.verification_status or "").upper() not in ("APPROVED", "VERIFIED")
        or org.is_deleted
        or not org.is_active
        or (org.verification_status or "").upper() not in ("APPROVED", "VERIFIED")
    ):
        raise HTTPException(status_code=403, detail="Organization or member account is not approved")
    if user.role == "branch_admin":
        if organization_wide:
            raise HTTPException(403, "Organization-level access is required")
        operational_branch_ids(db, org, user)
        return True
        
    membership = db.query(OrganizationMembership).filter(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.user_id == user.id,
        OrganizationMembership.status == "ACTIVE",
        OrganizationMembership.is_deleted.is_(False),
    ).first()
    
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: You are not a member of this organization."
        )


def operational_branch_ids(db: Session, org: Organization, user: User, branch_id: int | None = None):
    if user.role == "branch_admin":
        assigned = [member.branch_id for member in authorized_branch_memberships(db, user)
                    if member.organization_id == org.id and (branch_id is None or member.branch_id == branch_id)]
        if not assigned:
            raise HTTPException(403, "Organization or branch access denied")
        return list(dict.fromkeys(assigned))
    branches = db.query(Branch.id).filter(Branch.organization_id == org.id, Branch.is_deleted.is_(False))
    if user.role != "admin":
        memberships = db.query(OrganizationMembership).filter_by(
            organization_id=org.id, user_id=user.id, status="ACTIVE", is_deleted=False,
        ).all()
        if not memberships or (user.verification_status or "").upper() in ("REJECTED", "SUSPENDED"):
            raise HTTPException(status_code=403, detail="Organization or branch access denied")
        organization_wide = any(member.branch_id is None for member in memberships)
        if not organization_wide:
            branches = branches.filter(Branch.id.in_([member.branch_id for member in memberships if member.branch_id]))
    if branch_id is not None:
        branches = branches.filter(Branch.id == branch_id)
    result = [row.id for row in branches]
    if branch_id is not None and not result:
        raise HTTPException(status_code=403, detail="Organization or branch access denied")
    return result

# -----------------
# Schema Payloads
# -----------------
class OrganizationUpdatePayload(BaseModel):
    name: Optional[str] = None
    legal_name: Optional[str] = None
    organization_type: Optional[str] = None
    gst_number: Optional[str] = None
    nabh_status: Optional[str] = None
    nabl_status: Optional[str] = None
    website: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    pincode: Optional[str] = None
    district: Optional[str] = None
    latitude: Optional[str] = None
    longitude: Optional[str] = None
    logo_url: Optional[str] = None

class BranchCreatePayload(BaseModel):
    name: str
    address: Optional[str] = None
    city: Optional[str] = None
    district: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    landmark: Optional[str] = None
    latitude: Optional[str] = None
    longitude: Optional[str] = None
    google_place_id: Optional[str] = None
    location_verified: Optional[bool] = False
    phone: Optional[str] = None
    email: Optional[str] = None
    admin_name: str
    admin_email: str
    admin_mobile: str

class BranchVerifyOtpPayload(BaseModel):
    otp: str

class BranchUpdatePayload(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    district: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    landmark: Optional[str] = None
    latitude: Optional[str] = None
    longitude: Optional[str] = None
    google_place_id: Optional[str] = None
    location_verified: Optional[bool] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    status: Optional[str] = None # 'ACTIVE', 'INACTIVE'

class BranchLocationPayload(BaseModel):
    address: Optional[str] = None
    city: Optional[str] = None
    district: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    landmark: Optional[str] = None
    latitude: Optional[str] = None
    longitude: Optional[str] = None
    google_place_id: Optional[str] = None
    location_verified: Optional[bool] = None

class DepartmentCreatePayload(BaseModel):
    branch_id: int
    name: str
    description: Optional[str] = None

class DepartmentUpdatePayload(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None

class DoctorAffiliatePayload(BaseModel):
    doctor_email_or_id: str # Can be email or vritan_id
    branch_id: int
    department_id: Optional[int] = None
    employment_type: Optional[str] = "EMPLOYED" # 'EMPLOYED', 'VISITING'

class MemberInvitePayload(BaseModel):
    email_or_id: str
    role: str # doctor, pharmacist, nurse, lab_technician, admin, staff
    branch_id: int
    department_id: Optional[int] = None
    employment_type: Optional[str] = "EMPLOYED" # EMPLOYED, VISITING, CONTRACT
    designation: Optional[str] = None

class DoctorDepartmentPayload(BaseModel):
    branch_id: int
    department_id: int

class DoctorTransferPayload(BaseModel):
    from_branch_id: Optional[int] = None
    to_branch_id: int
    department_id: Optional[int] = None

class DoctorTransferConfirmPayload(BaseModel):
    token: str

# -----------------
# API Endpoints
# -----------------

@router.get("/{org_id}", summary="Get Organization Profile")
def get_organization_profile(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_member_access(org, current_user, db)
    
    # Hide database internal ID, expose only public details
    return success_response(
        data={
            "vritan_id": org.vritan_id,
            "name": org.name,
            "legal_name": org.legal_name,
            "organization_type": org.organization_type,
            "registration_number": org.registration_number,
            "gst_number": org.gst_number,
            "nabh_status": org.nabh_status,
            "nabl_status": org.nabl_status,
            "website": org.website,
            "address": org.address,
            "city": org.city,
            "state": org.state,
            "country": org.country,
            "pincode": org.pincode,
            "district": org.district,
            "latitude": org.latitude,
            "longitude": org.longitude,
            "logo_url": org.logo_url,
            "verification_status": org.verification_status,
            "status": org.status,
            "representative_name": org.representative_name,
            "representative_designation": org.representative_designation,
        },
        message="Organization profile retrieved successfully",
        request_id=get_current_request_id()
    )

@router.put("/{org_id}", summary="Update Organization Profile")
def update_organization_profile(
    org_id: str,
    payload: OrganizationUpdatePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    update_data = payload.model_dump(exclude_unset=True)
    for key, val in update_data.items():
        setattr(org, key, val)
        
    db.commit()
    db.refresh(org)
    
    # Log audit event
    audit = AuditService(AuditRepository(db))
    audit.log_enterprise_event(
        event_type="OrganizationUpdated",
        entity_type="Organization",
        entity_id=str(org.id),
        action=f"Organization profile updated by {current_user.email}",
        organization_id=org.id,
        user_id=current_user.id
    )
    
    return success_response(
        data={"vritan_id": org.vritan_id, "status": "Updated"},
        message="Organization profile updated successfully"
    )

# Branches CRUD
@router.post("/{org_id}/branches", summary="Create Branch")
def create_branch(
    org_id: str,
    payload: BranchCreatePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    if payload.admin_email.strip().lower() == (current_user.email or "").strip().lower():
        raise HTTPException(status_code=400, detail="Branch Admin must be a distinct user from the Main Admin")

    from services.location_service import validate_coordinates, validate_pincode
    try:
        lat, lng = validate_coordinates(payload.latitude, payload.longitude)
        pin = validate_pincode(payload.pincode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    branch = Branch(
        organization_id=org.id,
        name=payload.name,
        address=payload.address,
        city=payload.city,
        district=payload.district,
        state=payload.state,
        pincode=pin,
        landmark=payload.landmark,
        latitude=str(lat) if lat is not None else None,
        longitude=str(lng) if lng is not None else None,
        google_place_id=(payload.google_place_id or "").strip() or None,
        location_verified=bool(payload.location_verified and lat is not None and lng is not None),
        location_verification_status="VERIFIED" if (payload.location_verified and lat is not None) else "UNVERIFIED",
        location_updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        phone=payload.phone,
        email=payload.email,
        admin_name=payload.admin_name,
        admin_email=payload.admin_email,
        admin_mobile=payload.admin_mobile,
        status="AWAITING_MAIN_ADMIN_OTP",
        verification_status="PENDING_EMAIL_VERIFICATION",
        is_active=False
    )
    db.add(branch)
    db.flush()
    log_privacy_event(db, actor_id=current_user.id, actor_role=current_user.role,
                      resource="registration_branch", resource_id=branch.id,
                      action="branch_registration_submitted", organization_id=org.id, commit=False)
    from services.stakeholder_notices import enqueue

    enqueue(db, event="submitted", kind="branch", target=branch)
    db.commit()
    db.refresh(branch)
    
    from services.otp_service import delivery_response

    delivery = _send_branch_creation_code(db, branch, current_user)
    return success_response(
        data={"id": branch.id, "branch_uid": branch.branch_uid, "name": branch.name,
              "status": branch.status, **delivery_response(delivery)},
        message=_branch_code_message(branch, delivery),
    )


BRANCH_CODE_STATES = {"AWAITING_MAIN_ADMIN_OTP", "AWAITING_BRANCH_ADMIN_OTP"}


def _branch_code_destination(branch, user):
    if branch.status == "AWAITING_MAIN_ADMIN_OTP":
        return user.email, f"BRANCH_OTP:{branch.id}"
    return (branch.admin_email or "").strip().lower(), f"BRANCH_ADMIN_OTP:{branch.id}"


def _branch_code_message(branch, sent):
    if not sent:
        from services.otp_service import delivery_error

        return f"Branch application saved. {delivery_error(sent).detail}"
    if branch.status == "AWAITING_MAIN_ADMIN_OTP":
        return "A code was sent to the main administrator’s registered email."
    return "A code was sent to the branch administrator’s email. Enter it to verify that address."


def _send_branch_creation_code(db, branch, current_user):
    from services.email_service import send_otp_email
    from services.otp_service import issue_email_code, lock_user

    user = lock_user(db, user_id=current_user.id)
    db.refresh(branch, with_for_update=True)
    if branch.status not in BRANCH_CODE_STATES:
        raise HTTPException(400, "Branch is not awaiting email verification.")
    email, purpose = _branch_code_destination(branch, user)
    try:
        return email and issue_email_code(db, user, email, purpose, send_otp_email)
    except HTTPException as exc:
        if exc.status_code != 429:
            raise
        from services.email_service import EmailDelivery

        return EmailDelivery("otp_rate_limited", int(exc.headers["Retry-After"]))


@router.post("/{org_id}/branches/{branch_id}/resend-creation-otp")
def resend_branch_creation_otp(org_id: str, branch_id: int, current_user: User = Depends(get_current_user),
                               db: Session = Depends(get_db)):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    branch = db.query(Branch).filter_by(id=branch_id, organization_id=org.id).first()
    if not branch or branch.status not in BRANCH_CODE_STATES:
        raise HTTPException(400, "Branch is not awaiting email verification.")
    from services.otp_service import delivery_error

    delivery = _send_branch_creation_code(db, branch, current_user)
    if not delivery:
        raise delivery_error(delivery)
    return success_response(data={"email_sent": True}, message=_branch_code_message(branch, True))


@router.post("/{org_id}/branches/{branch_id}/verify-creation-otp", summary="Verify Branch Creation OTP")
def verify_branch_creation_otp(
    org_id: str,
    branch_id: int,
    payload: BranchVerifyOtpPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from services.identity import utc_now
    from services.otp_service import delivery_response, lock_user, verify_email_code

    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    user = lock_user(db, user_id=current_user.id)
    branch = db.query(Branch).filter_by(id=branch_id, organization_id=org.id).populate_existing().with_for_update().first()
    if not branch:
        raise HTTPException(404, "Branch not found.")
    if branch.status not in BRANCH_CODE_STATES:
        raise HTTPException(400, "Branch is not awaiting email verification.")

    email, purpose = _branch_code_destination(branch, user)
    verify_email_code(db, user, email, purpose, payload.otp)
    if branch.status == "AWAITING_MAIN_ADMIN_OTP":
        branch.status = "AWAITING_BRANCH_ADMIN_OTP"
        db.commit()
        delivery = _send_branch_creation_code(db, branch, user)
        return success_response(data={"status": branch.status, **delivery_response(delivery)},
                                message=_branch_code_message(branch, delivery))

    branch.email_verified = True
    branch.email_verified_at = utc_now()
    branch.submitted_for_review_at = branch.email_verified_at
    branch.status = "PENDING_VERIFICATION"
    branch.verification_status = "PENDING_ADMIN_APPROVAL"
    from services.stakeholder_notices import enqueue

    enqueue(db, event="email_verified", kind="branch", target=branch)
    db.commit()
    db.refresh(branch)

    audit = AuditService(AuditRepository(db))
    audit.log_enterprise_event(
        event_type="BranchCreated",
        entity_type="Branch",
        entity_id=str(branch.id),
        action=f"Branch '{branch.name}' application authorized by '{current_user.email}'",
        organization_id=org.id,
        user_id=current_user.id
    )
    
    return success_response(
        data={"id": branch.id, "status": branch.status},
        message="Branch application successfully authorized and is now pending Super Admin approval."
    )


@router.post("/{org_id}/branches/{branch_id}/resubmit", summary="Resubmit Branch Corrections")
def resubmit_branch_application(
    org_id: str,
    branch_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from services.identity import utc_now
    from services.stakeholder_notices import enqueue

    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    branch = db.query(Branch).filter_by(id=branch_id, organization_id=org.id, is_deleted=False).with_for_update().first()
    if not branch:
        raise HTTPException(404, "Branch not found.")
    if (branch.verification_status or "").upper() != "RESUBMISSION_REQUIRED":
        raise HTTPException(409, "This branch application is not awaiting resubmission.")
    now = utc_now()
    branch.verification_status = "PENDING_ADMIN_APPROVAL"
    branch.status = "PENDING_VERIFICATION"
    branch.submitted_for_review_at = now
    event = log_privacy_event(
        db,
        actor_id=current_user.id,
        actor_role=current_user.role,
        resource="stakeholder_verification",
        resource_id=branch.id,
        action="application_resubmitted",
        organization_id=org.id,
        commit=False,
    )
    db.flush()
    enqueue(db, kind="branch", target=branch, event="resubmission_received", audit_id=event.id, decision_at=event.created_at)
    db.commit()
    return success_response(
        data={"id": branch.id, "status": branch.status, "verification_status": branch.verification_status},
        message="Branch corrections resubmitted for review.",
    )

@router.get("/{org_id}/branches", summary="List Branches")
def list_branches(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    query = db.query(Branch).filter(Branch.organization_id == org.id, Branch.is_deleted.is_(False))
    if current_user.role == "branch_admin":
        query = query.filter(Branch.id.in_(operational_branch_ids(db, org, current_user)))
    else:
        verify_member_access(org, current_user, db)
    branches = query.all()
    branch_data = []
    
    # Fetch all branch admins for this organization
    branch_admins = db.query(OrganizationMembership, User).join(User, User.id == OrganizationMembership.user_id).filter(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.branch_id.in_([branch.id for branch in branches]),
        OrganizationMembership.role == "branch_admin",
        OrganizationMembership.status == "ACTIVE",
        OrganizationMembership.is_deleted.is_(False),
        User.role == "branch_admin",
    ).order_by(OrganizationMembership.id).all()

    admin_map = {}
    for membership, admin_user in branch_admins:
        admin_map.setdefault(membership.branch_id, {})[admin_user.id] = {
            "name": admin_user.email or "Unknown",
            "email": admin_user.email,
            "status": admin_user.verification_status,
        }
    
    for b in branches:
        admins = list(admin_map.get(b.id, {}).values())
            
        from services.location_service import branch_location_payload
        loc = branch_location_payload(b, org)
        branch_data.append({
            "id": b.id,
            "branch_uid": b.branch_uid,
            "name": b.name,
            "address": b.address,
            "city": loc["city"],
            "district": loc["district"],
            "state": loc["state"],
            "pincode": loc["pincode"],
            "landmark": loc["landmark"],
            "latitude": loc["latitude"],
            "longitude": loc["longitude"],
            "google_place_id": loc["google_place_id"],
            "location_verified": loc["location_verified"],
            "location_verification_status": loc["location_verification_status"],
            "location_updated_at": loc["location_updated_at"],
            "location": loc,
            "phone": b.phone,
            "email": b.email,
            "status": b.status,
            "is_active": b.is_active,
            "branch_admin": admins[0] if admins else None,
            "branch_admins": admins,
        })
        
    return success_response(
        data=branch_data,
        message="Branches retrieved successfully"
    )

@router.put("/{org_id}/branches/{branch_id}", summary="Update/Disable Branch")
def update_branch(
    org_id: str,
    branch_id: int,
    payload: BranchUpdatePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    branch = db.query(Branch).filter(Branch.id == branch_id, Branch.organization_id == org.id).first()
    if not branch:
        raise HTTPException(status_code=404, detail="Branch not found")
        
    from services.location_service import branch_location_payload, notify_location_change_for_branch, validate_coordinates, validate_pincode

    update_data = payload.model_dump(exclude_unset=True)
    if "latitude" in update_data or "longitude" in update_data:
        try:
            lat, lng = validate_coordinates(
                update_data.get("latitude", branch.latitude),
                update_data.get("longitude", branch.longitude),
            )
            update_data["latitude"] = str(lat) if lat is not None else None
            update_data["longitude"] = str(lng) if lng is not None else None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    if "pincode" in update_data:
        try:
            update_data["pincode"] = validate_pincode(update_data["pincode"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    location_fields = {"address", "city", "district", "state", "pincode", "landmark", "latitude", "longitude", "google_place_id", "location_verified"}
    location_touched = any(k in update_data for k in location_fields)

    for key, val in update_data.items():
        if key == "status" and val:
            if val == "ACTIVE" and not branch.is_default and (
                not branch.email_verified or branch.verification_status not in {"APPROVED", "VERIFIED"}
            ):
                raise HTTPException(status_code=403, detail="Verify the branch email and obtain Super Admin approval before activation")
            branch.status = val
            branch.is_active = (val == "ACTIVE")
        elif val is not None or key in ("latitude", "longitude", "pincode", "google_place_id", "landmark"):
            setattr(branch, key, val)

    if location_touched:
        branch.location_updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        if branch.latitude and branch.longitude and branch.address:
            if "location_verified" in update_data:
                branch.location_verification_status = "VERIFIED" if branch.location_verified else "UNVERIFIED"
        notify_location_change_for_branch(db, branch)

    db.commit()
    db.refresh(branch)
    
    return success_response(
        data={"id": branch.id, "name": branch.name, "status": branch.status, "location": branch_location_payload(branch, org)},
        message="Branch updated successfully"
    )


@router.put("/{org_id}/branches/{branch_id}/location", summary="Update Branch Consultation Location")
def update_branch_location(
    org_id: str,
    branch_id: int,
    payload: BranchLocationPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from services.location_service import branch_location_payload, notify_location_change_for_branch, validate_coordinates, validate_pincode

    org = resolve_org(org_id, db)
    allowed_branch_ids = operational_branch_ids(db, org, current_user, branch_id=branch_id)
    if branch_id not in allowed_branch_ids:
        raise HTTPException(status_code=403, detail="Not authorized to manage this branch location")
    if current_user.role not in ("admin", "hospital_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Administrator role required")

    branch = db.query(Branch).filter(Branch.id == branch_id, Branch.organization_id == org.id).first()
    if not branch:
        raise HTTPException(status_code=404, detail="Branch not found")

    try:
        lat, lng = validate_coordinates(payload.latitude, payload.longitude)
        pin = validate_pincode(payload.pincode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    if payload.address is not None:
        branch.address = payload.address.strip() or None
    if payload.city is not None:
        branch.city = payload.city.strip() or None
    if payload.district is not None:
        branch.district = payload.district.strip() or None
    if payload.state is not None:
        branch.state = payload.state.strip() or None
    if payload.pincode is not None:
        branch.pincode = pin
    if payload.landmark is not None:
        branch.landmark = payload.landmark.strip() or None
    if payload.latitude is not None or payload.longitude is not None:
        branch.latitude = str(lat) if lat is not None else None
        branch.longitude = str(lng) if lng is not None else None
    if payload.google_place_id is not None:
        branch.google_place_id = payload.google_place_id.strip() or None

    has_coords = bool(branch.latitude and branch.longitude)
    if payload.location_verified is not None:
        branch.location_verified = bool(payload.location_verified and has_coords and branch.address)
    elif has_coords and branch.address:
        branch.location_verified = True
    branch.location_verification_status = "VERIFIED" if branch.location_verified else "UNVERIFIED"
    branch.location_updated_at = datetime.now(timezone.utc).replace(tzinfo=None)

    affected = notify_location_change_for_branch(db, branch)
    db.commit()
    db.refresh(branch)
    return success_response(
        data={"branch_id": branch.id, "affected_appointments": affected, "location": branch_location_payload(branch, org)},
        message="Branch consultation location updated",
    )

# Departments CRUD
@router.post("/{org_id}/departments", summary="Create Department")
def create_department(
    org_id: str,
    payload: DepartmentCreatePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    # Ensure branch belongs to this org
    branch = db.query(Branch).filter(Branch.id == payload.branch_id, Branch.organization_id == org.id).first()
    if not branch:
        raise HTTPException(status_code=400, detail="Branch not found or unauthorized")
        
    dept = Department(
        branch_id=branch.id,
        name=payload.name,
        description=payload.description,
        is_active=True
    )
    db.add(dept)
    db.commit()
    db.refresh(dept)
    
    return success_response(
        data={"id": dept.id, "name": dept.name, "branch_id": dept.branch_id},
        message="Department created successfully"
    )

@router.get("/{org_id}/departments", summary="List Departments")
def list_departments(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    branch_ids = operational_branch_ids(db, org, current_user)
    branches = db.query(Branch).filter(Branch.id.in_(branch_ids)).all()
    
    departments = db.query(Department).filter(Department.branch_id.in_(branch_ids), Department.is_deleted.is_(False)).all()
    return success_response(
        data=[
            {
                "id": d.id,
                "department_uid": d.department_uid,
                "name": d.name,
                "description": d.description,
                "branch_id": d.branch_id,
                "branch_name": next((b.name for b in branches if b.id == d.branch_id), "Unknown"),
                "is_active": d.is_active
            } for d in departments
        ],
        message="Departments retrieved successfully"
    )

@router.put("/{org_id}/departments/{dept_id}", summary="Update/Archive Department")
def update_department(
    org_id: str,
    dept_id: int,
    payload: DepartmentUpdatePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    # Ensure department is in a branch belonging to this org
    dept = db.query(Department).join(Branch).filter(
        Department.id == dept_id,
        Branch.organization_id == org.id
    ).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found under this organization")
        
    update_data = payload.model_dump(exclude_unset=True)
    for key, val in update_data.items():
        setattr(dept, key, val)
        
    db.commit()
    db.refresh(dept)
    
    return success_response(
        data={"id": dept.id, "name": dept.name, "is_active": dept.is_active},
        message="Department updated successfully"
    )

# Doctor Affiliations CRUD
# generic Employee Invitation and Affiliation
@router.post("/{org_id}/invite-member", summary="Invite / Affiliate Staff Member")
def invite_member(
    org_id: str,
    payload: MemberInvitePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    import secrets
    import hashlib
    from datetime import datetime, timezone, timedelta
    
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    # Resolve enums
    try:
        role_enum = StaffRole(payload.role.strip().lower())
    except ValueError:
        raise HTTPException(
            status_code=400, 
            detail=f"Invalid invited role. Supported roles: {[r.value for r in StaffRole]}"
        )
        
    try:
        emp_type_enum = EmploymentType(payload.employment_type.strip().upper())
    except ValueError:
        emp_type_enum = EmploymentType.EMPLOYED

    # Ensure branch belongs to org
    branch = db.query(Branch).filter(Branch.id == payload.branch_id, Branch.organization_id == org.id).first()
    if not branch:
        raise HTTPException(status_code=400, detail="Branch not found under this organization")

    if role_enum == StaffRole.DOCTOR:
        from services.doctor_affiliation_service import create_doctor_invitation, is_org_and_branch_active

        if not is_org_and_branch_active(org, branch):
            raise HTTPException(403, "An approved hospital and active branch are required")
        department = db.get(Department, payload.department_id) if payload.department_id else None
        if payload.department_id is not None and (
            not department or department.branch_id != branch.id or department.is_deleted or not department.is_active
        ):
            raise HTTPException(422, "The department must belong to this branch")
        invitation = create_doctor_invitation(db, org=org, branch=branch, department=department,
                                              email_or_id=payload.email_or_id, role_enum=role_enum, employment_type_enum=emp_type_enum,
                                              designation=payload.designation, message=None, actor=current_user)
        return success_response(data=invitation, message="Doctor invitation created", request_id=get_current_request_id())
        
    # Search User table first
    invited_user = None
    target_identifier = payload.email_or_id.strip()
    
    invited_user = db.query(User).filter(
        (User.email == target_identifier.lower()) |
        (User.phone_number == target_identifier)
    ).first()
    
    if not invited_user and target_identifier.startswith("VR-"):
        # Fallback to profile table lookup by Vritan ID
        if target_identifier.startswith("VR-DOC-"):
            doc = db.query(Doctor).filter(Doctor.vritan_id == target_identifier).first()
            if doc:
                invited_user = db.query(User).filter(User.id == doc.user_id).first()
                
    audit = AuditService(AuditRepository(db))
    
    # Check if target profile exists
    has_profile = False
    if invited_user:
        if role_enum == StaffRole.DOCTOR:
            has_profile = db.query(Doctor).filter(Doctor.user_id == invited_user.id).first() is not None
        elif role_enum == StaffRole.LAB_TECHNICIAN:
            has_profile = db.query(LabTechnician).filter(LabTechnician.user_id == invited_user.id).first() is not None
        else:
            # For simpler roles, check if the user is already bound or default to True
            has_profile = True

    # --- CASE 1: User exists and role-specific profile exists -> Instant Affiliation ---
    if invited_user and has_profile:
        # Create organization membership
        existing_membership = db.query(OrganizationMembership).filter(
            OrganizationMembership.organization_id == org.id,
            OrganizationMembership.user_id == invited_user.id
        ).first()
        
        if not existing_membership:
            membership = OrganizationMembership(
                organization_id=org.id,
                user_id=invited_user.id,
                role=role_enum.value,
                status="ACTIVE"
            )
            db.add(membership)
        else:
            existing_membership.status = "ACTIVE"
            
        # Create organization employee assignment
        existing_assignment = db.query(OrganizationEmployeeAssignment).filter(
            OrganizationEmployeeAssignment.organization_id == org.id,
            OrganizationEmployeeAssignment.branch_id == branch.id,
            OrganizationEmployeeAssignment.user_id == invited_user.id,
            OrganizationEmployeeAssignment.role == role_enum
        ).first()
        
        if not existing_assignment:
            assignment = OrganizationEmployeeAssignment(
                organization_id=org.id,
                branch_id=branch.id,
                department_id=payload.department_id,
                user_id=invited_user.id,
                role=role_enum,
                designation=payload.designation or payload.employment_type,
                employment_type=emp_type_enum,
                status="ACTIVE"
            )
            db.add(assignment)
        else:
            existing_assignment.status = "ACTIVE"
            existing_assignment.department_id = payload.department_id
            existing_assignment.designation = payload.designation or payload.employment_type
            existing_assignment.employment_type = emp_type_enum
            
        # Update doctor table to link hospital and ensure active branch affiliation
        if role_enum == StaffRole.DOCTOR:
            doc_prof = db.query(Doctor).filter(Doctor.user_id == invited_user.id).first()
            if doc_prof:
                doc_prof.hospital_vritan_id = org.vritan_id
                doc_prof.hospital_registered = True
                doc_prof.hospital = org.name
            from org_models import BranchDoctorAffiliation
            existing_aff = db.query(BranchDoctorAffiliation).filter(
                BranchDoctorAffiliation.branch_id == branch.id,
                BranchDoctorAffiliation.doctor_id == invited_user.id,
            ).first()
            if not existing_aff:
                db.add(BranchDoctorAffiliation(
                    branch_id=branch.id,
                    doctor_id=invited_user.id,
                    department_id=payload.department_id,
                    employment_type=emp_type_enum.value if hasattr(emp_type_enum, "value") else str(emp_type_enum or "EMPLOYED"),
                    status="ACTIVE",
                ))
            else:
                existing_aff.status = "ACTIVE"
                if payload.department_id is not None:
                    existing_aff.department_id = payload.department_id
                
        db.commit()
        
        # Send instant affiliation notification email
        from services.email_service import send_member_affiliation_notification_email
        aff_email_sent = bool(send_member_affiliation_notification_email(
            to_email=invited_user.email,
            member_name=(doc_prof.full_name if (role_enum == StaffRole.DOCTOR and doc_prof) else invited_user.email),
            org_name=org.name,
            role=role_enum.value
        ))
        
        # Create in-app Notification record
        try:
            from notification_models import Notification
            notif = Notification(
                user_id=invited_user.id,
                title=f"Affiliated with {org.name}",
                message=f"You have been affiliated with {org.name} as a {role_enum.value.title()}.",
                category="System",
                priority="Normal",
                type="info"
            )
            db.add(notif)
            db.commit()
        except Exception as e:
            local_debug(f"[NOTIFICATION ERROR] Failed to send in-app notification: {e}")
            
        # Log audit event
        audit.log_enterprise_event(
            event_type="MEMBERSHIP_CREATED",
            entity_type="Membership",
            entity_id=str(invited_user.id),
            action=f"User {invited_user.email} affiliated with Branch '{branch.name}' as {role_enum.value}",
            organization_id=org.id,
            user_id=current_user.id
        )
        
        return success_response(
            data={"user_id": invited_user.id, "status": "AFFILIATED", "email_sent": aff_email_sent},
            message=f"{role_enum.value.title()} affiliated successfully."
        )

    # --- CASE 2: User doesn't exist OR profile doesn't exist -> Create Pending Invitation ---
    else:
        invite_email = target_identifier.lower()
        if "@" not in invite_email:
            raise HTTPException(
                status_code=400,
                detail="A valid email address is required to invite a new member to the system."
            )
            
        # Mark any previous pending invitations as SUPERSEDED
        db.query(OrganizationInvitation).filter(
            OrganizationInvitation.organization_id == org.id,
            OrganizationInvitation.email == invite_email,
            OrganizationInvitation.role == role_enum,
            OrganizationInvitation.status == InvitationStatus.PENDING
        ).update({OrganizationInvitation.status: InvitationStatus.SUPERSEDED})
        db.commit()
        
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        
        invitation = OrganizationInvitation(
            organization_id=org.id,
            branch_id=branch.id,
            department_id=payload.department_id,
            designation=payload.designation or payload.employment_type,
            email=invite_email,
            role=role_enum,
            invite_token_hash=token_hash,
            status=InvitationStatus.PENDING,
            expires_at=now_utc + timedelta(days=7),
            invited_by_id=current_user.id
        )
        db.add(invitation)
        db.commit()
        db.refresh(invitation)
        
        # Send in-app notification if user exists
        if invited_user:
            try:
                from notification_models import Notification
                notif = Notification(
                    user_id=invited_user.id,
                    title=f"Invitation from {org.name}",
                    message=f"You have been invited to join {org.name} as a {role_enum.value.title()}.",
                    category="System",
                    priority="Normal",
                    type="info"
                )
                db.add(notif)
                db.commit()
            except Exception as e:
                local_debug(f"[NOTIFICATION ERROR] Failed to send in-app notification: {e}")

        # Send invite email
        from services.email_service import send_member_invitation_email
        from services.otp_service import delivery_response
        invite_link = f"{os.getenv('FRONTEND_URL', 'http://localhost:5173')}/register?invite={raw_token}"
        dept_name = ""
        if payload.department_id:
            dept = db.query(Department).filter(Department.id == payload.department_id).first()
            if dept:
                dept_name = dept.name
                
        delivery = send_member_invitation_email(
            to_email=invite_email,
            org_name=org.name,
            org_vritan_id=org.vritan_id,
            branch_name=branch.name,
            department_name=dept_name,
            designation=payload.designation or payload.employment_type,
            role=role_enum.value,
            invite_link=invite_link
        )
        email_result = delivery_response(delivery)
        invite_email_sent = email_result["email_sent"]
        
        # Log audit event
        audit.log_enterprise_event(
            event_type="INVITATION_CREATED",
            entity_type="Invitation",
            entity_id=str(invitation.id),
            action=f"Invitation created for {invite_email} as {role_enum.value} for Branch '{branch.name}' (email_sent={invite_email_sent})",
            organization_id=org.id,
            user_id=current_user.id
        )
        
        # We return the raw_token once to allow Copy Link functionality to work cleanly on creation
        return success_response(
            data={"status": "INVITED", "raw_token": raw_token, **email_result},
            message=(
                "Invitation sent successfully."
                if invite_email_sent
                else f"Invitation created. {email_result['email_error']} Copy the invite link manually."
            ),
        )


class DoctorInvitePayload(BaseModel):
    doctor_email_or_id: str
    branch_id: int
    department_id: Optional[int] = None

@router.post("/{org_id}/invite-doctor", summary="Legacy invite-doctor endpoint mapping to invite-member")
def invite_doctor_legacy(
    org_id: str,
    payload: DoctorInvitePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    member_payload = MemberInvitePayload(
        email_or_id=payload.doctor_email_or_id,
        role="doctor",
        branch_id=payload.branch_id,
        department_id=payload.department_id,
        employment_type="EMPLOYED",
        designation="Doctor"
    )
    return invite_member(org_id=org_id, payload=member_payload, current_user=current_user, db=db)

@router.delete("/{org_id}/doctors/{doctor_id}", summary="Remove Doctor Affiliation")
def remove_doctor_affiliation(
    org_id: str,
    doctor_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from services.doctor_affiliation_service import sync_doctor_summary_fields

    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    db.query(OrganizationEmployeeAssignment).filter(
        OrganizationEmployeeAssignment.organization_id == org.id,
        OrganizationEmployeeAssignment.user_id == doctor_id,
        OrganizationEmployeeAssignment.role == StaffRole.DOCTOR,
        OrganizationEmployeeAssignment.status.in_(("ACTIVE", "PENDING_VERIFICATION")),
    ).update({OrganizationEmployeeAssignment.status: "ENDED"}, synchronize_session=False)
    
    branch_ids = db.query(Branch.id).filter(Branch.organization_id == org.id)
    db.query(BranchDoctorAffiliation).filter(
        BranchDoctorAffiliation.branch_id.in_(branch_ids),
        BranchDoctorAffiliation.doctor_id == doctor_id,
        BranchDoctorAffiliation.status.in_(("ACTIVE", "PENDING_VERIFICATION")),
    ).update({BranchDoctorAffiliation.status: "ENDED"}, synchronize_session=False)
    
    db.query(OrganizationMembership).filter(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.user_id == doctor_id,
        OrganizationMembership.role == "doctor",
        OrganizationMembership.status.in_(("ACTIVE", "PENDING_VERIFICATION")),
    ).update({OrganizationMembership.status: "ENDED"}, synchronize_session=False)

    sync_doctor_summary_fields(db, doctor_id)
        
    db.commit()
    
    return success_response(
        data={"doctor_id": doctor_id, "status": "REMOVED"},
        message="Doctor affiliation terminated successfully"
    )

@router.put("/{org_id}/doctors/{doctor_id}/department", summary="Assign an initial department within a doctor's branch")
def assign_doctor_department(
    org_id: str,
    doctor_id: int,
    payload: DoctorDepartmentPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from services.doctor_affiliation_service import is_doctor_professionally_verified, is_org_and_branch_active

    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db, branch_id=payload.branch_id)
    branch = db.query(Branch).filter_by(id=payload.branch_id, organization_id=org.id).with_for_update().first()
    if not is_org_and_branch_active(org, branch):
        raise HTTPException(409, "Select an active hospital branch.")
    department = db.query(Department).filter_by(
        id=payload.department_id, branch_id=branch.id, is_active=True, is_deleted=False,
    ).with_for_update().first()
    if not department:
        raise HTTPException(422, "Select an active department in the doctor's branch.")

    assignments = db.query(OrganizationEmployeeAssignment).filter_by(
        organization_id=org.id, branch_id=branch.id, user_id=doctor_id,
        role=StaffRole.DOCTOR, status="ACTIVE", is_deleted=False,
    ).with_for_update().limit(2).all()
    affiliations = db.query(BranchDoctorAffiliation).filter_by(
        branch_id=branch.id, doctor_id=doctor_id, status="ACTIVE", is_deleted=False,
    ).with_for_update().limit(2).all()
    if len(assignments) != 1 or len(affiliations) != 1:
        raise HTTPException(409, "A single active doctor affiliation is required for this branch.")
    doctor = db.query(Doctor).join(User, Doctor.user_id == User.id).filter(
        User.id == doctor_id, User.role == "doctor", User.verification_status.in_(("APPROVED", "VERIFIED")),
    ).first()
    if not is_doctor_professionally_verified(doctor):
        raise HTTPException(409, "The doctor must be verified before department assignment.")
    assignment, affiliation = assignments[0], affiliations[0]
    # Department changes still require the doctor's confirmation through the transfer workflow.
    if any(row.department_id not in (None, department.id) for row in (assignment, affiliation)):
        raise HTTPException(409, "A department is already assigned. Use Transfer Doctor to request a change.")
    unassigned = [row for row in (assignment, affiliation) if row.department_id is None]
    if unassigned:
        for row in unassigned:
            # Also guard against concurrent assignments on SQLite, which ignores FOR UPDATE.
            changed = db.query(type(row)).filter_by(
                id=row.id, department_id=None, status="ACTIVE", is_deleted=False,
            ).update({"department_id": department.id, "updated_by": current_user.id}, synchronize_session="fetch")
            if changed != 1:
                db.rollback()
                raise HTTPException(409, "The affiliation changed. Refresh the doctor list and try again.")
        log_privacy_event(
            db, actor_id=current_user.id, actor_role=current_user.role, organization_id=org.id,
            resource="doctor_affiliation", resource_id=affiliation.id, action="doctor_department_assigned",
            reason="initial_department", current=str(department.id), commit=False,
        )
    db.commit()
    return success_response(
        data={"doctor_id": doctor_id, "branch_id": branch.id, "department_id": department.id,
              "department_name": department.name},
        message="Department assigned successfully.",
    )


@router.put("/{org_id}/doctors/{doctor_id}/transfer", summary="Initiate Doctor Transfer Between Branches")
def transfer_doctor(
    org_id: str,
    doctor_id: int,
    payload: DoctorTransferPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    # Check if target branch belongs to org
    to_branch = db.query(Branch).filter_by(id=payload.to_branch_id, organization_id=org.id,
                                         status="ACTIVE", is_active=True, is_deleted=False).first()
    if not to_branch:
        raise HTTPException(status_code=400, detail="Target branch not found or unauthorized")
        
    doctor = db.query(User).filter_by(id=doctor_id, role="doctor").first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
        
    assignments = db.query(OrganizationEmployeeAssignment).filter_by(
        organization_id=org.id, user_id=doctor_id, role=StaffRole.DOCTOR, status="ACTIVE", is_deleted=False,
    )
    if payload.from_branch_id is not None:
        assignments = assignments.filter_by(branch_id=payload.from_branch_id)
    sources = assignments.limit(2).all()
    if len(sources) != 1 or sources[0].branch_id is None:
        raise HTTPException(409, "Select one active source affiliation")
    if sources[0].branch_id == to_branch.id and sources[0].department_id == payload.department_id:
        raise HTTPException(409, "Choose a different branch or department")
    if payload.department_id is not None and not db.query(Department.id).filter_by(
        id=payload.department_id, branch_id=to_branch.id, is_active=True, is_deleted=False,
    ).first():
        raise HTTPException(422, "Department must belong to the destination branch")
    
    # Create transfer request
    import secrets as _sec
    import hashlib
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    from org_models import DoctorTransferRequest
    
    raw_token = _sec.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    expires_at = _dt.now(_tz.utc).replace(tzinfo=None) + _td(days=7)
    
    transfer_req = DoctorTransferRequest(
        organization_id=org.id,
        doctor_id=doctor_id,
        from_branch_id=sources[0].branch_id,
        to_branch_id=to_branch.id,
        department_id=payload.department_id,
        status="PENDING",
        token_hash=token_hash,
        requested_by_id=current_user.id,
        expires_at=expires_at
    )
    db.add(transfer_req)
    db.commit()
    
    # Send email to doctor
    transfer_email_sent = False
    try:
        from services.email_service import _send_email
        doc_profile = db.query(Doctor).filter(Doctor.user_id == doctor.id).first()
        doc_display_name = doc_profile.full_name if doc_profile else (doctor.email or "Doctor")
        frontend_base = os.getenv("FRONTEND_URL", "http://localhost:5173")
        confirm_link = f"{frontend_base}/doctor/transfer-confirm?token={raw_token}&organization={org.id}"
        
        email_html = f"""
        <html>
            <body>
                <h2>Doctor Transfer Request</h2>
                <p>Hello Dr. {doc_display_name},</p>
                <p>A transfer request has been initiated for you to move to the <strong>{to_branch.name}</strong> branch.</p>
                <p>Organization: {org.name} ({org.vritan_id})</p>
                <p>Destination Branch: {to_branch.name} ({to_branch.branch_uid})</p>
                <p>Please click the button below to confirm the transfer:</p>
                <a href="{confirm_link}" style="display:inline-block;padding:10px 20px;background-color:#059669;color:white;text-decoration:none;border-radius:5px;">Confirm Transfer</a>
                <p>If you did not expect this request, you can ignore this email.</p>
            </body>
        </html>
        """
        transfer_email_sent = bool(_send_email(doctor.email, "Action Required: Branch Transfer Request", email_html))
        from services.otp_service import log_security_event
        log_security_event(db, doctor.id, doctor.email, "TRANSFER_REQUEST_EMAIL_SENT", "SUCCESS" if transfer_email_sent else "FAILED", f"Sent transfer email for branch {to_branch.id}")
    except Exception as e:
        local_debug(f"[DOCTOR TRANSFER EMAIL ERROR]: {e}")
        
    return success_response(
        data={"doctor_id": doctor_id, "transfer_status": "PENDING", "email_sent": transfer_email_sent},
        message=(
            "Transfer request initiated. An email has been sent to the doctor for confirmation."
            if transfer_email_sent
            else "Transfer request initiated, but email notification could not be delivered."
        ),
    )

@router.post("/{org_id}/doctors/transfer/confirm", summary="Confirm Doctor Transfer")
def confirm_doctor_transfer(
    org_id: str,
    payload: DoctorTransferConfirmPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from services.doctor_affiliation_service import (
        activate_affiliation_records, is_org_and_branch_active, sync_doctor_summary_fields,
    )

    org = resolve_org(org_id, db)
    token_hash = hashlib.sha256(payload.token.encode()).hexdigest()
    
    from org_models import DoctorTransferRequest
    from datetime import datetime as _dt, timezone as _tz
    
    req = db.query(DoctorTransferRequest).filter(
        DoctorTransferRequest.token_hash == token_hash,
        DoctorTransferRequest.organization_id == org.id,
        DoctorTransferRequest.is_deleted.is_(False),
    ).with_for_update().first()
    
    if not req:
        raise HTTPException(status_code=400, detail="Invalid or expired transfer token")
        
    if current_user.role != "doctor" or req.doctor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized to confirm this transfer")
    if req.status == "APPROVED":
        return success_response(data={"doctor_id": req.doctor_id, "new_branch_id": req.to_branch_id},
                                message="Transfer confirmed successfully.")
    if req.status != "PENDING" or req.expires_at < _dt.now(_tz.utc).replace(tzinfo=None):
        req.status = "EXPIRED"
        db.commit()
        raise HTTPException(status_code=400, detail="Transfer token has expired")
        
    assignment = db.query(OrganizationEmployeeAssignment).filter_by(
        organization_id=org.id, user_id=req.doctor_id, branch_id=req.from_branch_id,
        role=StaffRole.DOCTOR, status="ACTIVE", is_deleted=False,
    ).with_for_update().first()
    if not assignment or not req.to_branch or (
        req.to_branch.organization_id != org.id or not is_org_and_branch_active(org, req.to_branch)
    ):
        raise HTTPException(409, "The source affiliation or destination branch is no longer available")
    if req.department_id is not None and (
        not req.department or req.department.branch_id != req.to_branch_id or req.department.is_deleted or not req.department.is_active
    ):
        raise HTTPException(409, "The destination department is no longer available")

    if req.from_branch_id != req.to_branch_id:
        assignment.status = "ENDED"
        db.query(OrganizationMembership).filter_by(
            organization_id=org.id, user_id=req.doctor_id, branch_id=req.from_branch_id,
            role="doctor", status="ACTIVE", is_deleted=False,
        ).update({OrganizationMembership.status: "ENDED"}, synchronize_session=False)
        db.query(BranchDoctorAffiliation).filter_by(
            branch_id=req.from_branch_id, doctor_id=req.doctor_id, status="ACTIVE", is_deleted=False,
        ).update({BranchDoctorAffiliation.status: "ENDED", BranchDoctorAffiliation.ended_at: datetime.now(timezone.utc).replace(tzinfo=None),
                  BranchDoctorAffiliation.ended_by_id: current_user.id}, synchronize_session=False)
    destination = db.query(OrganizationEmployeeAssignment.id).filter_by(
        organization_id=org.id, user_id=req.doctor_id, branch_id=req.to_branch_id,
        role=StaffRole.DOCTOR, status="ACTIVE", is_deleted=False,
    ).first()
    if req.from_branch_id == req.to_branch_id or not destination:
        activate_affiliation_records(
            db, org=org, branch=req.to_branch, doctor_user_id=req.doctor_id,
            department_id=req.department_id, designation=assignment.designation,
            employment_type=assignment.employment_type, actor_id=current_user.id,
        )
    else:
        sync_doctor_summary_fields(db, req.doctor_id)
    
    req.status = "APPROVED"
    db.commit()
    
    return success_response(
        data={"doctor_id": req.doctor_id, "new_branch_id": req.to_branch_id},
        message="Transfer confirmed successfully."
    )

@router.get("/{org_id}/doctors", summary="List Affiliated Doctors")
def list_affiliated_doctors(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    branch_ids = operational_branch_ids(db, org, current_user)
    branches = db.query(Branch).filter(Branch.id.in_(branch_ids)).all()
    branch_map = {b.id: b.name for b in branches}
    
    # Query OrganizationEmployeeAssignment as primary source of truth
    affiliations = db.query(OrganizationEmployeeAssignment).filter(
        OrganizationEmployeeAssignment.organization_id == org.id,
        OrganizationEmployeeAssignment.branch_id.in_(branch_ids),
        OrganizationEmployeeAssignment.role == StaffRole.DOCTOR,
        OrganizationEmployeeAssignment.status == "ACTIVE",
        OrganizationEmployeeAssignment.is_deleted.is_(False),
    ).all()
    
    doc_ids = [aff.user_id for aff in affiliations]
    doctors = db.query(Doctor).filter(Doctor.user_id.in_(doc_ids)).all() if doc_ids else []
    doc_map = {d.user_id: d for d in doctors}
    
    department_names = {
        (dept.branch_id, dept.id): dept.name for dept in db.query(Department).filter(
            Department.branch_id.in_(branch_ids), Department.is_deleted.is_(False),
        )
    }
    result = []
    for aff in affiliations:
        doc_prof = doc_map.get(aff.user_id)
        if doc_prof:
            result.append({
                "id": doc_prof.user_id,
                "name": doc_prof.full_name,
                "email": doc_prof.email,
                "phone": doc_prof.phone,
                "vritan_id": doc_prof.vritan_id,
                "specialization": doc_prof.specialization,
                "branch_id": aff.branch_id,
                "branch_name": branch_map.get(aff.branch_id, "Unknown"),
                "department_id": aff.department_id,
                "department_name": department_names.get((aff.branch_id, aff.department_id)),
                "employment_type": aff.employment_type.value if hasattr(aff.employment_type, 'value') else str(aff.employment_type),
                "status": aff.status
            })
            
    return success_response(
        data=result,
        message="Affiliated doctors retrieved successfully"
    )

@router.get("/{org_id}/metrics", summary="Get Organization Dashboard Analytics")
@router.get("/{org_id}/analytics", summary="Get Organization Dashboard Analytics")
def get_dashboard_analytics(
    org_id: str,
    branch_id: Optional[int] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from services.analytics_service import OrganizationAnalyticsService
    org = resolve_org(org_id, db)
    verify_member_access(org, current_user, db, organization_wide=True)
    
    analytics_svc = OrganizationAnalyticsService(db)
    metrics = analytics_svc.get_live_metrics(org, branch_id=branch_id, start_date=start_date, end_date=end_date)
    
    return success_response(
        data=metrics,
        message="Analytics retrieved successfully"
    )

@router.get("/{org_id}/staff", summary="Get Organization Staff List")
def get_organization_staff(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from services.organization_service import OrganizationService
    org = resolve_org(org_id, db)
    verify_member_access(org, current_user, db, organization_wide=True)
    
    org_svc = OrganizationService(db)
    staff_list = org_svc.get_staff_list(org)
    
    return success_response(
        data={"staff": staff_list},
        message="Staff registry retrieved successfully"
    )

@router.get("/{org_id}/monitoring/{module}", summary="Get Organization Monitoring Data")
def get_organization_monitoring(
    org_id: str,
    module: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from services.analytics_service import OrganizationAnalyticsService
    org = resolve_org(org_id, db)
    verify_member_access(org, current_user, db, organization_wide=True)
    
    analytics_svc = OrganizationAnalyticsService(db)
    monitoring_data = analytics_svc.get_monitoring_data(org, module)
    
    return success_response(
        data=monitoring_data,
        message="Monitoring metrics retrieved successfully"
    )


@router.get("/{org_id}/appointments", summary="Get Organization Appointments")
def get_organization_appointments(
    org_id: str,
    branch_id: Optional[int] = Query(None),
    department_id: Optional[int] = Query(None),
    doctor_id: Optional[int] = Query(None),
    date: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(50),
    offset: int = Query(0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from appointment_models import Appointment, AppointmentSlot
    from models import Patient, Doctor
    
    org = resolve_org(org_id, db)
    branch_ids = operational_branch_ids(db, org, current_user, branch_id)
        
    if not branch_ids:
        return success_response(data={"appointments": [], "total": 0}, message="No branches found, hence no appointments.")
        
    query = db.query(Appointment).filter(Appointment.branch_id.in_(branch_ids), Appointment.is_deleted.is_(False))
    if current_user.role == "doctor":
        query = query.filter(Appointment.doctor_id == current_user.id)
    
    if department_id:
        query = query.filter(Appointment.department_id == department_id)
        
    if doctor_id:
        query = query.filter(Appointment.doctor_id == doctor_id)
        
    if status:
        query = query.filter(Appointment.status == status)
        
    if date:
        query = query.join(AppointmentSlot, Appointment.slot_id == AppointmentSlot.id).filter(AppointmentSlot.date == date)
        
    if search:
        search_term = f"%{search}%"
        from sqlalchemy import or_
        query = query.join(Patient, Appointment.patient_id == Patient.id).outerjoin(Doctor, Appointment.doctor_id == Doctor.user_id).filter(
            or_(
                Patient.full_name.ilike(search_term),
                Patient.patient_uid.ilike(search_term),
                Doctor.full_name.ilike(search_term)
            )
        )
        
    query = query.order_by(Appointment.id.desc())
    total = query.count()
    appointments = query.offset(offset).limit(limit).all()
    
    result = []
    for apt in appointments:
        slot = db.query(AppointmentSlot).filter(AppointmentSlot.id == apt.slot_id).first()
        result.append({
            "id": apt.id,
            "appointment_uid": apt.appointment_uid,
            "token_number": apt.token_number,
            "patient_name": apt.patient.full_name if apt.patient else "Unknown Patient",
            "patient_uid": apt.patient.patient_uid if apt.patient else "N/A",
            "patient_phone": apt.patient.mobile if apt.patient else "N/A",
            "doctor_name": apt.doctor.full_name if apt.doctor else "Unknown Doctor",
            "branch_name": apt.branch.name if apt.branch else "Unknown Branch",
            "department_name": apt.department.name if apt.department else "Unknown Department",
            "date": str(slot.date) if slot else "N/A",
            "start_time": slot.start_time if slot else "N/A",
            "end_time": slot.end_time if slot else "N/A",
            "status": apt.status,
            "appointment_type": apt.appointment_type,
            "consultation_mode": apt.consultation_mode
        })
        
    return success_response(data={"appointments": result, "total": total}, message="Appointments retrieved successfully")


# ─────────────────────────────────────────────────────────────
# DOCTOR INVITATIONS MANAGEMENT
# ─────────────────────────────────────────────────────────────

@router.get("/{org_id}/invitations", summary="List Organization Invitations")
def list_invitations(
    org_id: str,
    status: str = Query(None, description="Optional status filter (e.g. PENDING)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_member_access(org, current_user, db, organization_wide=True)
    
    query = db.query(OrganizationInvitation).filter(
        OrganizationInvitation.organization_id == org.id,
        OrganizationInvitation.is_deleted == False
    )
    
    if status:
        query = query.filter(OrganizationInvitation.status == status)
        
    invites = query.order_by(OrganizationInvitation.created_at.desc()).all()
    
    # Resolve creator email
    from models import User as UserModel
    creator_ids = [inv.invited_by_id for inv in invites if inv.invited_by_id]
    creators = db.query(UserModel).filter(UserModel.id.in_(creator_ids)).all() if creator_ids else []
    creator_map = {c.id: c.email for c in creators}
    
    # Resolve branch name
    branches = db.query(Branch).filter(Branch.organization_id == org.id).all()
    branch_map = {b.id: b.name for b in branches}
    
    # Resolve department name
    branch_ids = [b.id for b in branches]
    departments = db.query(Department).filter(Department.branch_id.in_(branch_ids)).all() if branch_ids else []
    dept_map = {d.id: d.name for d in departments}

    result = []
    from datetime import datetime, timezone
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    
    for inv in invites:
        status_val = inv.status.value if hasattr(inv.status, 'value') else str(inv.status)
        if status_val == "PENDING" and inv.expires_at < now_utc:
            status_val = "EXPIRED"
            
        result.append({
            "id": inv.id,
            "email": inv.email,
            "branch_id": inv.branch_id,
            "branch_name": branch_map.get(inv.branch_id, "Unknown Branch"),
            "department_id": inv.department_id,
            "department_name": dept_map.get(inv.department_id, "N/A") if inv.department_id else "N/A",
            "designation": inv.designation,
            "role": inv.role.value if hasattr(inv.role, 'value') else str(inv.role),
            "invite_token": "", # Hashed in DB, do not expose
            "status": status_val,
            "expires_at": inv.expires_at.isoformat(),
            "created_by_email": creator_map.get(inv.invited_by_id, "System"),
            "created_at": inv.created_at.isoformat() if inv.created_at else None
        })
        
    return success_response(data=result, message="Invitations retrieved successfully")


@router.post("/{org_id}/invitations/{invite_id}/resend", summary="Resend Staff Invitation")
def resend_invitation(
    org_id: str,
    invite_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    import secrets
    import hashlib
    from datetime import datetime, timedelta, timezone
    
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    invite = db.query(OrganizationInvitation).filter(
        OrganizationInvitation.id == invite_id,
        OrganizationInvitation.organization_id == org.id,
        OrganizationInvitation.is_deleted == False
    ).first()
    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")
        
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    
    invite.invite_token_hash = token_hash
    invite.status = InvitationStatus.PENDING
    invite.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=7)
    invite.invited_by_id = current_user.id
    db.commit()
    
    # Send email
    from services.email_service import send_member_invitation_email
    from services.otp_service import delivery_response
    invite_link = f"{os.getenv('FRONTEND_URL', 'http://localhost:5173')}/register?invite={raw_token}"
    dept_name = ""
    if invite.department_id:
        dept = db.query(Department).filter(Department.id == invite.department_id).first()
        if dept:
            dept_name = dept.name
    branch = db.query(Branch).filter(Branch.id == invite.branch_id).first()
    branch_name = branch.name if branch else "Main Branch"
    
    delivery = send_member_invitation_email(
        to_email=invite.email,
        org_name=org.name,
        org_vritan_id=org.vritan_id,
        branch_name=branch_name,
        department_name=dept_name,
        designation=invite.designation,
        role=invite.role.value if hasattr(invite.role, 'value') else str(invite.role),
        invite_link=invite_link
    )
    email_result = delivery_response(delivery)
    resend_email_sent = email_result["email_sent"]
    
    # Log audit event
    audit = AuditService(AuditRepository(db))
    audit.log_enterprise_event(
        event_type="INVITATION_RESENT",
        entity_type="Invitation",
        entity_id=str(invite.id),
        action=f"Invitation to {invite.email} resent by {current_user.email} (email_sent={resend_email_sent})",
        organization_id=org.id,
        user_id=current_user.id
    )
    
    return success_response(
        data={"id": invite.id, "status": "PENDING", "raw_token": raw_token, **email_result},
        message=(
            "Invitation resent successfully"
            if resend_email_sent
            else f"Invitation link updated. {email_result['email_error']} Copy the invite link manually."
        ),
    )


@router.post("/{org_id}/invitations/{invite_id}/cancel", summary="Cancel/Revoke Staff Invitation")
def cancel_invitation(
    org_id: str,
    invite_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    org = resolve_org(org_id, db)
    verify_admin_access(org, current_user, db)
    
    invite = db.query(OrganizationInvitation).filter(
        OrganizationInvitation.id == invite_id,
        OrganizationInvitation.organization_id == org.id,
        OrganizationInvitation.is_deleted == False
    ).first()
    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")
        
    invite.status = InvitationStatus.CANCELLED
    db.commit()
    
    # Log audit event
    audit = AuditService(AuditRepository(db))
    audit.log_enterprise_event(
        event_type="INVITATION_CANCELLED",
        entity_type="Invitation",
        entity_id=str(invite.id),
        action=f"Invitation to {invite.email} cancelled by {current_user.email}",
        organization_id=org.id,
        user_id=current_user.id
    )
    
    return success_response(data={"id": invite.id, "status": "CANCELLED"}, message="Invitation cancelled successfully")
@router.get("/{org_id}/patients", summary="Get Organization Patients")
def get_organization_patients(
    org_id: str,
    search: Optional[str] = Query(None),
    branch_id: Optional[int] = Query(None),
    limit: int = Query(50),
    offset: int = Query(0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from appointment_models import Appointment
    from models import Patient
    
    org = resolve_org(org_id, db)
    branch_ids = operational_branch_ids(db, org, current_user, branch_id)
        
    if not branch_ids:
        return success_response(data={"patients": [], "total": 0}, message="No patients found")
        
    scope = [Appointment.branch_id.in_(branch_ids), Appointment.is_deleted.is_(False)]
    if current_user.role == "doctor":
        scope.append(Appointment.doctor_id == current_user.id)
    query = db.query(Patient).join(Appointment, Appointment.patient_id == Patient.id).filter(*scope)
    
    if search:
        search_term = f"%{search}%"
        from sqlalchemy import or_
        query = query.filter(or_(
            Patient.full_name.ilike(search_term),
            Patient.patient_uid.ilike(search_term),
            Patient.mobile.ilike(search_term),
            Patient.email.ilike(search_term)
        ))
        
    query = query.distinct()
    total = query.count()
    patients = query.offset(offset).limit(limit).all()
    
    result = []
    for p in patients:
        latest_apt = db.query(Appointment).filter(
            Appointment.patient_id == p.id,
            *scope,
        ).order_by(Appointment.id.desc()).first()
        
        branch_name = "N/A"
        apt_date = "N/A"
        apt_status = "N/A"
        
        if latest_apt:
            if latest_apt.branch:
                branch_name = latest_apt.branch.name
            apt_status = latest_apt.status
            from appointment_models import AppointmentSlot
            slot = db.query(AppointmentSlot).filter(AppointmentSlot.id == latest_apt.slot_id).first()
            if slot:
                apt_date = str(slot.date)
                
        result.append({
            "id": p.id,
            "patient_uid": p.patient_uid,
            "full_name": p.full_name,
            "mobile": p.mobile,
            "email": p.email,
            "gender": p.gender,
            "date_of_birth": str(p.date_of_birth) if p.date_of_birth else None,
            "branch_name": branch_name,
            "latest_appointment_date": apt_date,
            "status": apt_status
        })
        
    return success_response(data={"patients": result, "total": total}, message="Patients retrieved successfully")


@router.get("/{org_id}/laboratories", summary="Get Organization Laboratories")
def get_organization_laboratories(
    org_id: str,
    limit: int = Query(50),
    offset: int = Query(0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from org_models import OrganizationLab
    from models import Laboratory
    
    org = resolve_org(org_id, db)
    verify_member_access(org, current_user, db, organization_wide=True)
    
    query = db.query(Laboratory).join(OrganizationLab, OrganizationLab.laboratory_id == Laboratory.id).filter(
        OrganizationLab.organization_id == org.id,
        OrganizationLab.is_deleted.is_(False),
    )
    
    total = query.count()
    labs = query.offset(offset).limit(limit).all()
    
    result = []
    for lab in labs:
        result.append({
            "id": lab.id,
            "name": lab.name,
            "email": getattr(lab, "email", None),
            "phone": getattr(lab, "phone", None),
            "license_number": lab.license_number,
            "status": "ACTIVE" if lab.is_active and lab.verification_status in ("APPROVED", "VERIFIED") else "INACTIVE",
        })
        
    return success_response(data={"laboratories": result, "total": total}, message="Laboratories retrieved successfully")


@router.get("/{org_id}/diagnostic-overview")
def diagnostic_overview(
    org_id: str, branch_id: int | None = None,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    if current_user.role not in ("hospital_admin", "branch_admin"):
        raise HTTPException(status_code=403, detail="Hospital or branch administrator access is required")
    org = resolve_org(org_id, db)
    branch_ids = operational_branch_ids(db, org, current_user, branch_id)
    counts = diagnostic_counts(db, branch_ids)
    if counts is None:
        raise HTTPException(status_code=503, detail="Diagnostic order workflow is awaiting its database migration")
    log_privacy_event(db, actor_id=current_user.id, actor_role=current_user.role, resource="organization",
                      resource_id=org.id, organization_id=org.id, action="diagnostic_overview_read")
    return {"counts": counts}


def diagnostic_counts(db: Session, branch_ids: list[int]):
    if not inspect(db.connection()).has_table(DiagnosticAssignment.__tablename__):
        return None
    return dict(db.query(LabOrder.status, func.count(LabOrder.id)).join(DiagnosticAssignment).join(
        Branch, (DiagnosticAssignment.branch_id == Branch.id) & (DiagnosticAssignment.organization_id == Branch.organization_id),
    ).filter(
        DiagnosticAssignment.branch_id.in_(branch_ids), LabOrder.is_deleted.is_(False),
    ).group_by(LabOrder.status).all())


@router.get("/my/branch-operations")
def branch_operations(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from appointment_models import Appointment, AppointmentSlot
    from appointment_utils import get_current_ist_time

    branch_ids = [member.branch_id for member in authorized_branch_memberships(db, current_user)]
    if not branch_ids:
        raise HTTPException(status_code=403, detail="No assigned branch")
    appointments = db.query(Appointment).filter(
        Appointment.branch_id.in_(branch_ids), Appointment.is_deleted.is_(False),
    )
    data = {
        "appointments_today": appointments.join(AppointmentSlot, AppointmentSlot.id == Appointment.slot_id)
        .filter(AppointmentSlot.date == get_current_ist_time().date()).count(),
        "active_doctors": db.query(BranchDoctorAffiliation.doctor_id).filter(
            BranchDoctorAffiliation.branch_id.in_(branch_ids), BranchDoctorAffiliation.status == "ACTIVE",
            BranchDoctorAffiliation.is_deleted.is_(False),
        ).distinct().count(),
        "patients": appointments.with_entities(Appointment.patient_id).distinct().count(),
        "diagnostic_counts": diagnostic_counts(db, branch_ids),
    }
    log_privacy_event(db, actor_id=current_user.id, actor_role=current_user.role, resource="user",
                      resource_id=current_user.id, action="branch_operations_read")
    return data


@router.get("/{org_id}/pharmacies", summary="Get Organization Pharmacies")
def get_organization_pharmacies(
    org_id: str,
    limit: int = Query(50),
    offset: int = Query(0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from org_models import OrganizationPharmacy
    from pharmacy_models import Pharmacy
    
    org = resolve_org(org_id, db)
    verify_member_access(org, current_user, db, organization_wide=True)
    
    query = db.query(Pharmacy).join(OrganizationPharmacy, OrganizationPharmacy.pharmacy_id == Pharmacy.id).filter(
        OrganizationPharmacy.organization_id == org.id
    )
    
    total = query.count()
    pharmacies = query.offset(offset).limit(limit).all()
    
    result = []
    for pharm in pharmacies:
        result.append({
            "id": pharm.id,
            "name": pharm.name,
            "email": pharm.email,
            "phone": pharm.phone,
            "license_number": pharm.license_number if hasattr(pharm, 'license_number') else 'N/A',
            "status": pharm.status if hasattr(pharm, 'status') else 'ACTIVE'
        })
        
    return success_response(data={"pharmacies": result, "total": total}, message="Pharmacies retrieved successfully")


def require_organization_record_consent(db, org, user, *, branch_id=None, record_id=None):
    if user.role not in ("hospital_admin", "branch_admin"):
        raise HTTPException(403, "Hospital or branch administrator access required")
    operational_branch_ids(db, org, user, branch_id)
    # Existing AccessRequest grants are issued to a doctor. They do not authorize
    # a hospital administrator, even when the doctor and administrator share an identity.
    log_privacy_event(
        db, actor_id=user.id, actor_role=user.role, organization_id=org.id,
        resource="medical_record" if record_id is not None else "organization",
        resource_id=record_id if record_id is not None else org.id,
        action="document_download" if record_id is not None else "medical_record_read", outcome="DENIED",
    )
    raise HTTPException(403, "Patient consent for this workspace is required")


@router.get("/{org_id}/medical-records", summary="List Organization Medical Records")
def get_organization_medical_records(
    org_id: str,
    branch_id: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_organization_record_consent(db, resolve_org(org_id, db), current_user, branch_id=branch_id)


@router.get("/{org_id}/medical-records/{record_id}/view", summary="View Secure Medical Record")
def view_medical_record(
    org_id: str,
    record_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_organization_record_consent(db, resolve_org(org_id, db), current_user, record_id=record_id)
