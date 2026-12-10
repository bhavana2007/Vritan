from datetime import timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from appointment_models import Appointment, AppointmentSlot, DoctorAvailability, DoctorProfile
from database import Base, get_db
from lab_models import BranchLaboratoryAffiliation, LabOrder, LabOrderItem
from main import app
from models import (
    AccessRequest,
    Admin,
    Doctor,
    GovernmentAuthority,
    Laboratory,
    LabTechnician,
    MedicalRecord,
    Patient,
    User,
)
from org_models import (
    Branch,
    BranchDoctorAffiliation,
    Department,
    Organization,
    OrganizationLab,
    OrganizationMembership,
)
from pharmacy_models import Pharmacy
import routers.admin
import routers.account
import routers.auth
from security import hash_password
from services import private_files
from services.consent import utc_now


@pytest.fixture(name="portal_env")
def fixture_portal_env(tmp_path, monkeypatch):
    db_url = "sqlite:///:memory:"
    local_engine = create_engine(db_url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    local_session = sessionmaker(autocommit=False, autoflush=False, bind=local_engine)
    Base.metadata.create_all(local_engine)

    monkeypatch.setattr(routers.auth, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)

    def override_db():
        db = local_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db

    try:
        with local_session() as db:
            pw = hash_password("SyntheticPortalPass123!")

            admin = Admin(email="superadmin@vritan-staging.example.invalid", password=pw, is_active=True)
            db.add(admin)

            patient_user = User(role="patient", phone_number="12025550191", verification_status="APPROVED")
            doctor_user = User(
                role="doctor",
                email="doctor@vritan-staging.example.invalid",
                vritan_id="VR-DOC-E2E",
                password=pw,
                verification_status="APPROVED",
            )
            hosp_user = User(
                role="hospital_admin",
                email="hospital_admin@vritan-staging.example.invalid",
                vritan_id="VR-HOSP-E2E",
                password=pw,
                verification_status="APPROVED",
            )
            branch_user = User(
                role="branch_admin",
                email="branch_admin@vritan-staging.example.invalid",
                vritan_id="VR-BR-E2E",
                password=pw,
                verification_status="APPROVED",
            )
            pharma_user = User(
                role="pharmacist",
                email="pharmacist@vritan-staging.example.invalid",
                vritan_id="VR-PHAR-E2E",
                password=pw,
                verification_status="APPROVED",
            )
            lab_user = User(
                role="lab_tech",
                email="lab_tech@vritan-staging.example.invalid",
                vritan_id="VR-LAB-E2E",
                password=pw,
                verification_status="APPROVED",
            )
            gov_user = User(
                role="government_authority",
                email="government_authority@vritan-staging.example.invalid",
                vritan_id="VR-GOV-E2E",
                password=pw,
                verification_status="APPROVED",
            )
            pending_doc_user = User(
                role="doctor",
                email="pending.doctor@vritan-staging.example.invalid",
                vritan_id="VR-DOC-PEND",
                password=pw,
                verification_status="PENDING_ADMIN_APPROVAL",
            )

            db.add_all([patient_user, doctor_user, hosp_user, branch_user, pharma_user, lab_user, gov_user, pending_doc_user])
            db.flush()

            patient = Patient(user_id=patient_user.id, full_name="E2E Synthetic Patient", mobile="12025550191", is_primary=True)
            db.add(patient)

            org = Organization(
                name="E2E Synthetic Medical Center",
                email=hosp_user.email,
                official_email=hosp_user.email,
                vritan_id="VR-HOSP-E2E",
                verification_status="APPROVED",
                status="ACTIVE",
                is_active=True,
                city="Bhimavaram",
            )
            db.add(org)
            db.flush()

            main_branch = Branch(
                organization_id=org.id,
                name="Bhimavaram Main Branch",
                is_default=True,
                verification_status="APPROVED",
                status="ACTIVE",
                is_active=True,
            )
            sibling_branch = Branch(
                organization_id=org.id,
                name="Vijayawada Sibling Branch",
                verification_status="APPROVED",
                status="ACTIVE",
                is_active=True,
            )
            db.add_all([main_branch, sibling_branch])
            db.flush()

            dept = Department(branch_id=main_branch.id, name="Cardiology")
            db.add(dept)
            db.flush()

            db.add_all([
                OrganizationMembership(organization_id=org.id, user_id=hosp_user.id, role="admin", status="ACTIVE"),
                OrganizationMembership(organization_id=org.id, user_id=branch_user.id, branch_id=main_branch.id, role="branch_admin", status="ACTIVE"),
                OrganizationMembership(organization_id=org.id, user_id=doctor_user.id, branch_id=main_branch.id, role="doctor", status="ACTIVE"),
            ])

            doc_profile_row = Doctor(
                user_id=doctor_user.id,
                full_name="Dr. E2E Cardiologist",
                email=doctor_user.email,
                specialization="Cardiologist",
                hospital="E2E Synthetic Medical Center",
                hospital_vritan_id=org.vritan_id,
                medical_license_number="E2E-LIC-001",
                verification_status="APPROVED",
                is_verified=True,
                vritan_id="VR-DOC-E2E",
            )
            pending_doc_row = Doctor(
                user_id=pending_doc_user.id,
                full_name="Dr. Pending Approval",
                email=pending_doc_user.email,
                specialization="General Physician",
                medical_license_number="E2E-LIC-PEND",
                verification_status="PENDING_ADMIN_APPROVAL",
                is_verified=False,
                vritan_id="VR-DOC-PEND",
            )
            db.add_all([doc_profile_row, pending_doc_row])
            db.add(DoctorProfile(doctor_id=doctor_user.id, department_id=dept.id, consultation_fee=600.0))
            db.add(BranchDoctorAffiliation(branch_id=main_branch.id, doctor_id=doctor_user.id, department_id=dept.id, status="ACTIVE"))

            tomorrow = utc_now().date() + timedelta(days=1)
            db.add(DoctorAvailability(
                doctor_id=doctor_user.id,
                branch_id=main_branch.id,
                day_of_week=tomorrow.weekday(),
                start_time="10:00",
                end_time="12:00",
                slot_duration_minutes=30,
            ))

            pharmacy = Pharmacy(
                user_id=pharma_user.id,
                name="E2E Synthetic Pharmacy",
                official_email=pharma_user.email,
                drug_license_number="E2E-DL-001",
                verification_status="APPROVED",
                is_active=True,
                vritan_id="VR-PHAR-E2E",
            )
            db.add(pharmacy)

            lab = Laboratory(
                name="E2E Synthetic Diagnostics",
                license_number="E2E-LAB-001",
                verification_status="APPROVED",
                is_active=True,
                vritan_id="VR-LAB-E2E",
            )
            db.add(lab)
            db.flush()
            db.add(OrganizationLab(organization_id=org.id, laboratory_id=lab.id))
            db.add(BranchLaboratoryAffiliation(branch_id=main_branch.id, laboratory_id=lab.id, status="Active", updated_by=hosp_user.id))
            db.add(LabTechnician(
                user_id=lab_user.id,
                laboratory_id=lab.id,
                full_name="E2E Lab Technician",
                email=lab_user.email,
                employee_id="TECH-E2E-001",
                is_active=True,
            ))

            gov = GovernmentAuthority(
                user_id=gov_user.id,
                agency_name="E2E Health Authority",
                authorized_officer_name="E2E Officer",
                designation="Health Director",
                jurisdiction_level="State",
                jurisdiction_region="Andhra Pradesh",
                official_email=gov_user.email,
                verification_status="APPROVED",
                is_verified=True,
                is_active=True,
                vritan_id="VR-GOV-E2E",
            )
            db.add(gov)

            # Seed one private patient document so clinical confidentiality checks have real data
            patient_doc = MedicalRecord(
                patient_id=patient.id,
                record_type="prescription",
                file_url="/uploads/e2e_synthetic_record.pdf",
                original_filename="e2e_synthetic_record.pdf",
                uploaded_by=patient_user.id,
                ai_status="AI_COMPLETED",
                document_type="prescription",
                document_title="Synthetic Hypertension Rx",
            )
            db.add(patient_doc)
            (tmp_path / "e2e_synthetic_record.pdf").write_bytes(b"%PDF-1.4\n%Synthetic private clinical record\n")
            db.commit()

            with TestClient(app) as client:
                yield {
                    "client": client,
                    "session": local_session,
                    "org_id": org.id,
                    "main_branch_id": main_branch.id,
                    "sibling_branch_id": sibling_branch.id,
                    "dept_id": dept.id,
                    "patient_id": patient.id,
                    "patient_user_id": patient_user.id,
                    "doctor_id": doctor_user.id,
                    "pending_doctor_id": pending_doc_user.id,
                    "lab_id": lab.id,
                    "patient_doc_id": patient_doc.id,
                    "tomorrow": tomorrow,
                }
    finally:
        app.dependency_overrides.clear()
        local_engine.dispose()


def test_all_stakeholder_email_password_and_google_signin(portal_env, monkeypatch):
    client = portal_env["client"]
    pw = "SyntheticPortalPass123!"

    def google_fixture(email, uid):
        monkeypatch.setattr(routers.account, "verify_firebase_google_token", lambda _: {
            "aud": "vritan-test-proj", "uid": uid, "email": email,
            "email_verified": True, "firebase": {"sign_in_provider": "google.com"},
        })

    # 1. Google availability endpoint reports Firebase status cleanly
    monkeypatch.setattr(routers.auth, "patient_auth_mode", lambda: "firebase")
    monkeypatch.setattr(routers.auth, "initialize_firebase", lambda: type("App", (), {"project_id": "vritan-test-proj"})())
    avail = client.get("/auth/google/availability")
    assert avail.status_code == 200 and avail.json() == {"enabled": True, "project_id": "vritan-test-proj"}

    # 2. All 6 non-admin stakeholder roles sign in via Email/Password AND Google Sign-In
    stakeholder_cases = [
        ("doctor", "doctor@vritan-staging.example.invalid", "VR-DOC-E2E", "/login/doctor", "doctor"),
        ("hospital", "hospital_admin@vritan-staging.example.invalid", "VR-HOSP-E2E", "/login/hospital", "hospital_admin"),
        ("branch_admin", "branch_admin@vritan-staging.example.invalid", "VR-BR-E2E", "/login", "branch_admin"),
        ("pharmacy", "pharmacist@vritan-staging.example.invalid", "VR-PHAR-E2E", "/login/pharmacy", "pharmacist"),
        ("government", "government_authority@vritan-staging.example.invalid", "VR-GOV-E2E", "/login/government", "government_authority"),
        ("lab_tech", "lab_tech@vritan-staging.example.invalid", "VR-LAB-E2E", "/login", "lab_tech"),
    ]

    for tab_role, email, vritan_id, login_path, db_role in stakeholder_cases:
        # Email + password
        r_email = client.post(login_path, json={"identifier": email, "password": pw})
        assert r_email.status_code == 200, (tab_role, r_email.text)
        assert r_email.json()["user"]["role"] == db_role

        # Vritan ID + password
        r_vid = client.post("/login", json={"identifier": vritan_id, "password": pw})
        assert r_vid.status_code == 200, (tab_role, r_vid.text)
        assert r_vid.json()["user"]["role"] == db_role

        # Lab-specific /lab/login still works for lab_tech email + password
        if db_role == "lab_tech":
            r_lab = client.post("/lab/login", json={"email": email, "password": pw})
            assert r_lab.status_code == 200 and r_lab.json()["user"]["role"] == "lab_tech"

        google_fixture(email, f"google-uid-{db_role}")
        proof = {"firebase_id_token": f"gtok-{db_role}"}
        assert client.post("/login/google", json={**proof, "expected_role": tab_role}).status_code == 409
        link = client.post("/account/link/google", json=proof, headers={"Authorization": "Bearer " + r_email.json()["account_token"]})
        assert link.status_code == 200
        r_google = client.post("/login/google", json={**proof, "expected_role": tab_role})
        assert r_google.status_code == 200, (tab_role, r_google.text)
        assert r_google.json()["user"]["role"] == db_role

    # 3. Super Admin Email+Password AND Google Sign-In
    r_adm = client.post("/admin/login", json={"identifier": "superadmin@vritan-staging.example.invalid", "password": pw})
    assert r_adm.status_code == 200 and r_adm.json()["user"]["role"] == "admin"

    google_fixture("superadmin@vritan-staging.example.invalid", "google-uid-admin")
    admin_auth = {"Authorization": "Bearer " + r_adm.json()["access_token"]}
    assert client.post("/admin/login/google", json={"firebase_id_token": "gtok-admin"}).status_code == 404
    assert client.post("/admin/google/link", json={"firebase_id_token": "gtok-admin", "password": pw}, headers=admin_auth).status_code == 200
    r_adm_g = client.post("/admin/login/google", json={"firebase_id_token": "gtok-admin"})
    assert r_adm_g.status_code == 200 and r_adm_g.json()["user"]["role"] == "admin"

    # 4. Security boundaries for Google Sign-In
    # A linked clinician can open Account but receives no pharmacy workspace.
    google_fixture("doctor@vritan-staging.example.invalid", "google-uid-doctor")
    wrong = client.post("/login/google", json={"firebase_id_token": "gtok", "expected_role": "pharmacy"})
    assert wrong.status_code == 200 and wrong.json()["user"]["role"] == "account"
    assert client.get("/api/v1/pharmacy/queue", headers={"Authorization": "Bearer " + wrong.json()["access_token"]}).status_code in {401, 403}

    # UID conflict rejected
    google_fixture("doctor@vritan-staging.example.invalid", "different-fixture-uid")
    assert client.post("/login/google", json={"firebase_id_token": "gtok", "expected_role": "doctor"}).status_code == 409

    # Pending approval does not grant a doctor workspace after linking.
    pending = "pending.doctor@vritan-staging.example.invalid"
    google_fixture(pending, "google-uid-pending")
    application = client.post("/account/password", json={"identifier": pending, "password": pw})
    assert application.status_code == 200
    pending_auth = {"Authorization": "Bearer " + application.json()["account_token"]}
    assert client.post("/account/link/google", json={"firebase_id_token": "gtok"}, headers=pending_auth).status_code == 200
    signed_in = client.post("/login/google", json={"firebase_id_token": "gtok", "expected_role": "doctor"})
    assert signed_in.status_code == 200 and signed_in.json()["user"]["role"] == "account"

    # Unregistered Google email returns 404 without creating an account
    google_fixture("unregistered@example.invalid", "google-uid-stranger")
    assert client.post("/login/google", json={"firebase_id_token": "gtok", "expected_role": "doctor"}).status_code == 404

    # Super Admin blocked from non-admin /login/google (403)
    google_fixture("superadmin@vritan-staging.example.invalid", "google-uid-admin")
    assert client.post("/login/google", json={"firebase_id_token": "gtok"}).status_code == 404

    # Patient phone user blocked from /login/google even if they had an email attached
    with portal_env["session"]() as db:
        pat_user = db.get(User, portal_env["patient_user_id"])
        pat_user.email = "patient-not-allowed@vritan-staging.example.invalid"
        db.commit()
    google_fixture("patient-not-allowed@vritan-staging.example.invalid", "google-uid-pat")
    assert client.post("/login/google", json={"firebase_id_token": "gtok"}).status_code == 409


def test_cross_stakeholder_portals_workflows_and_privacy(portal_env, monkeypatch):
    client = portal_env["client"]
    pw = "SyntheticPortalPass123!"

    def bearer(login_url, identifier, is_lab=False):
        payload = {"email": identifier, "password": pw} if is_lab else {"identifier": identifier, "password": pw}
        resp = client.post(login_url, json=payload)
        assert resp.status_code == 200, (login_url, resp.text)
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    # Patient signs in via Firebase OTP mock identity
    monkeypatch.setattr(
        routers.auth,
        "verified_phone_claims",
        lambda tok, mob: ("pat-phone-uid-e2e", "12025550191", "vritan-test-proj"),
    )
    monkeypatch.setattr(routers.auth, "_unspent_phone_exchange", lambda db, tok: f"e2e-exch-{uuid4()}")
    pat_login = client.post("/login/patient-firebase", json={"mobile": "+12025550191", "firebase_id_token": "valid-phone-tok"})
    assert pat_login.status_code == 200
    pat_hdrs = {"Authorization": f"Bearer {pat_login.json()['access_token']}"}

    doc_hdrs = bearer("/login", "doctor@vritan-staging.example.invalid")
    hosp_hdrs = bearer("/login", "hospital_admin@vritan-staging.example.invalid")
    branch_hdrs = bearer("/login", "branch_admin@vritan-staging.example.invalid")
    pharma_hdrs = bearer("/login", "pharmacist@vritan-staging.example.invalid")
    lab_hdrs = bearer("/lab/login", "lab_tech@vritan-staging.example.invalid", is_lab=True)
    gov_hdrs = bearer("/login", "government_authority@vritan-staging.example.invalid")
    admin_hdrs = bearer("/admin/login", "superadmin@vritan-staging.example.invalid")

    # 1. Super Admin: verification approval, governance & audit logs, denied clinical access
    assert portal_env["pending_doctor_id"] in [
        d["user_id"] for d in client.get("/admin/doctors?status=pending", headers=admin_hdrs).json()
    ]
    approve = client.post(
        f"/admin/organizations/doctor/{portal_env['pending_doctor_id']}/action",
        headers=admin_hdrs,
        json={"action": "APPROVE", "reason": "eligibility_verified"},
    )
    assert approve.status_code == 200 and approve.json()["status"] == "APPROVED"
    assert client.get(f"/records/{portal_env['patient_doc_id']}/file", headers=admin_hdrs).status_code == 403
    assert client.get("/admin/governance/dashboard", headers=admin_hdrs).status_code == 200
    assert client.get("/admin/governance/audit", headers=admin_hdrs).status_code == 200

    # 2. Hospital Admin: branches, doctors, live monitoring metrics
    org_id = portal_env["org_id"]
    assert client.get(f"/api/v1/organizations/{org_id}/branches", headers=hosp_hdrs).status_code == 200
    assert client.get(f"/api/v1/organizations/{org_id}/doctors", headers=hosp_hdrs).status_code == 200
    assert client.get(f"/api/v1/organizations/{org_id}/metrics", headers=hosp_hdrs).status_code == 200

    # 3. Branch Admin: branch-scoped document upload & read; cross-branch sibling denied
    doc_up = client.post(
        f"/api/v1/organizations/{org_id}/branches/{portal_env['main_branch_id']}/documents",
        headers=branch_hdrs,
        data={"document_type": "BRANCH_REGISTRATION"},
        files={"file": ("sop.pdf", b"%PDF-1.4\n%Synthetic SOP\n", "application/pdf")},
    )
    assert doc_up.status_code == 201, doc_up.text
    assert client.get(f"/api/v1/organizations/{org_id}/branches/{portal_env['sibling_branch_id']}/documents", headers=branch_hdrs).status_code == 403

    # 4. Government Authority: stakeholder portal authenticated, clinical patient access denied
    assert client.get(f"/records/{portal_env['patient_doc_id']}/file", headers=gov_hdrs).status_code == 403

    # 5. Patient appointment discovery, slot lock, booking & consent grant
    slots = client.get(
        "/api/v1/appointments/slots",
        headers=pat_hdrs,
        params={"doctor_id": portal_env["doctor_id"], "date": portal_env["tomorrow"].isoformat()},
    )
    assert slots.status_code == 200 and len(slots.json()) >= 1
    first_slot = slots.json()[0]
    lock = client.post(
        "/api/v1/appointments/slots/lock",
        headers=pat_hdrs,
        json={"doctor_id": portal_env["doctor_id"], "date": portal_env["tomorrow"].isoformat(), "start_time": first_slot["start_time"]},
    )
    assert lock.status_code == 200
    booked = client.post(
        "/api/v1/appointments/book",
        headers=pat_hdrs,
        json={
            "doctor_id": portal_env["doctor_id"],
            "date": portal_env["tomorrow"].isoformat(),
            "start_time": first_slot["start_time"],
            "slot_id": lock.json()["slot_id"],
            "time": first_slot["start_time"],
        },
    )
    assert booked.status_code == 201
    apt_uid = booked.json()["appointment_uid"]

    # Force appointment & consent into active consultation state cleanly for workflow verification
    with portal_env["session"]() as db:
        apt = db.query(Appointment).filter_by(appointment_uid=apt_uid).one()
        apt.status = "In Progress"
        if not apt.branch_id:
            apt.branch_id = portal_env["main_branch_id"]
        consent = AccessRequest(
            patient_id=portal_env["patient_id"],
            doctor_id=portal_env["doctor_id"],
            status="approved",
            expires_at=utc_now() + timedelta(hours=1),
        )
        db.add(consent)
        db.commit()
        consent_id = consent.id

    # Doctor reads consented patient file cleanly
    assert client.get(f"/records/{portal_env['patient_doc_id']}/file", headers=doc_hdrs).status_code == 200

    # 6. Digital prescription & QR -> Pharmacy inventory & dispense -> Patient prescription retrieval
    rx = client.post(
        "/prescriptions/finalize",
        headers=doc_hdrs,
        json={
            "appointment_id": apt_uid,
            "diagnosis": "Synthetic Stage 1 Hypertension",
            "request_id": str(uuid4()),
            "medicines": [{"name": "Amlodipine", "dosage": "5 mg", "quantity": 10, "frequency": "OD", "duration": "10 days"}],
        },
    )
    assert rx.status_code == 200, rx.text
    verification_id = rx.json()["verification"]["verification_id"]
    assert client.get(f"/prescriptions/verify/{verification_id}").status_code == 401
    assert client.get(f"/prescriptions/verify/{verification_id}", headers=pharma_hdrs).status_code == 200

    batch = client.post(
        "/api/v1/pharmacy/inventory/batches",
        headers=pharma_hdrs,
        json={
            "medicine_name": "Amlodipine",
            "strength": "5 mg",
            "batch_number": "BATCH-E2E-1",
            "expires_on": (utc_now().date() + timedelta(days=90)).isoformat(),
            "quantity": 25,
        },
    )
    assert batch.status_code in (200, 201), batch.text
    claim = client.post("/api/v1/pharmacy/orders/claim", headers=pharma_hdrs, json={"verification_id": verification_id})
    assert claim.status_code == 200, claim.text
    order = claim.json()["data"]
    dispense = client.post(
        f"/api/v1/pharmacy/orders/{order['order_uid']}/dispense",
        headers=pharma_hdrs,
        json={"request_id": str(uuid4()), "quantities": {str(order["items"][0]["id"]): 10}},
    )
    assert dispense.status_code == 200 and dispense.json()["data"]["status"] == "Dispensed", dispense.text

    # 7. Diagnostic order -> Lab claim, report upload, result draft & finalization -> Patient reads result
    diag_order = client.post(
        "/api/v1/laboratory/orders",
        headers=doc_hdrs,
        json={
            "appointment_id": apt_uid,
            "laboratory_id": portal_env["lab_id"],
            "request_id": str(uuid4()),
            "items": [{"category": "Biochemistry", "test_name": "Lipid Profile"}],
        },
    )
    assert diag_order.status_code == 200, diag_order.text
    order_uid = diag_order.json()["order_uid"]
    with portal_env["session"]() as db:
        item_id = db.query(LabOrderItem.id).join(LabOrder).filter(LabOrder.order_uid == order_uid).scalar()
    assert client.patch(f"/api/v1/laboratory/orders/{order_uid}/status", headers=lab_hdrs, json={"status": "Accepted"}).status_code == 200
    assert client.patch(f"/api/v1/laboratory/orders/{order_uid}/status", headers=lab_hdrs, json={"status": "Collected", "sample_type": "Blood"}).status_code == 200
    assert client.patch(f"/api/v1/laboratory/orders/{order_uid}/status", headers=lab_hdrs, json={"status": "Processing"}).status_code == 200
    rep = client.post(
        f"/api/v1/laboratory/orders/{order_uid}/report",
        headers=lab_hdrs,
        files={"file": ("lipid.pdf", b"%PDF-1.4\n%Synthetic Lipid Report\n", "application/pdf")},
    )
    assert rep.status_code == 200
    draft = client.put(
        f"/api/v1/laboratory/orders/{order_uid}/result-draft",
        headers=lab_hdrs,
        json={
            "version": 0,
            "revision": 0,
            "panels": [{
                "item_id": item_id,
                "parameters": [
                    {"name": "Total Cholesterol", "numeric_value": "178", "reference_low": "0", "reference_high": "200", "unit": "mg/dL", "flag": "Normal"},
                ],
            }],
        },
    )
    assert draft.status_code == 200, draft.text
    version = draft.json()["version"]
    finalized = client.post(
        f"/api/v1/laboratory/orders/{order_uid}/results/{version}/finalize",
        headers=lab_hdrs,
        json={"revision": 1},
    )
    assert finalized.status_code == 200, finalized.text

    # Patient sees finalized diagnostic result and digital prescription
    assert client.get(f"/api/v1/laboratory/orders/{order_uid}/results", headers=pat_hdrs).status_code == 200
    assert len(client.get("/records/my-records", headers=pat_hdrs).json()) >= 2

    # 8. Consent revocation immediately blocks doctor from reading patient's private file
    rev = client.post(f"/patient/access-requests/{consent_id}/revoke", headers=pat_hdrs)
    assert rev.status_code == 200
    assert client.get(f"/records/{portal_env['patient_doc_id']}/file", headers=doc_hdrs).status_code == 403
