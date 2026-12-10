from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, inspect
from sqlalchemy.orm import Session

from appointment_models import Appointment
from database import get_db
from lab_models import DiagnosticAssignment, LabOrder
from models import Doctor, Laboratory, MedicalRecord, Prescription, User
from org_models import Branch, Organization
from pharmacy_models import Pharmacy, PharmacyDispenseReceipt, PharmacyOrder
from routers.auth import _current_user_from_token
from services.condition_normalizer import ConditionNormalizer

router = APIRouter(prefix="/api/v1/government", tags=["Government Analytics"])
MINIMUM_PATIENTS = 10
CONDITION_LABELS = {
    label.casefold(): label
    for label in (
        *ConditionNormalizer.ABBREVIATION_MAP.values(), *ConditionNormalizer.SPELLING_CORRECTIONS.values(),
        "Allergic Rhinitis", "Essential Hypertension", "Seasonal Allergy",
        "Synthetic follow-up", "Synthetic seasonal allergy", "Synthetic fatigue review",
    )
}


def _require_gov_or_admin(current_user: User = Depends(_current_user_from_token)) -> User:
    if current_user.role not in {"government_authority", "admin"}:
        raise HTTPException(status_code=403, detail="Government authority or administrator access required")
    if current_user.role == "government_authority" and (current_user.verification_status or "").upper() != "APPROVED":
        raise HTTPException(status_code=403, detail="Government authority account is awaiting approval")
    return current_user


@router.get("/analytics")
def get_anonymized_public_health_analytics(
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    """
    Return aggregated, anonymized public health analytics across facilities and regions.
    No personally identifiable patient data is returned.
    """
    del current_user

    inspector = inspect(db.connection())

    def _safe_scalar(query_fn, table_name: str, default=0):
        if not inspector.has_table(table_name):
            return default
        return query_fn()

    hospitals_total = db.query(func.count(Organization.id)).filter(Organization.is_deleted.is_(False)).scalar() or 0
    branches_total = db.query(func.count(Branch.id)).filter(Branch.is_deleted.is_(False)).scalar() or 0
    doctors_verified = db.query(func.count(Doctor.user_id)).filter(Doctor.is_verified.is_(True)).scalar() or 0
    doctors_total = db.query(func.count(Doctor.user_id)).scalar() or 0
    pharmacies_total = db.query(func.count(Pharmacy.id)).scalar() or 0
    labs_total = db.query(func.count(Laboratory.id)).scalar() or 0
    appointments_total = db.query(func.count(Appointment.id)).filter(Appointment.is_deleted.is_(False)).scalar() or 0
    prescriptions_total = db.query(func.count(Prescription.id)).scalar() or 0
    records_total = db.query(func.count(MedicalRecord.id)).scalar() or 0
    lab_orders_total = _safe_scalar(lambda: db.query(func.count(LabOrder.id)).scalar() or 0, LabOrder.__tablename__)
    dispenses_total = _safe_scalar(
        lambda: db.query(func.count(PharmacyDispenseReceipt.id)).scalar() or 0,
        PharmacyDispenseReceipt.__tablename__,
    )
    pharmacy_orders_total = _safe_scalar(
        lambda: db.query(func.count(PharmacyOrder.id)).scalar() or 0,
        PharmacyOrder.__tablename__,
    )

    # Regional/city infrastructure distribution (facility & provider density, zero patient PII)
    city_stats: dict[str, dict] = {}

    def _city_bucket(city: str | None, state: str | None = None) -> dict:
        key = (city or "Unspecified").strip() or "Unspecified"
        if key not in city_stats:
            city_stats[key] = {
                "city": key,
                "state": (state or "India").strip() or "India",
                "hospitals": 0,
                "branches": 0,
                "doctors": 0,
                "pharmacies": 0,
                "labs": 0,
                "appointments": 0,
            }
        elif state and city_stats[key]["state"] == "India":
            city_stats[key]["state"] = state
        return city_stats[key]

    org_city_map: dict[int, tuple[str, str]] = {}
    for org in db.query(Organization).filter(Organization.is_deleted.is_(False)).all():
        city_name = (org.city or org.district or "Unspecified").strip()
        state_name = (org.state or "India").strip()
        org_city_map[org.id] = (city_name, state_name)
        _city_bucket(city_name, state_name)["hospitals"] += 1

    branch_city_map: dict[int, tuple[str, str]] = {}
    for br in db.query(Branch).filter(Branch.is_deleted.is_(False)).all():
        fallback_city, fallback_state = org_city_map.get(br.organization_id, ("Unspecified", "India"))
        city_name = fallback_city
        state_name = fallback_state
        branch_city_map[br.id] = (city_name, state_name)
        _city_bucket(city_name, state_name)["branches"] += 1

    for doc in db.query(Doctor).all():
        city_name = (doc.clinic_city or doc.clinic_district or "").strip()
        state_name = (doc.clinic_state or "").strip()
        if not city_name and doc.hospital:
            for c_city, c_state in org_city_map.values():
                if c_city and c_city != "Unspecified":
                    city_name = city_name or c_city
                    break
        if city_name:
            _city_bucket(city_name, state_name or "India")["doctors"] += 1

    eligible_regions = {
        (state, city) for state, city, people in (
            db.query(Organization.state, Organization.city, func.count(func.distinct(Appointment.patient_id)))
            .join(Branch, Branch.organization_id == Organization.id).join(Appointment, Appointment.branch_id == Branch.id)
            .filter(Appointment.is_deleted.is_(False)).group_by(Organization.state, Organization.city).all()
        ) if people >= MINIMUM_PATIENTS
    }
    for br_id, cnt in (
        db.query(Appointment.branch_id, func.count(Appointment.id))
        .filter(Appointment.is_deleted.is_(False))
        .group_by(Appointment.branch_id)
        .all()
    ):
        if br_id in branch_city_map:
            c_city, c_state = branch_city_map[br_id]
            _city_bucket(c_city, c_state)["appointments"] += int(cnt or 0)

    for lab in db.query(Laboratory).all():
        addr = lab.address or ""
        matched = False
        for c_name in list(city_stats.keys()):
            if c_name != "Unspecified" and c_name.lower() in addr.lower():
                city_stats[c_name]["labs"] += 1
                matched = True
                break
        if not matched:
            _city_bucket("Undistributed", "India")["labs"] += 1

    for phar in db.query(Pharmacy).all():
        addr = phar.address or ""
        matched = False
        for c_name in list(city_stats.keys()):
            if c_name != "Unspecified" and c_name.lower() in addr.lower():
                city_stats[c_name]["pharmacies"] += 1
                matched = True
                break
        if not matched:
            _city_bucket("Undistributed", "India")["pharmacies"] += 1

    regions = sorted(
        [v for k, v in city_stats.items() if k != "Unspecified"],
        key=lambda x: (x["hospitals"] + x["branches"] + x["doctors"] + x["appointments"]),
        reverse=True,
    )
    for region in regions:
        if region["appointments"] and (region["state"], region["city"]) not in eligible_regions:
            region["appointments"] = None

    # Aggregate controlled labels by distinct patients. Free-text notes and OCR guesses
    # can contain identifiers even when ten or more records share the same text.
    labels = {}
    for model, value in ((Prescription, Prescription.diagnosis), (MedicalRecord, MedicalRecord.condition)):
        conditions = db.query(model.patient_id, value).filter(value.isnot(None))
        if model is Prescription:
            conditions = conditions.filter(Prescription.deleted_at.is_(None))
        for patient_id, label in conditions.distinct():
            label = CONDITION_LABELS.get(ConditionNormalizer.normalize(label).casefold())
            if label and patient_id is not None:
                labels.setdefault(label, set()).add(patient_id)
    condition_counter = Counter({name: len(people) for name, people in labels.items() if len(people) >= MINIMUM_PATIENTS})
    disease_trends = [
        {"condition": name, "cases": count}
        for name, count in condition_counter.most_common(10)
    ]

    # Specialization distribution
    spec_counter: Counter[str] = Counter()
    for (spec,) in db.query(Doctor.specialization).all():
        if spec and str(spec).strip():
            spec_counter[str(spec).strip()] += 1
    specialization_coverage = [
        {"specialization": k, "doctors": v}
        for k, v in spec_counter.most_common(10)
    ]

    # Diagnostic lab order status summary
    lab_status_rows = (
        db.query(LabOrder.status, func.count(LabOrder.id), func.count(func.distinct(LabOrder.patient_id)))
        .group_by(LabOrder.status)
        .all()
    )
    lab_status_breakdown = [
        {"status": st, "count": int(cnt)}
        for st, cnt, people in lab_status_rows if people >= MINIMUM_PATIENTS
        and st in {"Ordered", "Collection", "Processing", "Verification", "Completed", "Cancelled"}
    ]

    # Appointment status breakdown
    apt_status_rows = (
        db.query(Appointment.status, func.count(Appointment.id), func.count(func.distinct(Appointment.patient_id)))
        .filter(Appointment.is_deleted.is_(False))
        .group_by(Appointment.status)
        .all()
    )
    appointment_breakdown = [
        {"status": st, "count": int(cnt)}
        for st, cnt, people in apt_status_rows if people >= MINIMUM_PATIENTS
        and st in {"Requested", "Confirmed", "Booked", "Checked-In", "Waiting", "In Progress", "Completed",
                   "Cancelled", "Rescheduled", "Missed", "Consultation Started", "Prescription Generated", "Lab Tests Ordered"}
    ]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "anonymized": True,
        "minimum_patient_cohort": MINIMUM_PATIENTS,
        "overview": {
            "hospitals": hospitals_total,
            "branches": branches_total,
            "doctors_total": doctors_total,
            "doctors_verified": doctors_verified,
            "pharmacies": pharmacies_total,
            "laboratories": labs_total,
            "appointments": appointments_total,
            "prescriptions": prescriptions_total,
            "medical_records": records_total,
            "lab_orders": lab_orders_total,
            "pharmacy_orders": pharmacy_orders_total,
            "pharmacy_dispenses": dispenses_total,
        },
        "regional_infrastructure": regions,
        "disease_surveillance": disease_trends,
        "specialization_coverage": specialization_coverage,
        "lab_order_breakdown": lab_status_breakdown,
        "appointment_breakdown": appointment_breakdown,
    }
