from fastapi import APIRouter, Body, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session
from typing import Any, Dict, List, Optional, Union
from datetime import datetime, date, timedelta, timezone
from pydantic import BaseModel
import logging
import json
import uuid

from appointment_utils import (
    IN_CONSULTATION_STATUSES,
    can_start_appointment,
    get_current_ist_time,
    slot_time,
    sync_appointment_status,
)
from database import get_db
from models import Appointment, User, Doctor, Patient, Branch, Department, DoctorAvailability, AppointmentSlot, AppointmentSlotLock
from security import get_current_user
from services.clinician_schedule import ensure_slot_clear, override_allows, schedule_override, schedule_viewer
from surveillance_models import ConsultationCompletionOutbox, ConsultationReport

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/appointments", tags=["Appointments"])
NON_BLOCKING_APPOINTMENT_STATUSES = ("Cancelled", "Missed")

def require_role(allowed_roles: List[str]):
    def role_checker(current_user: User = Depends(get_current_user)):
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action"
            )
        return current_user
    return role_checker


class LockSlotPayload(BaseModel):
    doctor_id: int
    date: date
    start_time: str
    branch_id: Optional[int] = None


@router.get("/slots")
def get_available_slots(
    doctor_id: int,
    date: date,
    db: Session = Depends(get_db),
    current_user: User = Depends(schedule_viewer),
    branch_id: int | None = None,
    scope: str | None = None,
):
    """
    Dynamically generates bookable slots based on doctor availability, exceptions, and existing bookings.
    """
    # 0. RBAC Validation for Hospital Admin
    if current_user.role in {"hospital_admin", "branch_admin"}:
        from routers.doctor_schedule import _read_scope

        _, branch_id = _read_scope(db, current_user, doctor_id, branch_id)
        scope = "branch"

    # 1. Fetch weekly schedule for the given day of week (0=Monday)
    day_of_week = date.weekday()
    schedule = db.query(DoctorAvailability).filter(
        DoctorAvailability.doctor_id == doctor_id,
        DoctorAvailability.day_of_week == day_of_week,
        DoctorAvailability.is_deleted.is_(False),
    )
    if branch_id is not None or scope == "independent":
        schedule = schedule.filter(DoctorAvailability.branch_id == branch_id)
    availabilities = schedule.all()

    # 2. Fetch exceptions for the given date
    exception = schedule_override(db, doctor_id, date)
    if exception and exception.exception_type != "Partial":
        return []

    # Determine base intervals
    base_intervals = []
    for period in availabilities:
        base_intervals.append({
            "start": period.start_time, "end": period.end_time, "duration": period.slot_duration_minutes,
            "branch_id": period.branch_id,
        })

    if not base_intervals:
        return []

    # Generate all possible slots
    all_slots = []
    for interval in base_intervals:
        duration = interval["duration"] or 30
        curr = datetime.strptime(interval["start"], "%H:%M")
        end_time = datetime.strptime(interval["end"], "%H:%M")
        
        while curr + timedelta(minutes=duration) <= end_time:
            slot_start = curr.strftime("%H:%M")
            slot_end = (curr + timedelta(minutes=duration)).strftime("%H:%M")
            if not override_allows(exception, slot_start, slot_end):
                curr += timedelta(minutes=duration)
                continue
            
            # Format time like "09:00 AM" for frontend compatibility
            time_formatted = curr.strftime("%I:%M %p")
            
            all_slots.append({
                "time": time_formatted,
                "start_time": slot_start,
                "end_time": slot_end,
                "available": True,
                "id": f"temp-{slot_start}",
                "branch_id": interval["branch_id"],
            })
            curr += timedelta(minutes=duration)

    now_ist = get_current_ist_time()
    today_ist = now_ist.date()
    current_ist_time_str = now_ist.strftime("%H:%M")

    # 3. Check existing locks and bookings
    # Need to find existing AppointmentSlot for this doctor/date
    db_slots = db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == doctor_id,
        AppointmentSlot.date == date,
        AppointmentSlot.is_deleted.is_(False),
    ).all()
    
    db_slot_map = {(slot.branch_id, slot.start_time): slot for slot in db_slots}
    
    # Also check direct appointments just in case
    appointments = db.query(Appointment).filter(
        Appointment.doctor_id == doctor_id,
        Appointment.slot_id.in_(slot.id for slot in db_slots),
        Appointment.is_deleted.is_(False),
        Appointment.status.notin_(NON_BLOCKING_APPOINTMENT_STATUSES),
    ).all()
    booked_slot_ids = {a.slot_id for a in appointments}

    current_time = datetime.utcnow()

    # Update availability
    for s in all_slots:
        # Check if slot is in the past for today
        if date == today_ist and s["start_time"] < current_ist_time_str:
            s["available"] = False

        db_slot = db_slot_map.get((s["branch_id"], s["start_time"]))
        if any((other.status == "BOOKED" or other.id in booked_slot_ids)
               and other.start_time < s["end_time"] and s["start_time"] < other.end_time for other in db_slots):
            s["available"] = False
        if db_slot:
            s["id"] = db_slot.id # Use real ID if exists
            
            # Check if booked
            if db_slot.status == "BOOKED" or db_slot.id in booked_slot_ids:
                s["available"] = False
            elif db_slot.status == "LOCKED":
                # Check if lock expired
                lock = db.query(AppointmentSlotLock).filter(AppointmentSlotLock.slot_id == db_slot.id).first()
                if lock and lock.expires_at > current_time:
                    # If this user holds the lock, they can see it as locked for them
                    # But for now, we just mark it unavailable to others
                    s["available"] = False

    return all_slots


@router.post("/slots/lock")
def lock_slot(
    payload: LockSlotPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(["patient"]))
):
    from dependencies.patient_profile import get_active_patient
    patient = get_active_patient(None, current_user, db)
    from settings import hosted
    doctor = db.query(Doctor.user_id, Doctor.is_verified).filter(Doctor.user_id == payload.doctor_id).with_for_update().first()
    if doctor is None or (hosted() and not doctor.is_verified):
        raise HTTPException(status_code=404, detail="Doctor is unavailable")

    parsed_time = slot_time(payload.date, payload.start_time)
    if not parsed_time:
        raise HTTPException(422, "Enter a valid appointment time")
    db_start_time = parsed_time.strftime("%H:%M")
    selected_branch = payload.branch_id
    legacy_scope = "branch_id" not in payload.model_fields_set
    if legacy_scope:
        options = get_available_slots(payload.doctor_id, payload.date, db, current_user)
        branches = {item["branch_id"] for item in options if item["start_time"] == db_start_time}
        if len(branches) == 1:
            selected_branch = branches.pop()

    # Find or create AppointmentSlot
    db_slot = db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == payload.doctor_id,
        AppointmentSlot.date == payload.date,
        AppointmentSlot.branch_id == selected_branch,
        AppointmentSlot.start_time == db_start_time,
        AppointmentSlot.is_deleted.is_(False),
    ).with_for_update().first()
    
    now_ist = get_current_ist_time()
        
    if payload.date < now_ist.date():
        raise HTTPException(status_code=400, detail="Cannot lock an appointment in the past.")
    elif payload.date == now_ist.date() and db_start_time < now_ist.strftime("%H:%M"):
        raise HTTPException(status_code=400, detail="Cannot lock a past time slot.")

    if not db_slot:
        candidates = get_available_slots(payload.doctor_id, payload.date, db, current_user, selected_branch,
                                         "independent" if selected_branch is None else "branch")
        available = next((item for item in candidates if item["start_time"] == db_start_time and item["available"]), None)
        if available is None:
            raise HTTPException(409, "This time is no longer available at the selected practice")
        db_slot = AppointmentSlot(
            doctor_id=payload.doctor_id,
            branch_id=selected_branch,
            date=payload.date,
            start_time=db_start_time,
            end_time=available["end_time"],
            status="AVAILABLE"
        )
        db.add(db_slot)
        db.flush()

    current_time = datetime.utcnow()

    if db_slot.status == "BOOKED":
        raise HTTPException(status_code=400, detail="Slot is already booked.")
    ensure_slot_clear(db, payload.doctor_id, payload.date, db_slot.start_time, db_slot.end_time, slot_id=db_slot.id)
    
    if db_slot.status == "LOCKED":
        existing_lock = db.query(AppointmentSlotLock).filter(
            AppointmentSlotLock.slot_id == db_slot.id,
        ).with_for_update().first()
        if existing_lock and existing_lock.expires_at > current_time:
            if existing_lock.patient_id != patient.id:
                raise HTTPException(status_code=400, detail="Slot is currently locked by another user.")
            else:
                # Renew lock for current user
                existing_lock.expires_at = current_time + timedelta(minutes=5)
                db.commit()
                return {"message": "Lock renewed", "slot_id": db_slot.id}

    # Acquire lock
    db_slot.status = "LOCKED"
    
    # Delete any stale locks
    db.query(AppointmentSlotLock).filter(AppointmentSlotLock.slot_id == db_slot.id).delete()
    
    new_lock = AppointmentSlotLock(
        slot_id=db_slot.id,
        patient_id=patient.id,
        locked_at=current_time,
        expires_at=current_time + timedelta(minutes=5)
    )
    db.add(new_lock)
    db.commit()
    
    return {"message": "Slot locked successfully", "slot_id": db_slot.id}


class BookAppointmentPayload(BaseModel):
    doctor_id: int
    branch_id: Optional[int] = None
    department_id: Optional[int] = None
    organization_id: Optional[int] = None
    date: str # YYYY-MM-DD
    time: str # 09:00 AM
    slot_id: Optional[Union[int, str]] = None
    appointment_type: Optional[str] = "Physical"


def _parse_booking_start_time(time_value: str) -> str:
    try:
        return datetime.strptime(time_value, "%I:%M %p").strftime("%H:%M")
    except ValueError:
        return time_value


def _resolve_booking_slot(db: Session, payload: BookAppointmentPayload, *, lock: bool = False) -> Optional[AppointmentSlot]:
    query = db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == payload.doctor_id,
        AppointmentSlot.is_deleted.is_(False),
    )
    if lock:
        query = query.with_for_update()
    if payload.slot_id and not str(payload.slot_id).startswith("temp-"):
        try:
            return query.filter(AppointmentSlot.id == int(payload.slot_id)).first()
        except (TypeError, ValueError):
            return None

    db_start_time = _parse_booking_start_time(payload.time)
    return query.filter(
        AppointmentSlot.date == payload.date,
        AppointmentSlot.start_time == db_start_time
    ).first()


def _active_appointment_for_slot(db: Session, slot_id: int) -> Optional[Appointment]:
    return db.query(Appointment).filter(
        Appointment.slot_id == slot_id,
        Appointment.is_deleted.is_(False),
        Appointment.status.notin_(NON_BLOCKING_APPOINTMENT_STATUSES),
    ).first()


def _release_patient_slot_lock(db: Session, slot_id: int, patient_id: Optional[int] = None):
    try:
        lock_query = db.query(AppointmentSlotLock).filter(AppointmentSlotLock.slot_id == slot_id)
        if patient_id is not None:
            lock_query = lock_query.filter(AppointmentSlotLock.patient_id == patient_id)
        lock = lock_query.first()
        if not lock:
            return

        db.delete(lock)
        slot = db.query(AppointmentSlot).filter(AppointmentSlot.id == slot_id).first()
        if slot and slot.status == "LOCKED" and not _active_appointment_for_slot(db, slot_id):
            slot.status = "AVAILABLE"
        db.commit()
    except Exception:
        db.rollback()


def _build_appointment_response(db: Session, appointment: Appointment, slot: AppointmentSlot) -> dict:
    from services.location_service import appointment_location_details

    doctor = db.query(Doctor).filter(Doctor.user_id == appointment.doctor_id).first()
    doctor_name = doctor.full_name if doctor else "Unknown"

    hospital_name = None
    branch_name = None
    if appointment.branch_id:
        branch = db.query(Branch).filter(Branch.id == appointment.branch_id).first()
        if branch:
            branch_name = branch.name
            if branch.organization:
                hospital_name = branch.organization.name

    department_name = None
    if appointment.department_id:
        dept = db.query(Department).filter(Department.id == appointment.department_id).first()
        if dept:
            department_name = dept.name

    loc_details = appointment_location_details(db, appointment)
    return {
        "id": appointment.id,
        "appointment_uid": appointment.appointment_uid,
        "patient_id": appointment.patient_id,
        "doctor_id": appointment.doctor_id,
        "doctor_name": doctor_name,
        "hospital_name": hospital_name or loc_details["location"].get("location_name"),
        "branch_name": branch_name or loc_details["location"].get("branch_name"),
        "department_name": department_name or loc_details["location"].get("department_name"),
        "slot_id": appointment.slot_id,
        "date": slot.date.isoformat() if slot.date else None,
        "start_time": slot.start_time,
        "end_time": slot.end_time,
        "appointment_type": appointment.appointment_type,
        "status": appointment.status,
        "token": appointment.token_number,
        **loc_details,
    }


@router.post("/book", status_code=status.HTTP_201_CREATED)
def book_appointment(
    payload: BookAppointmentPayload,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(["patient"]))
):
    """
    Book a new appointment.
    """
    from dependencies.patient_profile import get_active_patient
    patient = get_active_patient(None, current_user, db)
    
    current_time = datetime.utcnow()

    db.query(Doctor.user_id).filter(Doctor.user_id == payload.doctor_id).with_for_update().first()
    db_slot = _resolve_booking_slot(db, payload, lock=True)

    if not db_slot:
        raise HTTPException(status_code=400, detail="Invalid slot. Please select a slot first.")
    if "branch_id" in payload.model_fields_set and db_slot.branch_id != payload.branch_id:
        raise HTTPException(409, "The slot belongs to a different practice or branch")

    now_ist = get_current_ist_time().replace(second=0, microsecond=0)
    start = slot_time(db_slot.date, db_slot.start_time)
    end = slot_time(db_slot.date, db_slot.end_time)
    if not start or not end or start >= end:
        raise HTTPException(status_code=400, detail="Invalid appointment slot time.")
    if start < now_ist:
        raise HTTPException(status_code=400, detail="Cannot book a past time slot.")

    # Check for existing appointment to prevent duplicate/double-click bookings
    existing = _active_appointment_for_slot(db, db_slot.id)
    
    if existing:
        if existing.patient_id == patient.id:
            # Idempotent return: user already booked this exact slot, treat as success
            response.status_code = status.HTTP_200_OK
            return _build_appointment_response(db, existing, db_slot)
        else:
            raise HTTPException(status_code=409, detail="Slot is already booked.")

    if db_slot.status == "BOOKED":
        raise HTTPException(status_code=409, detail="Slot is already booked.")
    ensure_slot_clear(db, payload.doctor_id, db_slot.date, db_slot.start_time, db_slot.end_time, slot_id=db_slot.id)

    from services.appointment_discovery import check_duplicate_patient_booking

    duplicate = check_duplicate_patient_booking(db, patient.id, payload.doctor_id, db_slot)
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail="You already have an active appointment with this doctor on this date or at this time.",
        )

    if db_slot.status == "LOCKED":
        lock = db.query(AppointmentSlotLock).filter(
            AppointmentSlotLock.slot_id == db_slot.id,
        ).with_for_update().first()
        if not lock or lock.expires_at <= current_time:
            _release_patient_slot_lock(db, db_slot.id)
            raise HTTPException(status_code=409, detail="Slot reservation expired. Please select the slot again.")
        if lock.patient_id != patient.id:
            raise HTTPException(status_code=409, detail="Slot is currently locked by another user.")

    try:
        # Convert slot to booked
        db_slot.status = "BOOKED"

        new_apt = Appointment(
            appointment_uid=f"APT-{uuid.uuid4().hex[:8].upper()}",
            token_number=f"TKN-{uuid.uuid4().hex[:4].upper()}",
            patient_id=patient.id,
            doctor_id=payload.doctor_id,
            branch_id=db_slot.branch_id,
            department_id=payload.department_id,
            slot_id=db_slot.id,
            appointment_type=payload.appointment_type or "Physical",
            status="Confirmed" # Auto confirm for MVP
        )
        
        db.add(new_apt)
        # Remove lock
        db.query(AppointmentSlotLock).filter(AppointmentSlotLock.slot_id == db_slot.id).delete()
        from services.location_service import apply_appointment_location_snapshot
        apply_appointment_location_snapshot(db, new_apt)
        db.flush()
        response_payload = _build_appointment_response(db, new_apt, db_slot)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        _release_patient_slot_lock(db, db_slot.id, patient.id)
        raise HTTPException(
            status_code=500,
            detail="Could not complete appointment booking. Please try again."
        ) from exc
    
    # Notify Patient and Doctor in-app and via email when authorized
    try:
        from notification_models import Notification
        from services.email_service import send_appointment_confirmation_email

        slot_display = f"{db_slot.date} {db_slot.start_time}-{db_slot.end_time}"
        apt_uid = response_payload.get("appointment_uid") or str(new_apt.id)
        doc_obj = db.query(Doctor).filter(Doctor.user_id == db_slot.doctor_id).first()
        doc_user = db.query(User).filter(User.id == db_slot.doctor_id).first()
        doc_name = doc_obj.full_name if doc_obj else "Doctor"
        branch_name = response_payload.get("branch_name") or (doc_obj.hospital if doc_obj else None) or "Clinic / Telemedicine"

        db.add(Notification(
            user_id=current_user.id,
            recipient_user_id=current_user.id,
            recipient_role="patient",
            title="Appointment Confirmed",
            message=f"Your appointment {apt_uid} with Dr. {doc_name} at {branch_name} is confirmed for {slot_display}.",
            priority="Normal",
            category="Appointment",
            type="success",
            source_module="appointments",
            entity_uid=str(apt_uid),
            channels_supported=["in-app", "email"],
        ))
        if doc_user:
            db.add(Notification(
                user_id=doc_user.id,
                recipient_user_id=doc_user.id,
                recipient_role="doctor",
                title="New Appointment Scheduled",
                message=f"Appointment {apt_uid} booked with {patient.full_name} for {slot_display}.",
                priority="Normal",
                category="Appointment",
                type="info",
                source_module="appointments",
                entity_uid=str(apt_uid),
                channels_supported=["in-app", "email"],
            ))
        db.commit()

        if current_user.email:
            send_appointment_confirmation_email(
                to_email=current_user.email,
                recipient_name=patient.full_name,
                appointment_uid=apt_uid,
                doctor_name=doc_name,
                branch_name=branch_name,
                slot_display=slot_display,
                patient_name=patient.full_name,
            )
        if doc_user and doc_user.email:
            send_appointment_confirmation_email(
                to_email=doc_user.email,
                recipient_name=f"Dr. {doc_name}",
                appointment_uid=apt_uid,
                doctor_name=doc_name,
                branch_name=branch_name,
                slot_display=slot_display,
                patient_name=patient.full_name,
            )
    except Exception:
        pass
    
    return response_payload


@router.get("/book/status")
def get_booking_status(
    doctor_id: int,
    date: str,
    time: str,
    slot_id: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(["patient"]))
):
    from dependencies.patient_profile import get_active_patient
    patient = get_active_patient(None, current_user, db)
    payload = BookAppointmentPayload(
        doctor_id=doctor_id,
        date=date,
        time=time,
        slot_id=slot_id
    )
    db_slot = _resolve_booking_slot(db, payload)
    if not db_slot:
        return {"found": False, "appointment": None}

    appointment = db.query(Appointment).filter(
        Appointment.slot_id == db_slot.id,
        Appointment.patient_id == patient.id,
        Appointment.is_deleted.is_(False),
        Appointment.status.notin_(NON_BLOCKING_APPOINTMENT_STATUSES),
    ).first()

    if not appointment:
        return {"found": False, "appointment": None}

    return {
        "found": True,
        "appointment": _build_appointment_response(db, appointment, db_slot)
    }


@router.get("/my-appointments")
def get_my_appointments(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get appointments for the current user (either patient or doctor).
    """
    if current_user.role == "patient":
        from dependencies.patient_profile import get_active_patient
        try:
            patient = get_active_patient(None, current_user, db)
            return db.query(Appointment).filter(
                Appointment.patient_id == patient.id,
                Appointment.is_deleted.is_(False),
            ).all()
        except HTTPException as e:
            raise e
        except Exception:
            raise HTTPException(status_code=404, detail="Active patient profile not found")
        
    elif current_user.role == "doctor":
        # Get doctor id from user id
        doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
        if not doctor:
            raise HTTPException(status_code=404, detail="Doctor profile not found")
            
        from org_models import Organization
        # Return full details for dashboard
        appointments = db.query(Appointment).filter(
            Appointment.doctor_id == doctor.user_id,
            Appointment.is_deleted.is_(False),
        ).all()
        result = []
        has_changes = False
        now = get_current_ist_time()
        
        # Resolve doctor name once
        doctor_name = doctor.full_name if doctor else "Unknown"
        
        for apt in appointments:
            # Need to get slot to know time
            slot = db.query(AppointmentSlot).filter(AppointmentSlot.id == apt.slot_id).first()
            
            # Sync stale appointments
            changed = sync_appointment_status(db, apt, slot)
            if changed:
                has_changes = True
                
            # Resolve hospital and branch
            hospital_name = None
            branch_name = None
            if apt.branch_id:
                branch = db.query(Branch).filter(Branch.id == apt.branch_id).first()
                if branch:
                    branch_name = branch.name
                    org = db.query(Organization).filter(Organization.id == branch.organization_id).first()
                    if org:
                        hospital_name = org.name
                        
            # Resolve department
            department_name = None
            if apt.department_id:
                dept = db.query(Department).filter(Department.id == apt.department_id).first()
                if dept:
                    department_name = dept.name
            
            # Resolve patient
            patient = db.query(Patient).filter(Patient.id == apt.patient_id).first()
            patient_name = patient.full_name if patient else "Unknown"
            patient_uid = patient.patient_uid if patient else None
            
            result.append({
                "id": apt.id,
                "appointment_uid": apt.appointment_uid,
                "patient_id": apt.patient_id,
                "patient_uid": patient_uid,
                "patient_name": patient_name,
                "doctor_id": apt.doctor_id,
                "doctor_name": doctor_name,
                "hospital_name": hospital_name,
                "branch_name": branch_name,
                "department_name": department_name,
                "slot_id": apt.slot_id,
                "date": slot.date if slot else None,
                "start_time": slot.start_time if slot else None,
                "end_time": slot.end_time if slot else None,
                "token": apt.token_number,
                "status": apt.status,
                "can_start": can_start_appointment(apt, slot, now),
                "appointment_type": apt.appointment_type,
                "consultation_mode": apt.consultation_mode
            })
            
        if has_changes:
            db.commit()
            
        return result


def _lock_doctor_appointment(db: Session, appointment_id_or_uid: str, doctor_id: int) -> Appointment:
    try:
        appointment_filter = Appointment.id == int(appointment_id_or_uid)
    except ValueError:
        appointment_filter = Appointment.appointment_uid == appointment_id_or_uid
    apt = db.query(Appointment).filter(
        appointment_filter, Appointment.is_deleted.is_(False)
    ).populate_existing().with_for_update().first()
    if not apt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if apt.doctor_id != doctor_id:
        raise HTTPException(status_code=403, detail="Unauthorized")
    return apt


@router.put("/{appointment_id_or_uid}/start")
def start_appointment(
    appointment_id_or_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(["doctor"]))
):
    apt = _lock_doctor_appointment(db, appointment_id_or_uid, current_user.id)
    if apt.status not in IN_CONSULTATION_STATUSES:
        slot = db.get(AppointmentSlot, apt.slot_id)
        if not can_start_appointment(apt, slot, get_current_ist_time()):
            raise HTTPException(status_code=409, detail="Only an eligible appointment scheduled for today can be started.")
        apt.status = "In Progress"
        db.commit()
    return {"message": "Appointment started successfully."}


class ConsultationReportPayload(BaseModel):
    clinical_description: Optional[str] = None
    clinical_notes: Optional[str] = None
    chief_complaints: Optional[str] = None
    chief_complaint: Optional[str] = None
    symptoms: Optional[Union[List[str], str]] = None
    clinical_observations: Optional[str] = None
    preliminary_diagnosis: Optional[str] = None
    final_diagnosis: Optional[str] = None
    diagnosis: Optional[str] = None
    differential_diagnosis: Optional[str] = None
    prescribed_investigations: Optional[str] = None
    laboratory_findings: Optional[str] = None
    follow_up_recommendations: Optional[str] = None
    follow_up_notes: Optional[str] = None
    clinical_outcome: Optional[str] = None
    probable_exposure_location: Optional[Union[Dict[str, Any], str]] = None
    disease_onset_date: Optional[date] = None
    diagnosis_date: Optional[date] = None
    severity: Optional[str] = None
    change_reason: Optional[str] = None
    prescription_id: Optional[int] = None


def _run_surveillance_hook(
    db: Session,
    apt: Appointment,
    doctor_user_id: int,
    payload: Optional[ConsultationReportPayload],
    *,
    finalize: bool,
    change_reason: Optional[str] = None,
) -> Optional[ConsultationReport]:
    if not payload and not finalize:
        return None
    data = payload.model_dump(exclude_none=True) if payload else {}
    report: Optional[ConsultationReport] = None
    job = None
    try:
        from services.surveillance_pipeline import process_surveillance_job, upsert_consultation_report

        # Stage 1: Durably persist consultation report & queued surveillance job FIRST so jobs cannot be silently lost
        with db.begin_nested():
            report, job = upsert_consultation_report(
                db,
                apt,
                doctor_user_id,
                data,
                finalize=finalize,
                change_reason=change_reason or data.get("change_reason"),
                is_synthetic=False,
                allow_gemini=False,
                process_immediately=False,
            )
        db.commit()

        # Stage 2: Execute extraction & aggregation cleanly in isolated savepoint; any failure leaves durable job for retry
        if job and job.status == "queued":
            try:
                with db.begin_nested():
                    process_surveillance_job(db, job, allow_gemini=False)
                db.commit()
            except Exception as proc_exc:
                log.warning(
                    "Surveillance inline dispatch deferred for retry on appointment %s (job %s): %s",
                    apt.appointment_uid,
                    getattr(job, "id", None),
                    type(proc_exc).__name__,
                )
                try:
                    reloaded_job = db.get(type(job), job.id)
                    if reloaded_job and reloaded_job.status == "processing":
                        reloaded_job.status = "queued"
                        reloaded_job.claim_until = None
                        reloaded_job.last_error = type(proc_exc).__name__
                        db.commit()
                except Exception:
                    db.rollback()
        return report
    except Exception as exc:
        db.rollback()
        log.warning("Surveillance report could not be saved for appointment %s: %s", apt.appointment_uid, type(exc).__name__)
        return None


def _serialize_consultation_report(report: Optional[ConsultationReport], apt: Appointment) -> Dict[str, Any]:
    if not report:
        return {
            "exists": False,
            "appointment_uid": apt.appointment_uid,
            "appointment_status": apt.status,
            "revision_number": 0,
            "is_finalized": False,
        }
    return {
        "exists": True,
        "id": report.id,
        "appointment_uid": apt.appointment_uid,
        "appointment_status": apt.status,
        "clinical_description": report.clinical_description,
        "chief_complaints": report.chief_complaints,
        "symptoms": report.symptoms_json,
        "clinical_observations": report.clinical_observations,
        "preliminary_diagnosis": report.preliminary_diagnosis,
        "final_diagnosis": report.final_diagnosis,
        "differential_diagnosis": report.differential_diagnosis,
        "prescribed_investigations": report.prescribed_investigations,
        "laboratory_findings": report.laboratory_findings,
        "follow_up_recommendations": report.follow_up_recommendations,
        "clinical_outcome": report.clinical_outcome,
        "probable_exposure_location": report.probable_exposure_location,
        "disease_onset_date": report.disease_onset_date.isoformat() if report.disease_onset_date else None,
        "diagnosis_date": report.diagnosis_date.isoformat() if report.diagnosis_date else None,
        "severity": report.severity,
        "is_finalized": bool(report.is_finalized),
        "finalized_at": report.finalized_at.isoformat() if report.finalized_at else None,
        "revision_number": report.revision_number,
    }


@router.get("/{appointment_id_or_uid}/consultation-report")
def get_consultation_report(
    appointment_id_or_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(["doctor"]))
):
    apt = _lock_doctor_appointment(db, appointment_id_or_uid, current_user.id)
    report = db.query(ConsultationReport).filter_by(appointment_id=apt.id).first()
    return _serialize_consultation_report(report, apt)


@router.put("/{appointment_id_or_uid}/consultation-report")
def save_or_revise_consultation_report(
    appointment_id_or_uid: str,
    payload: ConsultationReportPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(["doctor"]))
):
    apt = _lock_doctor_appointment(db, appointment_id_or_uid, current_user.id)
    finalize = apt.status == "Completed"
    report = _run_surveillance_hook(
        db,
        apt,
        current_user.id,
        payload,
        finalize=finalize,
        change_reason=payload.change_reason or ("clinical_correction" if finalize else "draft_saved"),
    )
    if report is None:
        report = db.query(ConsultationReport).filter_by(appointment_id=apt.id).first()
    return _serialize_consultation_report(report, apt)


@router.put("/{appointment_id_or_uid}/complete")
def complete_appointment(
    appointment_id_or_uid: str,
    payload: Optional[ConsultationReportPayload] = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(["doctor"]))
):
    apt = _lock_doctor_appointment(db, appointment_id_or_uid, current_user.id)
    if apt.status == "Completed" and payload is None:
        existing = db.query(ConsultationReport).filter_by(appointment_id=apt.id, is_finalized=True).first()
        if existing or db.get(ConsultationCompletionOutbox, apt.id):
            return {
                "message": "Appointment completed successfully.",
                "consultation_report": _serialize_consultation_report(existing, apt) if existing else None,
            }
    if apt.status != "Completed":
        if apt.status not in IN_CONSULTATION_STATUSES:
            raise HTTPException(status_code=409, detail="Only an appointment in consultation can be completed.")
        apt.status = "Completed"
        apt.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    report = _run_surveillance_hook(
        db,
        apt,
        current_user.id,
        payload,
        finalize=True,
        change_reason="appointment_completed",
    )
    if report is None:
        apt = _lock_doctor_appointment(db, appointment_id_or_uid, current_user.id)
        apt.status = "Completed"
        apt.completed_at = apt.completed_at or datetime.now(timezone.utc).replace(tzinfo=None)
        pending = db.get(ConsultationCompletionOutbox, apt.id)
        if pending is None:
            pending = ConsultationCompletionOutbox(appointment_id=apt.id)
            db.add(pending)
        if payload or not pending.payload_json:
            pending.payload_json = json.dumps(payload.model_dump(mode="json", exclude_none=True) if payload else {})
        db.commit()
    return {
        "message": "Appointment completed successfully.",
        "consultation_report": _serialize_consultation_report(report, apt) if report else None,
    }
