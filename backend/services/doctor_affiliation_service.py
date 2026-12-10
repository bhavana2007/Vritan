"""Shared doctor affiliation, invitation lifecycle, and multi-branch schedule overlap service."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import os
import secrets
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot, DoctorAvailability
from appointment_utils import get_current_ist_time
from models import Doctor, User
from notification_models import Notification
from org_models import (
    Branch,
    BranchDoctorAffiliation,
    Department,
    EmploymentType,
    InvitationStatus,
    Organization,
    OrganizationEmployeeAssignment,
    OrganizationInvitation,
    OrganizationMembership,
    StaffRole,
)
from repositories.audit_repo import AuditRepository
from services.audit_service import AuditService, log_privacy_event
from services.email_service import send_member_invitation_email
from settings import local_debug

APPROVED_STATES = ("APPROVED", "VERIFIED")
ENDED_STATUSES = ("ENDED", "INACTIVE")
UPCOMING_BOOKED_STATUSES = ("Requested", "Confirmed", "Booked", "Rescheduled")


def now_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def is_doctor_professionally_verified(doctor: Optional[Doctor]) -> bool:
    if not doctor:
        return False
    return bool(
        doctor.is_verified
        and (doctor.verification_status or "").strip().upper() in APPROVED_STATES
    )


def is_org_and_branch_active(org: Optional[Organization], branch: Optional[Branch]) -> bool:
    if not org or not branch:
        return False
    if org.is_deleted or org.status != "ACTIVE" or not org.is_active:
        return False
    if (org.verification_status or "").strip().upper() not in APPROVED_STATES:
        return False
    if branch.is_deleted or branch.status != "ACTIVE" or not branch.is_active:
        return False
    return True


def professional_verification_label(doctor: Optional[Doctor]) -> str:
    if not doctor:
        return "Pending"
    raw = (doctor.verification_status or "").strip().upper()
    if raw in APPROVED_STATES and doctor.is_verified:
        return "Verified"
    if raw == "REJECTED":
        return "Rejected"
    if raw == "SUSPENDED":
        return "Suspended"
    return "Pending"


def compute_doctor_affiliation_state(db: Session, doctor_user_id: int, doctor_email: Optional[str] = None) -> str:
    """Return high-level hospital affiliation state independent of professional verification."""
    expire_stale_invitations(db, email=doctor_email, user_id=doctor_user_id)

    active_aff = db.query(BranchDoctorAffiliation.id).filter(
        BranchDoctorAffiliation.doctor_id == doctor_user_id,
        BranchDoctorAffiliation.status == "ACTIVE",
        BranchDoctorAffiliation.is_deleted.is_(False),
    ).first()
    if active_aff:
        return "Active affiliation"

    filters = [OrganizationInvitation.invited_user_id == doctor_user_id]
    if doctor_email:
        filters.append(func.lower(OrganizationInvitation.email) == doctor_email.strip().lower())

    pending_inv = db.query(OrganizationInvitation.id).filter(
        or_(*filters),
        OrganizationInvitation.role == StaffRole.DOCTOR,
        OrganizationInvitation.status == InvitationStatus.PENDING,
        OrganizationInvitation.is_deleted.is_(False),
    ).first()
    if pending_inv:
        return "Pending invitation"

    ended_aff = db.query(BranchDoctorAffiliation.id).filter(
        BranchDoctorAffiliation.doctor_id == doctor_user_id,
        BranchDoctorAffiliation.status.in_(ENDED_STATUSES),
        BranchDoctorAffiliation.is_deleted.is_(False),
    ).first()
    if ended_aff:
        return "Ended"

    declined_inv = db.query(OrganizationInvitation.id).filter(
        or_(*filters),
        OrganizationInvitation.role == StaffRole.DOCTOR,
        OrganizationInvitation.status == InvitationStatus.DECLINED,
        OrganizationInvitation.is_deleted.is_(False),
    ).first()
    if declined_inv:
        return "Declined"

    return "Unaffiliated"


def expire_stale_invitations(
    db: Session,
    *,
    organization_id: Optional[int] = None,
    email: Optional[str] = None,
    user_id: Optional[int] = None,
) -> int:
    now = now_utc_naive()
    query = db.query(OrganizationInvitation).filter(
        OrganizationInvitation.status == InvitationStatus.PENDING,
        OrganizationInvitation.expires_at < now,
        OrganizationInvitation.is_deleted.is_(False),
    )
    if organization_id is not None:
        query = query.filter(OrganizationInvitation.organization_id == organization_id)
    if user_id is not None and email:
        query = query.filter(
            or_(
                OrganizationInvitation.invited_user_id == user_id,
                func.lower(OrganizationInvitation.email) == email.strip().lower(),
            )
        )
    elif user_id is not None:
        query = query.filter(OrganizationInvitation.invited_user_id == user_id)
    elif email:
        query = query.filter(func.lower(OrganizationInvitation.email) == email.strip().lower())

    updated = query.update({OrganizationInvitation.status: InvitationStatus.EXPIRED}, synchronize_session=False)
    if updated:
        db.flush()
    return updated


def verify_branch_admin_permission(
    db: Session,
    org: Organization,
    branch_id: Optional[int],
    user: User,
) -> list[int]:
    """
    Validate that the current user is Super Admin, an approved Organization Admin,
    or an approved Branch Admin for the requested branch.
    Returns the list of authorized branch IDs.
    """
    if user.role == "admin":
        branches = db.query(Branch.id).filter(
            Branch.organization_id == org.id,
            Branch.is_deleted.is_(False),
        )
        if branch_id is not None:
            branches = branches.filter(Branch.id == branch_id)
        ids = [row.id for row in branches.all()]
        if branch_id is not None and not ids:
            raise HTTPException(status_code=404, detail="Branch not found under this organization")
        return ids

    if user.role not in ("hospital_admin", "branch_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Hospital or branch administrator access is required.",
        )

    if (user.verification_status or "").strip().upper() != "APPROVED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator account must be approved.",
        )

    memberships = db.query(OrganizationMembership).filter(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.user_id == user.id,
        OrganizationMembership.status == "ACTIVE",
        OrganizationMembership.is_deleted.is_(False),
    ).all()

    if user.role == "hospital_admin":
        admin_members = [m for m in memberships if (m.role or "").lower() == "admin"]
        if not admin_members:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You are not an administrator of this organization.",
            )
        org_wide = any(m.branch_id is None for m in admin_members)
        allowed_branch_ids = None if org_wide else [m.branch_id for m in admin_members if m.branch_id]
    else:
        branch_members = [m for m in memberships if (m.role or "").lower() == "branch_admin" and m.branch_id]
        if not branch_members:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You are not a branch administrator of this organization.",
            )
        allowed_branch_ids = [m.branch_id for m in branch_members]

    query = db.query(Branch.id).filter(
        Branch.organization_id == org.id,
        Branch.is_deleted.is_(False),
    )
    if allowed_branch_ids is not None:
        query = query.filter(Branch.id.in_(allowed_branch_ids or [-1]))
    if branch_id is not None:
        query = query.filter(Branch.id == branch_id)
    ids = [row.id for row in query.all()]

    if branch_id is not None and not ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to manage doctors or invitations in this branch.",
        )
    return ids


def doctor_active_branch_ids(db: Session, doctor_user_id: int, organization_id: Optional[int] = None) -> list[int]:
    query = db.query(BranchDoctorAffiliation.branch_id).join(
        Branch, Branch.id == BranchDoctorAffiliation.branch_id
    ).join(
        Organization, Organization.id == Branch.organization_id
    ).filter(
        BranchDoctorAffiliation.doctor_id == doctor_user_id,
        BranchDoctorAffiliation.status == "ACTIVE",
        BranchDoctorAffiliation.is_deleted.is_(False),
        Branch.is_deleted.is_(False),
        Branch.status == "ACTIVE",
        Organization.is_deleted.is_(False),
        Organization.status == "ACTIVE",
        Organization.verification_status.in_(APPROVED_STATES),
    )
    if organization_id is not None:
        query = query.filter(Branch.organization_id == organization_id)
    return [row.branch_id for row in query.all()]


def sync_doctor_summary_fields(db: Session, doctor_user_id: int) -> None:
    """Keep legacy Doctor.hospital / hospital_vritan_id / hospital_registered aligned with active affiliations."""
    doc_prof = db.query(Doctor).filter(Doctor.user_id == doctor_user_id).first()
    if not doc_prof:
        return

    active_aff = (
        db.query(BranchDoctorAffiliation, Organization)
        .join(Branch, Branch.id == BranchDoctorAffiliation.branch_id)
        .join(Organization, Organization.id == Branch.organization_id)
        .filter(
            BranchDoctorAffiliation.doctor_id == doctor_user_id,
            BranchDoctorAffiliation.status == "ACTIVE",
            BranchDoctorAffiliation.is_deleted.is_(False),
            Branch.is_deleted.is_(False),
            Organization.is_deleted.is_(False),
        )
        .order_by(BranchDoctorAffiliation.id.asc())
        .first()
    )
    if active_aff:
        _, org = active_aff
        doc_prof.hospital = org.name
        doc_prof.hospital_vritan_id = org.vritan_id
        doc_prof.hospital_registered = True
    else:
        doc_prof.hospital_vritan_id = None
        doc_prof.hospital_registered = False
        # Preserve self-reported hospital text only if unaffiliated; clear if it matched a removed org
        if doc_prof.hospital:
            # Clear stale org name when all affiliations have ended
            ended_org_names = {
                row[0]
                for row in db.query(Organization.name)
                .join(Branch, Branch.organization_id == Organization.id)
                .join(BranchDoctorAffiliation, BranchDoctorAffiliation.branch_id == Branch.id)
                .filter(
                    BranchDoctorAffiliation.doctor_id == doctor_user_id,
                    BranchDoctorAffiliation.status.in_(ENDED_STATUSES),
                )
                .all()
            }
            if doc_prof.hospital in ended_org_names:
                doc_prof.hospital = None


def activate_affiliation_records(
    db: Session,
    *,
    org: Organization,
    branch: Branch,
    doctor_user_id: int,
    department_id: Optional[int],
    designation: Optional[str],
    employment_type: EmploymentType,
    role: StaffRole = StaffRole.DOCTOR,
    actor_id: Optional[int] = None,
    pending_verification: bool = False,
) -> BranchDoctorAffiliation:
    """Create or reactivate synchronized membership, employee assignment, and branch affiliation."""
    target_status = "PENDING_VERIFICATION" if pending_verification else "ACTIVE"

    membership = db.query(OrganizationMembership).filter(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.user_id == doctor_user_id,
        OrganizationMembership.branch_id == branch.id,
        OrganizationMembership.role == role.value,
    ).first()
    if not membership:
        # Check legacy org-wide doctor membership row
        membership = db.query(OrganizationMembership).filter(
            OrganizationMembership.organization_id == org.id,
            OrganizationMembership.user_id == doctor_user_id,
            OrganizationMembership.role == role.value,
            OrganizationMembership.branch_id.is_(None),
        ).first()
    if not membership:
        membership = OrganizationMembership(
            organization_id=org.id,
            user_id=doctor_user_id,
            branch_id=branch.id,
            role=role.value,
            status=target_status,
            created_by=actor_id,
        )
        db.add(membership)
    else:
        membership.branch_id = branch.id
        membership.status = target_status
        membership.is_deleted = False
        membership.deleted_at = None
        membership.updated_by = actor_id

    assignment = db.query(OrganizationEmployeeAssignment).filter(
        OrganizationEmployeeAssignment.organization_id == org.id,
        OrganizationEmployeeAssignment.branch_id == branch.id,
        OrganizationEmployeeAssignment.user_id == doctor_user_id,
        OrganizationEmployeeAssignment.role == role,
    ).first()
    if not assignment:
        assignment = OrganizationEmployeeAssignment(
            organization_id=org.id,
            branch_id=branch.id,
            department_id=department_id,
            user_id=doctor_user_id,
            role=role,
            designation=designation or employment_type.value,
            employment_type=employment_type,
            status=target_status,
            created_by=actor_id,
        )
        db.add(assignment)
    else:
        assignment.department_id = department_id
        assignment.designation = designation or assignment.designation or employment_type.value
        assignment.employment_type = employment_type
        assignment.status = target_status
        assignment.is_deleted = False
        assignment.deleted_at = None
        assignment.updated_by = actor_id

    affiliation = db.query(BranchDoctorAffiliation).filter(
        BranchDoctorAffiliation.branch_id == branch.id,
        BranchDoctorAffiliation.doctor_id == doctor_user_id,
    ).first()
    if not affiliation:
        affiliation = BranchDoctorAffiliation(
            branch_id=branch.id,
            doctor_id=doctor_user_id,
            department_id=department_id,
            designation=designation or employment_type.value,
            employment_type=employment_type.value,
            status=target_status,
            created_by=actor_id,
        )
        db.add(affiliation)
    else:
        affiliation.department_id = department_id
        affiliation.designation = designation or affiliation.designation or employment_type.value
        affiliation.employment_type = employment_type.value
        affiliation.status = target_status
        affiliation.is_deleted = False
        affiliation.deleted_at = None
        affiliation.ended_at = None
        affiliation.ended_by_id = None
        affiliation.end_reason = None
        affiliation.updated_by = actor_id

    db.flush()
    if not pending_verification:
        sync_doctor_summary_fields(db, doctor_user_id)
    return affiliation


def activate_pending_affiliations_for_doctor(db: Session, doctor_user_id: int) -> int:
    """Activate any PENDING_VERIFICATION affiliations once doctor & org/branch are approved."""
    doc = db.query(Doctor).filter(Doctor.user_id == doctor_user_id).first()
    if not is_doctor_professionally_verified(doc):
        return 0

    pending = db.query(BranchDoctorAffiliation).filter(
        BranchDoctorAffiliation.doctor_id == doctor_user_id,
        BranchDoctorAffiliation.status == "PENDING_VERIFICATION",
        BranchDoctorAffiliation.is_deleted.is_(False),
    ).all()

    activated = 0
    for aff in pending:
        branch = db.query(Branch).filter(Branch.id == aff.branch_id).first()
        org = db.query(Organization).filter(Organization.id == branch.organization_id).first() if branch else None
        if not is_org_and_branch_active(org, branch):
            continue
        aff.status = "ACTIVE"
        db.query(OrganizationEmployeeAssignment).filter(
            OrganizationEmployeeAssignment.organization_id == org.id,
            OrganizationEmployeeAssignment.branch_id == branch.id,
            OrganizationEmployeeAssignment.user_id == doctor_user_id,
            OrganizationEmployeeAssignment.role == StaffRole.DOCTOR,
            OrganizationEmployeeAssignment.status == "PENDING_VERIFICATION",
        ).update({OrganizationEmployeeAssignment.status: "ACTIVE"}, synchronize_session=False)
        db.query(OrganizationMembership).filter(
            OrganizationMembership.organization_id == org.id,
            OrganizationMembership.user_id == doctor_user_id,
            OrganizationMembership.role == "doctor",
            OrganizationMembership.status == "PENDING_VERIFICATION",
        ).update({OrganizationMembership.status: "ACTIVE"}, synchronize_session=False)
        activated += 1

    if activated:
        db.flush()
        sync_doctor_summary_fields(db, doctor_user_id)
    return activated


def terminate_doctor_affiliation(
    db: Session,
    *,
    affiliation: BranchDoctorAffiliation,
    actor: User,
    reason: Optional[str] = None,
) -> dict:
    """
    End a doctor's branch affiliation while preserving historical records,
    clearing future open branch slots/availability, cancelling future unstarted
    appointments at that branch, and recording audit logs.
    """
    now = now_utc_naive()
    today_ist = get_current_ist_time().date()
    branch = db.query(Branch).filter(Branch.id == affiliation.branch_id).first()
    org_id = branch.organization_id if branch else None
    clean_reason = (reason or "").strip() or "Affiliation ended"

    affiliation.status = "ENDED"
    affiliation.ended_at = now
    affiliation.ended_by_id = actor.id
    affiliation.end_reason = clean_reason
    affiliation.updated_by = actor.id

    if org_id is not None:
        db.query(OrganizationEmployeeAssignment).filter(
            OrganizationEmployeeAssignment.organization_id == org_id,
            OrganizationEmployeeAssignment.branch_id == affiliation.branch_id,
            OrganizationEmployeeAssignment.user_id == affiliation.doctor_id,
            OrganizationEmployeeAssignment.role == StaffRole.DOCTOR,
            OrganizationEmployeeAssignment.status.in_(("ACTIVE", "PENDING_VERIFICATION")),
        ).update(
            {
                OrganizationEmployeeAssignment.status: "ENDED",
                OrganizationEmployeeAssignment.updated_by: actor.id,
            },
            synchronize_session=False,
        )

        remaining_active = db.query(BranchDoctorAffiliation.id).join(
            Branch, Branch.id == BranchDoctorAffiliation.branch_id
        ).filter(
            Branch.organization_id == org_id,
            BranchDoctorAffiliation.doctor_id == affiliation.doctor_id,
            BranchDoctorAffiliation.id != affiliation.id,
            BranchDoctorAffiliation.status == "ACTIVE",
            BranchDoctorAffiliation.is_deleted.is_(False),
        ).first()

        if not remaining_active:
            db.query(OrganizationMembership).filter(
                OrganizationMembership.organization_id == org_id,
                OrganizationMembership.user_id == affiliation.doctor_id,
                OrganizationMembership.role == "doctor",
                OrganizationMembership.status.in_(("ACTIVE", "PENDING_VERIFICATION")),
            ).update(
                {
                    OrganizationMembership.status: "ENDED",
                    OrganizationMembership.updated_by: actor.id,
                },
                synchronize_session=False,
            )

    # Clear branch-specific weekly availability so no future slots are generated
    db.query(DoctorAvailability).filter(
        DoctorAvailability.doctor_id == affiliation.doctor_id,
        DoctorAvailability.branch_id == affiliation.branch_id,
    ).delete(synchronize_session=False)

    # Soft-delete unbooked future slots for this branch
    db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == affiliation.doctor_id,
        AppointmentSlot.branch_id == affiliation.branch_id,
        AppointmentSlot.date >= today_ist,
        AppointmentSlot.status == "AVAILABLE",
        AppointmentSlot.is_deleted.is_(False),
    ).update(
        {
            AppointmentSlot.is_deleted: True,
            AppointmentSlot.deleted_at: now,
            AppointmentSlot.deleted_by: actor.id,
        },
        synchronize_session=False,
    )

    # Cancel upcoming unstarted booked appointments for this branch and notify patients
    upcoming_apts = (
        db.query(Appointment, AppointmentSlot)
        .join(AppointmentSlot, Appointment.slot_id == AppointmentSlot.id)
        .filter(
            Appointment.doctor_id == affiliation.doctor_id,
            Appointment.branch_id == affiliation.branch_id,
            Appointment.status.in_(UPCOMING_BOOKED_STATUSES),
            Appointment.is_deleted.is_(False),
            AppointmentSlot.date >= today_ist,
        )
        .all()
    )
    cancelled_count = 0
    for apt, slot in upcoming_apts:
        apt.status = "Cancelled"
        slot.status = "AVAILABLE"
        slot.is_deleted = True
        slot.deleted_at = now
        cancelled_count += 1
        if apt.patient and apt.patient.user_id:
            db.add(Notification(
                user_id=apt.patient.user_id,
                recipient_user_id=apt.patient.user_id,
                recipient_role="patient",
                title="Appointment Cancelled",
                message=(
                    f"Your upcoming appointment {apt.appointment_uid} at "
                    f"{branch.name if branch else 'hospital branch'} was cancelled because the doctor's affiliation ended."
                ),
                priority="High",
                category="Appointment",
                type="warning",
                source_module="doctor_affiliations",
                entity_uid=str(apt.appointment_uid),
                channels_supported=["in-app"],
            ))

    db.flush()
    sync_doctor_summary_fields(db, affiliation.doctor_id)

    audit = AuditService(AuditRepository(db))
    audit.log_enterprise_event(
        event_type="AFFILIATION_ENDED",
        entity_type="BranchDoctorAffiliation",
        entity_id=str(affiliation.id),
        action=f"Doctor {affiliation.doctor_id} affiliation at branch {affiliation.branch_id} ended: {clean_reason}",
        organization_id=org_id,
        user_id=actor.id,
    )
    log_privacy_event(
        db,
        actor_id=actor.id,
        actor_role=actor.role,
        resource="branch_doctor_affiliation",
        resource_id=affiliation.id,
        organization_id=org_id,
        action="affiliation_ended",
        reason=clean_reason,
        commit=False,
    )

    return {
        "affiliation_id": affiliation.id,
        "doctor_id": affiliation.doctor_id,
        "branch_id": affiliation.branch_id,
        "status": "ENDED",
        "cancelled_appointments": cancelled_count,
    }


def _to_minutes(hhmm: str) -> int:
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        raise ValueError("Time must be HH:MM")
    hour, minute = int(parts[0]), int(parts[1])
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError("Invalid HH:MM time")
    return hour * 60 + minute


def intervals_overlap(start_a: str, end_a: str, start_b: str, end_b: str) -> bool:
    sa, ea = _to_minutes(start_a), _to_minutes(end_a)
    sb, eb = _to_minutes(start_b), _to_minutes(end_b)
    return sa < eb and sb < ea


def find_schedule_overlap(
    candidate_intervals: list[tuple[int, str, str, Optional[int]]],
    existing_intervals: list[tuple[int, str, str, Optional[int]]],
) -> Optional[str]:
    """Check overlaps within candidate_intervals and against existing_intervals."""
    combined = list(existing_intervals)
    for day, start, end, branch_id in candidate_intervals:
        for ex_day, ex_start, ex_end, ex_branch_id in combined:
            if day == ex_day and intervals_overlap(start, end, ex_start, ex_end):
                scope = f"branch #{ex_branch_id}" if ex_branch_id is not None else "Independent Practice"
                return (
                    f"Schedule interval {start}-{end} on day {day} overlaps with existing "
                    f"{scope} schedule ({ex_start}-{ex_end})."
                )
        combined.append((day, start, end, branch_id))
    return None


def doctor_has_overlapping_slot(
    db: Session,
    *,
    doctor_id: int,
    slot_date,
    start_time: str,
    end_time: str,
    exclude_slot_id: Optional[int] = None,
) -> bool:
    """Return True if the doctor already has a BOOKED or unexpired LOCKED slot overlapping [start_time, end_time)."""
    from appointment_models import AppointmentSlotLock

    now = now_utc_naive()
    slots = db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == doctor_id,
        AppointmentSlot.date == slot_date,
        AppointmentSlot.is_deleted.is_(False),
        AppointmentSlot.status.in_(("BOOKED", "LOCKED")),
    ).all()
    for s in slots:
        if exclude_slot_id is not None and s.id == exclude_slot_id:
            continue
        if not intervals_overlap(start_time, end_time, s.start_time, s.end_time):
            continue
        if s.status == "BOOKED":
            return True
        lock = db.query(AppointmentSlotLock).filter(AppointmentSlotLock.slot_id == s.id).first()
        if lock and lock.expires_at > now:
            return True

    # Also check active Appointment rows directly in case slot status lagged
    active_apts = (
        db.query(Appointment, AppointmentSlot)
        .join(AppointmentSlot, Appointment.slot_id == AppointmentSlot.id)
        .filter(
            Appointment.doctor_id == doctor_id,
            Appointment.is_deleted.is_(False),
            Appointment.status.notin_(("Cancelled", "Missed")),
            AppointmentSlot.date == slot_date,
            AppointmentSlot.is_deleted.is_(False),
        )
        .all()
    )
    for _, s in active_apts:
        if exclude_slot_id is not None and s.id == exclude_slot_id:
            continue
        if intervals_overlap(start_time, end_time, s.start_time, s.end_time):
            return True
    return False


def create_doctor_invitation(
    db: Session,
    *,
    org: Organization,
    branch: Branch,
    department: Optional[Department],
    email_or_id: str,
    role_enum: StaffRole,
    employment_type_enum: EmploymentType,
    designation: Optional[str],
    message: Optional[str],
    actor: User,
) -> dict:
    """Create a pending invitation without forcing instant affiliation or leaking PII."""
    target_identifier = (email_or_id or "").strip()
    if not target_identifier:
        raise HTTPException(status_code=400, detail="Email address or Vritan ID is required.")

    invited_user = db.query(User).filter(
        (func.lower(User.email) == target_identifier.lower())
        | (User.phone_number == target_identifier)
    ).first()

    if not invited_user and target_identifier.upper().startswith("VR-DOC-"):
        doc = db.query(Doctor).filter(Doctor.vritan_id == target_identifier.upper()).first()
        if doc:
            invited_user = db.query(User).filter(User.id == doc.user_id).first()

    if invited_user:
        if role_enum == StaffRole.DOCTOR and invited_user.role != "doctor":
            raise HTTPException(
                status_code=409,
                detail="This email belongs to an account with a different role.",
            )
        invite_email = (invited_user.email or "").strip().lower()
        if not invite_email or "@" not in invite_email:
            raise HTTPException(
                status_code=400,
                detail="Target user does not have a valid registered email address.",
            )
    else:
        invite_email = target_identifier.lower()
        if "@" not in invite_email or "." not in invite_email.split("@")[-1]:
            raise HTTPException(
                status_code=400,
                detail="A valid email address is required to send an invitation.",
            )

    # Expire stale pending invitations before checking duplicates
    expire_stale_invitations(db, organization_id=org.id, email=invite_email)

    # Prevent duplicate active affiliation
    if invited_user:
        if role_enum == StaffRole.DOCTOR:
            active_aff = db.query(BranchDoctorAffiliation.id).filter(
                BranchDoctorAffiliation.branch_id == branch.id,
                BranchDoctorAffiliation.doctor_id == invited_user.id,
                BranchDoctorAffiliation.status == "ACTIVE",
                BranchDoctorAffiliation.is_deleted.is_(False),
            ).first()
            if active_aff:
                raise HTTPException(
                    status_code=409,
                    detail="This doctor already has an active affiliation at the selected branch.",
                )
        active_assign = db.query(OrganizationEmployeeAssignment.id).filter(
            OrganizationEmployeeAssignment.organization_id == org.id,
            OrganizationEmployeeAssignment.branch_id == branch.id,
            OrganizationEmployeeAssignment.user_id == invited_user.id,
            OrganizationEmployeeAssignment.role == role_enum,
            OrganizationEmployeeAssignment.status == "ACTIVE",
            OrganizationEmployeeAssignment.is_deleted.is_(False),
        ).first()
        if active_assign:
            raise HTTPException(
                status_code=409,
                detail="This user already has an active affiliation at the selected branch.",
            )

    # Prevent duplicate pending invitation for the same org + branch + email + role
    existing_pending = db.query(OrganizationInvitation).filter(
        OrganizationInvitation.organization_id == org.id,
        OrganizationInvitation.branch_id == branch.id,
        func.lower(OrganizationInvitation.email) == invite_email,
        OrganizationInvitation.role == role_enum,
        OrganizationInvitation.status == InvitationStatus.PENDING,
        OrganizationInvitation.is_deleted.is_(False),
    ).first()
    if existing_pending:
        raise HTTPException(
            status_code=409,
            detail="A pending invitation already exists for this doctor at the selected branch.",
        )

    now_utc = now_utc_naive()
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    clean_message = message.strip() if message and message.strip() else None
    clean_designation = (designation or "").strip() or employment_type_enum.value

    invitation = OrganizationInvitation(
        organization_id=org.id,
        branch_id=branch.id,
        department_id=department.id if department else None,
        designation=clean_designation,
        employment_type=employment_type_enum,
        message=clean_message,
        email=invite_email,
        invited_user_id=invited_user.id if invited_user else None,
        role=role_enum,
        invite_token_hash=token_hash,
        status=InvitationStatus.PENDING,
        expires_at=now_utc + timedelta(days=7),
        invited_by_id=actor.id,
        created_by=actor.id,
    )
    db.add(invitation)
    db.flush()

    frontend_base = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
    if invited_user and role_enum == StaffRole.DOCTOR:
        invite_link = f"{frontend_base}/account"
        db.add(Notification(
            user_id=invited_user.id,
            recipient_user_id=invited_user.id,
            recipient_role="doctor",
            title=f"Affiliation Invitation from {org.name}",
            message=(
                f"{org.name} ({branch.name}) invited you to affiliate as {clean_designation} "
                f"({employment_type_enum.value}). Review and respond in My Affiliations."
            ),
            priority="High",
            category="System",
            type="info",
            source_module="doctor_affiliations",
            entity_uid=str(invitation.id),
            action_url="/account",
            channels_supported=["in-app", "email"],
        ))
    else:
        invite_link = f"{frontend_base}/register?invite={raw_token}"

    audit = AuditService(AuditRepository(db))
    audit.log_enterprise_event(
        event_type="INVITATION_CREATED",
        entity_type="Invitation",
        entity_id=str(invitation.id),
        action=f"Invitation created for {invite_email} as {role_enum.value} ({employment_type_enum.value}) for Branch '{branch.name}'",
        organization_id=org.id,
        user_id=actor.id,
    )
    log_privacy_event(
        db,
        actor_id=actor.id,
        actor_role=actor.role,
        resource="organization_invitation",
        resource_id=invitation.id,
        organization_id=org.id,
        action="invitation_created",
        commit=False,
    )
    db.commit()
    db.refresh(invitation)

    from services.otp_service import delivery_response

    delivery = False
    try:
        delivery = send_member_invitation_email(
            to_email=invite_email,
            org_name=org.name,
            org_vritan_id=org.vritan_id or "",
            branch_name=branch.name,
            department_name=department.name if department else "",
            designation=clean_designation,
            role=role_enum.value,
            invite_link=invite_link,
            employment_type=employment_type_enum.value,
            custom_message=clean_message or "",
        )
    except Exception as exc:
        local_debug(f"[INVITATION EMAIL ERROR] Safe fallback: {type(exc).__name__}")

    return {
        "id": invitation.id,
        "status": "INVITED",
        "invitation_status": "PENDING",
        **delivery_response(delivery),
        "accept_in_account": bool(invited_user),
        "branch_id": branch.id,
        "expires_at": invitation.expires_at.isoformat(),
        "raw_token": raw_token,
    }
