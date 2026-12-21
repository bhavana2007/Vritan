"""Deterministic synthetic outbreak & multi-disease surveillance scenarios processed via the real clinical pipeline."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot
from lab_models import LabOrder, LabOrderItem, LabResult, ResultVerification
from models import Doctor, Patient, User, VerificationState
from org_models import Branch, Organization
from services.geo_registry import ensure_geo_catalog, match_geo_location, record_patient_address_change
from services.surveillance_extractor import ensure_disease_catalog
from services.surveillance_pipeline import (
    _evaluate_alerts,
    recalculate_daily_aggregates,
    upsert_consultation_report,
)
from surveillance_models import SurveillanceCase


# Scenario 1: Exact mandal allocation reconciling to 449 confirmed Nipah cases
NIPAH_SYNTHETIC_MANDAL_PLAN = [
    ("Telangana", "Hyderabad", "Shaikpet", 65, "HYD"),
    ("Telangana", "Hyderabad", "Khairatabad", 50, "HYD"),
    ("Telangana", "Hyderabad", "Charminar", 45, "HYD"),
    ("Telangana", "Hyderabad", "Serilingampally", 35, "HYD"),
    ("Telangana", "Rangareddy", "Rajendranagar", 45, "HYD"),
    ("Telangana", "Rangareddy", "Shamshabad", 35, "HYD"),
    ("Andhra Pradesh", "West Godavari", "Bhimavaram", 50, "AP_BHV"),
    ("Andhra Pradesh", "West Godavari", "Narsapur", 40, "HYD"),
    ("Andhra Pradesh", "Krishna", "Vijayawada Central", 30, "HYD"),
    ("Andhra Pradesh", "Krishna", "Gannavaram", 20, "HYD"),
    ("Kerala", "Kozhikode", "Perambra", 20, "KZK"),
    ("Kerala", "Kozhikode", "Kozhikode North", 14, "KZK"),
]

# Scenario 2: Original scenario — 356 confirmed cases in Hyderabad + additional cases across Andhra Pradesh
HYD_356_AP_MANDAL_PLAN = [
    ("Telangana", "Hyderabad", "Shaikpet", 112, "HYD"),
    ("Telangana", "Hyderabad", "Khairatabad", 94, "HYD"),
    ("Telangana", "Hyderabad", "Charminar", 82, "HYD"),
    ("Telangana", "Hyderabad", "Serilingampally", 68, "HYD"),  # Total Hyderabad residents = 356
    ("Andhra Pradesh", "Krishna", "Vijayawada Central", 42, "AP_VJW"),
    ("Andhra Pradesh", "Visakhapatnam", "Visakhapatnam Urban", 23, "AP_VSP"),
    ("Andhra Pradesh", "West Godavari", "Bhimavaram", 16, "AP_BHV"),
    ("Andhra Pradesh", "Tirupati", "Tirupati Urban", 12, "AP_TPT"),
]


def _ensure_syn_facility(
    db: Session,
    *,
    vritan_id: str,
    org_name: str,
    branch_name: str,
    state: str,
    district: str,
    city: str,
    pincode: str,
    lat: str,
    lng: str,
    doc_email: str,
    doc_name: str,
) -> tuple[Organization, Branch, User]:
    org = db.query(Organization).filter_by(vritan_id=vritan_id).first()
    if not org:
        org = Organization(
            name=org_name,
            vritan_id=vritan_id,
            organization_type="Hospital",
            city=city,
            district=district,
            state=state,
            country="India",
            pincode=pincode,
            verification_status=VerificationState.APPROVED.value,
            status="ACTIVE",
        )
        db.add(org)
        db.flush()
    branch = db.query(Branch).filter_by(organization_id=org.id, name=branch_name).first()
    if not branch:
        branch = Branch(
            organization_id=org.id,
            name=branch_name,
            city=city,
            district=district,
            state=state,
            pincode=pincode,
            latitude=lat,
            longitude=lng,
            location_verified=True,
            is_default=True,
            verification_status=VerificationState.APPROVED.value,
            status="ACTIVE",
            is_active=True,
        )
        db.add(branch)
        db.flush()
    doc_user = db.query(User).filter_by(email=doc_email).first()
    if not doc_user:
        doc_user = User(
            email=doc_email,
            role="doctor",
            verification_status=VerificationState.APPROVED.value,
            vritan_id=f"VR-DR-{vritan_id.replace('VR-SURV-', '')}",
        )
        db.add(doc_user)
        db.flush()
        db.add(Doctor(
            user_id=doc_user.id,
            full_name=doc_name,
            email=doc_email,
            hospital=org_name,
            hospital_vritan_id=vritan_id,
            specialization="Infectious Diseases",
            medical_license_number=f"SYN-MCI-{vritan_id}",
            clinic_state=state,
            clinic_district=district,
            clinic_city=city,
            clinic_pin_code=pincode,
            clinic_latitude=lat,
            clinic_longitude=lng,
            clinic_location_verified=True,
            is_verified=True,
            verification_status=VerificationState.APPROVED.value,
        ))
        db.flush()
    return org, branch, doc_user


def _build_facility_map(db: Session) -> dict[str, tuple[Branch, User]]:
    _, br_hyd, dr_hyd = _ensure_syn_facility(
        db, vritan_id="VR-SURV-HYD-01", org_name="VRITAN Synthetic Institute of Infectious Diseases",
        branch_name="Hyderabad Fever Referral Wing", state="Telangana", district="Hyderabad",
        city="Hyderabad", pincode="500034", lat="17.4156", lng="78.4347",
        doc_email="dr.nipah.hyd@demo.vritan.internal", doc_name="Dr. Kavya Rao (Synthetic)",
    )
    _, br_hyd_sec, dr_hyd_sec = _ensure_syn_facility(
        db, vritan_id="VR-SURV-HYD-02", org_name="Deccan Multi-Specialty Hospital (Synthetic)",
        branch_name="Gachibowli Tertiary Block", state="Telangana", district="Hyderabad",
        city="Hyderabad", pincode="500032", lat="17.4401", lng="78.3489",
        doc_email="dr.nipah.hyd2@demo.vritan.internal", doc_name="Dr. Rohan Verma (Synthetic)",
    )
    _, br_bhv, dr_bhv = _ensure_syn_facility(
        db, vritan_id="VR-SURV-BHV-01", org_name="Coastal Delta Regional Hospital (Synthetic)",
        branch_name="Bhimavaram General Wing", state="Andhra Pradesh", district="West Godavari",
        city="Bhimavaram", pincode="534201", lat="16.5449", lng="81.5212",
        doc_email="dr.nipah.bhv@demo.vritan.internal", doc_name="Dr. Srinivas Naidu (Synthetic)",
    )
    _, br_kzk, dr_kzk = _ensure_syn_facility(
        db, vritan_id="VR-SURV-KZK-01", org_name="Malabar Public Care Center (Synthetic)",
        branch_name="Kozhikode Containment Wing", state="Kerala", district="Kozhikode",
        city="Kozhikode", pincode="673008", lat="11.2725", lng="75.8371",
        doc_email="dr.nipah.kzk@demo.vritan.internal", doc_name="Dr. Meera Nair (Synthetic)",
    )
    _, br_mum, dr_mum = _ensure_syn_facility(
        db, vritan_id="VR-SURV-MUM-01", org_name="Western Metro Care Hospital (Synthetic)",
        branch_name="Andheri Infectious Diseases Unit", state="Maharashtra", district="Mumbai",
        city="Mumbai", pincode="400053", lat="19.1364", lng="72.8296",
        doc_email="dr.surv.mum@demo.vritan.internal", doc_name="Dr. Ananya Deshmukh (Synthetic)",
    )
    _, br_del, dr_del = _ensure_syn_facility(
        db, vritan_id="VR-SURV-DEL-01", org_name="Capital Public Health Center (Synthetic)",
        branch_name="Chanakyapuri Referral Wing", state="Delhi", district="New Delhi",
        city="New Delhi", pincode="110029", lat="28.5672", lng="77.2100",
        doc_email="dr.surv.del@demo.vritan.internal", doc_name="Dr. Vikram Malhotra (Synthetic)",
    )
    facilities = {
        "HYD": (br_hyd, dr_hyd),
        "HYD2": (br_hyd_sec, dr_hyd_sec),
        "AP_BHV": (br_bhv, dr_bhv),
        "KZK": (br_kzk, dr_kzk),
        "MUM": (br_mum, dr_mum),
        "DEL": (br_del, dr_del),
    }
    for key, city, district, pin, lat, lng in (
        ("AP_VJW", "Vijayawada", "Krishna", "520002", "16.5062", "80.6480"),
        ("AP_VSP", "Visakhapatnam", "Visakhapatnam", "530002", "17.7041", "83.3075"),
        ("AP_TPT", "Tirupati", "Tirupati", "517501", "13.6288", "79.4192"),
    ):
        _, branch, doctor = _ensure_syn_facility(
            db, vritan_id=f"VR-SURV-{key.replace('_', '-')}", org_name=f"{city} Hospital (Synthetic)",
            branch_name=f"{city} Diagnostic Wing (Synthetic)", state="Andhra Pradesh", district=district,
            city=city, pincode=pin, lat=lat, lng=lng, doc_email=f"{key.lower()}@demo.vritan.internal",
            doc_name=f"{city} Clinician (Synthetic)",
        )
        facilities[key] = (branch, doctor)
    return facilities


def _create_syn_patient(
    db: Session,
    uid_code: str,
    name: str,
    geo_tuple: tuple[str, str, str] | None,
    effective_from: datetime,
    *,
    pin: str | None = None,
) -> Patient:
    p_email = f"{uid_code.lower()}@demo.vritan.internal"
    u = db.query(User).filter_by(email=p_email).first()
    if not u:
        u = User(email=p_email, role="patient", verification_status=VerificationState.APPROVED.value, vritan_id=uid_code)
        db.add(u)
        db.flush()
    pat = db.query(Patient).filter_by(patient_uid=uid_code).first()
    if not pat:
        pat = Patient(
            user_id=u.id,
            patient_uid=uid_code,
            full_name=name,
            country="India",
            is_primary=True,
            consent_analytics=True,
        )
        db.add(pat)
        db.flush()
        if geo_tuple:
            st, dist, mandal = geo_tuple
            geo = match_geo_location(db, state=st, district=dist, mandal=mandal, pin_code=pin)
            record_patient_address_change(
                db, pat,
                country="India", state=st, district=dist, mandal=mandal,
                city=geo.locality if geo else mandal,
                municipality=geo.municipality if geo else None,
                pin_code=pin or (geo.pin_code if geo else None),
                geo_location_id=geo.id if geo else None,
                effective_from=effective_from,
            )
    return pat


def _record_syn_consult(
    db: Session,
    fac_map: dict[str, tuple[Branch, User]],
    pat: Patient,
    fac_key: str,
    consult_dt: datetime,
    payload: dict[str, Any],
    *,
    scenario_key: str,
    edit_payload: dict[str, Any] | None = None,
):
    branch, doc_user = fac_map[fac_key]
    slot = AppointmentSlot(
        doctor_id=doc_user.id,
        branch_id=branch.id,
        date=consult_dt.date(),
        start_time="09:00",
        end_time="09:30",
        status="BOOKED",
    )
    db.add(slot)
    db.flush()
    apt = Appointment(
        patient_id=pat.id,
        doctor_id=doc_user.id,
        branch_id=branch.id,
        slot_id=slot.id,
        appointment_type="Physical",
        consultation_mode="Offline",
        status="Completed",
        completed_at=consult_dt,
        booked_location_name=f"{branch.name}",
        booked_state=branch.state,
        booked_district=branch.district,
        booked_city=branch.city,
        booked_pincode=branch.pincode,
        booked_latitude=branch.latitude,
        booked_longitude=branch.longitude,
        booked_location_verified=True,
    )
    db.add(apt)
    db.flush()
    if payload.get("laboratory_findings") and str(payload.get("final_diagnosis", "")).startswith("Confirmed "):
        test, _, result = payload["laboratory_findings"].rpartition(" ")
        order = LabOrder(appointment_id=apt.id, patient_id=pat.id, doctor_id=doc_user.id,
                         status="Completed", notes="SYNTHETIC DEMONSTRATION — NOT A REAL OUTBREAK")
        item = LabOrderItem(order=order, test_name=test, category="Synthetic surveillance", status="Completed")
        item.results.append(LabResult(parameter_name=test, value=result, remarks="Synthetic demonstration"))
        order.verification = ResultVerification(verified_by_id=doc_user.id, verified_time=consult_dt,
                                               status="Verified", comments="Synthetic verification")
        db.add(order)
        db.flush()
    report, _ = upsert_consultation_report(
        db, apt, doc_user.id, payload, finalize=True, is_synthetic=True, scenario_key=scenario_key, allow_gemini=False,
        refresh_aggregates=False,
    )
    if edit_payload:
        upsert_consultation_report(
            db, apt, doc_user.id, edit_payload, finalize=True, change_reason="diagnostic_update",
            is_synthetic=True, scenario_key=scenario_key, allow_gemini=False,
            refresh_aggregates=False,
        )
    return report


def seed_synthetic_nipah_surveillance(db: Session) -> dict[str, Any]:
    """
    Scenario 1 ('nipah_449'): 449 confirmed Nipah virus cases across Telangana (275), AP (140), Kerala (34),
    including cross-state referrals, multi-visit dedup, suspected/ruled-out/historical & unmapped cases.
    """
    ensure_geo_catalog(db)
    ensure_disease_catalog(db)

    existing_demo = db.query(SurveillanceCase).filter(SurveillanceCase.scenario_key == "nipah_449").count()
    if existing_demo >= 449:
        return {"seeded": False, "already_present": True, "scenario_key": "nipah_449", "synthetic_cases": existing_demo, "confirmed": 449, "total_confirmed": 449}

    fac_map = _build_facility_map(db)
    base_dt = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=10)
    confirmed_counter = 0

    for state, district, mandal, count, fac_key in NIPAH_SYNTHETIC_MANDAL_PLAN:
        for i in range(count):
            confirmed_counter += 1
            uid = f"SYN-NIV-C-{confirmed_counter:04d}"
            pat = _create_syn_patient(db, uid, f"Synthetic Resident {confirmed_counter}", (state, district, mandal), base_dt - timedelta(days=30))
            d_off = confirmed_counter % 9
            cdt = base_dt + timedelta(days=d_off)
            exp_loc = {"country": "India", "state": state, "district": district, "mandal": mandal, "verified": True} if i < 6 else None
            _record_syn_consult(
                db, fac_map, pat, fac_key, cdt,
                {
                    "chief_complaints": "High fever, severe headache, altered sensorium for 3 days (SYNTHETIC)",
                    "clinical_description": "Acute febrile encephalitis picture compatible with Nipah virus infection.",
                    "preliminary_diagnosis": "Nipah virus suspected",
                    "final_diagnosis": "Confirmed Nipah Virus Disease",
                    "laboratory_findings": "Throat swab RT-PCR positive for Nipah virus (NiV)",
                    "clinical_outcome": "Recovered" if i % 4 == 0 else "Under Treatment",
                    "severity": "Severe" if i % 3 == 0 else "Moderate",
                    "disease_onset_date": (cdt - timedelta(days=2)).date(),
                    "diagnosis_date": cdt.date(),
                    "probable_exposure_location": exp_loc,
                },
                scenario_key="nipah_449",
            )
            if confirmed_counter <= 5:
                _record_syn_consult(
                    db, fac_map, pat, "HYD2", cdt + timedelta(days=1),
                    {
                        "chief_complaints": "Follow-up evaluation after tertiary referral",
                        "final_diagnosis": "Confirmed Nipah Virus Disease",
                        "laboratory_findings": "Repeated NiV IgM ELISA positive; continuing supportive care",
                    },
                    scenario_key="nipah_449",
                )

    for j in range(1, 13):
        geo_t = None if j <= 4 else ("Telangana", "Hyderabad", "Shaikpet")
        pat = _create_syn_patient(db, f"SYN-NIV-S-{j:03d}", f"Synthetic Suspected {j}", geo_t, base_dt - timedelta(days=30))
        _record_syn_consult(
            db, fac_map, pat, "HYD", base_dt + timedelta(days=j % 5),
            {
                "chief_complaints": "Acute fever and cough; awaiting RT-PCR result",
                "preliminary_diagnosis": "Nipah virus suspected",
                "prescribed_investigations": "Send throat swab and urine for NiV RT-PCR",
            },
            scenario_key="nipah_449",
        )

    for k in range(1, 7):
        pat = _create_syn_patient(db, f"SYN-NIV-R-{k:03d}", f"Synthetic RuledOut {k}", ("Telangana", "Hyderabad", "Khairatabad"), base_dt - timedelta(days=30))
        _record_syn_consult(
            db, fac_map, pat, "HYD", base_dt + timedelta(days=k % 4),
            {"preliminary_diagnosis": "Nipah virus suspected", "clinical_description": "Initial fever triage pending lab exclusion."},
            scenario_key="nipah_449",
            edit_payload={
                "final_diagnosis": "Nipah virus ruled out; viral URI",
                "laboratory_findings": "RT-PCR negative for Nipah virus; excluded",
                "clinical_outcome": "Recovered",
            },
        )

    for h in range(1, 4):
        pat = _create_syn_patient(db, f"SYN-NIV-H-{h:03d}", f"Synthetic Historical {h}", ("Kerala", "Kozhikode", "Perambra"), base_dt - timedelta(days=30))
        _record_syn_consult(
            db, fac_map, pat, "KZK", base_dt,
            {
                "clinical_description": "History of Nipah contact quarantine five years ago; routine checkup today, asymptomatic.",
                "final_diagnosis": "Healthy routine checkup",
            },
            scenario_key="nipah_449",
        )

    recalculate_daily_aggregates(db, is_synthetic=True)
    _evaluate_alerts(db, is_synthetic=True, scenario_key="nipah_449")
    db.commit()
    return {
        "seeded": True,
        "scenario_key": "nipah_449",
        "confirmed": confirmed_counter,
        "total_confirmed": confirmed_counter,
        "suspected": 12,
        "ruled_out": 6,
        "historical": 3,
        "unmapped_geo_suspected": 4,
    }


def seed_synthetic_hyd_356_ap_scenario(db: Session) -> dict[str, Any]:
    """
    Scenario 2 ('hyd_356_ap'): 356 confirmed cases in Hyderabad + 93 in Andhra Pradesh (449 confirmed),
    preserving all existing scenarios safely via separate scenario_key.
    """
    ensure_geo_catalog(db)
    ensure_disease_catalog(db)

    existing = db.query(SurveillanceCase).filter_by(scenario_key="hyd_356_ap", is_synthetic=True, status="confirmed").count()
    if existing == 449:
        return {"seeded": False, "already_present": True, "scenario_key": "hyd_356_ap", "confirmed": 449, "total_confirmed": 449, "hyderabad_confirmed": 356}
    if existing:
        raise ValueError("A different Hyderabad demonstration is already present in this database. Use an isolated clean staging database.")

    fac_map = _build_facility_map(db)
    base_dt = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=14)
    total_conf = 0
    hyd_conf = 0

    for state, district, mandal, count, fac_key in HYD_356_AP_MANDAL_PLAN:
        for i in range(count):
            total_conf += 1
            if district == "Hyderabad":
                hyd_conf += 1
            uid = f"SYN-H356-C-{total_conf:04d}"
            pat = _create_syn_patient(db, uid, f"Synthetic H356 Patient {total_conf}", (state, district, mandal), base_dt - timedelta(days=30))
            cdt = base_dt + timedelta(days=total_conf % 12)
            _record_syn_consult(
                db, fac_map, pat, fac_key, cdt,
                {
                    "chief_complaints": "High fever, severe myalgia and thrombocytopenia (SYNTHETIC)",
                    "clinical_description": "Hospitalized dengue/viral hemorrhagic cluster presentation.",
                    "final_diagnosis": "Confirmed Dengue Fever",
                    "laboratory_findings": "Dengue NS1 antigen & IgM ELISA positive",
                    "clinical_outcome": "Recovered" if i % 3 == 0 else "Under Treatment",
                    "severity": "Moderate",
                    "disease_onset_date": (cdt - timedelta(days=2)).date(),
                    "diagnosis_date": cdt.date(),
                },
                scenario_key="hyd_356_ap",
            )

    for j in range(1, 9):
        pat = _create_syn_patient(db, f"SYN-H356-S-{j:03d}", f"Synthetic H356 Suspected {j}", ("Telangana", "Hyderabad", "Shaikpet"), base_dt - timedelta(days=30))
        _record_syn_consult(
            db, fac_map, pat, "HYD", base_dt + timedelta(days=j % 5),
            {"preliminary_diagnosis": "Dengue fever suspected", "prescribed_investigations": "Order Dengue NS1 test"},
            scenario_key="hyd_356_ap",
        )

    recalculate_daily_aggregates(db, is_synthetic=True)
    _evaluate_alerts(db, is_synthetic=True, scenario_key="hyd_356_ap")
    db.commit()
    return {
        "seeded": True,
        "scenario_key": "hyd_356_ap",
        "confirmed": total_conf,
        "total_confirmed": total_conf,
        "hyderabad_confirmed": hyd_conf,
        "ap_confirmed": total_conf - hyd_conf,
    }


def seed_synthetic_multi_disease_scenario(db: Session) -> dict[str, Any]:
    """
    Scenario 3 ('multi_disease_2026'): Multi-disease (Dengue, Malaria, Tuberculosis, Cholera, Typhoid,
    Chikungunya, Influenza) distributed across states & multi-month/year dates for progression & forecasting.
    """
    ensure_geo_catalog(db)
    ensure_disease_catalog(db)

    existing = db.query(SurveillanceCase).filter(SurveillanceCase.scenario_key == "multi_disease_2026").count()
    if existing >= 90:
        return {"seeded": False, "already_present": True, "scenario_key": "multi_disease_2026", "confirmed": existing, "total_confirmed": existing}

    fac_map = _build_facility_map(db)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    disease_plan = [
        ("Dengue Fever", "Dengue NS1 antigen positive", ("Telangana", "Hyderabad", "Shaikpet"), "HYD", 28, "recent_daily"),
        ("Malaria", "Plasmodium falciparum RDT & blood smear positive", ("Andhra Pradesh", "West Godavari", "Bhimavaram"), "AP_BHV", 20, "recent_daily"),
        ("Tuberculosis", "Sputum CBNAAT Mycobacterium tuberculosis detected", ("Maharashtra", "Mumbai", "Andheri"), "MUM", 18, "multi_month"),
        ("Cholera", "Stool culture Vibrio cholerae O1 positive", ("Kerala", "Kozhikode", "Perambra"), "KZK", 16, "recent_daily"),
        ("Typhoid Fever", "Blood culture Salmonella Typhi positive", ("Delhi", "New Delhi", "Chanakyapuri"), "DEL", 14, "multi_month"),
        ("Chikungunya", "Chikungunya IgM ELISA positive", ("Karnataka", "Bengaluru Urban", "Bengaluru East"), "HYD", 10, "multi_year"),
        ("Influenza (Seasonal / H1N1)", "Nasal swab H1N1 RT-PCR positive", ("Delhi", "New Delhi", "Chanakyapuri"), "DEL", 10, "recent_daily"),
    ]

    seq = 0
    for diag, lab, geo_t, fac_key, count, cadence in disease_plan:
        for i in range(count):
            seq += 1
            if cadence == "recent_daily":
                # Spread across last 18 days cleanly so weekly + daily progression & 7-day forecast validation fire
                cdt = now - timedelta(days=17 - (i % 16))
            elif cadence == "multi_month":
                cdt = now - timedelta(days=30 * (i % 5) + (i % 10))
            else:
                cdt = now - timedelta(days=365 if i % 2 == 0 else (40 + i * 5))
            pat = _create_syn_patient(db, f"SYN-MLT-{seq:04d}", f"Synthetic Multi Patient {seq}", geo_t, cdt - timedelta(days=20))
            _record_syn_consult(
                db, fac_map, pat, fac_key, cdt,
                {
                    "chief_complaints": f"Clinical evaluation for {diag} (SYNTHETIC)",
                    "clinical_description": f"Synthetic multi-disease case under {diag}.",
                    "final_diagnosis": f"Confirmed {diag}",
                    "laboratory_findings": lab,
                    "clinical_outcome": "Recovered" if i % 3 == 0 else "Under Treatment",
                    "disease_onset_date": (cdt - timedelta(days=2)).date(),
                    "diagnosis_date": cdt.date(),
                },
                scenario_key="multi_disease_2026",
            )

    recalculate_daily_aggregates(db, is_synthetic=True)
    _evaluate_alerts(db, is_synthetic=True, scenario_key="multi_disease_2026")
    db.commit()
    return {"seeded": True, "scenario_key": "multi_disease_2026", "confirmed": seq, "total_confirmed": seq}


def seed_surveillance_scenario(db: Session, scenario_key: str = "nipah_449") -> dict[str, Any]:
    key = (scenario_key or "nipah_449").strip().lower()
    if key == "hyd_356_ap":
        return seed_synthetic_hyd_356_ap_scenario(db)
    if key == "multi_disease_2026":
        return seed_synthetic_multi_disease_scenario(db)
    if key == "all":
        r1 = seed_synthetic_nipah_surveillance(db)
        r2 = seed_synthetic_hyd_356_ap_scenario(db)
        r3 = seed_synthetic_multi_disease_scenario(db)
        return {
            "scenario_key": "all",
            "nipah_449": r1,
            "hyd_356_ap": r2,
            "multi_disease_2026": r3,
            "total_confirmed": (r1.get("total_confirmed", 0) + r2.get("total_confirmed", 0) + r3.get("total_confirmed", 0)),
        }
    return seed_synthetic_nipah_surveillance(db)
