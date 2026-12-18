"""Standardized cascading geography, patient residential snapshot & facility location resolver."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from appointment_models import Appointment
from models import Doctor, Patient
from org_models import Branch, Organization
from surveillance_models import GeoLocation, PatientAddressHistory


DEFAULT_GEO_CATALOG = [
    # Telangana — Hyderabad & Rangareddy
    {"lgd_code": "LGD-TG-HYD-SHK", "country": "India", "state": "Telangana", "state_code": "TG", "district": "Hyderabad", "mandal": "Shaikpet", "locality": "Jubilee Hills", "municipality": "GHMC Ward 95", "pin_code": "500033", "urban_rural": "Urban", "latitude": "17.4326", "longitude": "78.4071"},
    {"lgd_code": "LGD-TG-HYD-KHR", "country": "India", "state": "Telangana", "state_code": "TG", "district": "Hyderabad", "mandal": "Khairatabad", "locality": "Banjara Hills", "municipality": "GHMC Ward 93", "pin_code": "500034", "urban_rural": "Urban", "latitude": "17.4156", "longitude": "78.4347"},
    {"lgd_code": "LGD-TG-HYD-CHM", "country": "India", "state": "Telangana", "state_code": "TG", "district": "Hyderabad", "mandal": "Charminar", "locality": "Moghalpura", "municipality": "GHMC Ward 48", "pin_code": "500002", "urban_rural": "Urban", "latitude": "17.3616", "longitude": "78.4747"},
    {"lgd_code": "LGD-TG-HYD-SRL", "country": "India", "state": "Telangana", "state_code": "TG", "district": "Hyderabad", "mandal": "Serilingampally", "locality": "Gachibowli", "municipality": "GHMC Ward 105", "pin_code": "500032", "urban_rural": "Urban", "latitude": "17.4401", "longitude": "78.3489"},
    {"lgd_code": "LGD-TG-RR-RJN", "country": "India", "state": "Telangana", "state_code": "TG", "district": "Rangareddy", "mandal": "Rajendranagar", "locality": "Attapur", "municipality": "GHMC Rajendranagar Circle", "pin_code": "500048", "urban_rural": "Urban", "latitude": "17.3422", "longitude": "78.4267"},
    {"lgd_code": "LGD-TG-RR-SHM", "country": "India", "state": "Telangana", "state_code": "TG", "district": "Rangareddy", "mandal": "Shamshabad", "locality": "Shamshabad Town", "municipality": "Shamshabad Municipality", "pin_code": "501218", "urban_rural": "Semi-Urban", "latitude": "17.2587", "longitude": "78.3964"},
    # Andhra Pradesh — West Godavari, Krishna, Visakhapatnam
    {"lgd_code": "LGD-AP-WGD-BHV", "country": "India", "state": "Andhra Pradesh", "state_code": "AP", "district": "West Godavari", "mandal": "Bhimavaram", "locality": "Bhimavaram Town", "municipality": "Bhimavaram Municipality Ward 12", "pin_code": "534201", "urban_rural": "Urban", "latitude": "16.5449", "longitude": "81.5212"},
    {"lgd_code": "LGD-AP-WGD-NRS", "country": "India", "state": "Andhra Pradesh", "state_code": "AP", "district": "West Godavari", "mandal": "Narsapur", "locality": "Narsapur", "municipality": "Narsapur Municipality", "pin_code": "534275", "urban_rural": "Semi-Urban", "latitude": "16.4330", "longitude": "81.6966"},
    {"lgd_code": "LGD-AP-KRS-VJW", "country": "India", "state": "Andhra Pradesh", "state_code": "AP", "district": "Krishna", "mandal": "Vijayawada Central", "locality": "Governorpet", "municipality": "VMC Ward 21", "pin_code": "520002", "urban_rural": "Urban", "latitude": "16.5062", "longitude": "80.6480"},
    {"lgd_code": "LGD-AP-KRS-GNV", "country": "India", "state": "Andhra Pradesh", "state_code": "AP", "district": "Krishna", "mandal": "Gannavaram", "locality": "Gannavaram", "municipality": "Gannavaram Gram Panchayat", "pin_code": "521101", "urban_rural": "Rural", "latitude": "16.5409", "longitude": "80.8029"},
    {"lgd_code": "LGD-AP-GNT-EST", "country": "India", "state": "Andhra Pradesh", "state_code": "AP", "district": "Guntur", "mandal": "Guntur East", "locality": "Brodipet", "municipality": "GMC Ward 10", "pin_code": "522002", "urban_rural": "Urban", "latitude": "16.3067", "longitude": "80.4365"},
    {"lgd_code": "LGD-AP-VSP-URB", "country": "India", "state": "Andhra Pradesh", "state_code": "AP", "district": "Visakhapatnam", "mandal": "Visakhapatnam Urban", "locality": "Maharanipeta", "municipality": "GVMC Ward 14", "pin_code": "530002", "urban_rural": "Urban", "latitude": "17.7041", "longitude": "83.3075"},
    {"lgd_code": "LGD-AP-TPT-URB", "country": "India", "state": "Andhra Pradesh", "state_code": "AP", "district": "Tirupati", "mandal": "Tirupati Urban", "locality": "Tirupati", "pin_code": "517501", "urban_rural": "Urban"},
    # Kerala — Kozhikode, Ernakulam
    {"lgd_code": "LGD-KL-KZK-PRB", "country": "India", "state": "Kerala", "state_code": "KL", "district": "Kozhikode", "mandal": "Perambra", "locality": "Changaroath", "municipality": "Perambra Block", "pin_code": "673525", "urban_rural": "Rural", "latitude": "11.5612", "longitude": "75.7521"},
    {"lgd_code": "LGD-KL-KZK-NRT", "country": "India", "state": "Kerala", "state_code": "KL", "district": "Kozhikode", "mandal": "Kozhikode North", "locality": "Medical College Campus", "municipality": "Kozhikode Corp Ward 29", "pin_code": "673008", "urban_rural": "Urban", "latitude": "11.2725", "longitude": "75.8371"},
    {"lgd_code": "LGD-KL-ERN-KCH", "country": "India", "state": "Kerala", "state_code": "KL", "district": "Ernakulam", "mandal": "Kochi", "locality": "Edappally", "municipality": "Kochi Corp Ward 38", "pin_code": "682024", "urban_rural": "Urban", "latitude": "10.0261", "longitude": "76.3125"},
    # Other Major Hubs
    {"lgd_code": "LGD-KA-BLR-EST", "country": "India", "state": "Karnataka", "state_code": "KA", "district": "Bengaluru Urban", "mandal": "Bengaluru East", "locality": "Whitefield", "municipality": "BBMP Ward 84", "pin_code": "560066", "urban_rural": "Urban", "latitude": "12.9698", "longitude": "77.7499"},
    {"lgd_code": "LGD-MH-MUM-AND", "country": "India", "state": "Maharashtra", "state_code": "MH", "district": "Mumbai", "mandal": "Andheri", "locality": "Andheri West", "municipality": "BMC K-West Ward", "pin_code": "400053", "urban_rural": "Urban", "latitude": "19.1364", "longitude": "72.8296"},
    {"lgd_code": "LGD-TN-CHN-ADY", "country": "India", "state": "Tamil Nadu", "state_code": "TN", "district": "Chennai", "mandal": "Adyar", "locality": "Guindy", "municipality": "GCC Zone 13", "pin_code": "600032", "urban_rural": "Urban", "latitude": "13.0068", "longitude": "80.2206"},
    {"lgd_code": "LGD-DL-NDL-CHK", "country": "India", "state": "Delhi", "state_code": "DL", "district": "New Delhi", "mandal": "Chanakyapuri", "locality": "AIIMS Enclave", "municipality": "NDMC Ward 4", "pin_code": "110029", "urban_rural": "Urban", "latitude": "28.5672", "longitude": "77.2100"},
    {"lgd_code": "LGD-WB-KOL-BLG", "country": "India", "state": "West Bengal", "state_code": "WB", "district": "Kolkata", "mandal": "Ballygunge", "locality": "Park Circus", "municipality": "KMC Ward 64", "pin_code": "700017", "urban_rural": "Urban", "latitude": "22.5414", "longitude": "88.3665"},
]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _clean(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip()
    return text or None


def ensure_geo_catalog(db: Session) -> int:
    existing_codes = {row[0] for row in db.query(GeoLocation.lgd_code).all()}
    added = 0
    for item in DEFAULT_GEO_CATALOG:
        if item["lgd_code"] not in existing_codes:
            db.add(GeoLocation(**item))
            added += 1
    if added:
        db.flush()
    return added


def match_geo_location(
    db: Session,
    *,
    geo_location_id: int | None = None,
    state: str | None = None,
    district: str | None = None,
    mandal: str | None = None,
    pin_code: str | None = None,
) -> GeoLocation | None:
    if geo_location_id:
        row = db.get(GeoLocation, geo_location_id)
        if row:
            return row
    ensure_geo_catalog(db)
    s = _clean(state)
    d = _clean(district)
    m = _clean(mandal)
    p = _clean(pin_code)
    if s and d and m:
        row = db.query(GeoLocation).filter(
            func.lower(GeoLocation.state) == s.lower(),
            func.lower(GeoLocation.district) == d.lower(),
            func.lower(GeoLocation.mandal) == m.lower(),
        ).first()
        if row:
            return row
    if p:
        row = db.query(GeoLocation).filter(GeoLocation.pin_code == p).first()
        if row and (not s or row.state.lower() == s.lower()):
            return row
    if s and d:
        row = db.query(GeoLocation).filter(
            func.lower(GeoLocation.state) == s.lower(),
            func.lower(GeoLocation.district) == d.lower(),
        ).first()
        if row:
            return row
    return None


def get_geo_hierarchy(
    db: Session,
    *,
    country: str | None = None,
    state: str | None = None,
    district: str | None = None,
    mandal: str | None = None,
) -> dict[str, Any]:
    ensure_geo_catalog(db)
    rows = db.query(GeoLocation).all()
    if country:
        rows = [r for r in rows if r.country.lower() == country.strip().lower()]
    countries = sorted({r.country for r in rows}) or ["India"]
    states = sorted({r.state for r in rows})
    if state:
        rows = [r for r in rows if r.state.lower() == state.strip().lower()]
    districts = sorted({r.district for r in rows})
    if district:
        rows = [r for r in rows if r.district.lower() == district.strip().lower()]
    mandals = sorted({r.mandal for r in rows})
    if mandal:
        rows = [r for r in rows if r.mandal.lower() == mandal.strip().lower()]
    localities = [
        {
            "id": r.id,
            "lgd_code": r.lgd_code,
            "locality": r.locality,
            "municipality": r.municipality,
            "pin_code": r.pin_code,
            "urban_rural": r.urban_rural,
            "mandal": r.mandal,
            "district": r.district,
            "state": r.state,
            "country": r.country,
        }
        for r in sorted(rows, key=lambda item: (item.state, item.district, item.mandal, item.locality))
    ]
    return {
        "countries": countries,
        "states": states,
        "districts": districts,
        "mandals": mandals,
        "localities": localities,
    }


def record_patient_address_change(
    db: Session,
    patient: Patient,
    *,
    country: str | None = None,
    state: str | None = None,
    district: str | None = None,
    mandal: str | None = None,
    city: str | None = None,
    municipality: str | None = None,
    ward: str | None = None,
    pin_code: str | None = None,
    address_line: str | None = None,
    urban_rural: str | None = None,
    geo_location_id: int | None = None,
    updated_by_user_id: int | None = None,
    effective_from: datetime | None = None,
) -> PatientAddressHistory:
    """Persist structured address fields on Patient and append an immutable history entry."""
    now = effective_from or _utc_now()
    geo = match_geo_location(
        db,
        geo_location_id=geo_location_id,
        state=state or patient.state,
        district=district or patient.district,
        mandal=mandal or patient.mandal,
        pin_code=pin_code or patient.pin_code,
    )
    resolved_country = _clean(country) or (geo.country if geo else None) or _clean(patient.country) or "India"
    resolved_state = _clean(state) or (geo.state if geo and state is None and geo_location_id else _clean(patient.state))
    resolved_district = _clean(district) or (geo.district if geo and district is None and geo_location_id else _clean(patient.district))
    resolved_mandal = _clean(mandal) or (geo.mandal if geo and mandal is None and geo_location_id else _clean(patient.mandal))
    resolved_city = _clean(city) or (geo.locality if geo and city is None and geo_location_id else _clean(patient.city))
    resolved_muni = _clean(municipality) or (geo.municipality if geo and municipality is None and geo_location_id else _clean(patient.municipality))
    resolved_ward = _clean(ward) or _clean(getattr(patient, "ward", None))
    resolved_pin = _clean(pin_code) or (geo.pin_code if geo and pin_code is None and geo_location_id else _clean(patient.pin_code))
    resolved_addr = _clean(address_line) if address_line is not None else _clean(patient.address)
    resolved_ur = _clean(urban_rural) or (geo.urban_rural if geo else _clean(patient.urban_rural))

    if geo and resolved_state and resolved_district:
        verification = "VERIFIED"
        verified_flag = True
    elif resolved_state and resolved_district:
        verification = "UNMAPPED_STANDARD" if not resolved_mandal else "PENDING_VERIFICATION"
        verified_flag = False
    else:
        verification = "UNKNOWN"
        verified_flag = False

    # Close prior active snapshot(s) cleanly
    open_rows = (
        db.query(PatientAddressHistory)
        .filter(PatientAddressHistory.patient_id == patient.id, PatientAddressHistory.effective_to.is_(None))
        .all()
    )
    for row in open_rows:
        row.effective_to = now

    patient.country = resolved_country
    patient.state = resolved_state
    patient.district = resolved_district
    patient.mandal = resolved_mandal
    patient.city = resolved_city
    patient.municipality = resolved_muni
    patient.ward = resolved_ward
    patient.pin_code = resolved_pin
    if address_line is not None:
        patient.address = resolved_addr
    patient.urban_rural = resolved_ur
    patient.geo_location_id = geo.id if geo else None
    patient.address_verified = verified_flag
    patient.address_verification_status = verification
    patient.address_updated_at = now

    entry = PatientAddressHistory(
        patient_id=patient.id,
        geo_location_id=geo.id if geo else None,
        country=resolved_country,
        state=resolved_state,
        district=resolved_district,
        mandal=resolved_mandal,
        city=resolved_city,
        municipality=resolved_muni,
        ward=resolved_ward,
        pin_code=resolved_pin,
        address_line=resolved_addr,
        verification_status=verification,
        effective_from=now,
        effective_to=None,
        updated_by_user_id=updated_by_user_id,
    )
    db.add(entry)
    db.flush()
    return entry


def resolve_patient_residential_snapshot(
    db: Session,
    patient: Patient | None,
    *,
    at_time: datetime | None = None,
) -> dict[str, Any]:
    """Resolve patient residential geography at `at_time` without inferring missing address fields."""
    if not patient:
        return {
            "geo_id": None, "country": "India", "state": "Unknown", "district": "Unknown",
            "mandal": "Unknown", "locality": None, "municipality": None, "pin_code": None,
            "geo_status": "unknown",
        }

    ref_time = at_time or _utc_now()
    history = (
        db.query(PatientAddressHistory)
        .filter(
            PatientAddressHistory.patient_id == patient.id,
            PatientAddressHistory.effective_from <= ref_time,
        )
        .order_by(PatientAddressHistory.effective_from.desc(), PatientAddressHistory.id.desc())
        .all()
    )
    chosen = next(
        (h for h in history if h.effective_to is None or h.effective_to > ref_time),
        None,
    )
    if chosen:
        country = _clean(chosen.country) or "India"
        state = _clean(chosen.state)
        district = _clean(chosen.district)
        mandal = _clean(chosen.mandal)
        locality = _clean(chosen.city)
        muni = _clean(chosen.municipality) or _clean(chosen.ward)
        pin = _clean(chosen.pin_code)
        geo_id = chosen.geo_location_id
    else:
        country = _clean(patient.country) or "India"
        state = _clean(patient.state)
        district = _clean(patient.district)
        mandal = _clean(patient.mandal)
        locality = _clean(patient.city)
        muni = _clean(patient.municipality) or _clean(getattr(patient, "ward", None))
        pin = _clean(patient.pin_code)
        geo_id = getattr(patient, "geo_location_id", None)

    geo = match_geo_location(
        db,
        geo_location_id=geo_id,
        state=state,
        district=district,
        mandal=mandal,
        pin_code=pin if (state or district) else None,
    )
    if not state or not district:
        return {
            "geo_id": None,
            "country": country,
            "state": "Unknown",
            "district": "Unknown",
            "mandal": mandal or "Unknown",
            "locality": locality,
            "municipality": muni,
            "pin_code": pin,
            "geo_status": "unknown" if not (state or district or pin) else "pending_verification",
        }
    return {
        "geo_id": geo.id if geo else None,
        "country": country,
        "state": geo.state if geo and state.lower() == geo.state.lower() else state,
        "district": geo.district if geo and district.lower() == geo.district.lower() else district,
        "mandal": (geo.mandal if geo and mandal and mandal.lower() == geo.mandal.lower() else mandal) or "Unknown",
        "locality": locality or (geo.locality if geo and mandal else None),
        "municipality": muni,
        "pin_code": pin,
        "geo_status": "mapped" if (geo or mandal) else "pending_verification",
    }


def resolve_treatment_facility_snapshot(
    db: Session,
    appointment: Appointment | None,
    doctor_id: int | None = None,
) -> dict[str, Any]:
    """
    Resolve actual treatment facility snapshot from appointment branch OR independent doctor clinic,
    distinguishing teleconsultation mode cleanly and preserving booked location snapshots.
    """
    branch: Branch | None = None
    org: Organization | None = None
    doc: Doctor | None = None

    effective_doctor_id = appointment.doctor_id if appointment else doctor_id
    if appointment and appointment.branch_id:
        branch = db.get(Branch, appointment.branch_id)
        if branch:
            org = db.get(Organization, branch.organization_id)
    if effective_doctor_id:
        doc = db.query(Doctor).filter(Doctor.user_id == effective_doctor_id).first()

    is_tele = bool(
        appointment
        and (
            (appointment.consultation_mode or "").lower() in {"video", "audio"}
            or (appointment.appointment_type or "").lower() == "telemedicine"
        )
    )

    # Prefer immutable appointment booked_* snapshot first if state+district were frozen at booking
    if appointment and (_clean(appointment.booked_state) or _clean(appointment.booked_district)):
        state = _clean(appointment.booked_state) or "Unknown"
        district = _clean(appointment.booked_district) or "Unknown"
        city = _clean(appointment.booked_city)
        pin = _clean(appointment.booked_pincode)
        geo = match_geo_location(db, state=state, district=district, mandal=None, pin_code=pin)
        return {
            "org_id": org.id if org else None,
            "branch_id": branch.id if branch else None,
            "facility_name": _clean(appointment.booked_location_name)
            or (f"{org.name} - {branch.name}" if org and branch else _clean(doc.clinic_name if doc else None) or "Clinic"),
            "is_independent_clinic": branch is None,
            "is_teleconsultation": is_tele,
            "country": "India",
            "state": state,
            "district": district,
            "mandal": _clean(branch.mandal if hasattr(branch, "mandal") else None) or (geo.mandal if geo else None) or _clean(doc.clinic_mandal if not branch and doc else None) or city or "Unknown",
            "locality": city,
            "pin_code": pin,
            "latitude": _clean(appointment.booked_latitude),
            "longitude": _clean(appointment.booked_longitude),
            "geo_status": "mapped" if state != "Unknown" and district != "Unknown" else "pending_verification",
        }

    # Next use actual hospital branch location (NOT org HQ unless branch fields absent)
    if branch is not None:
        state = _clean(branch.state) or (_clean(org.state) if org and not _clean(branch.city) else None)
        district = _clean(branch.district) or (_clean(org.district) if org and not _clean(branch.city) else None)
        city = _clean(branch.city) or (_clean(org.city) if org and not _clean(branch.state) else None)
        pin = _clean(branch.pincode)
        geo = match_geo_location(db, state=state, district=district, pin_code=pin)
        if not state and geo:
            state = geo.state
        if not district and geo:
            district = geo.district
        return {
            "org_id": org.id if org else branch.organization_id,
            "branch_id": branch.id,
            "facility_name": f"{org.name} - {branch.name}" if org else branch.name,
            "is_independent_clinic": False,
            "is_teleconsultation": is_tele,
            "country": (org.country if org else None) or "India",
            "state": state or "Unknown",
            "district": district or "Unknown",
            "mandal": (geo.mandal if geo else None) or city or "Unknown",
            "locality": city,
            "pin_code": pin,
            "latitude": _clean(branch.latitude),
            "longitude": _clean(branch.longitude),
            "geo_status": "mapped" if state and district else "unknown",
        }

    # Independent doctor clinic
    if doc is not None:
        state = _clean(doc.clinic_state)
        district = _clean(doc.clinic_district)
        mandal = _clean(doc.clinic_mandal)
        city = _clean(doc.clinic_city)
        pin = _clean(doc.clinic_pin_code)
        geo = match_geo_location(db, state=state, district=district, mandal=mandal, pin_code=pin)
        return {
            "org_id": None,
            "branch_id": None,
            "facility_name": _clean(doc.clinic_name) or _clean(doc.hospital) or f"Dr. {doc.full_name} Clinic",
            "is_independent_clinic": True,
            "is_teleconsultation": is_tele,
            "country": "India",
            "state": state or "Unknown",
            "district": district or "Unknown",
            "mandal": mandal or (geo.mandal if geo else None) or city or "Unknown",
            "locality": city,
            "pin_code": pin,
            "latitude": _clean(doc.clinic_latitude),
            "longitude": _clean(doc.clinic_longitude),
            "geo_status": "mapped" if state and district else "unknown",
        }

    return {
        "org_id": None, "branch_id": None, "facility_name": "Unspecified Facility",
        "is_independent_clinic": False, "is_teleconsultation": is_tele,
        "country": "India", "state": "Unknown", "district": "Unknown", "mandal": "Unknown",
        "locality": None, "pin_code": None, "latitude": None, "longitude": None,
        "geo_status": "unknown",
    }
