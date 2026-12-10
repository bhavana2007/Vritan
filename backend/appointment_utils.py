from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot

IST = ZoneInfo("Asia/Kolkata")
STARTABLE_STATUSES = ("Confirmed", "Booked", "Checked-In", "Waiting")
CANCELLABLE_STATUSES = ("Confirmed", "Requested", "Booked")
IN_CONSULTATION_STATUSES = (
    "In Progress", "Consultation Started", "Prescription Generated", "Lab Tests Ordered"
)
MISSABLE_STATUSES = (*STARTABLE_STATUSES, "Requested", "Rescheduled")


def get_current_ist_time() -> datetime:
    return datetime.now(IST)


def slot_time(slot_date: date, time: str) -> datetime | None:
    if not slot_date or not time:
        return None
    for time_format in ("%H:%M", "%I:%M %p"):
        try:
            parsed = datetime.strptime(time, time_format).time()
            return datetime.combine(slot_date, parsed, tzinfo=IST)
        except ValueError:
            continue
    return None


def appointment_slot_end(appointment: Appointment, slot: AppointmentSlot | None) -> datetime | None:
    if not slot or slot.is_deleted or slot.doctor_id != appointment.doctor_id:
        return None
    start = slot_time(slot.date, slot.start_time)
    end = slot_time(slot.date, slot.end_time)
    return end if start and end and start < end else None


def can_start_appointment(appointment: Appointment, slot: AppointmentSlot | None, now: datetime) -> bool:
    end = appointment_slot_end(appointment, slot)
    return bool(appointment.status in STARTABLE_STATUSES and end and end.date() == now.date() and now < end)


def can_cancel_appointment(appointment: Appointment, slot: AppointmentSlot | None, now: datetime) -> bool:
    end = appointment_slot_end(appointment, slot)
    return bool(appointment.status in CANCELLABLE_STATUSES and end and now < end)


def has_eligible_appointment(db: Session, patient_id: int, doctor_id: int) -> bool:
    now = get_current_ist_time()
    appointments = db.query(Appointment, AppointmentSlot).join(
        AppointmentSlot, AppointmentSlot.id == Appointment.slot_id
    ).filter(
        Appointment.patient_id == patient_id,
        Appointment.doctor_id == doctor_id,
        Appointment.is_deleted.is_(False),
        Appointment.status.in_((*STARTABLE_STATUSES, *IN_CONSULTATION_STATUSES)),
        AppointmentSlot.doctor_id == doctor_id,
        AppointmentSlot.is_deleted.is_(False),
        AppointmentSlot.date >= now.date(),
    )
    for appointment, slot in appointments:
        end = appointment_slot_end(appointment, slot)
        if not end:
            continue
        if appointment.status in IN_CONSULTATION_STATUSES:
            if slot.date == now.date():
                return True
        elif now < end:
            return True
    return False


def sync_appointment_status(db: Session, appointment: Appointment, slot: AppointmentSlot | None) -> bool:
    """Persist a missed appointment without overwriting a concurrent transition."""
    if appointment.status not in MISSABLE_STATUSES:
        return False
    end = appointment_slot_end(appointment, slot)
    if not end or get_current_ist_time() < end:
        return False

    changed = db.query(Appointment).filter(
        Appointment.id == appointment.id,
        Appointment.status == appointment.status,
        Appointment.is_deleted.is_(False),
    ).update({Appointment.status: "Missed"}, synchronize_session=False)
    if changed:
        db.refresh(appointment)
    return bool(changed)
