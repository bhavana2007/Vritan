from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("APP_ENV", "test")

import main as app_main
from appointment_models import Appointment, AppointmentSlot, DoctorAvailability
from database import Base, get_db
from models import Doctor, GovernmentAuthority, Patient, User, VerificationState
from org_models import Branch, Organization
from security import create_access_token, hash_password
from services.geo_registry import (
    ensure_geo_catalog,
    record_patient_address_change,
    resolve_patient_residential_snapshot,
    resolve_treatment_facility_snapshot,
)
from services.surveillance_extractor import (
    _scrub_pii_for_ai,
    ensure_disease_catalog,
    extract_surveillance_signals,
)
from services.surveillance_pipeline import (
    process_due_surveillance_jobs,
    run_surveillance_backfill,
    upsert_consultation_report,
)
from services.surveillance_synthetic_demo import seed_synthetic_nipah_surveillance
from surveillance_models import (
    ConsultationCompletionOutbox,
    ConsultationReportRevision,
    SurveillanceAlert,
    SurveillanceCase,
    SurveillanceJob,
)


@pytest.fixture()
def surv_env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("APP_ENV", "test")

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app_main.app.dependency_overrides[get_db] = override_get_db
    db = TestingSession()
    try:
        ensure_geo_catalog(db)
        ensure_disease_catalog(db)
        db.commit()
        yield engine, TestingSession, db
    finally:
        db.close()
        app_main.app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _make_user(db, *, email: str, role: str, verification_status: str = VerificationState.APPROVED.value) -> User:
    u = User(
        email=email,
        password=hash_password("TestPass123!"),
        role=role,
        verification_status=verification_status,
        vritan_id=f"VR-TST-{uuid.uuid4().hex[:8].upper()}",
    )
    db.add(u)
    db.flush()
    return u


def _make_appointment(
    db,
    *,
    patient: Patient,
    doctor_user: User,
    branch: Branch | None = None,
    apt_date: date | None = None,
    status: str = "Completed",
    appointment_type: str = "Physical",
    consultation_mode: str = "Offline",
    apt_uid: str | None = None,
) -> Appointment:
    d = apt_date or date.today()
    slot = AppointmentSlot(
        doctor_id=doctor_user.id,
        branch_id=branch.id if branch else None,
        date=d,
        start_time="10:00",
        end_time="10:30",
        status="BOOKED",
    )
    db.add(slot)
    db.flush()
    apt = Appointment(
        appointment_uid=apt_uid or f"APT-{uuid.uuid4().hex[:8].upper()}",
        patient_id=patient.id,
        doctor_id=doctor_user.id,
        branch_id=branch.id if branch else None,
        slot_id=slot.id,
        appointment_type=appointment_type,
        consultation_mode=consultation_mode,
        status=status,
        completed_at=datetime.now(timezone.utc).replace(tzinfo=None) if status == "Completed" else None,
    )
    db.add(apt)
    db.flush()
    return apt


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        email=user.email,
        mobile=user.phone_number,
        is_verified=True,
    )
    return {"Authorization": f"Bearer {token}"}


def test_clinical_extraction_negation_uncertainty_multilingual_family_and_tests(surv_env):
    _, _, db = surv_env

    # 1. Suspected only -> AI/notes never auto-confirm
    sus = extract_surveillance_signals(db, {"preliminary_diagnosis": "Nipah virus suspected", "clinical_description": "Fever, cough"})
    assert any(
        s["disease_code"] == "ICD11-1D60" and s["classification"] == "suspected" and s["requires_clinical_verification"] is True
        for s in sus["signals"]
    )

    # 2. Ruled out -> ruled_out, never confirmed or active suspected
    ruled = extract_surveillance_signals(db, {"clinical_description": "Nipah virus ruled out after repeat panel."})
    assert any(s["disease_code"] == "ICD11-1D60" and s["classification"] == "ruled_out" for s in ruled["signals"])

    # 3. Test order -> must NOT count as diagnosis
    ordered = extract_surveillance_signals(db, {"clinical_description": "Test for dengue ordered today. Mild malaise."})
    assert all(s["disease_code"] != "ICD10-A90" for s in ordered["signals"])

    # 4. Family history -> must NOT count as patient's case
    fam = extract_surveillance_signals(db, {"clinical_description": "Patient's father has tuberculosis. Routine checkup."})
    assert all(s["disease_code"] != "ICD10-A15" for s in fam["signals"])

    # 5. Historical condition -> historical, not active confirmed case
    hist = extract_surveillance_signals(db, {"clinical_description": "History of malaria five years ago. Healthy now."})
    assert any(s["disease_code"] == "ICD10-B50" and s["classification"] == "historical" for s in hist["signals"])

    # 6. Telugu, Hindi & mixed text + abbreviation normalization
    te = extract_surveillance_signals(db, {"clinical_description": "రోగికి నిపా వైరస్ అనుమానం ఉంది, తీవ్ర జ్వరం"})
    assert any(s["disease_code"] == "ICD11-1D60" and s["classification"] == "suspected" for s in te["signals"])

    hi = extract_surveillance_signals(db, {"final_diagnosis": "डेंगू बुखार confirmed", "laboratory_findings": "NS1 antigen positive"})
    assert any(s["disease_code"] == "ICD10-A90" and s["classification"] == "confirmed" for s in hi["signals"])

    # 7. PII scrubber strips phone numbers, emails, Aadhaar & VRITAN IDs before external AI
    scrubbed = _scrub_pii_for_ai("Call +919876543210 or mail doc@example.org id VR-PAT-1234AB Aadhaar 1234 5678 9012")
    assert "9876543210" not in scrubbed
    assert "doc@example.org" not in scrubbed
    assert "VR-PAT-1234AB" not in scrubbed
    assert "1234 5678 9012" not in scrubbed


def test_patient_address_snapshot_and_unknown_geo_handling(surv_env):
    _, _, db = surv_env

    u = _make_user(db, email="addr-pat@example.test", role="patient")
    p = Patient(
        user_id=u.id,
        patient_uid=f"PAT-{uuid.uuid4().hex[:8].upper()}",
        full_name="Ramesh Rao",
        mobile="9876543210",
    )
    db.add(p)
    db.flush()

    # No address recorded -> must mark unknown and NEVER infer state from phone/name
    snap_unknown = resolve_patient_residential_snapshot(db, p)
    assert snap_unknown["geo_status"] == "unknown"
    assert snap_unknown["state"] == "Unknown"

    # Move 1: Shaikpet, Hyderabad at t1
    t1 = datetime(2026, 5, 1, 9, 0, 0)
    record_patient_address_change(
        db, p, state="Telangana", district="Hyderabad", mandal="Shaikpet",
        city="Shaikpet", pin_code="500008", effective_from=t1,
    )
    # Move 2: Vijayawada Central, Krishna at t2
    t2 = datetime(2026, 6, 1, 9, 0, 0)
    record_patient_address_change(
        db, p, state="Andhra Pradesh", district="Krishna", mandal="Vijayawada Central",
        city="Vijayawada Central", pin_code="520001", effective_from=t2,
    )
    db.flush()

    # Historical appointment at May 15 retains Hyderabad residential snapshot
    snap_past = resolve_patient_residential_snapshot(db, p, at_time=datetime(2026, 5, 15, 10, 0, 0))
    assert snap_past["state"] == "Telangana"
    assert snap_past["district"] == "Hyderabad"
    assert snap_past["mandal"] == "Shaikpet"

    # Current appointment at June 15 uses Krishna snapshot
    snap_now = resolve_patient_residential_snapshot(db, p, at_time=datetime(2026, 6, 15, 10, 0, 0))
    assert snap_now["state"] == "Andhra Pradesh"
    assert snap_now["district"] == "Krishna"


def test_treatment_facility_branch_vs_hq_clinic_and_teleconsultation(surv_env):
    _, _, db = surv_env

    # Org HQ in Hyderabad, Branch in Vijayawada
    org = Organization(
        name="Deccan Multi Hospital", vritan_id="VR-HSP-TST01", organization_type="Hospital",
        city="Hyderabad", district="Hyderabad", state="Telangana", pincode="500034",
        verification_status=VerificationState.APPROVED.value, status="ACTIVE",
    )
    db.add(org)
    db.flush()
    branch = Branch(
        organization_id=org.id, name="Vijayawada Branch",
        city="Vijayawada", district="Krishna", state="Andhra Pradesh", pincode="520001",
        verification_status=VerificationState.APPROVED.value, status="ACTIVE", is_active=True,
    )
    db.add(branch)
    db.flush()

    doc_user = _make_user(db, email="doc-branch@example.test", role="doctor")
    doc = Doctor(
        user_id=doc_user.id, email="doc-branch@example.test", full_name="Dr. Kavya",
        hospital="Deccan Multi Hospital", clinic_address="Banjara Hills, Hyderabad",
        clinic_state="Telangana", clinic_district="Hyderabad", clinic_city="Hyderabad",
        medical_license_number="MCI-BR-001",
        verification_status=VerificationState.APPROVED.value,
    )
    db.add(doc)
    db.flush()

    pat_user = _make_user(db, email="pat-tele@example.test", role="patient")
    pat = Patient(user_id=pat_user.id, patient_uid="PAT-TELE-1", full_name="Sita Devi", state="Telangana", district="Rangareddy")
    db.add(pat)
    db.flush()

    # Branch appointment uses actual branch geography (Andhra Pradesh / Krishna), NOT org HQ (Telangana)
    apt_branch = _make_appointment(db, patient=pat, doctor_user=doc_user, branch=branch, apt_date=date(2026, 7, 1))
    t_branch = resolve_treatment_facility_snapshot(db, apt_branch)
    assert t_branch["state"] == "Andhra Pradesh"
    assert t_branch["district"] == "Krishna"
    assert t_branch["is_independent_clinic"] is False
    assert t_branch["is_teleconsultation"] is False

    # Independent clinic teleconsultation uses doctor's clinic location + marks teleconsultation=True
    apt_tele = _make_appointment(
        db, patient=pat, doctor_user=doc_user, branch=None, apt_date=date(2026, 7, 2),
        appointment_type="Telemedicine", consultation_mode="Video",
    )
    t_tele = resolve_treatment_facility_snapshot(db, apt_tele)
    assert t_tele["state"] == "Telangana"
    assert t_tele["district"] == "Hyderabad"
    assert t_tele["is_independent_clinic"] is True
    assert t_tele["is_teleconsultation"] is True


def test_appointment_completion_non_blocking_and_report_corrections_dedup_alerts(surv_env, monkeypatch):
    _, TestingSession, db = surv_env

    org = Organization(
        name="Hyd Care Hospital", vritan_id="VR-HSP-HYD99", organization_type="Hospital",
        city="Hyderabad", district="Hyderabad", state="Telangana", pincode="500008",
        verification_status=VerificationState.APPROVED.value, status="ACTIVE",
    )
    db.add(org)
    db.flush()
    b1 = Branch(
        organization_id=org.id, name="Hyd Care Jubilee", city="Hyderabad", district="Hyderabad",
        state="Telangana", pincode="500033", verification_status=VerificationState.APPROVED.value,
        status="ACTIVE", is_active=True,
    )
    b2 = Branch(
        organization_id=org.id, name="Hyd Care Secunderabad", city="Hyderabad", district="Hyderabad",
        state="Telangana", pincode="500003", verification_status=VerificationState.APPROVED.value,
        status="ACTIVE", is_active=True,
    )
    db.add_all([b1, b2])
    db.flush()

    doc_user = _make_user(db, email="doc-corr@example.test", role="doctor")
    db.add(Doctor(
        user_id=doc_user.id, email="doc-corr@example.test", full_name="Dr. Arjun",
        medical_license_number="MCI-CORR-001",
        verification_status=VerificationState.APPROVED.value,
    ))
    pat_user = _make_user(db, email="pat-corr@example.test", role="patient")
    pat = Patient(user_id=pat_user.id, patient_uid="PAT-CORR-1", full_name="Anil Kumar")
    db.add(pat)
    db.flush()
    record_patient_address_change(
        db, pat, state="Telangana", district="Hyderabad", mandal="Shaikpet", pin_code="500008"
    )
    db.flush()

    apt1 = _make_appointment(db, patient=pat, doctor_user=doc_user, branch=b1, status="In Progress", apt_uid="APT-CORR-1")
    apt2 = _make_appointment(db, patient=pat, doctor_user=doc_user, branch=b2, status="Completed", apt_uid="APT-CORR-2")
    apt_fail = _make_appointment(db, patient=pat, doctor_user=doc_user, branch=b1, status="In Progress", apt_uid="APT-FAIL-1")
    db.commit()

    client = TestClient(app_main.app)
    headers = _auth_headers(doc_user)

    # 1. Doctor completes consultation -> triggers surveillance report creation & suspected classification
    r1 = client.put(
        f"/api/v1/appointments/{apt1.appointment_uid}/complete",
        headers=headers,
        json={
            "chief_complaints": "High fever",
            "preliminary_diagnosis": "Nipah virus suspected",
            "clinical_description": "Suspected Nipah encephalopathy, awaiting RT-PCR.",
        },
    )
    assert r1.status_code == 200
    assert r1.json()["consultation_report"]["is_finalized"] is True

    # Second visit at another branch for same illness -> deduplicated into single SurveillanceCase!
    upsert_consultation_report(
        db, apt2, doc_user.id,
        {"final_diagnosis": "Confirmed Nipah Virus", "laboratory_findings": "RT-PCR positive"},
        finalize=True,
    )
    db.commit()
    cases = db.query(SurveillanceCase).filter_by(patient_id=pat.id).all()
    assert len(cases) == 1
    assert cases[0].status == "confirmed"

    # Trigger an alert directly on this district to verify withdrawal on correction
    alert = SurveillanceAlert(
        alert_uid="ALRT-CORR-TEST",
        dimension="residential",
        disease_id=cases[0].disease_id,
        state="Telangana",
        district="Hyderabad",
        severity="high",
        title="Spike in Hyderabad",
        summary="Test alert",
        case_count=5,
        threshold_used=1,
        status="active",
        is_synthetic=False,
    )
    db.add(alert)
    db.commit()

    # 2. Doctor corrects finalized report -> ruled out! Alert should withdraw & revisions preserved
    r2 = client.put(
        f"/api/v1/appointments/{apt2.appointment_uid}/consultation-report",
        headers=headers,
        json={
            "final_diagnosis": "Nipah virus ruled out",
            "clinical_description": "Repeat confirmatory RT-PCR negative; Nipah virus ruled out.",
            "change_reason": "retest_negative",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["revision_number"] == 2

    check_db = TestingSession()
    try:
        reloaded = check_db.query(SurveillanceCase).filter_by(patient_id=pat.id).first()
        assert reloaded.status == "ruled_out"
        revs = check_db.query(ConsultationReportRevision).all()
        assert len(revs) >= 3
        refreshed_alert = check_db.query(SurveillanceAlert).filter_by(alert_uid="ALRT-CORR-TEST").first()
        assert refreshed_alert.status == "withdrawn_after_correction"
    finally:
        check_db.close()

    # 3. Appointment completion must NEVER fail even if surveillance raises an error
    from services import surveillance_pipeline

    monkeypatch.setattr(surveillance_pipeline, "upsert_consultation_report", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("simulated surveillance failure")))
    r_fail = client.put(f"/api/v1/appointments/{apt_fail.appointment_uid}/complete", headers=headers, json={"final_diagnosis": "Dengue"})
    assert r_fail.status_code == 200
    assert "completed" in r_fail.json()["message"].lower()


def test_durable_job_retry_and_controlled_backfill(surv_env, monkeypatch):
    _, TestingSession, db = surv_env

    doc_user = _make_user(db, email="doc-bf@example.test", role="doctor")
    pat_user = _make_user(db, email="pat-bf@example.test", role="patient")
    pat = Patient(user_id=pat_user.id, patient_uid="PAT-BF-1", full_name="Venkat", state="Telangana", district="Hyderabad", mandal="Shaikpet")
    db.add(pat)
    db.flush()

    apt = _make_appointment(db, patient=pat, doctor_user=doc_user, apt_date=date(2026, 7, 10), status="Completed", apt_uid="APT-BF-1")

    # Create non-synthetic finalized report
    report, _ = upsert_consultation_report(
        db, apt, doc_user.id, {"final_diagnosis": "Confirmed Dengue", "laboratory_findings": "NS1 positive"},
        finalize=True, is_synthetic=False,
    )
    # Simulate expired Render-sleep worker lease (processing with past claim_until) -> recovered & completed
    job = SurveillanceJob(
        idempotency_key=f"manual-retry-{uuid.uuid4().hex}",
        source_type="consultation_report",
        source_id=report.id,
        source_revision=report.revision_number + 1,
        patient_id=pat.id,
        appointment_id=apt.id,
        status="processing",
        attempt_count=1,
        claim_until=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=10),
        next_attempt_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=10),
        is_synthetic=True,
    )
    db.add(job)
    db.commit()

    processed = process_due_surveillance_jobs(TestingSession, limit=10)
    assert processed >= 1
    db.expire_all()
    assert db.get(SurveillanceJob, job.id).status in {"completed", "skipped_no_signal"}

    # Non-synthetic backfill is blocked cleanly by default
    with pytest.raises(ValueError, match="explicit institutional authorization"):
        run_surveillance_backfill(db, include_synthetic_only=False)

    bf = run_surveillance_backfill(db, include_synthetic_only=True, dry_run=True)
    assert "reports_scanned" in bf
    assert bf["dry_run"] is True

    from services import surveillance_pipeline
    with monkeypatch.context() as patch:
        def cannot_enqueue(*args, **kwargs):
            raise RuntimeError("simulated job insert failure")

        patch.setattr(surveillance_pipeline, "enqueue_surveillance_job", cannot_enqueue)
        report, missing = upsert_consultation_report(
            db, apt, doc_user.id, {"final_diagnosis": "Dengue ruled out"}, finalize=True,
        )
        assert missing is None
        db.commit()
    assert db.get(ConsultationCompletionOutbox, apt.id) is not None
    assert process_due_surveillance_jobs(TestingSession) >= 1
    db.expire_all()
    assert db.get(ConsultationCompletionOutbox, apt.id) is None
    assert db.query(SurveillanceJob).filter_by(source_id=report.id, source_revision=report.revision_number,
                                               is_synthetic=False).one().status == "completed"
    assert db.query(SurveillanceCase).filter_by(patient_id=pat.id).one().status == "ruled_out"


def test_government_jurisdiction_privacy_and_449_nipah_reconciliation(surv_env):
    _, _, db = surv_env

    # Load deterministic 449-case synthetic Nipah outbreak through real pipeline
    demo_stats = seed_synthetic_nipah_surveillance(db)
    assert demo_stats["confirmed"] == 449

    nat_gov = _make_user(db, email="gov-national@example.test", role="government_authority")
    ap_gov = _make_user(db, email="gov-ap@example.test", role="government_authority")
    hyd_gov = _make_user(db, email="gov-hyd@example.test", role="government_authority")
    db.add_all([
        GovernmentAuthority(
            user_id=nat_gov.id, agency_name="National PH Unit", authority_level="National",
            jurisdiction_level="National", country="India", official_email="gov-national@example.test",
            authorized_officer_name="National Officer", designation="Director",
        ),
        GovernmentAuthority(
            user_id=ap_gov.id, agency_name="AP PH Unit", authority_level="State",
            jurisdiction_level="State", country="India", state="Andhra Pradesh",
            official_email="gov-ap@example.test", authorized_officer_name="AP Officer", designation="State Commissioner",
        ),
        GovernmentAuthority(
            user_id=hyd_gov.id, agency_name="Hyderabad DHO", authority_level="District",
            jurisdiction_level="District", country="India", state="Telangana", district="Hyderabad",
            official_email="gov-hyd@example.test", authorized_officer_name="Hyderabad DHO", designation="DMHO",
        ),
    ])
    db.commit()

    client = TestClient(app_main.app)

    # 1. National overview - residential dimension reconciles to exact 449
    res_view = client.get("/api/v1/government/surveillance/overview?dimension=residential&scenario=nipah_449", headers=_auth_headers(nat_gov))
    assert res_view.status_code == 200
    body = res_view.json()
    assert body["synthetic_warning"] == "SYNTHETIC DEMONSTRATION — NOT A REAL OUTBREAK"
    assert "not represent total population-wide" in body["disclaimer"].lower()
    assert body["summary"]["confirmed_cases"] == 449
    assert body["summary"]["suspected_cases"] >= 12
    assert body["summary"]["ruled_out_cases"] >= 6
    assert body["summary"]["unknown_geo_cases"] >= 4
    assert body["progression"]["timeline_frames"]
    scoped_alert = next(alert for alert in body["alerts"] if alert["district"] == "Hyderabad")
    path = f"/api/v1/government/surveillance/alerts/{scoped_alert['alert_uid']}"
    headers = _auth_headers(nat_gov)
    for action in ("acknowledge", "start_investigation", "response_action", "resource_request", "verify_human"):
        assert client.post(path + "/manage", headers=headers, json={"action": action, "notes": "Synthetic exercise"}).status_code == 200
    assert client.post(path + "/manage", headers=headers,
                       json={"action": "declare_outbreak", "notes": "Synthetic exercise"}).status_code == 409
    assert client.post(path + "/manage", headers=headers, json={"action": "resolve", "notes": "Exercise resolved"}).status_code == 200
    assert client.post(path + "/manage", headers=headers, json={"action": "close", "notes": "Exercise closed"}).status_code == 200
    detail = client.get(path, headers=headers).json()
    assert detail["status"] == "closed"
    assert len(detail["actions"]) == 7
    assert client.get(path, headers=_auth_headers(ap_gov)).status_code == 404

    state_sum = sum(r["confirmed_cases"] for r in body["state_breakdown"])
    dist_sum = sum(r["confirmed_cases"] for r in body["district_breakdown"])
    mandal_sum = sum(r["confirmed_cases"] for r in body["mandal_breakdown"])
    assert state_sum == 449
    assert dist_sum == 449
    assert mandal_sum == 449

    # Confirm zero raw PII fields in response JSON
    raw_json = res_view.text
    assert "SYN-NIV-C-" not in raw_json
    assert "PatientAddressHistory" not in raw_json
    assert "IgM ELISA" not in raw_json

    # 2. Treatment dimension shows AP patients treated in Hyderabad without changing national total
    treat_view = client.get("/api/v1/government/surveillance/overview?dimension=treatment&scenario=nipah_449", headers=_auth_headers(nat_gov))
    assert treat_view.status_code == 200
    t_body = treat_view.json()
    assert t_body["summary"]["confirmed_cases"] == 449
    hyderabad_treat = next(d for d in t_body["district_breakdown"] if d["district"] == "Hyderabad")
    # 195 HYD residents + 80 Rangareddy residents + 90 AP cross-state referrals = 365
    assert hyderabad_treat["confirmed_cases"] == 365
    assert any(
        ref["resident_state"] == "Andhra Pradesh" and ref["treatment_state"] == "Telangana" and ref["confirmed_cases"] == 90
        for ref in t_body["cross_jurisdiction_referrals"]
    )

    # 3. Verified exposure clusters only include verified cases
    exp_view = client.get("/api/v1/government/surveillance/overview?dimension=exposure&scenario=nipah_449", headers=_auth_headers(nat_gov))
    assert exp_view.status_code == 200
    assert exp_view.json()["summary"]["confirmed_cases"] > 0

    # 4. Jurisdiction isolation enforcement (AP officer blocked from Telangana; Hyderabad officer blocked from Rangareddy)
    r_ap_ok = client.get("/api/v1/government/surveillance/overview?scenario=nipah_449", headers=_auth_headers(ap_gov))
    assert r_ap_ok.status_code == 200
    assert r_ap_ok.json()["summary"]["confirmed_cases"] == 140

    r_ap_forbidden = client.get("/api/v1/government/surveillance/overview?state=Telangana&scenario=nipah_449", headers=_auth_headers(ap_gov))
    assert r_ap_forbidden.status_code == 403

    r_hyd_forbidden = client.get("/api/v1/government/surveillance/overview?district=Rangareddy&scenario=nipah_449", headers=_auth_headers(hyd_gov))
    assert r_hyd_forbidden.status_code == 403
    assert client.get("/api/v1/government/surveillance/overview", headers=_auth_headers(nat_gov)).status_code == 403


def test_0006_migration_mysql_tidb_portability():
    sql_path = Path(__file__).resolve().parents[1] / "migrations" / "0006_clinical_disease_surveillance.sql"
    assert sql_path.exists()
    sql_text = sql_path.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS surveillance_cases" in sql_text
    assert "CREATE TABLE IF NOT EXISTS consultation_reports" in sql_text
    # Ensure MySQL 8.0 / TiDB safe DDL (never ADD COLUMN IF NOT EXISTS)
    assert "ADD COLUMN IF NOT EXISTS" not in sql_text.upper()
    assert "CREATE INDEX IF NOT EXISTS" not in sql_text.upper()


def test_sqlite_surveillance_upgrade_preserves_rows_and_enforces_references():
    from sqlalchemy import inspect
    from sqlalchemy.exc import IntegrityError
    from staging_migrate import migrate_sqlite_surveillance

    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")
            for name in ("patients", "appointments", "prescriptions", "users"):
                connection.exec_driver_sql(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY, fixture VARCHAR(20))")
            connection.exec_driver_sql("INSERT INTO patients (id, fixture) VALUES (1, 'preserve')")
        migrate_sqlite_surveillance(engine)
        migrate_sqlite_surveillance(engine)
        with engine.begin() as connection:
            assert connection.exec_driver_sql("SELECT fixture FROM patients WHERE id = 1").scalar_one() == "preserve"
            assert "scenario_key" in {column["name"] for column in inspect(connection).get_columns("surveillance_cases")}
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            with pytest.raises(IntegrityError):
                connection.exec_driver_sql("INSERT INTO consultation_completion_outbox (appointment_id, payload_json) VALUES (99, '{}')")
    finally:
        engine.dispose()


def test_daily_indicators_and_forecast_holdout_handle_reporting_gaps():
    from services.surveillance_analytics import add_daily_indicators, compute_short_term_forecast

    days = [{"date": (date(2026, 1, 1) + timedelta(days=idx)).isoformat(),
             "confirmed_cases": 10 + idx % 3} for idx in range(40)]
    stats = add_daily_indicators(days)
    assert stats[-1]["cumulative_confirmed_cases"] == sum(row["confirmed_cases"] for row in days)
    assert stats[-1]["moving_average_7d"] is not None
    assert stats[-1]["baseline_average_28d"] is not None
    forecast = compute_short_term_forecast(stats)
    assert forecast["status"] == "available"
    assert forecast["validation"]["holdout_days"] > 0
    assert len(forecast["forecast_points"]) == 7
    assert all(row["lower_bound_95"] <= row["projected_cases"] <= row["upper_bound_95"]
               and row["is_projection"] for row in forecast["forecast_points"])
    assert compute_short_term_forecast(days[:20] + days[21:])["status"] == "insufficient_data"


def test_address_booking_verification_and_live_overview_privacy(surv_env, monkeypatch):
    from appointment_utils import IST
    from routers import appointments as appointment_routes
    from services import email_service

    _, _, db = surv_env
    doctor = _make_user(db, email="flow-doctor@example.test", role="doctor")
    db.add(Doctor(user_id=doctor.id, email=doctor.email, full_name="Synthetic workflow doctor",
                  medical_license_number="SYN-FLOW", verification_status="APPROVED"))
    org = Organization(name="Synthetic workflow hospital", status="ACTIVE", state="Telangana", district="Hyderabad")
    db.add(org)
    db.flush()
    branch = Branch(organization_id=org.id, name="Synthetic workflow branch", status="ACTIVE",
                    state="Telangana", district="Hyderabad", city="Hyderabad", pincode="500033")
    db.add(branch)
    officer = _make_user(db, email="flow-officer@example.test", role="government_authority")
    db.add(GovernmentAuthority(
        user_id=officer.id, agency_name="Synthetic public health office", authorized_officer_name="Test Officer",
        official_email=officer.email, designation="Health Officer", gov_employee_id="SYN-OFFICER",
        gov_id_card_url="/uploads/verification_documents/fixture-id.pdf",
        gov_authorization_letter_url="/uploads/verification_documents/fixture-letter.pdf",
        authority_level="District", jurisdiction_level="District", jurisdiction_region="Hyderabad",
        country="India", state="Telangana", district="Hyderabad", is_verified=True,
        is_active=True, verification_status="APPROVED",
    ))
    db.commit()
    booked_on = datetime.now(IST).replace(hour=8, minute=0, second=0, microsecond=0)
    db.add(DoctorAvailability(doctor_id=doctor.id, branch_id=branch.id, day_of_week=booked_on.weekday(),
                              start_time="09:00", end_time="15:00", slot_duration_minutes=30))
    db.commit()
    monkeypatch.setattr(appointment_routes, "get_current_ist_time", lambda: booked_on)
    monkeypatch.setattr(email_service, "send_appointment_confirmation_email", lambda *args, **kwargs: False)
    client = TestClient(app_main.app)
    doctor_headers = _auth_headers(doctor)
    for index in range(6):
        user = _make_user(db, email=f"flow-patient-{index}@example.test", role="patient")
        db.add(Patient(user_id=user.id, full_name="Private fixture patient", patient_uid=f"PAT-FLOW-{index}"))
        db.commit()
        headers = _auth_headers(user)
        mandal, postal = ("Shaikpet", "500033") if index < 5 else ("Charminar", "500002")
        profile = client.put("/profile/patient", headers=headers, data={
            "state": "Telangana", "district": "Hyderabad", "mandal": mandal, "pin_code": postal,
            "address": f"Private exact fixture address {index}",
        })
        assert profile.status_code == 200
        time = f"{9 + index:02d}:00"
        slot = {"doctor_id": doctor.id, "branch_id": branch.id, "date": booked_on.date().isoformat(), "start_time": time}
        locked = client.post("/api/v1/appointments/slots/lock", headers=headers, json=slot)
        assert locked.status_code == 200, locked.text
        booked = client.post("/api/v1/appointments/book", headers=headers, json={
            **slot, "time": time, "slot_id": locked.json()["slot_id"], "appointment_type": "Hospital",
        })
        assert booked.status_code == 201, booked.text
        path = f"/api/v1/appointments/{booked.json()['appointment_uid']}"
        assert client.put(path + "/start", headers=doctor_headers).status_code == 200
        completed = client.put(path + "/complete", headers=doctor_headers, json={
            "clinical_description": "Symptoms and examination documented at the synthetic visit.",
            "final_diagnosis": "Confirmed Dengue", "laboratory_findings": "Dengue NS1 positive",
        })
        assert completed.status_code == 200, completed.text
        assert completed.json()["consultation_report"]["is_finalized"]

    db.expire_all()
    assert db.query(SurveillanceCase).filter_by(status="confirmed", scenario_key="live").count() == 6
    headers = _auth_headers(officer)
    overview = "/api/v1/government/surveillance/overview?scenario=live&disease=ICD10-A90"
    full = client.get(overview, headers=headers)
    assert full.status_code == 200, full.text
    assert full.json()["summary"]["confirmed_cases"] == 5
    assert full.json()["privacy_suppressed"] is True
    assert client.get(overview + "&mandal=Shaikpet", headers=headers).json()["summary"]["confirmed_cases"] == 5
    assert client.get(overview + "&mandal=Charminar", headers=headers).json()["data_status"] == "suppressed"
    assert client.get(overview + "&district=Rangareddy", headers=headers).status_code == 403
    exported = client.get("/api/v1/government/surveillance/report/export?format=json&scenario=live&disease=ICD10-A90", headers=headers)
    assert exported.status_code == 200
    assert exported.json()["summary"]["confirmed_cases"] == 5
    for private in ("PAT-FLOW-", "Private fixture patient", "Private exact fixture address"):
        assert private not in full.text
        assert private not in exported.text


def test_hyd_356_ap_and_multi_disease_progression_resources_and_export(surv_env):
    _, _, db = surv_env
    from lab_models import LabOrder
    from org_models import Organization
    from pharmacy_models import Pharmacy, PharmacyInventoryBatch
    from services.surveillance_synthetic_demo import seed_surveillance_scenario

    # 1. Load all three synthetic scenarios non-destructively and verify isolation
    r1 = seed_surveillance_scenario(db, "nipah_449")
    r2 = seed_surveillance_scenario(db, "hyd_356_ap")
    r3 = seed_surveillance_scenario(db, "multi_disease_2026")
    assert r1["confirmed"] == 449
    assert r2["hyderabad_confirmed"] == 356
    assert r3["confirmed"] >= 90

    nat_gov = _make_user(db, email="nat-multi@example.test", role="government_authority")
    db.add(GovernmentAuthority(
        user_id=nat_gov.id, agency_name="Central PH Bureau", authority_level="National",
        jurisdiction_level="National", jurisdiction_region="India", country="India",
        official_email="nat-multi@example.test", authorized_officer_name="Dr. National",
        designation="Director General", gov_employee_id="GOI-001",
        gov_id_card_url="/uploads/id.pdf", gov_authorization_letter_url="/uploads/auth.pdf",
        is_verified=True, is_active=True, verification_status="APPROVED",
    ))
    org = Organization(
        name="Resource Check Hospital", vritan_id="VR-RES-01", organization_type="Hospital",
        state="Telangana", district="Hyderabad", city="Hyderabad",
        verification_status="APPROVED", status="ACTIVE",
    )
    db.add(org)
    db.flush()
    db.add(Branch(
        organization_id=org.id, name="Resource Branch", state="Telangana", district="Hyderabad",
        city="Hyderabad", verification_status="APPROVED", status="ACTIVE", is_active=True,
    ))
    ph = Pharmacy(
        name="Resource Pharmacy",
        vritan_id="VR-PH-RES1",
        drug_license_number="DL-RES-001",
        official_email="res-pharm@example.test",
        phone="9848011111",
        state="Telangana",
        district="Hyderabad",
        is_active=True,
        verification_status="APPROVED",
    )
    db.add(ph)
    db.flush()
    db.add(PharmacyInventoryBatch(
        pharmacy_id=ph.id, product_key="paracetamol-500", medicine_name="Paracetamol",
        strength="500mg", batch_number="BATCH-01",
        expires_on=date.today() + timedelta(days=180), received_quantity=250, quantity_on_hand=200,
    ))
    res_doc_u = _make_user(db, email="res-doc@example.test", role="doctor")
    db.add(Doctor(
        user_id=res_doc_u.id, email=res_doc_u.email, full_name="Resource Doctor",
        clinic_state="Telangana", clinic_district="Hyderabad", medical_license_number="MCI-RES-1",
        verification_status="APPROVED",
    ))
    for k in range(5):
        pu = _make_user(db, email=f"res-pat-{k}@example.test", role="patient")
        pat_r = Patient(user_id=pu.id, patient_uid=f"PAT-RES-{k}", full_name=f"Res Pat {k}")
        db.add(pat_r)
        db.flush()
        db.add(LabOrder(patient_id=pat_r.id, doctor_id=res_doc_u.id, status="Ordered", priority="Urgent"))
    db.commit()

    client = TestClient(app_main.app)
    headers = _auth_headers(nat_gov)

    # Verify nipah_449 stayed exact 449 after loading other scenarios
    v_nipah = client.get("/api/v1/government/surveillance/overview?scenario=nipah_449", headers=headers)
    assert v_nipah.status_code == 200
    assert v_nipah.json()["summary"]["confirmed_cases"] == 449

    # Verify hyd_356_ap has exact 356 confirmed in Hyderabad + AP districts
    v_356 = client.get("/api/v1/government/surveillance/overview?scenario=hyd_356_ap", headers=headers)
    assert v_356.status_code == 200
    hyd_dist = next(d for d in v_356.json()["district_breakdown"] if d["district"] == "Hyderabad")
    assert hyd_dist["confirmed_cases"] == 356
    assert any(s["state"] == "Andhra Pradesh" and s["confirmed_cases"] > 0 for s in v_356.json()["state_breakdown"])

    # Verify multi_disease_2026 across daily, weekly, monthly, yearly granularities & disease-specific forecast
    for gran in ("daily", "weekly", "monthly", "yearly"):
        v_mlt = client.get(
            f"/api/v1/government/surveillance/overview?scenario=multi_disease_2026&granularity={gran}&disease=Dengue%20Fever",
            headers=headers,
        )
        assert v_mlt.status_code == 200
        body = v_mlt.json()
        assert body["progression"]["granularity"] == gran
        assert len(body["progression"]["timeline_frames"]) >= 1
        assert "does not establish" in body["progression"]["interpretation_notice"].lower()
        if gran == "daily":
            assert body["forecast"]["status"] == "available"
            assert body["forecast"]["validation"]["mae"] >= 0

    v_all_mlt = client.get("/api/v1/government/surveillance/overview?scenario=multi_disease_2026", headers=headers)
    names = {d["disease_name"] for d in v_all_mlt.json()["disease_breakdown"]}
    assert {"Dengue Fever", "Malaria", "Tuberculosis", "Cholera"}.issubset(names)

    # Verify CSV downloadable report has watermark & coverage metadata
    csv_resp = client.get("/api/v1/government/surveillance/report/export?format=csv&scenario=hyd_356_ap", headers=headers)
    assert csv_resp.status_code == 200
    assert "WATERMARK,SYNTHETIC DEMONSTRATION" in csv_resp.text
    assert "MAPPED_CASE_SHARE_PCT" in csv_resp.text

    # Verify Healthcare Resource Intelligence uses real DB metrics & NEVER fabricates unreported beds
    res_resp = client.get("/api/v1/government/surveillance/resources", headers=headers)
    assert res_resp.status_code == 200
    res_body = res_resp.json()
    assert res_body["summary"]["medicine_units_on_hand"] >= 200
    assert res_body["summary"]["lab_orders_demand"] >= 5
    assert res_body["summary"]["hospital_beds_total"] is None
    assert res_body["summary"]["icu_beds_available"] is None
    assert "unavailable" in res_body["summary"]["capacity_telemetry_status"].lower()


def test_pii_redaction_complementary_suppression_429_durability_and_gov_registration(surv_env, monkeypatch):
    _, TestingSession, db = surv_env
    from services import otp_service, surveillance_pipeline
    from services.surveillance_privacy import apply_cohort_suppression

    # 1. Strengthened PII scrubber strips patient names, exact addresses, PINs, phones & VRITAN IDs
    scrubbed = _scrub_pii_for_ai(
        "Meera Reddy stays at House No 12-B, Road 12 Banjara Hills, PIN 500034. Contact +919848012345 VR-PAT-ABCD",
        patient_context={
            "full_name": "Meera Reddy",
            "address": "House No 12-B, Road 12 Banjara Hills",
            "pin_code": "500034",
            "mobile": "9848012345",
        },
    )
    for secret in ("Meera", "Reddy", "Banjara Hills", "500034", "9848012345", "VR-PAT-ABCD"):
        assert secret not in scrubbed

    # 2. Complementary suppression hides single small cohort AND its next-smallest peer cell
    sup = apply_cohort_suppression([
        {"locality": "A", "confirmed_cases": 2},
        {"locality": "B", "confirmed_cases": 8},
        {"locality": "C", "confirmed_cases": 30},
    ])
    assert sup[0]["suppressed"] is True and sup[0]["confirmed_cases"] is None
    assert sup[1]["suppressed"] is True and sup[1]["suppression_reason"] == "complementary_suppression" and sup[1]["confirmed_cases"] is None
    assert sup[2]["suppressed"] is False and sup[2]["confirmed_cases"] == 30

    # 3. Government registration requires valid scope & email OTP alone NEVER grants portal access
    monkeypatch.setattr(otp_service, "generate_verification_otp_with_status", lambda *a, **kw: {"email_sent": True})
    client = TestClient(app_main.app)

    bad_dist = client.post("/register-gov-authority", json={
        "agency_name": "Test District Office",
        "jurisdiction_level": "District",
        "jurisdiction_region": "Hyderabad",
        "state": "Telangana",
        "official_email": "bad-dist@gov.example.test",
        "authorized_officer_name": "Officer A",
        "designation": "DMHO",
        "gov_employee_id": "EMP-1",
        "password": "Password123!",
    })
    assert bad_dist.status_code == 422

    reg = client.post("/register-gov-authority", json={
        "agency_name": "Telangana Surveillance Bureau",
        "jurisdiction_level": "State",
        "jurisdiction_region": "Telangana",
        "state": "Telangana",
        "official_email": "state-pending@gov.example.test",
        "authorized_officer_name": "Officer B",
        "designation": "Joint Director",
        "gov_employee_id": "TG-MED-889",
        "password": "Password123!",
    })
    assert reg.status_code == 200
    v_id = reg.json()["vritan_id"]

    # Attach official ID & authorization evidence using signed upload token
    ev = client.post(
        "/register-gov-authority/evidence",
        data={"evidence_upload_token": reg.json()["evidence_upload_token"]},
        files={"gov_id_card": ("id.pdf", b"%PDF-1.4\n%", "application/pdf"), "authorization_letter": ("auth.pdf", b"%PDF-1.4\n%", "application/pdf")},
    )
    assert ev.status_code == 200

    # Even if email verification transitions status to PENDING_ADMIN_APPROVAL, login & portal MUST return 403
    u_pending = db.query(User).filter_by(email="state-pending@gov.example.test").first()
    gov_obj = db.query(GovernmentAuthority).filter_by(user_id=u_pending.id).first()
    u_pending.verification_status = "PENDING_ADMIN_APPROVAL"
    gov_obj.verification_status = "PENDING_ADMIN_APPROVAL"
    db.commit()
    assert gov_obj.gov_employee_id == "TG-MED-889"
    assert gov_obj.gov_id_card_url and gov_obj.gov_authorization_letter_url
    assert gov_obj.is_active is False
    assert client.post("/login", json={"identifier": "state-pending@gov.example.test", "password": "Password123!"}).status_code == 403
    assert client.get("/api/v1/government/surveillance/overview?scenario=nipah_449", headers=_auth_headers(u_pending)).status_code == 403

    # 4. Repeated narrow-query rate guard (429) for approved government user
    gov_ok = _make_user(db, email="gov-rate@example.test", role="government_authority")
    db.add(GovernmentAuthority(
        user_id=gov_ok.id, agency_name="Rate Guard Agency", authority_level="State",
        jurisdiction_level="State", jurisdiction_region="Telangana", country="India", state="Telangana",
        official_email="gov-rate@example.test", authorized_officer_name="Rate Officer",
        designation="Epidemiologist", gov_employee_id="TG-RG-1",
        gov_id_card_url="/u/1.pdf", gov_authorization_letter_url="/u/2.pdf",
        is_verified=True, is_active=True, verification_status="APPROVED",
    ))
    db.commit()
    ok_headers = _auth_headers(gov_ok)
    statuses = [
        client.get("/api/v1/government/surveillance/overview?scenario=nipah_449&mandal=Shaikpet", headers=ok_headers).status_code
        for _ in range(42)
    ]
    assert 429 in statuses

    # 5. Durable job guarantee: even if inline processing crashes, queued job stays committed & recovers
    doc = _make_user(db, email="doc-dur@example.test", role="doctor")
    db.add(Doctor(user_id=doc.id, email=doc.email, full_name="Dr Dur", medical_license_number="MCI-DUR-1", verification_status="APPROVED"))
    pat_u = _make_user(db, email="pat-dur@example.test", role="patient")
    pat = Patient(user_id=pat_u.id, patient_uid="PAT-DUR-1", full_name="Dur Patient", state="Telangana", district="Hyderabad", mandal="Shaikpet")
    db.add(pat)
    db.flush()
    apt = _make_appointment(db, patient=pat, doctor_user=doc, status="In Progress", apt_uid="APT-DUR-1")
    db.commit()

    real_proc = surveillance_pipeline.process_surveillance_job
    monkeypatch.setattr(surveillance_pipeline, "process_surveillance_job", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("transient crash")))
    res_complete = client.put(
        f"/api/v1/appointments/{apt.appointment_uid}/complete",
        headers=_auth_headers(doc),
        json={"final_diagnosis": "Confirmed Dengue Fever", "laboratory_findings": "NS1 positive"},
    )
    assert res_complete.status_code == 200
    assert db.query(SurveillanceJob).filter_by(appointment_id=apt.id, status="queued").count() == 1

    monkeypatch.setattr(surveillance_pipeline, "process_surveillance_job", real_proc)
    recovered = process_due_surveillance_jobs(TestingSession, limit=10)
    assert recovered >= 1
    assert db.query(SurveillanceJob).filter_by(appointment_id=apt.id, status="completed").count() == 1

