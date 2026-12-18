from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from appointment_utils import get_current_ist_time
from database import get_db
from models import Doctor, DoctorAvailabilityException, User
from org_models import Branch, OrganizationMembership
from routers.appointments import require_role
from services.clinician_schedule import (
    APPROVED, active_schedule_branches, guard_date_override, replace_weekly_schedule, reserve_schedule_update, schedule_viewer, weekly_scope,
)

router = APIRouter(prefix="/api/v1/doctor-schedule", tags=["Doctor Schedule"])
ClockTime = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
doctor_role = require_role(["doctor"])


class DailyAvailability(BaseModel):
    day_of_week: int = Field(ge=0, le=6)
    start_time: ClockTime
    end_time: ClockTime


class AvailabilityPayload(BaseModel):
    slot_duration_minutes: int = Field(default=30, ge=1, le=1440)
    availability: list[DailyAvailability] = Field(max_length=168)
    branch_id: int | None = Field(default=None, gt=0)


class LegacyAvailabilityPayload(BaseModel):
    availabilities: list[DailyAvailability] = Field(max_length=168)
    slot_duration_minutes: int | None = Field(default=None, ge=1, le=1440)
    branch_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="before")
    @classmethod
    def resolve_legacy_scope(cls, data):
        if not isinstance(data, dict) or not isinstance(data.get("availabilities"), list):
            return data
        rows = [row for row in data["availabilities"] if isinstance(row, dict)]
        branch = [row.get("branch_id", data.get("branch_id")) for row in rows]
        duration = [row.get("slot_duration_minutes", data.get("slot_duration_minutes", 30)) for row in rows]
        if branch and (any(value != branch[0] for value in branch)
                       or "branch_id" in data and branch[0] != data["branch_id"]):
            raise ValueError("Update one branch or independent schedule at a time")
        if duration and any(value != duration[0] for value in duration):
            raise ValueError("Use the same slot duration throughout the weekly schedule")
        return {**data, "branch_id": branch[0] if branch else data.get("branch_id"),
                "slot_duration_minutes": duration[0] if duration else data.get("slot_duration_minutes")}


class ExceptionPayload(BaseModel):
    exception_date: date | None = None
    exception_type: Literal["Leave", "Holiday", "Emergency Leave", "Temporary Block", "Partial"]
    start_time: ClockTime | None = None
    end_time: ClockTime | None = None
    is_recurring: bool = False
    recurrence_pattern: Literal["EVERY_SATURDAY", "EVERY_SUNDAY", "EVERY_SECOND_FRIDAY"] | None = None

    @model_validator(mode="after")
    def validate_dates_and_hours(self):
        if self.is_recurring:
            if not self.recurrence_pattern or self.exception_date or self.exception_type == "Partial":
                raise ValueError("Select a recurrence pattern for a repeating full-day override")
        elif not self.exception_date or self.recurrence_pattern:
            raise ValueError("Select a date for a one-time override")
        if self.exception_type == "Partial":
            if not self.start_time or not self.end_time or self.start_time >= self.end_time:
                raise ValueError("Partial availability requires a valid start and end time")
        elif self.start_time or self.end_time:
            raise ValueError("A full-day override cannot include start or end times")
        return self


def _scope_doctor(db: Session, actor: User, doctor_id: int | None):
    if actor.role not in {"doctor", "hospital_admin", "branch_admin", "admin"}:
        raise HTTPException(403, "An authorised clinician or administration workspace is required")
    if actor.role == "doctor":
        if doctor_id is not None and doctor_id != actor.id:
            raise HTTPException(403, "You can only manage your own schedule")
        doctor_id = actor.id
    elif doctor_id is None:
        raise HTTPException(403, "Select a clinician in your authorised workspace")
    if (actor.verification_status or "").upper() not in APPROVED:
        raise HTTPException(403, "An approved workspace is required")
    doctor = db.get(Doctor, doctor_id)
    if not doctor or not doctor.is_verified or (doctor.verification_status or "").upper() not in APPROVED:
        raise HTTPException(404, "Verified clinician not found")
    return doctor


def _visible_branches(db, actor, doctor_id):
    query = active_schedule_branches(db, doctor_id)
    if actor.role in {"hospital_admin", "branch_admin"}:
        memberships = db.query(OrganizationMembership).filter(
            OrganizationMembership.user_id == actor.id,
            OrganizationMembership.role == ("admin" if actor.role == "hospital_admin" else "branch_admin"),
            OrganizationMembership.status == "ACTIVE",
            OrganizationMembership.is_deleted.is_(False),
        ).all()
        token_scope = db.info.get("account_membership_scope")
        if token_scope and token_scope[0] == actor.id:
            memberships = [entry for entry in memberships if entry.id == token_scope[1]]
        if actor.role == "branch_admin":
            query = query.filter(Branch.id.in_([entry.branch_id for entry in memberships if entry.branch_id]))
        else:
            query = query.filter(Branch.organization_id.in_([entry.organization_id for entry in memberships]))
    return query.order_by(Branch.organization_id, Branch.name, Branch.id).all()


def _read_scope(db, actor, doctor_id, branch_id):
    doctor = _scope_doctor(db, actor, doctor_id)
    if branch_id is None and actor.role in {"doctor", "admin"}:
        return doctor, None
    branches = _visible_branches(db, actor, doctor.user_id)
    if not branches or branch_id is not None and not any(branch.id == branch_id for branch, _ in branches):
        raise HTTPException(403, "This branch schedule is outside your authorised affiliations")
    return doctor, branch_id if branch_id is not None else branches[0][0].id


@router.get("/scopes")
def get_schedule_scopes(doctor_id: int | None = None, db: Session = Depends(get_db),
                        current_user: User = Depends(schedule_viewer)):
    doctor = _scope_doctor(db, current_user, doctor_id)
    branches = _visible_branches(db, current_user, doctor.user_id)
    if not branches and current_user.role in {"hospital_admin", "branch_admin"}:
        raise HTTPException(403, "No active branch affiliation in your workspace")
    return {
        "independent": current_user.role in {"doctor", "admin"},
        "branches": [{"id": branch.id, "name": branch.name, "hospital": org.name} for branch, org in branches],
    }


@router.get("/availability")
def get_availability(doctor_id: int | None = None, branch_id: int | None = None, db: Session = Depends(get_db),
                     current_user: User = Depends(schedule_viewer)):
    doctor, scope_id = _read_scope(db, current_user, doctor_id, branch_id)
    rows = weekly_scope(db, doctor.user_id, scope_id).order_by(
        "day_of_week", "start_time",
    ).all()
    return {
        "branch_id": scope_id,
        "slot_duration_minutes": (rows[0].slot_duration_minutes or 30) if rows else 30,
        "availability": [{"day_of_week": row.day_of_week, "start_time": row.start_time, "end_time": row.end_time}
                         for row in rows],
    }


@router.put("/availability")
def update_availability(payload: AvailabilityPayload, db: Session = Depends(get_db),
                        current_user: User = Depends(doctor_role)):
    doctor = _scope_doctor(db, current_user, None)
    replace_weekly_schedule(db, doctor.user_id, payload.branch_id, payload.slot_duration_minutes, payload.availability)
    return {"message": "Weekly availability updated successfully"}


@router.get("/exceptions")
def get_exceptions(doctor_id: int | None = None, db: Session = Depends(get_db), current_user: User = Depends(schedule_viewer)):
    doctor, _ = _read_scope(db, current_user, doctor_id, None)
    return list_schedule_exceptions(db, doctor.user_id)


def list_schedule_exceptions(db, doctor_id):
    rows = db.query(DoctorAvailabilityException).filter(
        DoctorAvailabilityException.doctor_id == doctor_id, DoctorAvailabilityException.is_deleted.is_(False),
    ).order_by(DoctorAvailabilityException.exception_date, DoctorAvailabilityException.id).all()
    return [{"id": row.id, "exception_date": row.exception_date, "exception_type": row.exception_type,
             "start_time": row.start_time, "end_time": row.end_time, "is_recurring": row.is_recurring,
             "recurrence_pattern": row.recurrence_pattern} for row in rows]


def save_schedule_exception(db, doctor_id, payload):
    reserve_schedule_update(db, doctor_id)
    guard_date_override(db, doctor_id, payload)
    query = db.query(DoctorAvailabilityException).filter(
        DoctorAvailabilityException.doctor_id == doctor_id,
        DoctorAvailabilityException.is_recurring == payload.is_recurring,
        DoctorAvailabilityException.recurrence_pattern == payload.recurrence_pattern,
        DoctorAvailabilityException.is_deleted.is_(False),
    )
    if not payload.is_recurring:
        query = query.filter(DoctorAvailabilityException.exception_date == payload.exception_date)
    row = query.first()
    if row is None:
        row = DoctorAvailabilityException(doctor_id=doctor_id)
        db.add(row)
    values = payload.model_dump(exclude={"exception_date"})
    for key, value in values.items():
        setattr(row, key, value)
    # The existing schema requires a date for recurring rows. Its weekday pattern controls recurrence.
    row.exception_date = payload.exception_date or row.exception_date or get_current_ist_time().date()
    db.commit()
    return row.id


@router.post("/exceptions")
def add_exception(payload: ExceptionPayload, db: Session = Depends(get_db), current_user: User = Depends(doctor_role)):
    doctor = _scope_doctor(db, current_user, None)
    return {"message": "Date override saved successfully", "id": save_schedule_exception(db, doctor.user_id, payload)}


@router.delete("/exceptions/{exception_id}")
def delete_exception(exception_id: int, db: Session = Depends(get_db), current_user: User = Depends(doctor_role)):
    doctor = _scope_doctor(db, current_user, None)
    reserve_schedule_update(db, doctor.user_id)
    row = db.query(DoctorAvailabilityException).filter(
        DoctorAvailabilityException.id == exception_id, DoctorAvailabilityException.doctor_id == doctor.user_id,
        DoctorAvailabilityException.is_deleted.is_(False),
    ).first()
    if not row:
        raise HTTPException(404, "Exception not found")
    db.delete(row)
    db.commit()
    return {"message": "Date override deleted successfully"}
