from datetime import timedelta
import hashlib
import json
import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from appointment_utils import get_current_ist_time
from models import AccessRequest, Admin, Appointment, AppointmentSlot, AuditLog, Doctor, Laboratory, LabTechnician, MedicalRecord, Patient, Prescription, User
from org_models import Branch, Organization, OrganizationInvitation, OrganizationLab, OrganizationMembership, StaffRole
from routers import auth, doctor, lab, organization, patient_portal, prescriptions, profile
from security import create_access_token
from services import private_files
from services.consent import utc_now
from utils.middleware import AccessLogPrivacyFilter, RequestIDMiddleware


def bearer(user):
    return {"Authorization": "Bearer " + create_access_token(
        user_id=user.id, role=user.role, email=None, mobile=None, is_verified=True,
    )}


def test_health_and_readiness_distinguish_an_unavailable_database(monkeypatch):
    import main

    with TestClient(main.app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/ready").json() == {"status": "ready"}

        def unavailable():
            raise OperationalError(None, None, RuntimeError("internal connection detail"))

        monkeypatch.setattr(main.engine, "connect", unavailable)
        assert client.get("/health").status_code == 200
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable"}


@pytest.fixture
def privacy(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    for name in ("record.pdf", "lab.pdf"):
        (uploads / name).write_bytes(b"%PDF-1.4 synthetic test document")
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", uploads)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    for module in (auth, doctor, lab, organization, patient_portal, prescriptions, profile):
        app.include_router(module.router)
    app.include_router(profile.avatar_router)

    def test_database():
        with session() as db:
            yield db

    app.dependency_overrides[get_db] = test_database
    with session() as db, TestClient(app) as client:
        owner, stranger, clinician, tech = [
            User(role=role, verification_status="APPROVED")
            for role in ("patient", "patient", "doctor", "lab_tech")
        ]
        db.add_all([owner, stranger, clinician, tech])
        db.flush()
        patient = Patient(user_id=owner.id, full_name="Synthetic Patient", patient_uid="TEST-PATIENT")
        other = Patient(user_id=stranger.id, full_name="Synthetic Other", patient_uid="TEST-OTHER")
        lab_owner = Laboratory(name="Test Lab", license_number="LAB-TEST", is_active=True)
        db.add_all([patient, other, lab_owner, Doctor(user_id=clinician.id, full_name="Test Doctor",
                                                     verification_status="APPROVED", is_verified=True)])
        db.flush()
        db.add(LabTechnician(user_id=tech.id, laboratory_id=lab_owner.id,
                             full_name="Test Technician", employee_id="TEST", email="lab@example.test"))
        record = MedicalRecord(patient_id=patient.id, uploaded_by=owner.id, record_type="report",
                               file_url="/uploads/record.pdf", original_filename="record.pdf")
        report = MedicalRecord(patient_id=patient.id, uploaded_by=tech.id, laboratory_id=lab_owner.id,
                               record_type="report", file_url="/uploads/lab.pdf", original_filename="lab.pdf")
        rx = Prescription(patient_id=patient.id, doctor_id=clinician.id, prescription_id="RX-TEST",
                          symptoms="Test symptoms", diagnosis="<script>synthetic-payload</script>",
                          created_by=clinician.id)
        db.add_all([record, report, rx])
        db.commit()
        yield SimpleNamespace(db=db, client=client, owner=owner, stranger=stranger, clinician=clinician, tech=tech,
                              patient=patient, record=record, report=report, lab=lab_owner, rx=rx, uploads=uploads)
    engine.dispose()


def grant(privacy, *, status="approved", expires=None):
    request = AccessRequest(patient_id=privacy.patient.id, doctor_id=privacy.clinician.id,
                            status=status, expires_at=expires or utc_now() + timedelta(minutes=10))
    privacy.db.add(request)
    privacy.db.commit()
    return request


def file_url(privacy):
    return f"/records/{privacy.record.id}/file"


def test_file_requires_identity_and_ownership(privacy):
    assert privacy.client.get(file_url(privacy)).status_code == 401
    assert privacy.client.get(file_url(privacy), headers=bearer(privacy.stranger)).status_code == 403
    assert privacy.client.get(file_url(privacy), headers=bearer(privacy.clinician)).status_code == 403
    response = privacy.client.get(file_url(privacy), headers=bearer(privacy.owner))
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    events = privacy.db.query(AuditLog).filter_by(event_type="document_download").all()
    assert [event.status for event in events] == ["DENIED", "DENIED", "SUCCESS"]
    assert json.loads(events[-1].action)["actor_role"] == "patient"
    assert all(event.created_at for event in events)


def test_super_admin_cannot_download_a_patient_document(privacy):
    administrator = Admin(email="synthetic-admin@example.test", password="unused-test-value", is_active=True)
    privacy.db.add(administrator)
    privacy.db.commit()
    token = create_access_token(user_id=administrator.id, role="admin", email=None, mobile=None, is_verified=True)
    response = privacy.client.get(file_url(privacy), headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    event = privacy.db.query(AuditLog).filter_by(event_type="document_download").one()
    assert event.status == "DENIED" and json.loads(event.action)["actor_role"] == "admin"


def test_doctor_invitation_preserves_roles_and_requires_admin_review(privacy, monkeypatch):
    from services import otp_service

    codes = {}
    monkeypatch.setattr(otp_service, "send_otp_email", lambda email, code: not codes.update({email: code}))
    monkeypatch.setattr(auth, "UPLOAD_DIR", privacy.uploads)
    organization = Organization(name="Synthetic invitation network", vritan_id="VR-HOSP-INVITE")
    privacy.owner.email = "existing-patient@example.test"
    privacy.db.add(organization)
    privacy.db.flush()
    branch = Branch(organization_id=organization.id, name="Synthetic invitation branch")
    privacy.db.add(branch)
    privacy.db.flush()
    invitation = OrganizationInvitation(
        organization_id=organization.id, branch_id=branch.id, role=StaffRole.DOCTOR,
        invited_by_id=privacy.clinician.id, email="invited-doctor@example.test", expires_at=utc_now() + timedelta(days=1),
        invite_token_hash=hashlib.sha256(b"synthetic-doctor-invite").hexdigest(),
    )
    privacy.db.add(invitation)
    privacy.db.commit()
    fields = {"name": "Synthetic invitee", "phone": "9876543210", "medical_license_number": "SYNTHETIC-LICENSE",
              "years_of_experience": "2", "password": "Synthetic-signup-password"}
    evidence = {"file": ("synthetic.pdf", b"%PDF-1.4 synthetic document", "application/pdf")}
    duplicate = privacy.client.post("/register-doctor", data={**fields, "email": privacy.owner.email}, files=evidence)
    assert duplicate.status_code == 409
    privacy.db.refresh(privacy.owner)
    assert privacy.owner.role == "patient"

    accepted = privacy.client.post("/register-doctor", data={**fields, "email": invitation.email,
                                                            "invite_token": "synthetic-doctor-invite"}, files=evidence)
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "PENDING_EMAIL_VERIFICATION"
    doctor = privacy.db.query(Doctor).filter_by(email=invitation.email).one()
    assert not doctor.is_verified
    membership = privacy.db.query(OrganizationMembership).filter_by(user_id=doctor.user_id).one()
    assert membership.organization_id == organization.id and membership.role == "doctor"
    login = privacy.client.post("/login", json={"identifier": invitation.email, "password": fields["password"]})
    assert login.status_code == 403
    verified = privacy.client.post("/verify-email-otp", json={"email": invitation.email, "otp": codes[invitation.email]})
    assert verified.json()["status"] == "PENDING_ADMIN_APPROVAL"


@pytest.mark.parametrize("reference", ["/uploads/../outside.pdf", "..\\outside.pdf", "C:/outside.pdf", "/uploads//outside.pdf"])
def test_database_file_reference_cannot_escape_upload_storage(privacy, reference):
    (privacy.uploads.parent / "outside.pdf").write_bytes(b"synthetic outside file")
    privacy.record.file_url = reference
    privacy.db.commit()
    assert privacy.client.get(file_url(privacy), headers=bearer(privacy.owner)).status_code == 404
    assert privacy.client.get("/uploads/profile_pictures/%2E%2E%5Crecord.pdf").status_code == 404


def test_production_never_bootstraps_demo_accounts(monkeypatch):
    import main

    def unexpected_session(*args, **kwargs):
        pytest.fail("Production startup tried to open a demo-account bootstrap session")

    monkeypatch.setattr(main, "IS_PRODUCTION", True)
    monkeypatch.setattr(main, "Session", unexpected_session)
    monkeypatch.setattr(main, "inspect", unexpected_session)
    monkeypatch.setattr(main.engine, "begin", unexpected_session)
    main.bootstrap_admin()
    main.bootstrap_laboratory()
    main.bootstrap_medicines()
    main.backfill_verification_statuses()
    main.check_and_add_ai_status_column()
    main.ensure_table_columns("doctors", {"test": "INT"})
    main.normalize_legacy_doctors()


def test_legacy_urls_do_not_serve_private_files(privacy):
    assert privacy.client.get("/uploads/record.pdf").status_code == 404
    assert privacy.client.get("/uploads/lab.pdf", headers=bearer(privacy.owner)).status_code == 404
    avatars = privacy.uploads / "profile_pictures"
    avatars.mkdir()
    (avatars / "avatar.png").write_bytes(b"synthetic avatar")
    assert privacy.client.get("/uploads/profile_pictures/avatar.png").status_code == 200


def test_revoke_blocks_subsequent_downloads_and_record_reads(privacy):
    approved = grant(privacy)
    overlapping = grant(privacy)
    pending = grant(privacy, status="pending")
    doctor_headers = bearer(privacy.clinician)
    read = f"/doctor/patient/{privacy.patient.patient_uid}/records"
    profile_url = f"/doctor/patient-by-id/{privacy.patient.id}"
    for url in (file_url(privacy), read, profile_url):
        response = privacy.client.get(url, headers=doctor_headers)
        assert response.status_code == 200, url

    revoke = f"/patient/access-requests/{approved.id}/revoke"
    assert privacy.client.post(revoke, headers=bearer(privacy.stranger)).status_code == 404
    original_expiry = approved.expires_at
    for _ in range(2):
        response = privacy.client.post(revoke, headers=bearer(privacy.owner))
        assert response.status_code == 200
        assert response.json()["status"] == "revoked"
    privacy.db.refresh(approved)
    assert approved.expires_at == original_expiry
    for request in (overlapping, pending):
        privacy.db.refresh(request)
        assert request.status == "revoked"
    assert privacy.client.post(f"/patient/access-requests/{pending.id}/approve", headers=bearer(privacy.owner)).status_code == 400
    for url in (file_url(privacy), read, profile_url):
        assert privacy.client.get(url, headers=doctor_headers).status_code == 403
    status_url = f"/doctor/patient/{privacy.patient.patient_uid}/access-status"
    assert privacy.client.get(status_url, headers=doctor_headers).json()["status"] == "revoked"
    assert privacy.db.query(AuditLog).filter_by(event_type="consent_revoked", status="SUCCESS").count() == 3
    file_event = privacy.db.query(AuditLog).filter_by(event_type="document_download", status="SUCCESS").one()
    assert json.loads(file_event.action)["consent_id"] == overlapping.id


@pytest.mark.parametrize("status", ["approved", "denied", "expired", "pending"])
def test_expired_or_nonactive_grants_are_ineligible_for_download_and_revocation(privacy, status):
    consent = grant(privacy, status=status, expires=utc_now() - timedelta(seconds=1))
    assert privacy.client.get(file_url(privacy), headers=bearer(privacy.clinician)).status_code == 403
    response = privacy.client.post(f"/patient/access-requests/{consent.id}/revoke", headers=bearer(privacy.owner))
    assert response.status_code == 409


def test_legitimate_lab_and_prescription_reads(privacy):
    report_url = f"/lab/reports/{privacy.report.id}/file"
    assert privacy.client.get(report_url, headers=bearer(privacy.tech)).status_code == 200
    unrelated_url = f"/lab/reports/{privacy.record.id}/file"
    assert privacy.client.get(unrelated_url, headers=bearer(privacy.tech)).status_code == 404
    assert privacy.client.get(f"/records/{privacy.report.id}/file", headers=bearer(privacy.owner)).status_code == 200
    assert privacy.client.get("/prescriptions/RX-TEST", headers=bearer(privacy.stranger)).status_code == 403
    response = privacy.client.get("/prescriptions/RX-TEST/view", headers=bearer(privacy.owner))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert "&lt;script&gt;synthetic-payload" in response.text
    assert "<script>synthetic-payload" not in response.text
    assert privacy.db.query(AuditLog).filter_by(event_type="prescription_read", status="SUCCESS").count() == 1


def test_hospital_workspaces_cannot_reuse_a_treating_doctors_consent(privacy):
    db = privacy.db
    hospital = Organization(name="Test Hospital", status="ACTIVE", verification_status="APPROVED")
    admin = User(role="hospital_admin", verification_status="APPROVED")
    branch_admin = User(role="branch_admin", verification_status="APPROVED")
    db.add_all([hospital, admin, branch_admin])
    db.flush()
    branch = Branch(organization_id=hospital.id, name="Treating Branch", status="ACTIVE")
    db.add(branch)
    db.flush()
    slot = AppointmentSlot(doctor_id=privacy.clinician.id, branch_id=branch.id, date=get_current_ist_time().date(),
                           start_time="09:00", end_time="09:30", status="BOOKED")
    db.add(slot)
    db.flush()
    db.add_all([
        OrganizationLab(organization_id=hospital.id, laboratory_id=privacy.lab.id),
        OrganizationMembership(organization_id=hospital.id, user_id=admin.id, role="admin"),
        OrganizationMembership(organization_id=hospital.id, user_id=branch_admin.id,
                               branch_id=branch.id, role="branch_admin"),
        Appointment(patient_id=privacy.patient.id, doctor_id=privacy.clinician.id, slot_id=slot.id,
                    branch_id=branch.id, status="Completed"),
    ])
    db.commit()
    root = f"/api/v1/organizations/{hospital.id}/medical-records"
    report = f"{root}/{privacy.report.id}/view"
    patient_upload = f"{root}/{privacy.record.id}/view"
    grant(privacy)
    assert privacy.client.get(f"/records/{privacy.record.id}/file", headers=bearer(privacy.clinician)).status_code == 200
    for actor in (admin, branch_admin):
        for path in (root, report, patient_upload):
            denied = privacy.client.get(path, headers=bearer(actor))
            assert denied.status_code == 403
            assert denied.json()["detail"] == "Patient consent for this workspace is required"
    assert privacy.client.get(report, headers=bearer(privacy.clinician)).status_code == 403


def test_request_approval_and_denial_write_consistent_audit_events(privacy):
    db = privacy.db
    slot = AppointmentSlot(doctor_id=privacy.clinician.id, date=get_current_ist_time().date() + timedelta(days=1),
                           start_time="09:00", end_time="09:30", status="BOOKED")
    db.add(slot)
    db.flush()
    db.add(Appointment(patient_id=privacy.patient.id, doctor_id=privacy.clinician.id, slot_id=slot.id, status="Confirmed"))
    db.commit()
    request_url = f"/doctor/request-access/{privacy.patient.patient_uid}"
    patient_headers = bearer(privacy.owner)
    requested = privacy.client.post(request_url, headers=bearer(privacy.clinician)).json()
    assert requested["status"] == "pending"
    assert privacy.client.post(f"/patient/access-requests/{requested['id']}/deny", headers=patient_headers).status_code == 200
    new_request = privacy.client.post(request_url, headers=bearer(privacy.clinician)).json()
    assert privacy.client.post(f"/patient/access-requests/{new_request['id']}/approve", headers=patient_headers).status_code == 200
    events = db.query(AuditLog).order_by(AuditLog.id).all()
    assert [event.event_type for event in events] == ["consent_requested", "consent_denied", "consent_requested", "consent_approved"]
    assert json.loads(events[-1].action) == {
        "action": "consent_approved", "actor_id": privacy.owner.id, "actor_role": "patient", "consent_id": new_request["id"],
    }


def test_patient_and_exception_logs_omit_credentials(privacy, capsys, caplog):
    headers = bearer(privacy.owner)
    auth_value = headers["Authorization"]
    for path in ("/patient/records", "/patient/prescriptions", file_url(privacy)):
        assert privacy.client.get(path, headers=headers).status_code == 200

    @privacy.client.app.get("/test-exception")
    def test_exception():
        raise RuntimeError(auth_value)

    assert privacy.client.get("/test-exception", headers=headers).status_code == 500
    result = capsys.readouterr()
    logs = result.out + result.err + caplog.text
    assert auth_value not in logs
    assert auth_value.split()[1][:16] not in logs
    assert "Decoded payload" not in logs


@pytest.mark.parametrize("target, expected", [
    ("/validate-setup-token?token=secret-test-value", "/validate-setup-token"),
    ("/prescriptions/verify/secret-test-value", "/prescriptions/verify/[redacted]"),
])
def test_server_access_logs_remove_credentials(target, expected):
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                               '%s - "%s %s HTTP/%s" %d', ("test", "GET", target, "1.1", 200), None)
    assert AccessLogPrivacyFilter().filter(record)
    assert expected in record.getMessage()
    assert "secret-test-value" not in record.getMessage()


def test_doctor_reset_delivers_code_without_logging_it(privacy, monkeypatch, capsys):
    from security import hash_password
    from services import email_service

    email = "doctor@example.com"
    privacy.clinician.email = email
    privacy.clinician.password = hash_password("synthetic-reset-fixture-password")
    privacy.db.get(Doctor, privacy.clinician.id).email = email
    privacy.db.commit()
    delivered = {}

    def deliver(recipient, code):
        delivered[recipient] = code
        return True

    monkeypatch.setattr(email_service, "send_password_reset_otp_email", deliver)
    response = privacy.client.post("/doctor/send-reset-otp", json={"email": email})
    assert response.status_code == 200
    code = delivered[email]
    assert code not in response.text
    assert code not in capsys.readouterr().out
    response = privacy.client.post("/doctor/verify-reset-otp", json={"email": email, "otp": code})
    assert response.status_code == 200
