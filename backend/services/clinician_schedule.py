from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import Depends, Header, HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot, AppointmentSlotLock, DoctorAvailability, DoctorAvailabilityException
from appointment_utils import get_current_ist_time
from database import get_db
from models import Doctor
from org_models import Branch, BranchDoctorAffiliation, Organization
from security import InvalidTokenError, decode_access_token, get_current_user
from services.governance import require_current_admin

APPROVED = ("APPROVED", "VERIFIED")


def schedule_viewer(authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    if authorization and authorization.startswith("Bearer "):
        try:
            claims = decode_access_token(authorization.split(" ", 1)[1])
        except InvalidTokenError:
            claims = {}
        if claims.get("role") == "admin":
            admin = require_current_admin(authorization, db)
            return SimpleNamespace(id=admin.id, role="admin", verification_status="APPROVED")
    return get_current_user(authorization, db)


def active_schedule_branches(db: Session, doctor_id: int):
    return db.query(Branch, Organization).join(Organization, Branch.organization_id == Organization.id).join(
        BranchDoctorAffiliation, BranchDoctorAffiliation.branch_id == Branch.id,
    ).filter(
        BranchDoctorAffiliation.doctor_id == doctor_id,
        BranchDoctorAffiliation.status == "ACTIVE",
        BranchDoctorAffiliation.is_deleted.is_(False),
        Branch.status == "ACTIVE",
        Branch.is_active.is_(True),
        Branch.is_deleted.is_(False),
        Organization.is_active.is_(True),
        Organization.is_deleted.is_(False),
        Organization.verification_status.in_(APPROVED),
    ).distinct()


def weekly_scope(db: Session, doctor_id: int, branch_id: int | None):
    return db.query(DoctorAvailability).filter(
        DoctorAvailability.doctor_id == doctor_id,
        DoctorAvailability.branch_id == branch_id,
        DoctorAvailability.is_deleted.is_(False),
    )


def reserve_schedule_update(db: Session, doctor_id: int):
    # Booking and slot generation also use the clinician row as their transaction lock.
    db.query(Doctor.user_id).filter(Doctor.user_id == doctor_id).with_for_update().one()


def _overlap(first_start, first_end, second_start, second_end):
    return first_start < second_end and second_start < first_end


def _future_slots(db: Session, doctor_id: int):
    now = get_current_ist_time()
    return db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == doctor_id, AppointmentSlot.is_deleted.is_(False),
        or_(AppointmentSlot.date > now.date(),
            and_(AppointmentSlot.date == now.date(), AppointmentSlot.end_time > now.strftime("%H:%M"))),
    )


def _protected_slot_ids(db: Session, slots) -> set[int]:
    ids = slots.with_entities(AppointmentSlot.id)
    booked = select(Appointment.slot_id).where(
        Appointment.slot_id.in_(ids.statement), Appointment.is_deleted.is_(False),
        ~Appointment.status.in_(("Cancelled", "Missed", "Completed", "Rejected")),
    )
    held = select(AppointmentSlotLock.slot_id).where(
        AppointmentSlotLock.slot_id.in_(ids.statement),
        AppointmentSlotLock.expires_at > datetime.now(timezone.utc).replace(tzinfo=None),
    )
    return set(db.scalars(booked.with_for_update())) | set(db.scalars(held.with_for_update())) | set(
        row.id for row in slots.filter(AppointmentSlot.status == "BOOKED").with_entities(AppointmentSlot.id).with_for_update()
    )


def _covers(periods, slot):
    return any(day == slot.date.weekday() and start <= slot.start_time < slot.end_time <= end
               for day, start, end in periods)


def _minutes(value):
    return int(value[:2]) * 60 + int(value[3:])


def _matches_slot(periods, duration, slot):
    return any(day == slot.date.weekday() and start <= slot.start_time < slot.end_time <= end
               and _minutes(slot.end_time) - _minutes(slot.start_time) == duration
               and (_minutes(slot.start_time) - _minutes(start)) % duration == 0
               for day, start, end in periods)


def _matches_recurrence(pattern, day):
    return (pattern == "EVERY_SATURDAY" and day.weekday() == 5
            or pattern == "EVERY_SUNDAY" and day.weekday() == 6
            or pattern == "EVERY_SECOND_FRIDAY" and day.weekday() == 4 and 8 <= day.day <= 14)


def schedule_override(db, doctor_id, day):
    rows = db.query(DoctorAvailabilityException).filter(
        DoctorAvailabilityException.doctor_id == doctor_id, DoctorAvailabilityException.is_deleted.is_(False),
        or_(DoctorAvailabilityException.exception_date == day, DoctorAvailabilityException.is_recurring.is_(True)),
    ).order_by(DoctorAvailabilityException.id.desc()).all()
    one_off = next((row for row in rows if not row.is_recurring), None)
    return one_off or next((row for row in rows if row.is_recurring and _matches_recurrence(row.recurrence_pattern, day)), None)


def override_allows(override, start, end):
    return not override or (override.exception_type == "Partial" and override.start_time and override.end_time
                            and override.start_time <= start < end <= override.end_time)


def guard_date_override(db, doctor_id, override):
    future = _future_slots(db, doctor_id)
    if not override.is_recurring:
        future = future.filter(AppointmentSlot.date == override.exception_date)
    protected = _protected_slot_ids(db, future)
    for slot in future.filter(AppointmentSlot.id.in_(protected)):
        if (not override.is_recurring or _matches_recurrence(override.recurrence_pattern, slot.date)) and not override_allows(
            override, slot.start_time, slot.end_time
        ):
            raise HTTPException(409, "This override would conflict with a booked or reserved appointment")


def ensure_slot_clear(db, doctor_id, day, start, end, *, slot_id=None):
    override = schedule_override(db, doctor_id, day)
    if not override_allows(override, start, end):
        raise HTTPException(409, "This time is blocked by a clinician schedule override")
    overlaps = db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == doctor_id, AppointmentSlot.date == day, AppointmentSlot.is_deleted.is_(False),
        AppointmentSlot.start_time < end, AppointmentSlot.end_time > start,
    )
    if slot_id is not None:
        overlaps = overlaps.filter(AppointmentSlot.id != slot_id)
    if _protected_slot_ids(db, overlaps):
        raise HTTPException(409, "The clinician already has an overlapping booked or reserved appointment")


def replace_weekly_schedule(db: Session, doctor_id: int, branch_id: int | None, duration: int, periods):
    """Replace one weekly schedule while retaining bookings and unrelated schedules."""
    reserve_schedule_update(db, doctor_id)
    if branch_id is not None and not active_schedule_branches(db, doctor_id).filter(Branch.id == branch_id).first():
        raise HTTPException(403, "An active affiliation with this hospital branch is required")

    submitted = sorted((item.day_of_week, item.start_time, item.end_time) for item in periods)
    for index, (day, start, end) in enumerate(submitted):
        if start >= end or _minutes(end) - _minutes(start) < duration:
            raise HTTPException(422, "Each period must run forward and fit at least one appointment slot")
        if index and submitted[index - 1][0] == day and start < submitted[index - 1][2]:
            raise HTTPException(422, "Schedule periods cannot overlap or be duplicated")

    scope = weekly_scope(db, doctor_id, branch_id)
    old = scope.populate_existing().with_for_update().all()
    if sorted((a.day_of_week, a.start_time, a.end_time, a.slot_duration_minutes or 30) for a in old) == [
        (*period, duration) for period in submitted
    ]:
        return

    other_branch_ids = [branch.id for branch, _ in active_schedule_branches(db, doctor_id)]
    other_scope = (DoctorAvailability.branch_id.is_(None) if branch_id is not None else
                   DoctorAvailability.branch_id.is_not(None))
    if branch_id is not None:
        other_scope = or_(other_scope, DoctorAvailability.branch_id != branch_id)
    other_periods = db.query(DoctorAvailability).filter(
        DoctorAvailability.doctor_id == doctor_id, DoctorAvailability.is_deleted.is_(False), other_scope,
        or_(DoctorAvailability.branch_id.is_(None), DoctorAvailability.branch_id.in_(other_branch_ids)),
    ).with_for_update().all()
    if any(day == row.day_of_week and _overlap(start, end, row.start_time, row.end_time)
           for day, start, end in submitted for row in other_periods):
        raise HTTPException(409, "These hours overlap another practice or branch schedule")

    future = _future_slots(db, doctor_id)
    protected = _protected_slot_ids(db, future)
    for slot in future.filter(AppointmentSlot.id.in_(protected)):
        if slot.branch_id == branch_id:
            old_periods = [(row.day_of_week, row.start_time, row.end_time) for row in old]
            if _covers(old_periods, slot) and not _covers(submitted, slot):
                raise HTTPException(409, "This change would remove hours with a booked or reserved appointment")
        elif any(day == slot.date.weekday() and _overlap(start, end, slot.start_time, slot.end_time)
                 for day, start, end in submitted):
            raise HTTPException(409, "These hours conflict with a booked or reserved appointment at another location")

    for slot in future.filter(AppointmentSlot.branch_id == branch_id, AppointmentSlot.id.notin_(protected)):
        if any(_matches_slot([(row.day_of_week, row.start_time, row.end_time)], row.slot_duration_minutes or 30, slot)
               for row in old) and not _matches_slot(submitted, duration, slot):
            slot.is_deleted = True

    # Do not affect any other branch or the independent schedule.
    scope.delete(synchronize_session=False)
    db.add_all(DoctorAvailability(doctor_id=doctor_id, branch_id=branch_id, day_of_week=day,
                                  start_time=start, end_time=end, slot_duration_minutes=duration)
               for day, start, end in submitted)
    db.commit()

