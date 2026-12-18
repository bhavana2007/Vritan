from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import json
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from sqlalchemy import func, inspect
from sqlalchemy.orm import Session

from appointment_models import Appointment
from database import get_db
from lab_models import DiagnosticAssignment, LabOrder
from models import Admin, Doctor, GovernmentAuthority, Laboratory, MedicalRecord, Prescription, User
from org_models import Branch, Organization
from pharmacy_models import Pharmacy, PharmacyDispenseReceipt, PharmacyOrder
from routers.auth import _current_user_from_token
from services.condition_normalizer import ConditionNormalizer
from settings import app_environment
from services.surveillance_analytics import (
    add_daily_indicators,
    compute_healthcare_resource_intelligence,
    compute_progression_and_playback,
    compute_short_term_forecast,
    generate_privacy_protected_export,
)
from services.surveillance_privacy import (
    DEFAULT_MIN_COHORT,
    DEMO_SCENARIOS,
    apply_cohort_suppression,
    enforce_dimension_jurisdiction,
    record_and_guard_query,
    resolve_government_scope,
)
from surveillance_models import (
    SurveillanceAlert,
    SurveillanceAlertAction,
    SurveillanceAuditLog,
    SurveillanceCase,
    SurveillanceDisease,
    SurveillanceJob,
)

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


def _require_gov_or_admin(current_user: Admin | User = Depends(_current_user_from_token)) -> Admin | User:
    if isinstance(current_user, Admin):
        return current_user
    if current_user.role != "government_authority":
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
    scope = resolve_government_scope(db, current_user)
    if not isinstance(current_user, Admin):
        resources = compute_healthcare_resource_intelligence(db, scope)
        db.commit()
        return {"anonymized": True, "overview": {}, "regional_infrastructure": [],
                "disease_surveillance": [], "specialization_coverage": [],
                "jurisdiction": scope, "resources": resources}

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


def _case_geo(case: SurveillanceCase, dimension: str) -> tuple[str, str, str, str, str | None, bool]:
    if dimension == "treatment":
        return (
            case.treat_country or "India",
            case.treat_state or "Unknown",
            case.treat_district or "Unknown",
            case.treat_mandal or "Unknown",
            case.treat_locality,
            case.treat_geo_status != "mapped",
        )
    if dimension == "exposure":
        if not case.exp_verified or not case.exp_state:
            return ("India", "Unverified Exposure", "Unverified Exposure", "Unverified Exposure", None, True)
        return (
            case.exp_country or "India",
            case.exp_state,
            case.exp_district or "Unknown",
            case.exp_mandal or "Unknown",
            case.exp_locality,
            False,
        )
    return (
        case.res_country or "India",
        case.res_state or "Unknown",
        case.res_district or "Unknown",
        case.res_mandal or "Unknown",
        case.res_locality,
        case.res_geo_status != "mapped",
    )


def _case_date(case: SurveillanceCase, date_field: str) -> date | None:
    if date_field == "onset_date":
        return case.onset_date
    if date_field == "confirmation_date":
        return case.confirmation_date
    if date_field == "reporting_date":
        return case.reported_at.date() if case.reported_at else None
    if date_field == "appointment_date":
        return case.diagnosis_date or (case.reported_at.date() if case.reported_at else None)
    return case.diagnosis_date or case.onset_date or (case.reported_at.date() if case.reported_at else None)


def _actor_display_name(db: Session, current_user: Admin | User) -> str:
    if isinstance(current_user, Admin):
        return f"Administrator #{current_user.id}"
    gov = db.query(GovernmentAuthority).filter_by(user_id=current_user.id).first()
    if gov and gov.authorized_officer_name:
        return f"{gov.authorized_officer_name} ({gov.designation or gov.agency_name})"
    return current_user.email or current_user.vritan_id or f"Officer #{current_user.id}"


def _live_release_partition(cases):
    """Determine eligibility before filters so equivalent queries use the same cohorts."""
    people = defaultdict(set)
    keys = {}
    for case in cases:
        key = (
            case.disease_id, case.status, case.clinical_outcome, case.clinical_verification_status,
            case.treat_facility_name, bool(case.treat_is_teleconsultation),
            tuple(_case_geo(case, dim) for dim in ("residential", "treatment", "exposure")),
            tuple(_case_date(case, field) for field in (
                "diagnosis_date", "appointment_date", "onset_date", "confirmation_date", "reporting_date",
            )),
        )
        keys[case.id] = key
        people[key].add(case.patient_id)
    return {case_id for case_id, key in keys.items() if len(people[key]) >= DEFAULT_MIN_COHORT}


@router.get("/surveillance/overview")
def get_disease_surveillance_overview(
    dimension: str = Query(default="residential", pattern="^(residential|treatment|exposure)$"),
    granularity: str = Query(default="daily", pattern="^(daily|weekly|monthly|yearly)$"),
    scenario: str = Query(default="live"),
    disease: Optional[str] = Query(default=None),
    country: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    district: Optional[str] = Query(default=None),
    mandal: Optional[str] = Query(default=None),
    locality: Optional[str] = Query(default=None),
    date_field: str = Query(
        default="diagnosis_date",
        pattern="^(appointment_date|onset_date|diagnosis_date|reporting_date|confirmation_date)$",
    ),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    classification: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    facility_name: Optional[str] = Query(default=None),
    include_synthetic: bool = Query(default=True),
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    """
    Aggregate, anonymized clinical disease surveillance endpoint with strict dimension isolation,
    jurisdiction access control, small-cohort suppression, progression/forecasting & zero patient PII.
    """
    scenario = (scenario or "live").strip().lower()
    if scenario == "all":
        scenario = "live"
    if scenario not in ("live", *DEMO_SCENARIOS):
        raise HTTPException(status_code=422, detail="Select one surveillance scenario")
    synthetic = scenario in DEMO_SCENARIOS
    if synthetic and not include_synthetic:
        raise HTTPException(status_code=422, detail="The selected scenario contains synthetic data")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="The end date must be on or after the start date")
    scope = resolve_government_scope(db, current_user, synthetic=synthetic)
    if country and country.strip().casefold() != scope["country"].casefold():
        raise HTTPException(status_code=403, detail="The requested country is outside your jurisdiction")
    eff_state, eff_district = enforce_dimension_jurisdiction(scope, requested_state=state, requested_district=district)
    record_and_guard_query(
        db,
        current_user=current_user,
        scope=scope,
        action="surveillance_overview",
        filters={
            "dimension": dimension, "granularity": granularity, "scenario": scenario,
            "disease": disease, "country": country,
            "state": eff_state, "district": eff_district, "mandal": mandal, "locality": locality,
            "date_field": date_field, "classification": classification, "outcome": outcome,
            "date_from": str(date_from) if date_from else None, "date_to": str(date_to) if date_to else None,
            "verification_status": verification_status, "facility_name": facility_name,
        },
    )

    if not inspect(db.connection()).has_table(SurveillanceCase.__tablename__):
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "jurisdiction": scope,
            "dimension": dimension,
            "granularity": granularity,
            "scenario": scenario,
            "disclaimer": "Near-real-time clinical surveillance from participating VRITAN facilities; not population-wide disease prevalence.",
            "summary": {"confirmed_cases": 0, "suspected_cases": 0, "probable_cases": 0, "ruled_out_cases": 0, "pending_verification": 0, "unknown_geo_cases": 0},
            "state_breakdown": [], "district_breakdown": [], "mandal_breakdown": [], "locality_breakdown": [],
            "disease_breakdown": [], "cross_jurisdiction_referrals": [], "facility_contributions": [],
            "daily_trends": [], "progression": {"granularity": granularity, "series": [], "timeline_frames": []},
            "forecast": {"status": "insufficient_data", "forecast_points": [], "validation": None},
            "alerts": [], "diseases": [], "scenarios_available": ["live", "nipah_449", "hyd_356_ap", "multi_disease_2026"],
        }

    diseases_by_id = {d.id: d for d in db.query(SurveillanceDisease).all()}
    target_disease_id: int | None = None
    if disease and disease.strip():
        needle = disease.strip().lower()
        for d in diseases_by_id.values():
            if d.canonical_name.lower() == needle or d.disease_code.lower() == needle:
                target_disease_id = d.id
                break
        if target_disease_id is None:
            return {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "jurisdiction": scope,
                "dimension": dimension,
                "granularity": granularity,
                "scenario": scenario,
                "disclaimer": "Near-real-time clinical surveillance from participating VRITAN facilities; not population-wide disease prevalence.",
                "summary": {"confirmed_cases": 0, "suspected_cases": 0, "probable_cases": 0, "ruled_out_cases": 0, "pending_verification": 0, "unknown_geo_cases": 0},
                "state_breakdown": [], "district_breakdown": [], "mandal_breakdown": [], "locality_breakdown": [],
                "disease_breakdown": [], "cross_jurisdiction_referrals": [], "facility_contributions": [],
                "daily_trends": [], "progression": {"granularity": granularity, "series": [], "timeline_frames": []},
                "forecast": {"status": "insufficient_data", "forecast_points": [], "validation": None},
                "alerts": [],
                "diseases": [{"id": d.id, "code": d.disease_code, "name": d.canonical_name} for d in diseases_by_id.values()],
                "scenarios_available": ["live", "nipah_449", "hyd_356_ap", "multi_disease_2026"],
            }

    q = db.query(SurveillanceCase).filter(
        SurveillanceCase.is_synthetic.is_(synthetic), SurveillanceCase.status != "withdrawn",
    )
    if scenario == "nipah_449":
        # Releases before scenario keys stored the original synthetic cases under the default key.
        q = q.filter(SurveillanceCase.scenario_key.in_(("live", scenario)))
    else:
        q = q.filter(SurveillanceCase.scenario_key == scenario)
    if target_disease_id is not None:
        q = q.filter(SurveillanceCase.disease_id == target_disease_id)
    if classification and classification.strip():
        q = q.filter(SurveillanceCase.status == classification.strip().lower())
    if outcome and outcome.strip():
        q = q.filter(func.lower(SurveillanceCase.clinical_outcome) == outcome.strip().lower())
    if verification_status and verification_status.strip():
        q = q.filter(SurveillanceCase.clinical_verification_status == verification_status.strip().lower())
    if facility_name and facility_name.strip():
        q = q.filter(SurveillanceCase.treat_facility_name.ilike(f"%{facility_name.strip()}%"))

    raw_cases = q.all()
    releasable = _live_release_partition(raw_cases) if not synthetic else None
    filtered_cases: list[tuple[SurveillanceCase, tuple[str, str, str, str, str | None, bool]]] = []
    privacy_suppressed = False
    suppressed_keys = [set(), set(), set()]
    for c in raw_cases:
        if dimension == "exposure" and not (c.exp_verified and c.exp_state):
            continue
        geo = _case_geo(c, dimension)
        c_country, c_state, c_dist, c_mandal, c_loc, _ = geo
        if c_country.casefold() != scope["country"].casefold():
            continue
        if eff_state and c_state.lower() != eff_state.lower():
            continue
        if eff_district and c_dist.lower() != eff_district.lower():
            continue
        if mandal and c_mandal.lower() != mandal.strip().lower():
            continue
        if locality and (c_loc or "").lower() != locality.strip().lower():
            continue
        dval = _case_date(c, date_field)
        if date_from and (not dval or dval < date_from):
            continue
        if date_to and (not dval or dval > date_to):
            continue
        if releasable is not None and c.id not in releasable:
            privacy_suppressed = True
            suppressed_keys[0].add((c_state,))
            suppressed_keys[1].add((c_state, c_dist))
            suppressed_keys[2].add((c_state, c_dist, c_mandal))
        else:
            filtered_cases.append((c, geo))

    summary = {
        "total_episodes": len(filtered_cases),
        "confirmed_cases": 0,
        "suspected_cases": 0,
        "probable_cases": 0,
        "ruled_out_cases": 0,
        "historical_cases": 0,
        "pending_verification": 0,
        "unknown_geo_cases": 0,
        "recovered_cases": 0,
        "deceased_cases": 0,
        "teleconsultation_cases": 0,
        "mapped_cases": 0,
    }
    state_map: dict[str, dict] = {}
    dist_map: dict[tuple[str, str], dict] = {}
    mandal_map: dict[tuple[str, str, str], dict] = {}
    locality_map: dict[tuple[str, str, str, str], dict] = {}
    trend_map: dict[str, dict] = {}
    fac_map: dict[str, dict] = {}
    ref_map: dict[tuple[str, str], int] = {}
    includes_synthetic = synthetic

    def _inc(bucket: dict, c: SurveillanceCase, unmapped: bool):
        bucket["total"] += 1
        if c.status == "confirmed":
            bucket["confirmed_cases"] += 1
        elif c.status == "suspected":
            bucket["suspected_cases"] += 1
        elif c.status == "probable":
            bucket["probable_cases"] += 1
        elif c.status == "ruled_out":
            bucket["ruled_out_cases"] += 1
        if c.clinical_verification_status == "pending_verification":
            bucket["pending_verification"] += 1
        if unmapped:
            bucket["unknown_geo_cases"] += 1

    def _new_bucket(**extra):
        return {**extra, "total": 0, "confirmed_cases": 0, "suspected_cases": 0, "probable_cases": 0, "ruled_out_cases": 0, "pending_verification": 0, "unknown_geo_cases": 0}

    for c, (c_country, c_state, c_dist, c_mandal, c_loc, unmapped) in filtered_cases:
        if c.is_synthetic:
            includes_synthetic = True
        if c.status == "confirmed":
            summary["confirmed_cases"] += 1
        elif c.status == "suspected":
            summary["suspected_cases"] += 1
        elif c.status == "probable":
            summary["probable_cases"] += 1
        elif c.status == "ruled_out":
            summary["ruled_out_cases"] += 1
        elif c.status == "historical":
            summary["historical_cases"] += 1
        if c.clinical_verification_status == "pending_verification":
            summary["pending_verification"] += 1
        if unmapped:
            summary["unknown_geo_cases"] += 1
        else:
            summary["mapped_cases"] += 1
        if (c.clinical_outcome or "").lower() == "recovered":
            summary["recovered_cases"] += 1
        elif (c.clinical_outcome or "").lower() == "deceased":
            summary["deceased_cases"] += 1
        if c.treat_is_teleconsultation:
            summary["teleconsultation_cases"] += 1

        sb = state_map.setdefault(c_state, _new_bucket(country=c_country, state=c_state))
        _inc(sb, c, unmapped)
        db_row = dist_map.setdefault((c_state, c_dist), _new_bucket(state=c_state, district=c_dist))
        _inc(db_row, c, unmapped)
        mb = mandal_map.setdefault((c_state, c_dist, c_mandal), _new_bucket(state=c_state, district=c_dist, mandal=c_mandal))
        _inc(mb, c, unmapped)
        loc_key = c_loc or "Unspecified Locality"
        lb = locality_map.setdefault((c_state, c_dist, c_mandal, loc_key), _new_bucket(state=c_state, district=c_dist, mandal=c_mandal, locality=loc_key))
        _inc(lb, c, unmapped)

        dval = _case_date(c, date_field)
        dk = dval.isoformat() if dval else "Undated"
        tb = trend_map.setdefault(dk, _new_bucket(date=dk))
        _inc(tb, c, unmapped)

        if scope["level"] == "National" or dimension == "treatment":
            fname = c.treat_facility_name or "Unspecified Facility"
            fb = fac_map.setdefault(fname, _new_bucket(facility_name=fname, state=c.treat_state or "Unknown", district=c.treat_district or "Unknown", is_independent_clinic=bool(c.treat_is_independent_clinic)))
            _inc(fb, c, unmapped)

        if scope["level"] in {"National", "State"} and c.res_state and c.treat_state and c.res_state != "Unknown" and c.treat_state != "Unknown" and c.res_state != c.treat_state:
            ref_map[(c.res_state, c.treat_state)] = ref_map.get((c.res_state, c.treat_state), 0) + (1 if c.status == "confirmed" else 0)

    summary["reporting_completeness_pct"] = round(
        (summary["mapped_cases"] / summary["total_episodes"]) * 100.0, 1
    ) if summary["total_episodes"] else None

    last_job_at = max((c.last_updated_at for c, _geo in filtered_cases if c.last_updated_at), default=None)

    # Granular locality/ward view always enforces small-cohort + complementary suppression (k >= 5)
    suppressed_localities = apply_cohort_suppression(
        sorted(locality_map.values(), key=lambda x: x["confirmed_cases"], reverse=True),
        count_field="confirmed_cases",
        min_cohort=DEFAULT_MIN_COHORT,
    )
    for row in suppressed_localities:
        if row["suppressed"]:
            for field in _new_bucket():
                row[field] = None
    referrals = apply_cohort_suppression(
        [{"resident_state": rs, "treatment_state": ts, "confirmed_cases": cnt} for (rs, ts), cnt in ref_map.items() if cnt > 0],
        count_field="confirmed_cases",
        min_cohort=DEFAULT_MIN_COHORT,
    )

    alert_q = db.query(SurveillanceAlert).filter(
        SurveillanceAlert.dimension == dimension, SurveillanceAlert.country == scope["country"],
        SurveillanceAlert.is_synthetic.is_(synthetic), SurveillanceAlert.scenario_key == scenario,
    )
    if target_disease_id is not None:
        alert_q = alert_q.filter(SurveillanceAlert.disease_id == target_disease_id)
    if eff_state:
        alert_q = alert_q.filter(SurveillanceAlert.state == eff_state)
    if eff_district:
        alert_q = alert_q.filter(SurveillanceAlert.district == eff_district)
    alerts = [
        {
            "alert_uid": a.alert_uid,
            "dimension": a.dimension,
            "scenario_key": a.scenario_key,
            "disease": diseases_by_id[a.disease_id].canonical_name if a.disease_id in diseases_by_id else None,
            "state": a.state,
            "district": a.district,
            "severity": a.severity,
            "title": a.title,
            "summary": a.summary if synthetic else "Disease-specific reporting threshold reached",
            "case_count": a.case_count if synthetic else None,
            "threshold_used": a.threshold_used,
            "status": a.status,
            "assigned_to_name": a.assigned_to_name,
            "acknowledged_at": a.acknowledged_at.isoformat() if a.acknowledged_at else None,
            "human_verified_at": a.human_verified_at.isoformat() if a.human_verified_at else None,
            "outbreak_declared": bool(a.outbreak_declared),
            "outbreak_declaration_note": a.outbreak_declaration_note,
            "closed_at": a.closed_at.isoformat() if a.closed_at else None,
            "closure_summary": a.closure_summary,
            "withdrawn_reason": a.withdrawn_reason,
            "is_synthetic": a.is_synthetic,
            "triggered_at": a.triggered_at.isoformat() if a.triggered_at else None,
        }
        for a in alert_q.order_by(SurveillanceAlert.triggered_at.desc()).limit(30).all()
    ]

    disease_map: dict[int, dict] = {}
    for c, (_c_country, _c_state, _c_dist, _c_mandal, _c_loc, unmapped) in filtered_cases:
        dis = diseases_by_id.get(c.disease_id)
        if not dis:
            continue
        dbkt = disease_map.setdefault(
            dis.id,
            _new_bucket(
                disease_code=dis.disease_code,
                disease_name=dis.canonical_name,
                category=dis.category,
                alert_threshold_daily=dis.alert_threshold_daily,
                notifiable=dis.notifiable,
            ),
        )
        _inc(dbkt, c, unmapped)

    ordered_daily_trends = add_daily_indicators(sorted(trend_map.values(), key=lambda x: x["date"]))
    progression = compute_progression_and_playback(
        filtered_cases,
        granularity=granularity,
        date_field=date_field,
        case_date_fn=_case_date,
    )
    forecast = compute_short_term_forecast(ordered_daily_trends if disease else [], horizon=7)
    if privacy_suppressed:
        forecast = {"status": "insufficient_data", "reason": "Privacy-suppressed observations prevent a regional forecast.",
                    "forecast_points": [], "validation": None}

    def regional_rows(rows, fields, withheld):
        normalized = {(key,) if isinstance(key, str) else key: row for key, row in rows.items()}
        for key in withheld:
            if key not in normalized and len(fields) < 3:
                normalized[key] = {**dict(zip(fields, key)), "confirmed_cases": None,
                                   "suppressed": True, "data_status": "suppressed"}
        for row in normalized.values():
            row.setdefault("data_status", "reported" if row["confirmed_cases"] else "zero_cases")
        return sorted(normalized.values(), key=lambda row: row["confirmed_cases"] or 0, reverse=True)

    db.commit()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "anonymized": True,
        "minimum_cohort": DEFAULT_MIN_COHORT,
        "jurisdiction": scope,
        "dimension": dimension,
        "granularity": granularity,
        "scenario": scenario,
        "scenarios_available": ["live", *DEMO_SCENARIOS],
        "privacy_suppressed": privacy_suppressed,
        "data_status": ("reported" if filtered_cases else "suppressed" if privacy_suppressed else "unavailable"),
        "filters_applied": {
            "dimension": dimension,
            "granularity": granularity,
            "scenario": scenario,
            "disease": disease,
            "country": country,
            "state": eff_state,
            "district": eff_district,
            "mandal": mandal,
            "locality": locality,
            "date_field": date_field,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
            "classification": classification,
            "outcome": outcome,
            "verification_status": verification_status,
            "facility_name": facility_name,
        },
        "includes_synthetic": includes_synthetic,
        "synthetic_warning": "SYNTHETIC DEMONSTRATION — NOT A REAL OUTBREAK" if includes_synthetic else None,
        "disclaimer": (
            "Near-real-time clinical surveillance reported by participating VRITAN healthcare facilities only. "
            "Figures do not represent total population-wide disease prevalence."
        ),
        "last_successful_processing_at": last_job_at.isoformat() if last_job_at else None,
        "summary": summary,
        "state_breakdown": regional_rows(state_map, ("state",), suppressed_keys[0]),
        "district_breakdown": regional_rows(dist_map, ("state", "district"), suppressed_keys[1]),
        "mandal_breakdown": regional_rows(mandal_map, ("state", "district", "mandal"), suppressed_keys[2]),
        "locality_breakdown": suppressed_localities[:60],
        "disease_breakdown": sorted(disease_map.values(), key=lambda x: x["confirmed_cases"], reverse=True),
        "cross_jurisdiction_referrals": referrals,
        "facility_contributions": sorted(fac_map.values(), key=lambda x: x["total"], reverse=True)[:30],
        "daily_trends": ordered_daily_trends,
        "progression": progression,
        "forecast": forecast,
        "alerts": alerts,
        "diseases": [{"id": d.id, "code": d.disease_code, "name": d.canonical_name, "category": d.category, "alert_threshold_daily": d.alert_threshold_daily} for d in diseases_by_id.values()],
    }


@router.get("/surveillance/resources")
def get_surveillance_healthcare_resources(
    state: Optional[str] = Query(default=None),
    district: Optional[str] = Query(default=None),
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    """Real facility, doctor, lab demand & pharmacy stock resource intelligence without fabricated beds."""
    scope = resolve_government_scope(db, current_user)
    eff_state, eff_district = enforce_dimension_jurisdiction(scope, requested_state=state, requested_district=district)
    record_and_guard_query(
        db, current_user=current_user, scope=scope, action="surveillance_resources",
        filters={"state": eff_state, "district": eff_district},
    )
    res = compute_healthcare_resource_intelligence(db, scope, requested_state=eff_state, requested_district=eff_district)
    db.commit()
    return res


@router.get("/surveillance/report/export")
def export_surveillance_report(
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    dimension: str = Query(default="residential", pattern="^(residential|treatment|exposure)$"),
    granularity: str = Query(default="daily", pattern="^(daily|weekly|monthly|yearly)$"),
    scenario: str = Query(default="live"),
    disease: Optional[str] = Query(default=None),
    country: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    district: Optional[str] = Query(default=None),
    mandal: Optional[str] = Query(default=None),
    locality: Optional[str] = Query(default=None),
    date_field: str = Query(
        default="diagnosis_date",
        pattern="^(appointment_date|onset_date|diagnosis_date|reporting_date|confirmation_date)$",
    ),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    classification: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    facility_name: Optional[str] = Query(default=None),
    include_synthetic: bool = Query(default=True),
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    """Download privacy-protected, watermarked epidemiological summary report (CSV or JSON)."""
    overview = get_disease_surveillance_overview(
        dimension=dimension, granularity=granularity, scenario=scenario,
        disease=disease, country=country, state=state, district=district,
        mandal=mandal, locality=locality, date_field=date_field,
        date_from=date_from, date_to=date_to, classification=classification,
        outcome=outcome, verification_status=verification_status,
        facility_name=facility_name, include_synthetic=include_synthetic,
        current_user=current_user, db=db,
    )
    content, media_type, filename = generate_privacy_protected_export(overview, export_format=format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/surveillance/demo/load")
def load_synthetic_surveillance_demo(
    scenario_key: str = Body(default="nipah_449", embed=True),
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    """Idempotently load isolated synthetic clinical surveillance scenarios through the real pipeline."""
    from services.surveillance_synthetic_demo import seed_surveillance_scenario

    if app_environment() not in {"test", "staging"}:
        raise HTTPException(status_code=404, detail="Synthetic scenario loading is available in staging")
    if not isinstance(current_user, Admin):
        raise HTTPException(status_code=403, detail="Only an administrator can load a synthetic scenario")
    if scenario_key not in DEMO_SCENARIOS:
        raise HTTPException(status_code=422, detail="Select one synthetic demonstration")
    try:
        result = seed_surveillance_scenario(db, scenario_key=scenario_key)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {**result, "notice": "SYNTHETIC DEMONSTRATION ONLY — NOT A REAL OUTBREAK"}


@router.post("/surveillance/backfill")
def trigger_surveillance_backfill(
    dry_run: bool = Body(default=True),
    limit: int = Body(default=100, ge=1, le=500),
    allow_gemini: bool = Body(default=False),
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    if not isinstance(current_user, Admin):
        raise HTTPException(status_code=403, detail="Only system administrators may execute historical backfill")
    from services.surveillance_pipeline import run_surveillance_backfill

    report = run_surveillance_backfill(
        db, include_synthetic_only=True, dry_run=dry_run, limit=limit,
        allow_gemini=allow_gemini, actor_user_id=None,
    )
    db.commit()
    return report


@router.post("/surveillance/jobs/retry")
def retry_surveillance_jobs(
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    if not isinstance(current_user, Admin):
        raise HTTPException(status_code=403, detail="Only system administrators may retry surveillance jobs")
    from services.surveillance_pipeline import process_due_surveillance_jobs
    from sqlalchemy.orm import sessionmaker

    processed = process_due_surveillance_jobs(sessionmaker(db.get_bind()), limit=20)
    return {"retried_and_processed": processed}


def _scoped_alert(db, current_user, alert_uid, *, lock=False):
    query = db.query(SurveillanceAlert).filter_by(alert_uid=alert_uid)
    alert = (query.with_for_update() if lock else query).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Surveillance alert not found")
    scope = resolve_government_scope(db, current_user, synthetic=alert.is_synthetic)
    if (alert.country != scope["country"]
            or (scope["state"] and (alert.state or "").casefold() != scope["state"].casefold())
            or (scope["district"] and (alert.district or "").casefold() != scope["district"].casefold())):
        raise HTTPException(status_code=404, detail="Surveillance alert not found")
    return alert, scope


@router.get("/surveillance/alerts/{alert_uid}")
def get_surveillance_alert_detail(
    alert_uid: str,
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    alert, scope = _scoped_alert(db, current_user, alert_uid)
    record_and_guard_query(db, current_user=current_user, scope=scope,
                           action="surveillance_alert_detail", filters={"alert_uid": alert_uid})
    actions = (
        db.query(SurveillanceAlertAction)
        .filter_by(alert_id=alert.id)
        .order_by(SurveillanceAlertAction.created_at.asc(), SurveillanceAlertAction.id.asc())
        .all()
    )
    db.commit()
    return {
        "alert_uid": alert.alert_uid,
        "dimension": alert.dimension,
        "scenario_key": alert.scenario_key,
        "state": alert.state,
        "district": alert.district,
        "severity": alert.severity,
        "title": alert.title,
        "summary": alert.summary if alert.is_synthetic else "Disease-specific reporting threshold reached",
        "case_count": alert.case_count if alert.is_synthetic else None,
        "threshold_used": alert.threshold_used,
        "status": alert.status,
        "assigned_to_name": alert.assigned_to_name,
        "acknowledged_at": alert.acknowledged_at.isoformat() if alert.acknowledged_at else None,
        "human_verified_at": alert.human_verified_at.isoformat() if alert.human_verified_at else None,
        "outbreak_declared": bool(alert.outbreak_declared),
        "outbreak_declaration_note": alert.outbreak_declaration_note,
        "closed_at": alert.closed_at.isoformat() if alert.closed_at else None,
        "closure_summary": alert.closure_summary,
        "withdrawn_reason": alert.withdrawn_reason,
        "is_synthetic": alert.is_synthetic,
        "actions": [
            {
                "id": act.id,
                "action_type": act.action_type,
                "actor_name": act.actor_name,
                "notes": act.notes,
                "created_at": act.created_at.isoformat() if act.created_at else None,
            }
            for act in actions
        ],
    }


@router.post("/surveillance/alerts/{alert_uid}/manage")
def manage_surveillance_alert(
    alert_uid: str,
    action: str = Body(..., pattern="^(acknowledge|start_investigation|assign|investigation_update|response_action|resource_request|verify_human|declare_outbreak|resolve|close)$"),
    notes: Optional[str] = Body(default=None, max_length=2000),
    assigned_to_user_id: Optional[int] = Body(default=None, gt=0),
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    """
    Authorized Outbreak Response Workflow: acknowledgement, assignment, investigation notes,
    response actions, mandatory human clinical/epidemiological verification, outbreak declaration & closure.
    """
    alert, scope = _scoped_alert(db, current_user, alert_uid, lock=True)
    notes = (notes or "").strip()
    if alert.status == "closed":
        raise HTTPException(status_code=409, detail="The investigation has been closed")

    if alert.status == "withdrawn_after_correction" and action != "close":
        raise HTTPException(status_code=409, detail="Alert was withdrawn after clinical correction; cannot escalate or declare outbreak.")

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    actor = _actor_display_name(db, current_user)

    if action not in {"acknowledge", "assign"} and not notes:
        raise HTTPException(status_code=422, detail="Provide the aggregate investigation rationale or action details")
    if action == "acknowledge":
        if alert.status == "active":
            alert.status = "acknowledged"
        if alert.acknowledged_at is None:
            alert.acknowledged_by_user_id = current_user.id
            alert.acknowledged_at = now
    elif action == "assign":
        assignee = db.get(User, assigned_to_user_id) if assigned_to_user_id else None
        if not assignee or assignee.role != "government_authority" or assignee.verification_status != "APPROVED":
            raise HTTPException(status_code=422, detail="Choose an approved government officer")
        _scoped_alert(db, assignee, alert_uid)
        alert.assigned_to_user_id = assignee.id
        alert.assigned_to_name = _actor_display_name(db, assignee)[:120]
        if alert.status in {"active", "acknowledged"}:
            alert.status = "under_investigation"
    elif action in {"start_investigation", "investigation_update"}:
        if alert.status in {"active", "acknowledged"}:
            alert.status = "under_investigation"
    elif action in {"response_action", "resource_request"}:
        if alert.status in {"active", "acknowledged", "under_investigation"}:
            alert.status = "response_active"
    elif action == "verify_human":
        alert.human_verified_by_user_id = current_user.id
        alert.human_verified_at = now
        if alert.status in {"active", "acknowledged"}:
            alert.status = "verified_under_review"
    elif action == "declare_outbreak":
        if alert.is_synthetic:
            raise HTTPException(status_code=409, detail="Synthetic demonstrations cannot be declared official outbreaks")
        if alert.human_verified_at is None or alert.human_verified_by_user_id is None:
            raise HTTPException(
                status_code=409,
                detail="Authorized human verification is required before declaring an outbreak.",
            )
        alert.outbreak_declared = True
        alert.outbreak_declaration_note = notes
        alert.status = "outbreak_declared"
    elif action == "resolve":
        alert.status = "resolved"
    elif action == "close":
        alert.status = "closed"
        alert.closed_by_user_id = current_user.id
        alert.closed_at = now
        alert.closure_summary = notes

    admin = isinstance(current_user, Admin)
    db.add(SurveillanceAlertAction(
        alert_id=alert.id,
        actor_user_id=None if admin else current_user.id,
        actor_name=actor,
        action_type=action,
        notes=(notes or "").strip() or (f"Assigned to {alert.assigned_to_name}" if action == "assign" else None),
    ))
    db.add(SurveillanceAuditLog(
        actor_user_id=None if admin else current_user.id,
        actor_role="admin" if admin else current_user.role,
        action=f"alert_{action}",
        jurisdiction_scope=scope.get("label"),
        details_json=json.dumps({"alert_uid": alert.alert_uid, "status": alert.status,
                                 "outbreak_declared": alert.outbreak_declared, "admin_id": current_user.id if admin else None}),
    ))
    db.commit()
    return {
        "alert_uid": alert.alert_uid,
        "status": alert.status,
        "assigned_to_name": alert.assigned_to_name,
        "human_verified_at": alert.human_verified_at.isoformat() if alert.human_verified_at else None,
        "outbreak_declared": bool(alert.outbreak_declared),
        "closed_at": alert.closed_at.isoformat() if alert.closed_at else None,
    }


@router.post("/surveillance/alerts/{alert_uid}/acknowledge")
def acknowledge_surveillance_alert(
    alert_uid: str,
    current_user: User = Depends(_require_gov_or_admin),
    db: Session = Depends(get_db),
):
    return manage_surveillance_alert(alert_uid=alert_uid, action="acknowledge", notes=None,
                                     assigned_to_user_id=None, current_user=current_user, db=db)
