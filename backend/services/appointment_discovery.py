"""Shared natural-language appointment discovery, duplicate prevention, and rescheduling helpers."""

from __future__ import annotations

from datetime import date as date_type, datetime, timedelta
from difflib import SequenceMatcher
import re
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot, DoctorProfile
from appointment_utils import (
    CANCELLABLE_STATUSES,
    get_current_ist_time,
    slot_time,
)
from models import Doctor, Patient, User
from org_models import Branch, BranchDoctorAffiliation, Department, Organization

ACTIVE_APPOINTMENT_STATUSES = (
    "Requested",
    "Confirmed",
    "Booked",
    "Rescheduled",
    "Checked-In",
    "Waiting",
    "In Progress",
    "Consultation Started",
)

# Maps canonical specialty keys to department/specialization match keywords and user-facing labels.
SPECIALTY_CATALOG: dict[str, dict[str, Any]] = {
    "cardiology": {
        "label": "Cardiologist",
        "department": "Cardiology",
        "aliases": [
            "heart doctor", "heart specialist", "heart", "cardiac", "cardio",
            "cardiologist", "cardiology", "chest pain", "palpitations", "bp", "hypertension",
        ],
        "match_terms": ["cardiol", "heart", "cardiac"],
    },
    "dermatology": {
        "label": "Dermatologist",
        "department": "Dermatology",
        "aliases": [
            "skin doctor", "skin specialist", "skin", "rash", "acne", "eczema",
            "dermatologist", "dermatology", "hair fall", "hair specialist",
        ],
        "match_terms": ["dermat", "skin"],
    },
    "ophthalmology": {
        "label": "Ophthalmologist",
        "department": "Ophthalmology",
        "aliases": [
            "eye doctor", "eye specialist", "eye", "vision", "ophthalmologist",
            "ophthalmology", "optometrist", "cataract", "glasses",
        ],
        "match_terms": ["ophthalm", "optom", "eye"],
    },
    "orthopedics": {
        "label": "Orthopedic specialist",
        "department": "Orthopedics",
        "aliases": [
            "bone doctor", "bone specialist", "bone", "joint", "joint pain",
            "fracture", "ortho", "orthopedic", "orthopedic specialist",
            "orthopaedic", "orthopedist", "orthopedics", "orthopaedics", "back pain", "knee pain",
        ],
        "match_terms": ["orthop", "ortho", "bone"],
    },
    "pediatrics": {
        "label": "Pediatrician",
        "department": "Pediatrics",
        "aliases": [
            "child doctor", "children doctor", "child specialist", "child", "kids doctor",
            "kids", "baby doctor", "baby", "infant", "pediatrician", "paediatrician",
            "pediatrics", "paediatrics", "pediatric",
        ],
        "match_terms": ["pediatr", "paediatr", "child"],
    },
    "ent": {
        "label": "ENT specialist",
        "department": "ENT",
        "aliases": [
            "ear doctor", "ear specialist", "ear", "nose", "throat", "ent",
            "ent specialist", "otolaryngologist", "sinus", "hearing", "tonsil",
        ],
        "match_terms": ["ent", "otolaryng", "ear"],
    },
    "nephrology": {
        "label": "Nephrologist",
        "department": "Nephrology",
        "aliases": [
            "kidney doctor", "kidney specialist", "kidney", "renal",
            "nephrologist", "nephrology", "dialysis",
        ],
        "match_terms": ["nephrol", "kidney", "renal"],
    },
    "general_medicine": {
        "label": "General physician",
        "department": "General Medicine",
        "aliases": [
            "general doctor", "general physician", "general medicine", "general",
            "physician", "family doctor", "internal medicine", "gp",
            "fever", "cold", "cough", "flu", "headache", "weakness", "checkup",
        ],
        "match_terms": ["general medicine", "general physician", "internal medicine", "physician", "general"],
    },
    "neurology": {
        "label": "Neurologist",
        "department": "Neurology",
        "aliases": ["brain doctor", "nerve doctor", "neurologist", "neurology", "migraine", "seizure"],
        "match_terms": ["neurol"],
    },
    "gynecology": {
        "label": "Gynecologist",
        "department": "Gynecology",
        "aliases": ["women doctor", "gynecologist", "gynaecologist", "gynecology", "obgyn", "pregnancy"],
        "match_terms": ["gynec", "gynaec", "obstet"],
    },
    "dentistry": {
        "label": "Dentist",
        "department": "Dental",
        "aliases": ["tooth doctor", "teeth doctor", "dentist", "dental", "toothache"],
        "match_terms": ["dent"],
    },
    "gastroenterology": {
        "label": "Gastroenterologist",
        "department": "Gastroenterology",
        "aliases": ["stomach doctor", "gastroenterologist", "gastro", "gastroenterology", "acidity", "liver"],
        "match_terms": ["gastro"],
    },
}

LOCATION_SPELLING_ALIASES: dict[str, str] = {
    "bheemavaram": "bhimavaram",
    "bhimavram": "bhimavaram",
    "bhimvaram": "bhimavaram",
    "beemavaram": "bhimavaram",
    "bvrm": "bhimavaram",
    "vijaywada": "vijayawada",
    "vijyawada": "vijayawada",
    "bza": "vijayawada",
    "bangalore": "bengaluru",
    "blr": "bengaluru",
    "hyd": "hyderabad",
    "hyderbad": "hyderabad",
    "vizag": "visakhapatnam",
    "vishakhapatnam": "visakhapatnam",
    "vishakapatnam": "visakhapatnam",
    "rajamundry": "rajahmundry",
    "rajamahendravaram": "rajahmundry",
    "eluruu": "eluru",
    "kakinadaa": "kakinada",
    "madras": "chennai",
    "bombay": "mumbai",
    "calcutta": "kolkata",
}


def _clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (value or "").lower())).strip()


def normalize_specialty(raw_specialty: str | None) -> dict[str, Any]:
    """Map conversational or clinical specialty phrasing to canonical matching terms."""
    cleaned = _clean_text(raw_specialty)
    if not cleaned:
        return {
            "key": "general_medicine",
            "label": "General physician",
            "department": "General Medicine",
            "match_terms": SPECIALTY_CATALOG["general_medicine"]["match_terms"],
            "raw": raw_specialty or "",
        }

    # Exact alias match first, then substring match longest-first.
    best_match: tuple[int, str, dict[str, Any]] | None = None
    for key, spec in SPECIALTY_CATALOG.items():
        for alias in spec["aliases"]:
            if cleaned == alias:
                return {"key": key, **spec, "raw": raw_specialty or ""}
            if re.search(rf"\b{re.escape(alias)}\b", cleaned):
                score = len(alias)
                if best_match is None or score > best_match[0]:
                    best_match = (score, key, spec)

    if best_match is not None:
        _, key, spec = best_match
        return {"key": key, **spec, "raw": raw_specialty or ""}

    # Token/fuzzy fallback against aliases
    tokens = [t for t in cleaned.split() if t not in {"doctor", "specialist", "appointment", "need", "want", "see"}]
    for key, spec in SPECIALTY_CATALOG.items():
        for alias in spec["aliases"]:
            for token in tokens:
                if len(token) >= 4 and SequenceMatcher(None, token, alias).ratio() >= 0.82:
                    return {"key": key, **spec, "raw": raw_specialty or ""}

    fallback_terms = tokens or [cleaned]
    return {
        "key": cleaned.replace(" ", "_"),
        "label": (raw_specialty or "").strip().title() or "Specialist",
        "department": (raw_specialty or "").strip(),
        "match_terms": fallback_terms,
        "raw": raw_specialty or "",
    }


def normalize_location(raw_location: str | None) -> str:
    cleaned = _clean_text(raw_location)
    if not cleaned:
        return ""
    tokens = [LOCATION_SPELLING_ALIASES.get(tok, tok) for tok in cleaned.split()]
    joined = " ".join(tokens)
    return LOCATION_SPELLING_ALIASES.get(joined, joined)


def location_matches(requested_city: str | None, *candidate_texts: str | None) -> bool:
    """Case-insensitive, spelling-tolerant location match across city/district/address fields."""
    norm_req = normalize_location(requested_city)
    if not norm_req:
        return True

    req_variants = {norm_req, _clean_text(requested_city)}
    for alias, canonical in LOCATION_SPELLING_ALIASES.items():
        if canonical == norm_req:
            req_variants.add(alias)

    for candidate in candidate_texts:
        cand_clean = _clean_text(candidate)
        if not cand_clean:
            continue
        cand_norm = normalize_location(candidate)
        for variant in req_variants:
            if not variant:
                continue
            if any(re.search(rf"\b{re.escape(variant)}\b", value) for value in (cand_clean, cand_norm)):
                return True
    return False


def _text_matches_specialty(text: str | None, spec: dict[str, Any]) -> bool:
    cleaned = _clean_text(text)
    if not cleaned:
        return False
    return any(re.search(rf"\b{re.escape(term)}" + (r"\b" if len(term) <= 3 or " " in term else ""), cleaned)
               for term in spec["match_terms"])


def parse_preferred_date(raw_date: str | None) -> Optional[str]:
    if not raw_date or not str(raw_date).strip():
        return None
    text = str(raw_date).strip()
    lower = text.lower()
    today = get_current_ist_time().date()
    if lower == "today":
        return today.isoformat()
    if lower == "tomorrow":
        return (today + timedelta(days=1)).isoformat()
    if lower in {"day after tomorrow", "day after"}:
        return (today + timedelta(days=2)).isoformat()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _slot_sort_key(time_str: str) -> tuple[int, str]:
    for fmt in ("%I:%M %p", "%H:%M"):
        try:
            parsed = datetime.strptime(time_str, fmt)
            return (parsed.hour * 60 + parsed.minute, time_str)
        except ValueError:
            continue
    return (9999, time_str)


def _filter_by_time_of_day(slots: list[dict[str, Any]], preferred_time: str | None) -> list[dict[str, Any]]:
    if not preferred_time or not slots:
        return slots
    pref = preferred_time.strip().lower()
    if pref in {"morning", "afternoon", "evening"}:
        filtered = []
        for s in slots:
            mins, _ = _slot_sort_key(s["time"])
            if pref == "morning" and mins < 12 * 60:
                filtered.append(s)
            elif pref == "afternoon" and 12 * 60 <= mins < 17 * 60:
                filtered.append(s)
            elif pref == "evening" and mins >= 17 * 60:
                filtered.append(s)
        return filtered or slots
    # Exact or close time preference
    exact = [s for s in slots if pref in s["time"].lower()]
    return exact or slots


def normalized_doctor_name(value: str | None) -> str:
    words = re.findall(r"[^\W_]+", (value or "").casefold())
    if words and words[0] in {"dr", "doctor"}:
        words = words[1:]
    return " ".join(words)


def _collect_eligible_doctors(db: Session, doctor_id: int | None = None) -> list[dict[str, Any]]:
    """Collect active, verified hospital-affiliated and independent/telemedicine doctors."""
    query = db.query(Doctor).join(User, User.id == Doctor.user_id).filter(
        User.role == "doctor",
        User.verification_status.in_(("APPROVED", "VERIFIED")),
        Doctor.is_verified.is_(True),
        Doctor.verification_status.in_(("APPROVED", "VERIFIED")),
    )
    if doctor_id is not None:
        query = query.filter(Doctor.user_id == doctor_id)
    doctors = query.populate_existing().all()
    if not doctors:
        return []

    doctor_ids = [d.user_id for d in doctors]
    profiles = db.query(DoctorProfile).filter(
        DoctorProfile.doctor_id.in_(doctor_ids),
        DoctorProfile.is_deleted.is_(False),
    ).all()
    profile_map = {p.doctor_id: p for p in profiles}

    orgs = db.query(Organization).filter(
        Organization.is_active.is_(True),
        Organization.is_deleted.is_(False),
        Organization.status == "ACTIVE",
        Organization.verification_status.in_(["VERIFIED", "APPROVED"]),
    ).all()
    org_map = {o.id: o for o in orgs}

    branches = db.query(Branch).filter(
        Branch.is_active.is_(True),
        Branch.is_deleted.is_(False),
        Branch.status == "ACTIVE",
        Branch.organization_id.in_(list(org_map.keys()) or [-1]),
    ).all()
    branch_map = {b.id: b for b in branches}

    depts = db.query(Department).filter(
        Department.is_deleted.is_(False),
        Department.is_active.is_(True),
        Department.branch_id.in_(list(branch_map.keys()) or [-1]),
    ).all()
    dept_map = {d.id: d for d in depts}

    affiliations = db.query(BranchDoctorAffiliation).filter(
        BranchDoctorAffiliation.is_deleted.is_(False),
        BranchDoctorAffiliation.status == "ACTIVE",
        BranchDoctorAffiliation.doctor_id.in_(doctor_ids),
        BranchDoctorAffiliation.branch_id.in_(list(branch_map.keys()) or [-1]),
    ).all()

    affil_by_doc: dict[int, list[BranchDoctorAffiliation]] = {}
    for aff in affiliations:
        affil_by_doc.setdefault(aff.doctor_id, []).append(aff)

    candidates: list[dict[str, Any]] = []
    for doc in doctors:
        profile = profile_map.get(doc.user_id)
        fee = profile.consultation_fee if profile and profile.consultation_fee is not None else None
        doc_affs = affil_by_doc.get(doc.user_id, [])

        if doc_affs:
            for aff in doc_affs:
                branch = branch_map.get(aff.branch_id)
                dept = dept_map.get(aff.department_id) if aff.department_id else None
                org = org_map.get(branch.organization_id) if branch else None
                if not branch or not org:
                    continue
                if aff.department_id and (not dept or dept.branch_id != branch.id):
                    continue
                from services.location_service import branch_location_payload
                candidates.append({
                    "doctor_id": doc.user_id,
                    "doctor_name": doc.full_name,
                    "specialization": doc.specialization or (dept.name if dept else ""),
                    "secondary_specialization": doc.secondary_specialization or "",
                    "qualification": doc.qualification or "",
                    "consultation_fee": fee,
                    "organization_id": org.id,
                    "organization_name": org.name,
                    "branch_id": branch.id,
                    "branch_name": branch.name,
                    "branch_address": branch.address or org.address or "",
                    "city": branch.city or org.city or doc.clinic_city or "",
                    "district": branch.district or org.district or doc.clinic_district or "",
                    "department_id": dept.id if dept else None,
                    "department_name": dept.name if dept else "",
                    "appointment_type": "Hospital",
                    "practice_type": doc.practice_type or "Hospital",
                    "location": branch_location_payload(branch, org, department_name=dept.name if dept else doc.specialization),
                })
        else:
            pt = (doc.practice_type or "").lower()
            if "telemedicine" in pt:
                apt_type = "Telemedicine"
            elif "independent" in pt or "clinic" in pt or "hybrid" in pt:
                apt_type = "Independent Clinic"
            else:
                continue
            from services.location_service import doctor_clinic_location_payload
            candidates.append({
                "doctor_id": doc.user_id,
                "doctor_name": doc.full_name,
                "specialization": doc.specialization or "",
                "secondary_specialization": doc.secondary_specialization or "",
                "qualification": doc.qualification or "",
                "consultation_fee": fee,
                "organization_id": None,
                "organization_name": doc.clinic_name or ("VRITAN Telemedicine" if apt_type == "Telemedicine" else "Independent Clinic"),
                "branch_id": None,
                "branch_name": None,
                "branch_address": doc.clinic_address or "",
                "city": doc.clinic_city or "",
                "district": doc.clinic_district or "",
                "department_id": None,
                "department_name": doc.specialization or "",
                "appointment_type": apt_type,
                "practice_type": doc.practice_type or apt_type,
                "location": None if apt_type == "Telemedicine" else doctor_clinic_location_payload(doc),
            })

    return candidates


def _get_open_slots_for_date(
    db: Session,
    patient: Patient,
    doctor_id: int,
    date_str: str,
    branch_id: int | None,
) -> list[dict[str, Any]]:
    """Reuse patient_portal.get_slots and exclude past slots for today (IST)."""
    from routers.patient_portal import get_slots

    dummy_user = User(id=patient.user_id, role="patient")
    slots = get_slots(doctor_id=doctor_id, date=date_str, db=db, current_user=dummy_user, branch_id=branch_id)
    now_ist = get_current_ist_time()
    today_str = now_ist.date().isoformat()
    available = []
    for s in slots:
        if not s.get("available") or s.get("branch_id") != branch_id:
            continue
        if date_str == today_str:
            parsed = slot_time(now_ist.date(), s["time"])
            if parsed and parsed <= now_ist:
                continue
        available.append(s)
    available.sort(key=lambda item: _slot_sort_key(item["time"]))
    return available


def discover_appointments(
    db: Session,
    patient: Patient,
    specialty: str | None = None,
    date: str | None = None,
    city: str | None = None,
    preferred_time: str | None = None,
    doctor_name: str | None = None,
    days_ahead: int = 10,
    hospital_name: str | None = None,
) -> dict[str, Any]:
    """
    Discover doctors and available slots using the exact patient portal eligibility and slot logic.
    Distinguishes missing doctors in location, missing slots on a specific date, and empty schedules.
    """
    spec = normalize_specialty(specialty) if specialty else {"label": None}
    parsed_date = parse_preferred_date(date) if date else None
    all_candidates = _collect_eligible_doctors(db)

    if not all_candidates and doctor_name:
        return {"success": False, "status": "NO_MATCHING_DOCTOR", "options": []}
    if not all_candidates:
        return {
            "success": False,
            "status": "NO_DOCTORS_IN_LOCATION" if city else "NO_MATCHING_SPECIALTY",
            "reason": "NO_REGISTERED_DOCTORS",
            "requested": {"specialty": spec["label"], "city": city, "date": parsed_date},
            "message": "There are no verified doctors currently registered in the system.",
            "options": [],
            "alternative_dates": [],
            "nearby_locations": [],
        }

    if doctor_name and doctor_name.strip():
        name = normalized_doctor_name(doctor_name)
        exact = [c for c in all_candidates if name and normalized_doctor_name(c["doctor_name"]) == name]
        all_candidates = exact or [
            c for c in all_candidates
            if name and f" {name} " in f" {normalized_doctor_name(c['doctor_name'])} "
        ]
        if not all_candidates:
            return {"success": False, "status": "NO_MATCHING_DOCTOR", "options": []}
    if hospital_name and hospital_name.strip():
        hospital = normalized_doctor_name(hospital_name)
        all_candidates = [
            c for c in all_candidates if c["branch_id"] is not None
            and hospital and any(
                f" {hospital} " in f" {normalized_doctor_name(place)} "
                for place in (c["organization_name"], c["branch_name"])
            )
        ]
        if not all_candidates:
            return {"success": False, "status": "NO_MATCHING_HOSPITAL", "options": []}

    # Filter by specialty (against department_name, specialization, secondary_specialization)
    if specialty and _clean_text(specialty):
        spec_matches = [
            c for c in all_candidates
            if _text_matches_specialty(c["department_name"], spec)
            or _text_matches_specialty(c["specialization"], spec)
            or _text_matches_specialty(c["secondary_specialization"], spec)
        ]
    else:
        spec_matches = list(all_candidates)

    if not spec_matches:
        available_specs = sorted({
            c["department_name"] or c["specialization"]
            for c in all_candidates
            if (not city or location_matches(city, c["city"], c["district"], c["branch_address"], c["organization_name"]))
            and (c["department_name"] or c["specialization"])
        })
        return {
            "success": False,
            "status": "NO_MATCHING_SPECIALTY",
            "reason": "NO_MATCHING_SPECIALTY",
            "requested": {"specialty": spec["label"], "city": city, "date": parsed_date},
            "available_specialties": available_specs[:8],
            "options": [],
            "alternative_dates": [],
            "nearby_locations": [],
        }

    # Filter by city/location if requested (do NOT silently include other cities in primary results)
    if city and _clean_text(city):
        local_matches = [
            c for c in spec_matches
            if c["appointment_type"] != "Telemedicine"
            and location_matches(city, c["city"], c["district"], c["branch_address"], c["branch_name"], c["organization_name"])
        ]
    else:
        local_matches = list(spec_matches)

    if city and not local_matches:
        other_cities = sorted({c["city"] for c in spec_matches if c["city"]})
        tele_options = [c for c in spec_matches if c["appointment_type"] == "Telemedicine"]
        city_specialties = sorted({
            c["department_name"] or c["specialization"]
            for c in all_candidates
            if location_matches(city, c["city"], c["district"], c["branch_address"])
            and (c["department_name"] or c["specialization"])
        })
        nearby_preview = []
        today = get_current_ist_time().date()
        for alt_doc in [c for c in spec_matches if c["city"] and (not c["branch_id"] or c["department_id"])][:3]:
            for offset in range(0, min(days_ahead, 7)):
                check_date = (today + timedelta(days=offset)).isoformat()
                open_slots = _get_open_slots_for_date(db, patient, alt_doc["doctor_id"], check_date, alt_doc["branch_id"])
                if open_slots:
                    nearby_preview.append({
                        "doctor_id": alt_doc["doctor_id"],
                        "doctor": alt_doc["doctor_name"],
                        "specialty": alt_doc["specialization"] or spec["label"],
                        "organization": alt_doc["organization_name"],
                        "city": alt_doc["city"],
                        "consultation_fee": alt_doc["consultation_fee"],
                        "next_date": check_date,
                        "sample_slots": [s["time"] for s in open_slots[:3]],
                    })
                    break

        return {
            "success": False,
            "status": "NO_DOCTORS_IN_LOCATION",
            "reason": "NO_DOCTORS_IN_LOCATION",
            "requested": {"specialty": spec["label"], "city": city.strip(), "date": parsed_date},
            "nearby_locations": other_cities,
            "nearby_options": nearby_preview,
            "telemedicine_available": bool(tele_options),
            "available_specialties_in_city": city_specialties,
            "options": [],
            "alternative_dates": [],
        }

    today = get_current_ist_time().date()
    dates_to_check = [parsed_date] if parsed_date else [
        (today + timedelta(days=offset)).isoformat() for offset in range(0, days_ahead)
    ]

    options: list[dict[str, Any]] = []
    # Hospital booking requires an assigned department. Keep unassigned
    # doctors in the directory without offering slots the portal would reject.
    bookable = [d for d in local_matches if d["branch_id"] is None or d["department_id"] is not None]
    for doc_info in bookable:
        for check_date in dates_to_check:
            open_slots = _get_open_slots_for_date(db, patient, doc_info["doctor_id"], check_date, doc_info["branch_id"])
            if not open_slots:
                continue
            filtered_slots = _filter_by_time_of_day(open_slots, preferred_time)
            chosen_slot = filtered_slots[0]
            options.append({
                "doctor_id": doc_info["doctor_id"],
                "doctor": doc_info["doctor_name"],
                "specialization": doc_info["specialization"] or spec["label"],
                "qualification": doc_info["qualification"],
                "consultation_fee": doc_info["consultation_fee"],
                "organization": doc_info["organization_name"],
                "organization_id": doc_info["organization_id"],
                "branch": doc_info["branch_name"],
                "branch_id": doc_info["branch_id"],
                "branch_address": doc_info["branch_address"],
                "city": doc_info["city"],
                "department": doc_info["department_name"],
                "department_id": doc_info["department_id"],
                "date": check_date,
                "time": chosen_slot["time"],
                "slot_id": chosen_slot["id"],
                "appointment_type": doc_info["appointment_type"],
                "location": doc_info.get("location"),
                "available_slots": [
                    {"slot_id": s["id"], "time": s["time"]}
                    for s in filtered_slots[:6]
                ],
            })
            # If searching across multiple dates without a date specified, pick earliest date per doctor.
            if not parsed_date:
                break

    # A verified directory listing is independent of whether a time can be offered.
    scheduled = {(opt["doctor_id"], opt["branch_id"]) for opt in options}
    without_slots = [
        {
            "doctor": d["doctor_name"], "doctor_id": d["doctor_id"],
            "organization": d["organization_name"], "branch": d["branch_name"], "branch_id": d["branch_id"],
            "specialization": d["specialization"], "department": d["department_name"],
            "city": d["city"], "consultation_fee": d["consultation_fee"],
        }
        for d in local_matches if (d["doctor_id"], d["branch_id"]) not in scheduled
    ]
    if options:
        options.sort(key=lambda opt: (opt["date"], _slot_sort_key(opt["time"]), opt["doctor_id"]))
        best = options[0]
        return {
            "success": True,
            "status": "AVAILABLE",
            "doctors_without_slots": without_slots,
            "requested": {"specialty": spec["label"], "city": city, "date": parsed_date},
            "doctor": best["doctor"],
            "doctor_id": best["doctor_id"],
            "specialization": best["specialization"],
            "consultation_fee": best["consultation_fee"],
            "organization": best["organization"],
            "organization_id": best["organization_id"],
            "branch": best["branch"],
            "branch_id": best["branch_id"],
            "branch_address": best["branch_address"],
            "city": best["city"],
            "department": best["department"],
            "department_id": best["department_id"],
            "date": best["date"],
            "time": best["time"],
            "slot_id": best["slot_id"],
            "appointment_type": best["appointment_type"],
            "location": best.get("location"),
            "available_slots": best["available_slots"],
            "options": options,
        }

    # Doctors exist in this city & specialty, but no slots found on requested date (or window)
    if parsed_date:
        alt_dates: list[dict[str, Any]] = []
        for offset in range(0, days_ahead):
            check_date = (today + timedelta(days=offset)).isoformat()
            if check_date == parsed_date:
                continue
            for doc_info in bookable:
                open_slots = _get_open_slots_for_date(db, patient, doc_info["doctor_id"], check_date, doc_info["branch_id"])
                if open_slots:
                    alt_dates.append({
                        "date": check_date,
                        "doctor": doc_info["doctor_name"],
                        "doctor_id": doc_info["doctor_id"],
                        "organization": doc_info["organization_name"],
                        "consultation_fee": doc_info["consultation_fee"],
                        "slots": [s["time"] for s in open_slots[:4]],
                    })
                    break
            if len(alt_dates) >= 3:
                break

        return {
            "success": False,
            "status": "NO_SLOTS_ON_DATE" if alt_dates else "NO_SLOTS_CONFIGURED",
            "reason": "NO_SLOTS_ON_DATE" if alt_dates else "NO_SLOTS_CONFIGURED",
            "requested": {"specialty": spec["label"], "city": city, "date": parsed_date},
            "doctors": without_slots,
            "alternative_dates": alt_dates,
            "options": [],
            "nearby_locations": [],
        }

    return {
        "success": False,
        "status": "NO_SLOTS_CONFIGURED",
        "reason": "NO_SLOTS_CONFIGURED",
        "requested": {"specialty": spec["label"], "city": city, "date": None},
        "doctors": without_slots,
        "alternative_dates": [],
        "options": [],
        "nearby_locations": [],
    }


def check_duplicate_patient_booking(
    db: Session,
    patient_id: int,
    doctor_id: int,
    slot: AppointmentSlot,
    *,
    exclude_appointment_id: int | None = None,
) -> Optional[Appointment]:
    """Return an existing active appointment if the patient already booked this doctor/day or overlapping time."""
    query = db.query(Appointment, AppointmentSlot).join(
        AppointmentSlot, Appointment.slot_id == AppointmentSlot.id
    ).filter(
        Appointment.patient_id == patient_id,
        Appointment.is_deleted.is_(False),
        Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
        AppointmentSlot.is_deleted.is_(False),
        AppointmentSlot.date == slot.date,
    )
    if exclude_appointment_id is not None:
        query = query.filter(Appointment.id != exclude_appointment_id)

    for existing_apt, existing_slot in query.all():
        if existing_slot.id == slot.id:
            continue
        if existing_apt.doctor_id == doctor_id:
            return existing_apt
        if existing_slot.start_time == slot.start_time:
            return existing_apt
    return None


def reschedule_patient_appointment(
    db: Session,
    patient: Patient,
    appointment_uid: str,
    new_date: str,
    new_time: str,
    new_slot_id: int | str | None = None,
) -> dict[str, Any]:
    """Atomically move a patient's upcoming appointment to a new available future slot."""
    from appointment_utils import can_cancel_appointment
    from routers.patient_portal import get_slots

    apt = db.query(Appointment).filter(
        Appointment.appointment_uid == appointment_uid,
        Appointment.patient_id == patient.id,
        Appointment.is_deleted.is_(False),
    ).populate_existing().with_for_update().first()
    if not apt:
        raise HTTPException(status_code=404, detail="Appointment not found")

    old_slot = db.query(AppointmentSlot).filter(
        AppointmentSlot.id == apt.slot_id,
    ).populate_existing().with_for_update().first()
    if not can_cancel_appointment(apt, old_slot, get_current_ist_time()):
        raise HTTPException(status_code=400, detail="Only upcoming appointments can be rescheduled")

    parsed_date = parse_preferred_date(new_date) or new_date
    try:
        target_date = datetime.strptime(parsed_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="Enter a valid reschedule date in YYYY-MM-DD format") from None

    # Ensure slots exist for target date if generated from availability
    dummy_user = User(id=patient.user_id, role="patient")
    get_slots(doctor_id=apt.doctor_id, date=parsed_date, db=db, current_user=dummy_user)

    new_slot = None
    if new_slot_id and not str(new_slot_id).startswith("temp-"):
        new_slot = db.query(AppointmentSlot).filter(
            AppointmentSlot.id == int(new_slot_id),
            AppointmentSlot.doctor_id == apt.doctor_id,
            AppointmentSlot.is_deleted.is_(False),
        ).populate_existing().with_for_update().first()
    else:
        parsed_start = new_time.strip()
        try:
            parsed_start = datetime.strptime(parsed_start, "%I:%M %p").strftime("%H:%M")
        except ValueError:
            pass
        new_slot = db.query(AppointmentSlot).filter(
            AppointmentSlot.doctor_id == apt.doctor_id,
            AppointmentSlot.date == target_date,
            AppointmentSlot.start_time == parsed_start,
            AppointmentSlot.is_deleted.is_(False),
        ).populate_existing().with_for_update().first()

    if not new_slot or new_slot.status != "AVAILABLE":
        raise HTTPException(status_code=400, detail="Selected new slot is not available")

    now_ist = get_current_ist_time().replace(second=0, microsecond=0)
    start = slot_time(new_slot.date, new_slot.start_time)
    end = slot_time(new_slot.date, new_slot.end_time)
    if not start or not end or start >= end or start < now_ist:
        raise HTTPException(status_code=400, detail="Cannot reschedule to a past time slot")

    conflict = check_duplicate_patient_booking(
        db, patient.id, apt.doctor_id, new_slot, exclude_appointment_id=apt.id
    )
    if conflict:
        raise HTTPException(status_code=409, detail="You already have another active appointment on this date or time.")

    if old_slot and old_slot.id != new_slot.id and old_slot.status == "BOOKED":
        old_slot.status = "AVAILABLE"

    new_slot.status = "BOOKED"
    apt.slot_id = new_slot.id
    apt.status = "Confirmed"
    db.commit()
    db.refresh(apt)

    formatted_time = start.strftime("%I:%M %p") if start else new_slot.start_time
    return {
        "appointment_uid": apt.appointment_uid,
        "date": new_slot.date.isoformat(),
        "time": formatted_time,
        "slot_id": new_slot.id,
        "status": apt.status,
        "token": apt.token_number or f"TKN-{apt.id}",
        "message": "Appointment rescheduled successfully.",
    }
