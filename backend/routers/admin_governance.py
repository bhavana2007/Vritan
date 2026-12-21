import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from secrets import token_hex
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import and_, func, literal, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from appointment_models import Appointment
from database import get_db
from lab_models import DiagnosticAssignment, DiagnosticResultVersion, LabOrder
from models import Admin, Doctor, Laboratory, MedicalRecord, Patient, Prescription, User
from org_models import AuditLog, Branch, Organization, OrganizationMembership
from pharmacy_models import Pharmacy, PharmacyDispenseReceipt, PharmacyOrder
from services.audit_service import log_privacy_event
from security import session_time_us
from services.governance import (
    ACCOUNT_EVENTS, REASONS, VERIFICATION_STATES, VERIFICATION_TARGETS,
    account_suspended, governance_hold, require_current_admin, verification_choices, verification_state,
)

router = APIRouter(prefix="/governance", tags=["Super Admin Governance"])
AccountRole = Literal["patient", "doctor", "hospital_admin", "branch_admin", "pharmacist", "lab_tech", "government_authority", "admin"]
TargetType = Literal["doctor", "hospital", "branch", "pharmacy", "lab", "government"]
EVENT_CATEGORIES = {
    "verification": ("verification_", "otp_", "application_resubmitted", "registration_submitted",
                     "registration_draft_saved_", "branch_registration_submitted"),
    "branch_documents": ("branch_document_",),
    "account": ("governance_account_", "account_", "user_register", "registration_started", "userregistered", "rolechanged"),
    "consent": ("consent_", "access_request_"),
    "medical_access": ("medical_record_", "document_", "diagnostic_", "prescription_"),
    "security": ("authorization_", "login_blocked", "auth_"),
}
KNOWN_EVENT_LABELS = frozenset({
    "OrganizationCreated", "BranchCreated", "DoctorAssigned", "RoleChanged", "UserRegistered",
    "APPROVAL_EMAIL_SENT", "REJECTION_EMAIL_SENT", "BRANCH_APPROVAL_EMAILS_SENT",
})


class AccountDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["SUSPEND", "REACTIVATE"]
    reason: str = Field(max_length=40)


class IntegrityReport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    measured_at: datetime
    orphan_references: int = Field(ge=0)
    missing_hospital_documents: int = Field(ge=0)
    invalid_medical_pdf_signatures: int = Field(ge=0)
    other_unresolved_medical_documents: int = Field(ge=0)
    branch_admin_enum_missing: list[Literal["organization_invitations", "organization_employee_assignments"]]
    backup: Literal["unknown", "checksum_verified", "restore_verified", "action_required"]
    migration_footprints: dict[
        Literal[
            "2026_11_branch_document_audit_columns.sql",
            "2026_11_pharmacy_fulfillment.sql",
            "2026_11_diagnostic_workflow.sql",
            "2026_11_diagnostic_results_and_affiliations.sql",
        ],
        Literal["present", "review_required"],
    ] = Field(default_factory=dict)
    unmatched_medical_relationships: dict[
        Literal["laboratory_id", "technician_id"], int,
    ] = Field(default_factory=dict)


def count(db, model, *conditions):
    return db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


def paginate(db, statement, page, size, serialize):
    total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    rows = db.execute(statement.offset((page - 1) * size).limit(size)).all()
    return {"items": [serialize(row) for row in rows], "total": total, "page": page, "size": size}


def workflow_counts(db, statement, allowed):
    result = defaultdict(int)
    for state, total in db.execute(statement):
        label = (state or "").upper()
        result[label if label in allowed else "OTHER"] += total
    return dict(result)


def category_for(event):
    return next((kind for kind, prefixes in EVENT_CATEGORIES.items() if event.lower().startswith(prefixes)), "administration")


def public_audit(row):
    # Historical free-text fields and network identifiers are never included.
    event = row.event_type
    category = category_for(event)
    trusted = (category != "administration" or event in KNOWN_EVENT_LABELS) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,99}", event)
    actor_id, actor_role = row.user_id, None
    reason = previous = current = None
    try:
        payload = json.loads(row.action)
    except (TypeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        if type(payload.get("actor_id")) is int and payload.get("actor_role") in (
            "admin", "patient", "doctor", "hospital_admin", "branch_admin", "lab_tech", "pharmacist", "government_authority",
        ):
            actor_id, actor_role = payload["actor_id"], payload["actor_role"]
        if isinstance(payload.get("reason"), str) and payload["reason"] in {reason for choices in REASONS.values() for reason in choices}:
            reason = payload["reason"]
        states = set(VERIFICATION_STATES) | {"ACTIVE"}
        previous = payload.get("previous") if isinstance(payload.get("previous"), str) and payload["previous"] in states else None
        current = payload.get("current") if isinstance(payload.get("current"), str) and payload["current"] in states else None
    outcome = row.status if row.status in {"FAILED", "SUCCESS", "DENIED"} else "UNKNOWN"
    return {"id": row.id, "event_type": event if trusted else "administrative_action", "category": category,
            "status": outcome, "actor_id": actor_id, "actor_role": actor_role,
            "entity_type": row.entity_type if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,49}", row.entity_type) else None,
            "entity_id": row.entity_id if row.entity_id.isascii() and row.entity_id.isdecimal() and len(row.entity_id) <= 12 else None,
            "created_at": row.created_at, "reason": reason, "previous": previous, "current": current}


@router.get("/dashboard")
def dashboard(_: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    patients = count(db, User, func.lower(User.role) == "patient")
    doctors = count(db, Doctor)
    verified = count(db, Doctor, func.upper(Doctor.verification_status).in_(VERIFICATION_STATES["APPROVED"]))
    suspended = count(db, User, func.lower(User.role) != "admin", account_suspended())
    users = count(db, User, func.lower(User.role) != "admin")
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
    verification = {}
    for kind, (model, *_) in VERIFICATION_TARGETS.items():
        totals = {"total": 0, "approved": 0, "pending_review": 0, "suspended": 0}
        query = select(model.verification_status, func.count()).group_by(model.verification_status)
        if kind in {"hospital", "branch"}:
            query = query.where(model.is_deleted.is_(False))
        for status, amount in db.execute(query):
            state = verification_state(status)
            totals["total"] += amount
            totals["approved"] += amount if state == "APPROVED" else 0
            totals["pending_review"] += amount if state in {"PENDING", "UNDER_REVIEW"} else 0
            totals["suspended"] += amount if state == "SUSPENDED" else 0
        verification[kind] = totals
    approved = sum(item["approved"] for item in verification.values())
    pending = sum(item["pending_review"] for item in verification.values())
    recent = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(8)).all()
    statistics = {
        "patient_accounts": patients, "patient_profiles": count(db, Patient), "doctors": doctors,
        "verified_doctors": verified, "unverified_doctors": doctors - verified,
        "hospitals": count(db, Organization, Organization.is_deleted.is_(False)),
        "branches": count(db, Branch, Branch.is_deleted.is_(False)), "pharmacies": count(db, Pharmacy),
        "laboratories": count(db, Laboratory), "pending_verifications": pending,
        "accounts_not_suspended": users - suspended, "suspended_accounts": suspended,
        "active_administrators": count(db, Admin, Admin.is_active.is_(True)),
        "appointments": count(db, Appointment, Appointment.is_deleted.is_(False)),
        "prescriptions": count(db, Prescription), "dispense_receipts": count(db, PharmacyDispenseReceipt),
        "diagnostic_orders": count(db, DiagnosticAssignment), "diagnostic_result_versions": count(db, DiagnosticResultVersion),
        "medical_records": count(db, MedicalRecord), "audit_events_30_days": count(db, AuditLog, AuditLog.created_at >= cutoff),
        "verified_stakeholders": approved,
        "unverified_stakeholders": sum(item["total"] for item in verification.values()) - approved,
    }
    workflow = {
        "pharmacy": workflow_counts(db, select(PharmacyOrder.status, func.count()).where(
            PharmacyOrder.is_deleted.is_(False),
        ).group_by(PharmacyOrder.status), {"PENDING", "VERIFIED", "PREPARING", "READY", "DISPENSED", "CANCELLED",
                                          "REJECTED", "EXPIRED", "PARTIALLY_DISPENSED"}),
        "diagnostics": workflow_counts(db, select(LabOrder.status, func.count()).join(
            DiagnosticAssignment, DiagnosticAssignment.order_id == LabOrder.id,
        ).group_by(LabOrder.status), {"ORDERED", "ACCEPTED", "REJECTED", "SAMPLE COLLECTED", "SAMPLE_COLLECTED",
                                     "PROCESSING", "IN PROGRESS", "IN_PROGRESS", "COMPLETED", "CANCELLED", "FINALIZED"}),
    }
    return {"statistics": statistics, "verification": verification, "workflows": workflow,
            "recent": [public_audit(row) for row in recent]}


@router.get("/verification")
def verification(kind: TargetType = "doctor", state: str = Query("PENDING", max_length=40),
                 search: str = Query("", max_length=100), page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=100),
                 organization_id: int | None = Query(None, ge=1),
                 _: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from routers.account import latest_application_evidence

    model, key, label, public_id = VERIFICATION_TARGETS[kind]
    evidence = model.verification_document_url.is_not(None) if kind in {"doctor", "lab"} else literal(False)
    statement = select(key, label, public_id, model.verification_status, evidence)
    if kind in {"hospital", "branch"}:
        statement = statement.where(model.is_deleted.is_(False))
    if organization_id is not None:
        if kind != "branch":
            raise HTTPException(status_code=422, detail="Organization filtering requires a branch listing")
        statement = statement.where(Branch.organization_id == organization_id)
    if kind == "branch":
        statement = statement.add_columns(Organization.id, Organization.name).join(
            Organization, and_(Organization.id == Branch.organization_id, Organization.is_deleted.is_(False)),
        )
    if state != "ALL":
        if state not in VERIFICATION_STATES:
            raise HTTPException(status_code=422, detail="Unknown verification state")
        statement = statement.where(func.upper(model.verification_status).in_(VERIFICATION_STATES[state]))
    term = search.strip()
    if term:
        statement = statement.where(or_(label.icontains(term, autoescape=True), public_id.icontains(term, autoescape=True)))
    return paginate(db, statement.order_by(key.desc()), page, size, lambda row: {
        "id": row[0], "name": row[1], "public_id": row[2], "status": verification_state(row[3]),
        "actions": verification_choices(row[3]), "kind": kind,
        "has_verification_document": row[4],
        "has_application_evidence": bool(latest_application_evidence(db, kind, row[0])),
        "organization": {"id": row[5], "name": row[6]} if kind == "branch" else None,
    })


@router.get("/registrations")
def registrations(role: Literal["patient", "doctor", "hospital_admin", "branch_admin", "pharmacist", "lab_tech",
                                 "government_authority"] | None = None,
                  email_status: Literal["verified", "pending", "not_recorded", "not_required"] | None = None,
                  approval: str | None = Query(None, max_length=40), state: str | None = Query(None, max_length=40),
                  search: str = Query("", max_length=255), start: date | None = None, end: date | None = None,
                  order: Literal["newest", "oldest"] = "newest", page: int = Query(1, ge=1),
                  size: int = Query(25, ge=1, le=100),
                  _: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from services.registrations import registration_list

    return registration_list(db, role=role, email_status=email_status, approval=approval, state=state, search=search,
                             start=start, end=end, order=order, page=page, size=size)


@router.get("/registrations/{kind}/{target_id}")
def read_registration(kind: str, target_id: int, role: str | None = Query(None, max_length=30),
                      _: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from services.registrations import registration_details

    return registration_details(db, kind, target_id, role, public_audit)


@router.get("/registrations/{kind}/{target_id}/notices")
def read_registration_notices(kind: str, target_id: int, _: Admin = Depends(require_current_admin),
                              db: Session = Depends(get_db)):
    from services.stakeholder_notices import application_notices

    return {"notices": application_notices(db, kind, target_id)}


@router.get("/registrations/{kind}/{target_id}/notices/{reference}/preview")
def preview_registration_notice(kind: str, target_id: int, reference: str,
                                _: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from services.stakeholder_notices import preview_notification

    return preview_notification(db, kind, target_id, reference)


@router.post("/registrations/{kind}/{target_id}/notices/{reference}/resend-notice", status_code=202)
def resend_registration_notice(kind: str, target_id: int, reference: str,
                               admin: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from services.stakeholder_notices import resend_notification

    identifier = resend_notification(db, kind, target_id, reference)
    log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="stakeholder_notice",
                      resource_id=identifier, action="registration_notice_resend_requested", commit=False)
    db.commit()
    return {"notice_id": identifier, "email_status": "queued"}


@router.post("/registrations/{kind}/{target_id}/resend")
def resend_registration_code(kind: str, target_id: int, admin: Admin = Depends(require_current_admin),
                             db: Session = Depends(get_db)):
    from services.otp_service import delivery_error, lock_user, resend_locked_registration
    from services.registrations import ROLES, registration_row

    row = registration_row(db, kind, target_id)
    if kind not in VERIFICATION_TARGETS or row["state"] != "PENDING_EMAIL_VERIFICATION":
        raise HTTPException(409, "This registration is not awaiting a verification email.")
    if kind == "branch":
        from routers.organization import BRANCH_CODE_STATES, _send_branch_creation_code

        branch = db.get(Branch, target_id)
        owner = db.scalar(select(User).join(OrganizationMembership).where(
            OrganizationMembership.organization_id == branch.organization_id, User.role == "hospital_admin",
            func.lower(OrganizationMembership.role) == "admin", OrganizationMembership.status == "ACTIVE",
            OrganizationMembership.is_deleted.is_(False), OrganizationMembership.branch_id.is_(None),
            User.verification_status.in_(("APPROVED", "VERIFIED")),
        ).order_by(User.id).limit(1))
        if owner is None or branch.status not in BRANCH_CODE_STATES:
            raise HTTPException(409, "This branch is not in an active email verification step.")
        log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="registration_branch",
                          resource_id=target_id, action="verification_resend_requested")
        delivery = _send_branch_creation_code(db, branch, owner)
        if not delivery:
            raise delivery_error(delivery)
        return {"email_sent": True}
    if row["user_id"] is None:
        raise HTTPException(409, "A linked applicant is required.")
    log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="stakeholder_verification",
                      resource_id=target_id, action=f"verification_{kind}_resend_requested",
                      subject_user_id=row["user_id"])
    user = lock_user(db, user_id=row["user_id"])
    if user is None or user.role != ROLES[kind] or user.email != row["email"]:
        raise HTTPException(409, "This registration changed. Reload it before requesting another code.")
    return resend_locked_registration(db, user)


def account_affiliations():
    member = OrganizationMembership
    return (
        select(member.user_id, Organization.id, Organization.name, Branch.id, Branch.name, member.role, member.status)
        .join(Organization, and_(Organization.id == member.organization_id, Organization.is_deleted.is_(False)))
        .outerjoin(Branch, and_(Branch.id == member.branch_id, Branch.organization_id == Organization.id,
                                Branch.is_deleted.is_(False)))
        .where(member.is_deleted.is_(False),
               or_(member.branch_id.is_(None), Branch.id.is_not(None)))
    )


@router.get("/accounts")
def accounts(role: AccountRole | None = None, status: Literal["active", "suspended"] | None = None,
             verification: str | None = Query(None, max_length=40), search: str = Query("", max_length=100),
             organization_id: int | None = Query(None, ge=1), branch_id: int | None = Query(None, ge=1),
             page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=100),
             actor: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    term = search.strip()
    if role == "admin":
        statement = select(Admin.id, Admin.is_active)
        if term:
            statement = statement.where(Admin.id == int(term) if term.isascii() and term.isdecimal() and len(term) <= 10 else text("1 = 0"))
        if status:
            statement = statement.where(Admin.is_active.is_(status == "active"))
        if verification or organization_id is not None or branch_id is not None:
            statement = statement.where(text("1 = 0"))
        return paginate(db, statement.order_by(Admin.id.desc()), page, size, lambda row: {
            "id": row.id, "role": "admin", "public_id": None, "verification": None,
            "status": "active" if row.is_active else "suspended", "current": row.id == actor.id,
            "governance_suspended": not row.is_active,
        })
    suspended = account_suspended()
    statement = select(User.id, User.role, User.vritan_id, User.verification_status, suspended.label("suspended"),
                       governance_hold().label("governance_suspended")).where(func.lower(User.role) != "admin")
    if role:
        statement = statement.where(func.lower(User.role) == role)
    if organization_id is not None or branch_id is not None:
        affiliations = account_affiliations().where(OrganizationMembership.user_id == User.id)
        if organization_id is not None:
            affiliations = affiliations.where(Organization.id == organization_id)
        if branch_id is not None:
            affiliations = affiliations.where(Branch.id == branch_id)
        statement = statement.where(affiliations.exists())
    if status:
        statement = statement.where(suspended if status == "suspended" else ~suspended)
    if verification:
        if verification not in VERIFICATION_STATES:
            raise HTTPException(status_code=422, detail="Unknown verification state")
        statement = statement.where(func.upper(User.verification_status).in_(VERIFICATION_STATES[verification]))
    if term:
        search_by = [User.vritan_id.icontains(term, autoescape=True)]
        if term.isascii() and term.isdecimal() and len(term) <= 10:
            search_by.append(User.id == int(term))
        statement = statement.where(or_(*search_by))
    result = paginate(db, statement.order_by(User.id.desc()), page, size, lambda row: {
        "id": row.id, "role": row.role, "public_id": row.vritan_id,
        "status": "suspended" if row.suspended else "active", "verification": verification_state(row.verification_status),
        "governance_suspended": bool(row.governance_suspended),
    })
    if result["items"]:
        affiliations = defaultdict(list)
        for user_id, org_id, org, branch_id, branch, role, affiliation_status in db.execute(
            account_affiliations().where(OrganizationMembership.user_id.in_(
                [item["id"] for item in result["items"]],
            )).order_by(Organization.name, Branch.name),
        ):
            affiliations[user_id].append({"organization_id": org_id, "organization": org, "branch_id": branch_id,
                                          "branch": branch, "role": role, "status": affiliation_status})
        for item in result["items"]:
            item["affiliations"] = affiliations[item["id"]]
    return result


@router.post("/accounts/{account_type}/{account_id}/status")
def account_status(account_type: Literal["user", "admin"], account_id: int, decision: AccountDecision,
                   actor: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from services.otp_service import lock_user
    from services.stakeholder_notices import enqueue_for_user

    if decision.reason not in REASONS[decision.action]:
        raise HTTPException(status_code=422, detail="Select a reason for the account action")
    suspend = decision.action == "SUSPEND"
    event = ACCOUNT_EVENTS[0 if suspend else 1]
    target_active = not suspend
    actor_id = actor.id
    if account_type == "admin":
        administrators = db.scalars(select(Admin).order_by(Admin.id).with_for_update().execution_options(populate_existing=True)).all()
        active = {admin.id for admin in administrators if admin.is_active}
        if actor_id not in active:
            raise HTTPException(status_code=403, detail="Administrator account is inactive")
        target = next((admin for admin in administrators if admin.id == account_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Administrator not found")
        if suspend and target.id in active and len(active) == 1:
            raise HTTPException(status_code=409, detail="Keep at least one active Super Admin")
        if suspend and target.id == actor_id:
            raise HTTPException(status_code=409, detail="A different administrator must approve suspension")
        if target.is_active == target_active:
            raise HTTPException(status_code=409, detail="Account status has already been set")
        target.is_active = target_active
    else:
        if not db.scalar(select(Admin.is_active).where(Admin.id == actor_id).with_for_update()):
            raise HTTPException(status_code=403, detail="Administrator account is inactive")
        target = lock_user(db, user_id=account_id)
        if target is None or (target.role or "").lower() == "admin":
            raise HTTPException(status_code=404, detail="Stakeholder account not found")
        existing = db.scalar(select(AuditLog.event_type).where(AuditLog.user_id == account_id,
            AuditLog.entity_type == "stakeholder_account", AuditLog.event_type.in_(ACCOUNT_EVENTS),
            AuditLog.status == "SUCCESS").order_by(AuditLog.id.desc()).limit(1).with_for_update())
        if (existing == ACCOUNT_EVENTS[0]) == suspend:
            raise HTTPException(status_code=409, detail="Account status has already been set")
    audit_event = log_privacy_event(db, actor_id=actor_id, actor_role="admin",
        resource="administrator_account" if account_type == "admin" else "stakeholder_account", resource_id=account_id,
        action=event, subject_user_id=account_id if account_type == "user" else None,
        reason=decision.reason, previous="ACTIVE" if suspend else "SUSPENDED", current="SUSPENDED" if suspend else "ACTIVE",
        session_cutoff_us=session_time_us(), commit=False)
    if account_type == "user":
        db.flush()
        enqueue_for_user(db, target, "suspended" if suspend else "reinstated", account_scope=True,
                         audit_id=audit_event.id, reason=decision.reason, decision_at=audit_event.created_at)
    db.commit()
    return {"status": "suspended" if suspend else "active"}


@router.post("/identities/{identity_id}/status")
def identity_status(identity_id: int, decision: AccountDecision, actor: Admin = Depends(require_current_admin),
                    db: Session = Depends(get_db)):
    from sqlalchemy import update
    from identity_models import Identity, IdentityRole, IdentitySession
    from services.stakeholder_notices import enqueue_for_user

    if decision.reason not in REASONS[decision.action]:
        raise HTTPException(422, "Select a reason for the identity action")
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(Identity).where(Identity.id == identity_id).values(suspended=Identity.suspended))
    identity = db.scalar(select(Identity).where(Identity.id == identity_id).with_for_update())
    if not identity:
        raise HTTPException(404, "Sign-in identity not found")
    suspended = decision.action == "SUSPEND"
    if identity.suspended == suspended:
        raise HTTPException(409, "This identity already has the requested status")
    identity.suspended = suspended
    db.execute(update(IdentitySession).where(IdentitySession.identity_id == identity_id).values(revoked=True))
    status = "SUSPENDED" if suspended else "ACTIVE"
    audit_event = log_privacy_event(db, actor_id=actor.id, actor_role="admin", resource="stakeholder_identity",
                                  resource_id=identity_id, action="identity_suspended" if suspended else "identity_reactivated",
                                  reason=decision.reason, current=status, commit=False)
    db.flush()
    users = db.scalars(select(User).join(IdentityRole, IdentityRole.user_id == User.id)
                       .where(IdentityRole.identity_id == identity_id)).all()
    for user in users:
        enqueue_for_user(db, user, "suspended" if suspended else "reinstated", account_scope=True,
                         audit_id=audit_event.id, reason=decision.reason, decision_at=audit_event.created_at)
    db.commit()
    return {"status": status}


@router.get("/audit")
def audit(category: str | None = Query(None, max_length=30), outcome: Literal["SUCCESS", "FAILED", "DENIED"] | None = None,
          entity_id: int | None = Query(None, ge=1), resource: str | None = Query(None, max_length=50),
          start: datetime | None = None, end: datetime | None = None,
          page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=100),
          _: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    statement = select(AuditLog)
    if category:
        if category == "administration":
            prefixes = [prefix for aliases in EVENT_CATEGORIES.values() for prefix in aliases]
            statement = statement.where(~or_(*(func.lower(AuditLog.event_type).startswith(prefix, autoescape=True) for prefix in prefixes)))
        elif category in EVENT_CATEGORIES:
            statement = statement.where(or_(*(
                func.lower(AuditLog.event_type).startswith(prefix, autoescape=True) for prefix in EVENT_CATEGORIES[category]
            )))
        else:
            raise HTTPException(status_code=422, detail="Unknown audit category")
    if outcome:
        statement = statement.where(AuditLog.status == outcome)
    if entity_id is not None:
        statement = statement.where(AuditLog.entity_id == str(entity_id))
    if resource:
        statement = statement.where(AuditLog.entity_type == resource)
    if start:
        statement = statement.where(AuditLog.created_at >= (start.astimezone(timezone.utc).replace(tzinfo=None) if start.tzinfo else start))
    if end:
        statement = statement.where(AuditLog.created_at <= (end.astimezone(timezone.utc).replace(tzinfo=None) if end.tzinfo else end))
    return paginate(db, statement.order_by(AuditLog.id.desc()), page, size, lambda row: public_audit(row[0]))


@router.get("/health")
def health(_: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    db.execute(text("SELECT 1")).scalar_one()
    return {"api": "healthy", "database": "healthy"}


@router.get("/integrity")
def integrity(_: Admin = Depends(require_current_admin)):
    configured = os.getenv("VRITAN_GOVERNANCE_REPORT_FILE")
    if not configured:
        return {"status": "unavailable", "report": None}
    try:
        with Path(configured).open("rb") as handle:
            report = IntegrityReport.model_validate_json(handle.read(16384))
    except (OSError, ValidationError):
        return {"status": "unavailable", "report": None}
    return {"status": "available", "report": report}


class DocumentPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow_attested_uploads: bool
    require_hash_only: bool = False


class ApprovedDocumentHashCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sha256: str = Field(..., min_length=64, max_length=64, pattern=r"^[a-fA-F0-9]{64}$")
    label: str = Field(default="Owner approved test document", max_length=255)


class AllowedRecipientCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(..., min_length=5, max_length=255)
    label: str = Field(default="Authorized test recipient", max_length=255)


class AllowedRecipientDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(..., min_length=5, max_length=255)


class EmailPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["strict", "domains", "pilot", "production"]
    daily_limit: int = Field(ge=1, le=10000)
    pilot_hours: int | None = Field(default=None, ge=1, le=168)


class AllowedEmailDomain(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(min_length=3, max_length=253)


def _compute_integration_snapshot(db: Session) -> dict:
    from services.provider_budget import (
        _ai_ocr_explicitly_disabled,
        get_document_policy,
        get_integration_events,
        get_provider_usage_summary,
        isolated_provider_test,
    )
    from services.email_service import get_smtp_status, list_allowed_recipients
    from services.gemini_service import _gemini_api_key, _gemini_model
    from services.ocr_service import _ocr_api_key
    from services.private_files import check_storage
    from firebase_config import initialize_firebase, patient_auth_mode
    from settings import app_environment, full_staging_enabled, hosted, storage_provider, upload_workspace

    usage = get_provider_usage_summary()
    events = get_integration_events()
    doc_policy = get_document_policy()

    # 1. Database connectivity
    db_ok = True
    db_err = None
    db_dialect = "unknown"
    try:
        db.execute(text("SELECT 1")).scalar_one()
        db_dialect = db.get_bind().dialect.name
    except Exception as exc:
        db_ok = False
        db_err = type(exc).__name__

    # 2. Firebase availability
    try:
        fb_mode = patient_auth_mode()
    except RuntimeError:
        fb_mode = "unconfigured"
    fb_project = os.getenv("FIREBASE_PROJECT_ID") or ""
    fb_configured = bool(fb_project) and fb_mode == "firebase"
    fb_available = False
    fb_err = None
    if fb_mode == "firebase":
        try:
            fb_app = initialize_firebase()
            fb_available = fb_app is not None
            fb_project = getattr(fb_app, "project_id", None) or fb_project
            if not fb_available:
                fb_err = "Firebase Admin SDK not initialized"
        except Exception as exc:
            fb_err = type(exc).__name__
    else:
        fb_err = f"Running in {fb_mode} mode"

    # 3. SMTP / Email availability
    smtp_info = get_smtp_status()
    email_budget = usage["email"]
    if smtp_info.get("compromised_blocked"):
        smtp_state = "unavailable"
    elif not smtp_info.get("configured"):
        smtp_state = "unavailable"
    elif email_budget.get("quota_exhausted"):
        smtp_state = "quota_exhausted"
    elif smtp_info.get("available"):
        smtp_state = "available"
    else:
        smtp_state = "unavailable"

    # 4. OCR.Space availability
    ocr_key_set = bool(_ocr_api_key())
    ocr_disabled_flag = _ai_ocr_explicitly_disabled() or (isolated_provider_test() and not full_staging_enabled())
    ocr_budget = usage["ocr"]
    if not ocr_key_set or ocr_disabled_flag:
        ocr_state = "unavailable" if ocr_key_set else "unavailable"
    elif ocr_budget.get("quota_exhausted"):
        ocr_state = "quota_exhausted"
    else:
        ocr_state = "available"

    # 5. Gemini AI availability
    gemini_key_set = bool(_gemini_api_key())
    gemini_disabled_flag = _ai_ocr_explicitly_disabled() or (isolated_provider_test() and not full_staging_enabled())
    gemini_budget = usage["gemini"]
    if not gemini_key_set or gemini_disabled_flag:
        gemini_state = "unavailable"
    elif gemini_budget.get("quota_exhausted"):
        gemini_state = "quota_exhausted"
    else:
        gemini_state = "available"

    # 6. Voice assistant availability (WebSocket + Gemini conversational core)
    if gemini_state == "available":
        voice_state = "available"
    elif gemini_state == "quota_exhausted":
        voice_state = "quota_exhausted"
    else:
        voice_state = "unavailable"

    # 7. Private file storage availability
    storage_ok = True
    storage_err = None
    storage_mode = storage_provider() if hosted() else "local_private"
    try:
        if hosted():
            check_storage()
        else:
            root = upload_workspace()
            root.mkdir(parents=True, exist_ok=True)
            if not os.access(root, os.W_OK):
                storage_ok = False
                storage_err = "Upload workspace is not writable"
    except Exception as exc:
        storage_ok = False
        storage_err = type(exc).__name__

    def _service_card(
        key: str,
        label: str,
        configured: bool,
        state: str,
        details: dict,
        budget: dict | None = None,
        fallback_error: str | None = None,
    ) -> dict:
        ev = events.get(key, {})
        return {
            "service": key,
            "label": label,
            "configured": configured,
            "status": state,  # available | unavailable | quota_exhausted | configured
            "details": details,
            "budget": budget,
            "last_operation": ev.get("last_operation") or None,
            "last_status": ev.get("last_status") or None,
            "last_success_at": ev.get("last_success_at"),
            "last_error_at": ev.get("last_error_at"),
            "last_error": ev.get("last_error") or fallback_error,
        }

    services = [
        _service_card(
            "database",
            "Database Connectivity",
            True,
            "available" if db_ok else "unavailable",
            {"dialect": db_dialect, "isolated_sqlite": bool(os.getenv("VRITAN_MANUAL_SQLITE"))},
            fallback_error=db_err,
        ),
        _service_card(
            "firebase",
            "Firebase Authentication",
            fb_configured,
            "available" if fb_available else ("configured" if fb_configured else "unavailable"),
            {"auth_mode": fb_mode, "project_id": fb_project or None},
            fallback_error=fb_err,
        ),
        _service_card(
            "smtp",
            "Email Delivery (SMTP / Sandbox)",
            bool(smtp_info.get("configured")),
            smtp_state,
            {
                "transport": smtp_info.get("transport"),
                "host": smtp_info.get("host"),
                "port": smtp_info.get("port"),
                "compromised_blocked": bool(smtp_info.get("compromised_blocked")),
                "authorized_recipient_count": len(list_allowed_recipients()),
            },
            budget=email_budget,
            fallback_error=smtp_info.get("reason"),
        ),
        _service_card(
            "ocr",
            "OCR.Space Document Extraction",
            ocr_key_set,
            ocr_state,
            {"engine": "OCR.Space Engine 2 + Native PDF/PyMuPDF", "enabled": not ocr_disabled_flag},
            budget=ocr_budget,
            fallback_error=("OCR.Space API key missing" if not ocr_key_set else ("Disabled by configuration flag" if ocr_disabled_flag else None)),
        ),
        _service_card(
            "gemini",
            "Gemini AI Structuring & Summaries",
            gemini_key_set,
            gemini_state,
            {"model": _gemini_model(), "enabled": not gemini_disabled_flag},
            budget=gemini_budget,
            fallback_error=("Gemini API key missing" if not gemini_key_set else ("Disabled by configuration flag" if gemini_disabled_flag else None)),
        ),
        _service_card(
            "voice",
            "Voice Assistant & Booking",
            gemini_key_set,
            voice_state,
            {"model": _gemini_model(), "websocket_route": "/voice/ws", "speech_mode": "browser_web_speech + gemini"},
            budget=gemini_budget,
            fallback_error=(None if voice_state == "available" else "Requires available Gemini AI backend"),
        ),
        _service_card(
            "private_storage",
            "Private File Storage",
            True,
            "available" if storage_ok else "unavailable",
            {"mode": storage_mode},
            fallback_error=storage_err,
        ),
    ]

    return {
        "mode": {
            "app_environment": app_environment(),
            "full_staging_enabled": full_staging_enabled(),
            "hosted": hosted(),
            "isolated_sqlite": bool(os.getenv("VRITAN_MANUAL_SQLITE")),
        },
        "document_policy": doc_policy,
        "services": services,
    }


@router.get("/integrations")
def get_integrations_health(
    _: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    """Administrator-only live integration health, budget, and last-operation diagnostics."""
    return _compute_integration_snapshot(db)


@router.post("/integrations/test/{service}")
def test_single_integration(
    service: Literal["database", "firebase", "smtp", "ocr", "gemini", "voice", "private_storage"],
    _: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    """Run a non-destructive live health probe against a configured integration (never sends unsolicited emails)."""
    from services.provider_budget import record_integration_event
    from services.email_service import test_smtp_connection
    from services.gemini_service import _gemini_api_key, _gemini_api_url
    from services.ocr_service import _ocr_api_key
    from services.private_files import check_storage
    from firebase_config import initialize_firebase
    from settings import hosted, upload_workspace
    import requests as _requests

    probe_result: dict = {"service": service, "ok": False, "message": ""}

    if service == "database":
        try:
            db.execute(text("SELECT 1")).scalar_one()
            record_integration_event("database", "success", operation="health_probe")
            probe_result = {"service": service, "ok": True, "message": f"Database reachable ({db.get_bind().dialect.name})"}
        except Exception as exc:
            record_integration_event("database", "error", operation="health_probe", error=type(exc).__name__)
            probe_result = {"service": service, "ok": False, "message": f"Database check failed: {type(exc).__name__}"}

    elif service == "firebase":
        try:
            fb = initialize_firebase()
            ok = fb is not None
            record_integration_event("firebase", "success" if ok else "unavailable", operation="sdk_init_probe",
                                     error="" if ok else "Firebase Admin SDK not initialized")
            probe_result = {
                "service": service,
                "ok": ok,
                "message": f"Firebase initialized (project: {getattr(fb, 'project_id', 'unknown')})" if ok else "Firebase unavailable or offline mode",
            }
        except Exception as exc:
            record_integration_event("firebase", "error", operation="sdk_init_probe", error=type(exc).__name__)
            probe_result = {"service": service, "ok": False, "message": f"Firebase probe failed: {type(exc).__name__}"}

    elif service == "smtp":
        res = test_smtp_connection()
        probe_result = {
            "service": service,
            "ok": bool(res.get("ok")),
            "message": res.get("message") or res.get("reason") or "SMTP probe failed",
        }

    elif service in {"gemini", "voice"}:
        key = _gemini_api_key()
        if not key:
            record_integration_event(service, "unavailable", operation="health_probe", error="GEMINI_API_KEY missing")
            probe_result = {"service": service, "ok": False, "message": "GEMINI_API_KEY not configured"}
        else:
            try:
                resp = _requests.post(
                    _gemini_api_url(),
                    headers={"x-goog-api-key": key},
                    json={"contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}],
                          "generationConfig": {"maxOutputTokens": 4, "temperature": 0}},
                    timeout=(5, 15),
                )
                if resp.status_code == 200:
                    record_integration_event("gemini", "success", operation="live_health_probe")
                    if service == "voice":
                        record_integration_event("voice", "success", operation="voice_gemini_probe")
                    probe_result = {"service": service, "ok": True, "message": "Gemini endpoint responded HTTP 200"}
                elif resp.status_code == 429:
                    record_integration_event(service, "quota_exceeded", operation="live_health_probe", error="HTTP 429")
                    probe_result = {"service": service, "ok": False, "message": "Gemini rate limit / quota exceeded (HTTP 429)"}
                else:
                    record_integration_event(service, "error", operation="live_health_probe", error=f"HTTP {resp.status_code}")
                    probe_result = {"service": service, "ok": False, "message": f"Gemini returned HTTP {resp.status_code}"}
            except Exception as exc:
                record_integration_event(service, "error", operation="live_health_probe", error=type(exc).__name__)
                probe_result = {"service": service, "ok": False, "message": f"Gemini probe error: {type(exc).__name__}"}

    elif service == "ocr":
        key = _ocr_api_key()
        if not key:
            record_integration_event("ocr", "unavailable", operation="health_probe", error="OCR_SPACE_API_KEY missing")
            probe_result = {"service": service, "ok": False, "message": "OCR_SPACE_API_KEY not configured"}
        else:
            # Minimal lossless PNG synthetic probe so we never upload clinical documents during a health check
            from io import BytesIO
            from PIL import Image, ImageDraw
            probe_buf = BytesIO()
            probe_img = Image.new("RGB", (120, 40), "white")
            ImageDraw.Draw(probe_img).text((12, 10), "OK", fill="black")
            probe_img.save(probe_buf, format="PNG")
            probe_png = probe_buf.getvalue()
            try:
                resp = _requests.post(
                    "https://api.ocr.space/parse/image",
                    files={"file": ("health.png", probe_png, "image/png")},
                    data={"apikey": key, "language": "eng", "OCREngine": "2"},
                    timeout=(5, 15),
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("OCRExitCode") in (1, 2) or "ParsedResults" in payload:
                        record_integration_event("ocr", "success", operation="live_health_probe")
                        probe_result = {"service": service, "ok": True, "message": "OCR.Space endpoint reachable and authenticated"}
                    else:
                        err = str(payload.get("ErrorMessage") or f"ExitCode {payload.get('OCRExitCode')}")[:200]
                        record_integration_event("ocr", "error", operation="live_health_probe", error=err)
                        probe_result = {"service": service, "ok": False, "message": f"OCR.Space error: {err}"}
                else:
                    record_integration_event("ocr", "error", operation="live_health_probe", error=f"HTTP {resp.status_code}")
                    probe_result = {"service": service, "ok": False, "message": f"OCR.Space HTTP {resp.status_code}"}
            except Exception as exc:
                record_integration_event("ocr", "error", operation="live_health_probe", error=type(exc).__name__)
                probe_result = {"service": service, "ok": False, "message": f"OCR.Space probe error: {type(exc).__name__}"}

    elif service == "private_storage":
        try:
            if hosted():
                check_storage()
            else:
                root = upload_workspace()
                root.mkdir(parents=True, exist_ok=True)
            record_integration_event("private_storage", "success", operation="storage_probe")
            probe_result = {"service": service, "ok": True, "message": "Private storage accessible and writable"}
        except Exception as exc:
            record_integration_event("private_storage", "error", operation="storage_probe", error=type(exc).__name__)
            probe_result = {"service": service, "ok": False, "message": f"Storage probe failed: {type(exc).__name__}"}

    return {**probe_result, "snapshot": _compute_integration_snapshot(db)}


@router.get("/staging/document-policy")
def read_staging_document_policy(_: Admin = Depends(require_current_admin)):
    from services.provider_budget import get_document_policy
    return get_document_policy()


@router.post("/staging/document-policy")
def update_staging_document_policy(
    payload: DocumentPolicyUpdate,
    admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    from services.provider_budget import set_document_policy
    updated = set_document_policy(
        allow_attested_uploads=payload.allow_attested_uploads,
        require_hash_only=payload.require_hash_only,
        updated_by=f"admin:{admin.id}",
    )
    log_privacy_event(
        db,
        actor_id=admin.id,
        actor_role="admin",
        resource="staging_document_policy",
        resource_id=1,
        action="staging_document_policy_updated",
        reason="governance_update",
        commit=True,
    )
    return updated


@router.get("/staging/approved-documents")
def read_approved_documents(_: Admin = Depends(require_current_admin)):
    from services.provider_budget import list_approved_documents
    return {"documents": list_approved_documents()}


@router.post("/staging/approved-documents")
def add_approved_document_hash(
    payload: ApprovedDocumentHashCreate,
    admin: Admin = Depends(require_current_admin),
):
    from services.provider_budget import approve_document_hash, list_approved_documents
    ok = approve_document_hash(
        payload.sha256,
        label=payload.label,
        approved_by=f"admin:{admin.id}",
        source="admin",
    )
    if not ok:
        raise HTTPException(status_code=500, detail="Could not record approved document hash")
    return {"ok": True, "documents": list_approved_documents()}


@router.post("/staging/approved-documents/compute-hash")
def approve_uploaded_test_document_hash(
    file: UploadFile = File(...),
    label: str = Query(default="", max_length=255),
    admin: Admin = Depends(require_current_admin),
):
    """Compute SHA-256 of an owner-provided synthetic/de-identified document in memory and approve it without keeping file bytes."""
    import hashlib
    from services.provider_budget import approve_document_hash, list_approved_documents

    hasher = hashlib.sha256()
    total = 0
    while chunk := file.file.read(256 * 1024):
        total += len(chunk)
        if total > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="File size exceeded 10 MB limit")
        hasher.update(chunk)
    if total == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    digest = hasher.hexdigest().lower()
    ok = approve_document_hash(
        digest,
        label=(label or file.filename or "Approved test document")[:255],
        approved_by=f"admin:{admin.id}",
        source="admin_file_hash",
    )
    if not ok:
        raise HTTPException(status_code=500, detail="Could not record approved document digest")
    return {"ok": True, "sha256": digest, "documents": list_approved_documents()}


@router.delete("/staging/approved-documents/{sha256}")
def remove_approved_document_hash(
    sha256: str,
    _: Admin = Depends(require_current_admin),
):
    from services.provider_budget import revoke_document_hash, list_approved_documents
    removed = revoke_document_hash(sha256)
    return {"removed": removed, "documents": list_approved_documents()}


@router.get("/staging/allowed-recipients")
def read_allowed_recipients(_: Admin = Depends(require_current_admin)):
    from services.email_service import list_allowed_recipients

    return {"enabled": True, "recipients": list_allowed_recipients(include_quota=True)}


@router.post("/staging/allowed-recipients")
def create_allowed_recipient(
    payload: AllowedRecipientCreate,
    admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    from services.email_service import add_allowed_recipient, list_allowed_recipients

    try:
        saved = add_allowed_recipient(payload.email, label=payload.label, added_by=f"admin:{admin.id}")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except SQLAlchemyError:
        saved = False
    if not saved:
        raise HTTPException(503, "Could not save the recipient authorization.")
    log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="staging_email",
                      resource_id=admin.id, action="recipient_authorized")
    return {"ok": True, "recipients": list_allowed_recipients(include_quota=True)}


@router.delete("/staging/allowed-recipients")
def delete_allowed_recipient(
    payload: AllowedRecipientDelete,
    admin: Admin = Depends(require_current_admin),
    db: Session = Depends(get_db),
):
    from services.email_service import list_allowed_recipients, remove_allowed_recipient

    try:
        removed = remove_allowed_recipient(payload.email)
    except (SQLAlchemyError, RuntimeError):
        raise HTTPException(503, "Could not revoke the recipient authorization.") from None
    if removed:
        log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="staging_email",
                          resource_id=admin.id, action="recipient_authorization_removed")
    return {"removed": removed, "recipients": list_allowed_recipients(include_quota=True)}


def _email_policy_payload(policy: dict | None = None, domains: list[str] | None = None) -> dict:
    from services.email_service import get_domain_statuses, get_email_policy, list_allowed_domains
    from services.provider_budget import get_provider_usage_summary

    resolved_policy = policy or get_email_policy()
    resolved_domains = domains if domains is not None else list_allowed_domains()
    return {
        "policy": resolved_policy,
        "domains": resolved_domains,
        "domain_statuses": get_domain_statuses(resolved_domains, policy=resolved_policy),
        "quota": get_provider_usage_summary()["email"],
    }


@router.get("/email-policy")
def read_email_policy(_: Admin = Depends(require_current_admin)):
    try:
        return _email_policy_payload()
    except (SQLAlchemyError, RuntimeError, ValueError):
        raise HTTPException(503, "Email policy storage is unavailable.") from None


@router.put("/email-policy")
def update_email_policy(payload: EmailPolicyUpdate, admin: Admin = Depends(require_current_admin),
                        db: Session = Depends(get_db)):
    from services.email_service import set_email_policy

    try:
        policy = set_email_policy(**payload.model_dump(), updated_by=f"admin:{admin.id}")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (SQLAlchemyError, RuntimeError):
        raise HTTPException(503, "Could not save the email policy.") from None
    log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="email_policy",
                      resource_id=admin.id, action=f"email_policy_{payload.mode}")
    return _email_policy_payload(policy=policy)


@router.post("/email-policy/domains")
@router.delete("/email-policy/domains")
def change_email_domain(payload: AllowedEmailDomain, request: Request,
                        admin: Admin = Depends(require_current_admin), db: Session = Depends(get_db)):
    from services.email_service import add_allowed_domain, list_allowed_domains, remove_allowed_domain

    add = request.method == "POST"
    try:
        if add:
            add_allowed_domain(payload.domain, added_by=f"admin:{admin.id}")
            changed = True
        else:
            changed = remove_allowed_domain(payload.domain)
        domains = list_allowed_domains()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (SQLAlchemyError, RuntimeError):
        raise HTTPException(503, "Could not update the authorized domains.") from None
    if changed:
        log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="email_policy",
                          resource_id=admin.id, action="email_domain_authorized" if add else "email_domain_revoked")
    return _email_policy_payload(domains=domains)


@router.post("/email-policy/validate")
def validate_email_policy_recipient(
    payload: AllowedRecipientDelete,
    _: Admin = Depends(require_current_admin),
):
    from services.email_service import validate_email_delivery_policy

    try:
        return validate_email_delivery_policy(payload.email)
    except (SQLAlchemyError, RuntimeError):
        raise HTTPException(503, "Email policy validation is unavailable.") from None


@router.post("/email-policy/test-delivery")
def probe_email_delivery(payload: AllowedRecipientDelete, admin: Admin = Depends(require_current_admin),
                         db: Session = Depends(get_db)):
    from services.email_service import _send_email, get_recipient_email_quota
    from services.otp_service import delivery_error
    from services.provider_budget import get_provider_usage_summary

    subject = f"VRITAN SMTP delivery check {token_hex(5)}"
    result = _send_email(payload.email, subject, "<p>VRITAN System Health email delivery check.</p>",
                         require_delivery=True, test_probe=True)
    log_privacy_event(db, actor_id=admin.id, actor_role="admin", resource="email_policy",
                      resource_id=admin.id, action="email_delivery_probe", outcome="SUCCESS" if result else "FAILED")
    if not result:
        raise delivery_error(result)
    return {
        "subject": subject,
        "status": "smtp_accepted",
        "quota": get_provider_usage_summary()["email"],
        "recipient_quota": get_recipient_email_quota(payload.email),
    }
