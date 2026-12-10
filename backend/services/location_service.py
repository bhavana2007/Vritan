"""Healthcare location validation, Google Maps URL generation, and appointment location-change safety."""

from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import Any, Optional
from urllib.parse import quote_plus

from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot
from appointment_utils import get_current_ist_time
from models import Doctor, Laboratory, Patient, User
from notification_models import Notification
from org_models import Branch, Department, Organization
from pharmacy_models import Pharmacy


ACTIVE_LOCATION_CHANGE_STATUSES = (
    "Requested",
    "Confirmed",
    "Booked",
    "Rescheduled",
    "Checked-In",
    "Waiting",
)


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def validate_coordinates(latitude: Any, longitude: Any) -> tuple[Optional[float], Optional[float]]:
    """Strictly validate geographic coordinates when provided; reject invalid or (0, 0) pairs."""
    lat_empty = latitude is None or str(latitude).strip() == ""
    lng_empty = longitude is None or str(longitude).strip() == ""
    if lat_empty and lng_empty:
        return None, None
    if lat_empty != lng_empty:
        raise ValueError("Provide both latitude and longitude together.")

    try:
        lat = float(str(latitude).strip())
        lng = float(str(longitude).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Latitude and longitude must be valid decimal numbers.") from exc

    if not (math.isfinite(lat) and math.isfinite(lng)):
        raise ValueError("Latitude and longitude must be finite numbers.")
    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        raise ValueError("Latitude must be between -90 and 90, and longitude between -180 and 180.")
    if abs(lat) < 1e-6 and abs(lng) < 1e-6:
        raise ValueError("Coordinates (0, 0) are invalid.")
    return round(lat, 6), round(lng, 6)


def try_parse_coordinates(latitude: Any, longitude: Any) -> tuple[Optional[float], Optional[float]]:
    """Non-throwing coordinate parser for read paths; returns (None, None) on missing/invalid data."""
    try:
        return validate_coordinates(latitude, longitude)
    except ValueError:
        return None, None


def validate_pincode(pincode: Optional[str]) -> Optional[str]:
    if pincode is None or str(pincode).strip() == "":
        return None
    cleaned = str(pincode).strip()
    if not re.fullmatch(r"\d{6}", cleaned):
        raise ValueError("Pincode must be a 6-digit Indian postal code.")
    return cleaned


def format_full_address(
    *,
    name: Optional[str] = None,
    address: Optional[str] = None,
    landmark: Optional[str] = None,
    city: Optional[str] = None,
    district: Optional[str] = None,
    state: Optional[str] = None,
    pincode: Optional[str] = None,
) -> str:
    parts = [p.strip() for p in (address, landmark, city, district, state, pincode) if p and str(p).strip()]
    deduped: list[str] = []
    seen: set[str] = set()
    for part in parts:
        key = part.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(part)
    if deduped:
        return ", ".join(deduped)
    return (name or "").strip()


def build_google_maps_urls(
    *,
    name: Optional[str] = None,
    address: Optional[str] = None,
    landmark: Optional[str] = None,
    city: Optional[str] = None,
    district: Optional[str] = None,
    state: Optional[str] = None,
    pincode: Optional[str] = None,
    latitude: Any = None,
    longitude: Any = None,
    google_place_id: Optional[str] = None,
    origin_latitude: Any = None,
    origin_longitude: Any = None,
    origin_address: Optional[str] = None,
) -> dict[str, Any]:
    """Build free, privacy-safe Google Maps URLs (no API billing, no patient PHI)."""
    lat, lng = try_parse_coordinates(latitude, longitude)
    place_id = (google_place_id or "").strip() or None
    formatted_address = format_full_address(
        name=name,
        address=address,
        landmark=landmark,
        city=city,
        district=district,
        state=state,
        pincode=pincode,
    )

    origin_param = ""
    o_lat, o_lng = try_parse_coordinates(origin_latitude, origin_longitude)
    if o_lat is not None and o_lng is not None:
        origin_param = f"&origin={o_lat},{o_lng}"
    elif origin_address and origin_address.strip():
        origin_param = f"&origin={quote_plus(origin_address.strip())}"

    if lat is not None and lng is not None:
        coord_str = f"{lat},{lng}"
        place_view = f"&query_place_id={quote_plus(place_id)}" if place_id else ""
        place_dir = f"&destination_place_id={quote_plus(place_id)}" if place_id else ""
        view_url = f"https://www.google.com/maps/search/?api=1&query={coord_str}{place_view}"
        directions_url = (
            f"https://www.google.com/maps/dir/?api=1&destination={coord_str}"
            f"{place_dir}{origin_param}&travelmode=driving"
        )
        return {
            "has_coordinates": True,
            "coordinate_warning": None,
            "view_url": view_url,
            "directions_url": directions_url,
            "navigate_url": directions_url,
        }

    search_text = ", ".join(p for p in (name, formatted_address) if p and p.strip()) or "India"
    if formatted_address and name and name.lower() in formatted_address.lower():
        search_text = formatted_address
    encoded = quote_plus(search_text)
    view_url = f"https://www.google.com/maps/search/?api=1&query={encoded}"
    directions_url = f"https://www.google.com/maps/dir/?api=1&destination={encoded}{origin_param}&travelmode=driving"
    return {
        "has_coordinates": False,
        "coordinate_warning": (
            "Exact coordinates are unavailable; using address-based map search. "
            "Verify the landmark and building entrance before travelling."
        ),
        "view_url": view_url,
        "directions_url": directions_url,
        "navigate_url": directions_url,
    }


def build_location_payload(
    *,
    location_name: Optional[str] = None,
    branch_name: Optional[str] = None,
    department_name: Optional[str] = None,
    address: Optional[str] = None,
    city: Optional[str] = None,
    district: Optional[str] = None,
    state: Optional[str] = None,
    pincode: Optional[str] = None,
    landmark: Optional[str] = None,
    latitude: Any = None,
    longitude: Any = None,
    google_place_id: Optional[str] = None,
    location_verified: bool = False,
    location_verification_status: Optional[str] = None,
    location_updated_at: Optional[datetime] = None,
    origin_latitude: Any = None,
    origin_longitude: Any = None,
    origin_address: Optional[str] = None,
) -> dict[str, Any]:
    lat, lng = try_parse_coordinates(latitude, longitude)
    urls = build_google_maps_urls(
        name=branch_name or location_name,
        address=address,
        landmark=landmark,
        city=city,
        district=district,
        state=state,
        pincode=pincode,
        latitude=lat,
        longitude=lng,
        google_place_id=google_place_id,
        origin_latitude=origin_latitude,
        origin_longitude=origin_longitude,
        origin_address=origin_address,
    )
    return {
        "location_name": location_name,
        "branch_name": branch_name,
        "department_name": department_name,
        "address": address,
        "full_address": format_full_address(
            name=location_name,
            address=address,
            landmark=landmark,
            city=city,
            district=district,
            state=state,
            pincode=pincode,
        ),
        "city": city,
        "district": district,
        "state": state,
        "pincode": pincode,
        "landmark": landmark,
        "latitude": str(lat) if lat is not None else None,
        "longitude": str(lng) if lng is not None else None,
        "google_place_id": (google_place_id or "").strip() or None,
        "location_verified": bool(location_verified),
        "location_verification_status": location_verification_status or ("VERIFIED" if location_verified else "UNVERIFIED"),
        "location_updated_at": location_updated_at.isoformat() + "Z" if location_updated_at else None,
        **urls,
    }


def branch_location_payload(branch: Branch, org: Optional[Organization] = None, department_name: Optional[str] = None) -> dict[str, Any]:
    org = org or branch.organization
    return build_location_payload(
        location_name=org.name if org else branch.name,
        branch_name=branch.name,
        department_name=department_name,
        address=branch.address or (org.address if org else None),
        city=branch.city or (org.city if org else None),
        district=branch.district or (org.district if org else None),
        state=branch.state or (org.state if org else None),
        pincode=branch.pincode or (org.pincode if org else None),
        landmark=branch.landmark,
        latitude=branch.latitude if branch.latitude is not None else (org.latitude if org else None),
        longitude=branch.longitude if branch.longitude is not None else (org.longitude if org else None),
        google_place_id=branch.google_place_id,
        location_verified=bool(branch.location_verified),
        location_verification_status=branch.location_verification_status,
        location_updated_at=branch.location_updated_at or branch.updated_at,
    )


def doctor_clinic_location_payload(doctor: Doctor) -> dict[str, Any]:
    """Professional clinic consultation location only (never private residential addresses)."""
    return build_location_payload(
        location_name=doctor.clinic_name or f"Dr. {doctor.full_name} Clinic",
        branch_name=doctor.clinic_name or "Independent Clinic",
        department_name=doctor.specialization,
        address=doctor.clinic_address,
        city=doctor.clinic_city,
        district=doctor.clinic_district,
        state=doctor.clinic_state,
        pincode=doctor.clinic_pin_code,
        landmark=doctor.clinic_landmark,
        latitude=doctor.clinic_latitude,
        longitude=doctor.clinic_longitude,
        google_place_id=doctor.clinic_google_place_id,
        location_verified=bool(doctor.clinic_location_verified),
        location_verification_status=doctor.clinic_location_verification_status,
        location_updated_at=doctor.clinic_location_updated_at,
    )


def pharmacy_location_payload(pharmacy: Pharmacy) -> dict[str, Any]:
    return build_location_payload(
        location_name=pharmacy.name,
        branch_name=pharmacy.store_type or "Pharmacy",
        address=pharmacy.address,
        city=pharmacy.city,
        district=pharmacy.district,
        state=pharmacy.state,
        pincode=pharmacy.pincode,
        landmark=pharmacy.landmark,
        latitude=pharmacy.latitude,
        longitude=pharmacy.longitude,
        google_place_id=pharmacy.google_place_id,
        location_verified=bool(pharmacy.location_verified),
        location_verification_status="VERIFIED" if pharmacy.location_verified else "UNVERIFIED",
        location_updated_at=pharmacy.location_updated_at or pharmacy.updated_at,
    )


def laboratory_location_payload(lab: Laboratory) -> dict[str, Any]:
    return build_location_payload(
        location_name=lab.name,
        branch_name="Diagnostic Laboratory",
        address=lab.address,
        city=lab.city,
        district=lab.district,
        state=lab.state,
        pincode=lab.pincode,
        landmark=lab.landmark,
        latitude=lab.latitude,
        longitude=lab.longitude,
        google_place_id=lab.google_place_id,
        location_verified=bool(lab.location_verified),
        location_verification_status="VERIFIED" if lab.location_verified else "UNVERIFIED",
        location_updated_at=lab.location_updated_at,
    )


def apply_appointment_location_snapshot(
    db: Session,
    appointment: Appointment,
    *,
    doctor: Optional[Doctor] = None,
    branch: Optional[Branch] = None,
    department: Optional[Department] = None,
) -> None:
    """Capture the exact booked location snapshot on an appointment for historical accuracy."""
    if (appointment.appointment_type or "").lower() == "telemedicine":
        appointment.booked_location_name = "VRITAN Telemedicine"
        appointment.booked_branch_name = "Online Consultation"
        appointment.booked_department_name = department.name if department else (doctor.specialization if doctor else None)
        appointment.booked_address = "Online Video / Voice Consultation"
        appointment.booked_location_verified = True
        appointment.booked_location_updated_at = _utc_now_naive()
        appointment.location_change_status = "NONE"
        return

    if appointment.branch_id and not branch:
        branch = db.get(Branch, appointment.branch_id)
    if appointment.department_id and not department:
        department = db.get(Department, appointment.department_id)
    if not doctor:
        doctor = db.query(Doctor).filter(Doctor.user_id == appointment.doctor_id).first()

    if branch:
        loc = branch_location_payload(branch, department_name=department.name if department else None)
    elif doctor:
        loc = doctor_clinic_location_payload(doctor)
    else:
        return

    appointment.booked_location_name = loc["location_name"]
    appointment.booked_branch_name = loc["branch_name"]
    appointment.booked_department_name = loc["department_name"]
    appointment.booked_address = loc["address"]
    appointment.booked_city = loc["city"]
    appointment.booked_district = loc["district"]
    appointment.booked_state = loc["state"]
    appointment.booked_pincode = loc["pincode"]
    appointment.booked_landmark = loc["landmark"]
    appointment.booked_latitude = loc["latitude"]
    appointment.booked_longitude = loc["longitude"]
    appointment.booked_google_place_id = loc["google_place_id"]
    appointment.booked_location_verified = bool(loc["location_verified"])
    appointment.booked_location_updated_at = _utc_now_naive()
    appointment.location_change_status = "NONE"


def appointment_location_details(db: Session, appointment: Appointment) -> dict[str, Any]:
    """Return booked location snapshot and any unconfirmed location-change warning."""
    if (appointment.appointment_type or "").lower() == "telemedicine":
        return {
            "is_telemedicine": True,
            "location_change_status": appointment.location_change_status or "NONE",
            "location_change_required": False,
            "location_change_notice": None,
            "location": {
                "location_name": appointment.booked_location_name or "VRITAN Telemedicine",
                "branch_name": "Online Consultation",
                "department_name": appointment.booked_department_name,
                "address": "Online Video / Voice Consultation",
                "full_address": "Online Video / Voice Consultation",
                "location_verified": True,
                "location_verification_status": "TELEMEDICINE",
                "has_coordinates": False,
                "coordinate_warning": None,
                "view_url": None,
                "directions_url": None,
                "navigate_url": None,
            },
            "pending_location": None,
        }

    # Resolve current live location for comparison / fallback
    live_loc = None
    if appointment.branch_id:
        branch = db.get(Branch, appointment.branch_id)
        dept = db.get(Department, appointment.department_id) if appointment.department_id else None
        if branch:
            live_loc = branch_location_payload(branch, department_name=dept.name if dept else None)
    else:
        doc = db.query(Doctor).filter(Doctor.user_id == appointment.doctor_id).first()
        if doc:
            live_loc = doctor_clinic_location_payload(doc)

    if appointment.booked_location_name or appointment.booked_address or appointment.booked_latitude:
        booked_loc = build_location_payload(
            location_name=appointment.booked_location_name,
            branch_name=appointment.booked_branch_name,
            department_name=appointment.booked_department_name,
            address=appointment.booked_address,
            city=appointment.booked_city,
            district=appointment.booked_district,
            state=appointment.booked_state,
            pincode=appointment.booked_pincode,
            landmark=appointment.booked_landmark,
            latitude=appointment.booked_latitude,
            longitude=appointment.booked_longitude,
            google_place_id=appointment.booked_google_place_id,
            location_verified=bool(appointment.booked_location_verified),
            location_updated_at=appointment.booked_location_updated_at,
        )
    elif live_loc:
        booked_loc = live_loc
    else:
        booked_loc = build_location_payload(location_name="Consultation Location")

    change_status = appointment.location_change_status or "NONE"
    pending_loc = live_loc if change_status == "PENDING_CONFIRMATION" else None

    return {
        "is_telemedicine": False,
        "location_change_status": change_status,
        "location_change_required": change_status == "PENDING_CONFIRMATION",
        "location_change_notice": appointment.location_change_notice,
        "location": booked_loc,
        "pending_location": pending_loc,
    }


def _flag_appointments_location_changed(
    db: Session,
    appointments: list[Appointment],
    *,
    new_location: dict[str, Any],
) -> int:
    today_ist = get_current_ist_time().date()
    flagged = 0
    now = _utc_now_naive()

    for apt in appointments:
        slot = db.get(AppointmentSlot, apt.slot_id)
        if slot and slot.date and slot.date < today_ist:
            continue
        old_sig = (
            (apt.booked_address or "").strip().lower(),
            (apt.booked_latitude or "").strip(),
            (apt.booked_longitude or "").strip(),
            (apt.booked_city or "").strip().lower(),
        )
        new_sig = (
            (new_location.get("address") or "").strip().lower(),
            (new_location.get("latitude") or "").strip(),
            (new_location.get("longitude") or "").strip(),
            (new_location.get("city") or "").strip().lower(),
        )
        if not any(old_sig) or old_sig == new_sig:
            continue

        apt.location_change_status = "PENDING_CONFIRMATION"
        apt.location_changed_at = now
        old_display = apt.booked_address or apt.booked_city or "previously booked location"
        new_display = new_location.get("full_address") or new_location.get("address") or "updated location"
        apt.location_change_notice = (
            f"Consultation location changed from '{old_display}' to '{new_display}'. "
            "Please confirm the updated location before travelling."
        )
        flagged += 1

        patient = db.get(Patient, apt.patient_id)
        if patient and patient.user_id:
            db.add(
                Notification(
                    user_id=patient.user_id,
                    recipient_user_id=patient.user_id,
                    recipient_role="patient",
                    title="Appointment Location Changed — Confirmation Required",
                    message=apt.location_change_notice,
                    priority="High",
                    category="Appointment",
                    type="warning",
                    source_module="appointments",
                    entity_uid=str(apt.appointment_uid),
                    action_url="/dashboard/appointments?tab=manage",
                    channels_supported=["in-app"],
                )
            )
    return flagged


def notify_location_change_for_branch(db: Session, branch: Branch) -> int:
    apts = (
        db.query(Appointment)
        .filter(
            Appointment.branch_id == branch.id,
            Appointment.is_deleted.is_(False),
            Appointment.status.in_(ACTIVE_LOCATION_CHANGE_STATUSES),
        )
        .all()
    )
    if not apts:
        return 0
    return _flag_appointments_location_changed(db, apts, new_location=branch_location_payload(branch))


def notify_location_change_for_clinic(db: Session, doctor: Doctor) -> int:
    apts = (
        db.query(Appointment)
        .filter(
            Appointment.doctor_id == doctor.user_id,
            Appointment.branch_id.is_(None),
            Appointment.appointment_type == "Independent Clinic",
            Appointment.is_deleted.is_(False),
            Appointment.status.in_(ACTIVE_LOCATION_CHANGE_STATUSES),
        )
        .all()
    )
    if not apts:
        return 0
    return _flag_appointments_location_changed(db, apts, new_location=doctor_clinic_location_payload(doctor))
