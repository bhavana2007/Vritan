from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from threading import Barrier

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from models import Admin, Doctor, Laboratory, User
from org_models import AuditLog, Branch, Organization, OrganizationMembership
from routers import admin
from security import create_access_token, get_current_user, hash_password
from services.governance import enforce_governance_access


def bearer(identifier, role):
    token = create_access_token(user_id=identifier, role=role, email=None, mobile=None, is_verified=True)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def governance(monkeypatch):
    from services import email_service

    monkeypatch.setattr(email_service, "send_hospital_approval_email", lambda **_: False)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    app = FastAPI(dependencies=[Depends(enforce_governance_access)])
    app.include_router(admin.router)

    def db():
        with sessions() as session:
            yield session

    @app.get("/stakeholder")
    def stakeholder(user: User = Depends(get_current_user)):
        return {"id": user.id}

    app.dependency_overrides[get_db] = db
    with sessions() as session:
        password = hash_password("synthetic-test-password-for-admin")
        first = Admin(email="governance-a@example.test", password=password)
        second = Admin(email="governance-b@example.test", password=password)
        doctor_user = User(email="doctor@example.test", role="doctor", verification_status="PENDING_ADMIN_APPROVAL")
        laboratory = Laboratory(name="Synthetic laboratory", license_number="L-Phase8", verification_status="PENDING_ADMIN_APPROVAL")
        session.add_all([first, second, doctor_user, laboratory, User(role="patient")])
        session.flush()
        session.add(Doctor(user_id=doctor_user.id, full_name="Synthetic clinician", email=doctor_user.email,
                           verification_status="PENDING_ADMIN_APPROVAL", is_verified=False))
        session.commit()
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, sessions=sessions, admin=first, secondary=second, user=doctor_user,
                                  headers=bearer(first.id, "admin"), password_headers=bearer(doctor_user.id, "doctor"))
    engine.dispose()


def test_dashboard_and_directory_are_restricted_and_paginated(governance):
    flow = governance
    path = "/admin/governance/dashboard"
    assert flow.client.get(path).status_code == 401
    assert flow.client.get(path, headers=flow.password_headers).status_code == 403
    assert flow.client.post("/admin/login", json={"identifier": flow.admin.email, "password": "synthetic-test-password-for-admin"}).status_code == 200
    stats = flow.client.get(path, headers=flow.headers).json()["statistics"]
    assert (stats["doctors"], stats["verified_doctors"], stats["patient_accounts"], stats["pending_verifications"]) == (1, 0, 1, 2)
    assert stats["active_administrators"] == 2
    page = flow.client.get("/admin/governance/accounts?size=1&page=2", headers=flow.headers).json()
    assert page["total"] == 2 and len(page["items"]) == 1
    filtered = flow.client.get("/admin/governance/accounts?role=doctor", headers=flow.headers).json()
    assert filtered["items"][0]["id"] == flow.user.id
    assert "email" not in filtered["items"][0] and "password" not in filtered["items"][0]


def test_verification_transitions_and_safe_history(governance):
    flow = governance
    path = f"/admin/organizations/doctor/{flow.user.id}/action"
    assert flow.client.post(path, headers=flow.headers, json={"action": "APPROVE"}).status_code == 422
    assert flow.client.post(path, headers=flow.headers, json={"action": "REACTIVATE", "reason": "issue_resolved"}).status_code == 409
    for action, reason, destination in (
        ("START_REVIEW", "application_received", "UNDER_REVIEW"),
        ("REQUEST_RESUBMISSION", "documents_missing", "RESUBMISSION_REQUIRED"),
        ("START_REVIEW", "resubmission_received", "UNDER_REVIEW"),
        ("APPROVE", "eligibility_verified", "APPROVED"),
        ("SUSPEND", "policy_violation", "SUSPENDED"),
        ("REACTIVATE", "credential_reverified", "APPROVED"),
    ):
        result = flow.client.post(path, headers=flow.headers, json={"action": action, "reason": reason})
        assert result.status_code == 200, result.json()
        assert result.json()["status"] == destination
    entries = flow.client.get("/admin/governance/audit?category=verification&size=3", headers=flow.headers).json()
    assert entries["total"] == 6
    assert len(entries["items"]) == 3
    assert entries["items"][0]["actor_id"] == flow.admin.id
    assert entries["items"][0]["reason"] == "credential_reverified"
    with flow.sessions() as db:
        db.add(AuditLog(event_type="historical", entity_type="test", entity_id="internal@example.test",
                        action="old-password-or-token", status="SUCCESS", ip_address="192.0.2.5"))
        db.commit()
    result = flow.client.get("/admin/audit-logs", headers=flow.headers)
    assert "old-password-or-token" not in result.text and "192.0.2.5" not in result.text and "internal@example.test" not in result.text


def test_directory_includes_verification_suspensions(governance):
    flow = governance
    with flow.sessions() as db:
        db.get(User, flow.user.id).verification_status = "SUSPENDED"
        db.commit()
    listing = flow.client.get("/admin/governance/accounts?status=suspended", headers=flow.headers).json()
    account, = listing["items"]
    assert account["id"] == flow.user.id and account["status"] == "suspended"
    assert account["verification"] == "SUSPENDED" and account["governance_suspended"] is False
    assert flow.client.get("/stakeholder", headers=flow.password_headers).status_code == 403


def test_historical_decision_preview_and_manual_resend_preserve_approval(governance, monkeypatch):
    from datetime import datetime
    from notification_models import StakeholderNotice

    flow = governance
    monkeypatch.setenv("FRONTEND_URL", "https://vritan.sample.org")
    with flow.sessions.begin() as db:
        db.get(User, flow.user.id).verification_status = "APPROVED"
        doctor = db.get(Doctor, flow.user.id)
        doctor.verification_status = "APPROVED"
        doctor.vritan_id = "VR-DOC-HISTORICAL"
        timestamp = datetime(2026, 1, 8, 7)
        audit = AuditLog(entity_type="stakeholder_verification", entity_id=str(flow.user.id),
                         event_type="verification_doctor_approve", status="SUCCESS",
                         action='{"reason":"eligibility_verified","notes":"CONFIDENTIAL-FIXTURE"}', created_at=timestamp)
        db.add(audit)
        db.flush()
        reference = f"legacy-{audit.id}"
        db.add(AuditLog(entity_type="registration_doctor", entity_id=str(flow.user.id),
                        event_type="registration_email_delivery", status="SUCCESS", created_at=timestamp,
                        action=json.dumps({"purpose":"approval", "recipient":flow.user.email, "result":"accepted"})))
    route = f"/admin/governance/registrations/doctor/{flow.user.id}/notices"
    read = flow.client.get(route, headers=flow.headers)
    item, = read.json()["notices"]
    assert item["email_status"] == "accepted" and item["attempts"][0]["inbox_confirmed_at"] is None
    preview = flow.client.get(f"{route}/{reference}/preview", headers=flow.headers)
    assert "VR-DOC-HISTORICAL" in preview.json()["plain_text"] and "CONFIDENTIAL-FIXTURE" not in preview.text
    assert "token=" not in preview.text and "12:30 PM IST" in preview.text
    assert flow.client.post(f"{route}/{reference}/resend-notice", headers=flow.password_headers).status_code == 403
    assert flow.client.post(f"{route}/{reference}/resend-notice", headers=flow.headers).status_code == 202
    duplicate = flow.client.post(f"{route}/{reference}/resend-notice", headers=flow.headers)
    assert duplicate.status_code == 409
    with flow.sessions() as db:
        assert db.get(Doctor, flow.user.id).verification_status == "APPROVED"
        assert db.query(AuditLog).filter_by(event_type="verification_doctor_approve").count() == 1
        notice = db.query(StakeholderNotice).one()
        assert notice.attempt_count == 1 and notice.email_status == "queued"
    current, = flow.client.get(route, headers=flow.headers).json()["notices"]
    assert current["attempts"][0]["smtp_status"] == "accepted"


def test_registration_search_shared_identity_and_ist_filters(governance):
    from datetime import datetime
    from identity_models import Identity, IdentityCredential, IdentityRole, RoleDraft
    from models import GovernmentAuthority, Patient
    from pharmacy_models import Pharmacy

    flow = governance
    shared = "shared-registration@sample.org"
    with flow.sessions.begin() as db:
        doctor = db.get(Doctor, flow.user.id)
        doctor.email, doctor.phone, doctor.created_at = shared, "9998881234", datetime(2026, 12, 2, 18)
        doctor.vritan_id = "VR-DOC-REG-DATE"
        db.get(User, flow.user.id).email = shared
        identity = Identity(name="Shared applicant")
        government = User(role="government_authority", email=shared, verification_status="PENDING_EMAIL_VERIFICATION")
        pharmacist = User(role="pharmacist", email="missing-date@sample.org", verification_status="PENDING_PHONE_VERIFICATION")
        patient = User(role="patient", verification_status="APPROVED")
        db.add_all([identity, government, pharmacist, patient])
        db.flush()
        db.add_all([
            IdentityRole(user_id=flow.user.id, identity_id=identity.id, role="doctor"),
            IdentityRole(user_id=government.id, identity_id=identity.id, role=government.role),
            IdentityCredential(identity_id=identity.id, provider="phone", uid="fixture-phone", project="qa", address="+919998881234"),
            RoleDraft(identity_id=identity.id, role="lab_tech", fields='{"email":"shared-registration@sample.org","labName":"Saved draft","password":"discard"}'),
            GovernmentAuthority(user_id=government.id, official_email=shared, agency_name="Coastal Health Office",
                                authorized_officer_name="Shared applicant", designation="Officer",
                                vritan_id="VR-GOV-REG-DATE", created_at=datetime(2026, 12, 3, 18),
                                verification_status="PENDING_EMAIL_VERIFICATION"),
            Pharmacy(user_id=pharmacist.id, official_email=pharmacist.email, name="No dates pharmacy",
                     drug_license_number="TEST-UNKNOWN-DATE", verification_status="PENDING_PHONE_VERIFICATION"),
            Patient(user_id=patient.id, full_name="Patient queue fixture", email="patient-queue@sample.org",
                    patient_uid="VR-PAT-QUEUE", is_primary=True),
            AuditLog(user_id=flow.user.id, entity_type="registration_account", entity_id=str(flow.user.id),
                     event_type="registration_submitted_google", action="{}", created_at=datetime(2026, 12, 2, 18)),
            AuditLog(user_id=government.id, entity_type="registration_account", entity_id=str(government.id),
                     event_type="registration_submitted_conventional", action="{}", created_at=datetime(2026, 12, 3, 18)),
        ])
        db.flush()
        authority_id = db.query(GovernmentAuthority.id).filter_by(user_id=government.id).scalar()
        db.execute(text("UPDATE pharmacies SET created_at = NULL, updated_at = NULL WHERE user_id = :user"), {"user": pharmacist.id})

    path = "/admin/governance/registrations"
    assert flow.client.get(path).status_code == 401
    assert flow.client.get(path, headers=flow.password_headers).status_code == 403

    def listing(**params):
        response = flow.client.get(path, params=params, headers=flow.headers)
        assert response.status_code == 200, response.json()
        return response.json()

    newest = listing(search=shared, size=1)
    assert newest["total"] == 3 and newest["items"][0]["public_id"] == "VR-GOV-REG-DATE"
    oldest = listing(search=shared.upper(), order="oldest", size=1)
    assert oldest["items"][0]["public_id"] == "VR-DOC-REG-DATE"
    second = listing(search=shared, size=1, page=2)["items"][0]
    assert second["phone_status"] == "verified" and second["masked_phone"].endswith("1234")
    assert "9998881234" not in json.dumps(second)
    assert second["method"] == "google"
    assert [row["public_id"] for row in listing(search=shared, start="2026-12-02", end="2026-12-02")["items"]] == ["VR-DOC-REG-DATE"]
    assert listing(search="coastal health", email_status="pending")["total"] == 1
    assert listing(search="VR-GOV-REG-DATE", role="doctor")["total"] == 0
    patient_row, = listing(search="Patient queue fixture", approval="NOT_REQUIRED")["items"]
    assert patient_row["actions"] == {}
    draft, = listing(search=shared, state="DRAFT")["items"]
    draft_path = f"{path}/draft/{draft['id']}?role=lab_tech"
    assert "discard" not in flow.client.get(draft_path, headers=flow.headers).text
    unknown, = listing(search="No dates pharmacy")["items"]
    assert unknown["registered_at"] is None and unknown["submitted_at"] is None
    assert unknown["state"] == "PENDING_PHONE_VERIFICATION" and unknown["actions"] == {}
    detail = flow.client.get(f"{path}/government/{authority_id}", headers=flow.headers).json()
    assert detail["application"]["state"] == "PENDING_EMAIL_VERIFICATION"
    assert detail["application"]["actions"] == {}
    action_path = f"/admin/organizations/government/{authority_id}/action"
    assert flow.client.post(action_path, headers=flow.headers, json={"action": "APPROVE", "reason": "eligibility_verified"}).status_code == 409
    # Even an independently edited profile cannot bypass the account's outstanding verification.
    with flow.sessions.begin() as db:
        db.get(GovernmentAuthority, authority_id).verification_status = "PENDING_ADMIN_APPROVAL"
    assert flow.client.post(action_path, headers=flow.headers, json={"action": "APPROVE", "reason": "eligibility_verified"}).status_code == 409


def test_registration_resend_keeps_policy_result_and_enforces_cooldown(governance, monkeypatch):
    from services import otp_service
    from services.email_service import EmailDelivery

    flow = governance
    called = []
    def send(address, code, role=None):
        called.append((address, role))
        return EmailDelivery("unauthorized_recipient")

    monkeypatch.setattr(otp_service, "send_otp_email", send)
    with flow.sessions.begin() as db:
        db.get(User, flow.user.id).verification_status = "PENDING_EMAIL_VERIFICATION"
        db.get(Doctor, flow.user.id).verification_status = "PENDING_EMAIL_VERIFICATION"
    path = f"/admin/governance/registrations/doctor/{flow.user.id}"
    assert flow.client.post(path + "/resend", headers=flow.password_headers).status_code == 403
    denied = flow.client.post(path + "/resend", headers=flow.headers)
    assert denied.status_code == 403
    limited = flow.client.post(path + "/resend", headers=flow.headers)
    assert limited.status_code == 429 and limited.headers["retry-after"]
    assert called == [(flow.user.email, "doctor")]
    details = flow.client.get(path, headers=flow.headers).json()
    attempt, = details["email_delivery"]
    assert attempt["recipient"] == flow.user.email and attempt["failure_reason"] == "unauthorized_recipient"
    assert attempt["authorization"] == "blocked" and attempt["inbox_receipt"] == "not_recorded"
    assert details["application"]["state"] == "PENDING_EMAIL_VERIFICATION"


def test_branch_registration_keeps_attempts_and_documents_in_scope(governance):
    from datetime import datetime, timedelta
    from models import EmailVerificationToken
    from org_models import BranchDocument

    flow = governance
    now = datetime(2026, 12, 10, 3)
    with flow.sessions.begin() as db:
        owner = User(role="hospital_admin", email="hospital-owner@sample.org", verification_status="APPROVED")
        hospital = Organization(name="Branch registration test hospital", is_active=True, verification_status="APPROVED")
        db.add_all([owner, hospital])
        db.flush()
        first = Branch(name="First branch", organization_id=hospital.id, admin_email="first-branch@sample.org",
                       status="AWAITING_BRANCH_ADMIN_OTP", verification_status="PENDING_EMAIL_VERIFICATION")
        second = Branch(name="Second branch", organization_id=hospital.id, admin_email="second-branch@sample.org",
                        status="AWAITING_BRANCH_ADMIN_OTP", verification_status="PENDING_EMAIL_VERIFICATION")
        db.add_all([first, second, OrganizationMembership(user_id=owner.id, organization_id=hospital.id, role="admin")])
        db.flush()
        for branch in (first, second):
            db.add(EmailVerificationToken(user_id=owner.id, email=branch.admin_email, token=f"secret-placeholder-{branch.id}",
                                          token_type=f"BRANCH_ADMIN_OTP:{branch.id}", created_at=now,
                                          expires_at=now + timedelta(minutes=10), is_used=True))
        private_document = BranchDocument(branch_id=second.id, document_type="BRANCH_REGISTRATION",
                                          file_path="branch-document-v1/fixture.pdf", original_filename="staff-only.pdf",
                                          uploaded_by=owner.id)
        db.add(private_document)
        db.flush()
        first_id, second_document_id = first.id, private_document.id
    detail = flow.client.get(f"/admin/governance/registrations/branch/{first_id}", headers=flow.headers)
    assert detail.status_code == 200
    attempt, = detail.json()["email_delivery"]
    assert attempt["recipient"] == "first-branch@sample.org" and attempt["smtp"] == "not_recorded"
    assert "second-branch@sample.org" not in detail.text and "secret-placeholder" not in detail.text
    swapped = f"/admin/verification-document/registration:branch:evidence_{second_document_id}/{first_id}"
    assert flow.client.get(swapped, headers=flow.headers).status_code == 404


def test_hospital_branch_pharmacy_and_lab_review_decisions(governance):
    from models import LabTechnician
    from pharmacy_models import Pharmacy

    flow = governance
    with flow.sessions() as db:
        lab = db.query(Laboratory).one()
        accounts = [User(role=role, verification_status="PENDING_ADMIN_APPROVAL")
                    for role in ("hospital_admin", "pharmacist", "lab_tech")]
        hospital = Organization(name="Synthetic hospital", verification_status="PENDING_ADMIN_APPROVAL")
        db.add_all([hospital, *accounts])
        db.flush()
        hospital_admin, pharmacist, technician = accounts
        branch = Branch(organization_id=hospital.id, name="Synthetic branch", verification_status="PENDING_ADMIN_APPROVAL",
                        email_verified=True, admin_email="synthetic-branch-admin@example.test")
        pharmacy = Pharmacy(user_id=pharmacist.id, name="Synthetic pharmacy", drug_license_number="TEST-REVIEW-LICENSE",
                            verification_status="PENDING_ADMIN_APPROVAL")
        db.add_all([branch, pharmacy, OrganizationMembership(organization_id=hospital.id, user_id=hospital_admin.id, role="admin"),
                    LabTechnician(user_id=technician.id, laboratory_id=lab.id, full_name="Synthetic technician",
                                  employee_id="TEST-REVIEW", email="review-technician@example.test")])
        db.commit()
    endpoints = {kind: f"/admin/organizations/{kind}/{record.id}/action" for kind, record in
                 (("hospital", hospital), ("branch", branch), ("pharmacy", pharmacy), ("lab", lab))}

    def decide(kind, action, reason):
        return flow.client.post(endpoints[kind], headers=flow.headers, json={"action": action, "reason": reason})

    assert decide("branch", "APPROVE", "eligibility_verified").status_code == 409
    assert decide("hospital", "APPROVE", "eligibility_verified").json()["status"] == "APPROVED"
    assert decide("branch", "APPROVE", "eligibility_verified").json()["status"] == "APPROVED"
    assert decide("pharmacy", "APPROVE", "eligibility_verified").json()["status"] == "APPROVED"
    assert decide("lab", "REJECT", "documents_invalid").json()["status"] == "REJECTED"
    assert decide("lab", "START_REVIEW", "resubmission_received").json()["status"] == "UNDER_REVIEW"
    assert decide("lab", "APPROVE", "eligibility_verified").json()["status"] == "APPROVED"
    with flow.sessions() as db:
        link = db.query(OrganizationMembership).filter_by(branch_id=branch.id).one()
        assert (link.organization_id, db.get(User, link.user_id).role) == (hospital.id, "branch_admin")
        assert db.query(AuditLog).filter_by(event_type="verification_lab_reject").count() == 1


def test_suspension_blocks_existing_tokens_and_keeps_one_admin(governance):
    flow = governance
    path = f"/admin/governance/accounts/user/{flow.user.id}/status"
    suspend = {"action": "SUSPEND", "reason": "account_security"}
    assert flow.client.get("/stakeholder", headers=flow.password_headers).status_code == 200
    assert flow.client.post(path, headers=flow.password_headers, json=suspend).status_code == 403
    assert flow.client.post(path, headers=flow.headers, json={**suspend, "role": "admin"}).status_code == 422
    assert flow.client.post(path, headers=flow.headers, json=suspend).status_code == 200
    assert flow.client.get("/stakeholder", headers=flow.password_headers).status_code == 403
    query = flow.client.get("/admin/governance/accounts?status=suspended", headers=flow.headers).json()
    assert query["items"][0]["id"] == flow.user.id
    assert flow.client.post(path, headers=flow.headers, json={"action": "REACTIVATE", "reason": "issue_resolved"}).status_code == 200
    assert flow.client.get("/stakeholder", headers=flow.password_headers).status_code == 401
    assert flow.client.get("/stakeholder", headers=bearer(flow.user.id, "doctor")).status_code == 200
    secondary = f"/admin/governance/accounts/admin/{flow.secondary.id}/status"
    old_admin_session = bearer(flow.secondary.id, "admin")
    assert flow.client.post(secondary, headers=flow.headers, json=suspend).status_code == 200
    assert flow.client.get("/admin/profile", headers=old_admin_session).status_code == 401
    last = flow.client.post(f"/admin/governance/accounts/admin/{flow.admin.id}/status", headers=flow.headers, json=suspend)
    assert last.status_code == 409 and "at least one" in last.json()["detail"]
    assert flow.client.post(secondary, headers=flow.headers, json={"action": "REACTIVATE", "reason": "issue_resolved"}).status_code == 200
    assert flow.client.get("/admin/profile", headers=old_admin_session).status_code == 401
    assert flow.client.get("/admin/profile", headers=bearer(flow.secondary.id, "admin")).status_code == 200


def test_branch_approval_does_not_reassign_an_existing_account(governance):
    flow = governance
    with flow.sessions() as db:
        hospital = Organization(name="Synthetic hospital", verification_status="APPROVED")
        db.add(hospital)
        db.flush()
        branch = Branch(organization_id=hospital.id, name="Synthetic branch", verification_status="PENDING_ADMIN_APPROVAL",
                        email_verified=True, admin_email=flow.user.email)
        db.add(branch)
        db.commit()
    path = f"/admin/organizations/branch/{branch.id}/action"
    assert flow.client.post(path, headers=flow.headers, json={"action": "APPROVE", "reason": "eligibility_verified"}).status_code == 409
    with flow.sessions() as db:
        assert db.get(User, flow.user.id).role == "doctor"
        assert db.query(OrganizationMembership).count() == 0
        assert db.get(Branch, branch.id).verification_status == "PENDING_ADMIN_APPROVAL"


def test_account_directory_projects_only_valid_branch_affiliations(governance):
    flow = governance
    with flow.sessions() as db:
        first = Organization(name="Synthetic network A")
        second = Organization(name="Synthetic network B")
        db.add_all([first, second])
        db.flush()
        branch = Branch(organization_id=first.id, name="Synthetic branch A")
        db.add(branch)
        db.flush()
        db.add(OrganizationMembership(organization_id=first.id, branch_id=branch.id, user_id=flow.user.id, role="doctor"))
        db.add(OrganizationMembership(organization_id=second.id, branch_id=branch.id, user_id=flow.user.id, role="doctor"))
        db.commit()
    route = "/admin/governance/accounts"
    scoped = flow.client.get(route, params={"organization_id": first.id, "branch_id": branch.id}, headers=flow.headers)
    assert scoped.status_code == 200
    item, = scoped.json()["items"]
    assert [(link["organization_id"], link["branch_id"]) for link in item["affiliations"]] == [(first.id, branch.id)]
    other = flow.client.get(route, params={"organization_id": second.id, "branch_id": branch.id}, headers=flow.headers)
    assert other.json()["items"] == []
    branches = flow.client.get("/admin/governance/verification", params={
        "kind": "branch", "state": "ALL", "organization_id": first.id,
    }, headers=flow.headers)
    assert branches.json()["items"][0]["organization"]["id"] == first.id


def test_audit_and_snapshot_are_safe_projections(governance, monkeypatch, tmp_path):
    flow = governance
    with flow.sessions() as db:
        db.add(AuditLog(event_type="BRANCH_DOCUMENT_UPLOAD", entity_type="branch_document", entity_id="10",
                        action="secret-legacy-data", status="SUCCESS", ip_address="192.0.2.2"))
        db.commit()
    items = flow.client.get("/admin/governance/audit", params={"category": "branch_documents"}, headers=flow.headers)
    assert items.status_code == 200 and items.json()["total"] == 1
    assert items.json()["items"][0]["event_type"] == "BRANCH_DOCUMENT_UPLOAD"
    assert "secret-legacy-data" not in items.text and "192.0.2.2" not in items.text
    report = tmp_path / "report.json"
    report.write_text(json.dumps({
        "measured_at": "2026-11-26T00:00:00Z", "orphan_references": 87,
        "missing_hospital_documents": 6, "invalid_medical_pdf_signatures": 1,
        "other_unresolved_medical_documents": 0, "branch_admin_enum_missing": [],
        "backup": "restore_verified", "unmatched_medical_relationships": {"laboratory_id": 1, "technician_id": 1},
        "migration_footprints": {"2026_11_pharmacy_fulfillment.sql": "present"},
    }), encoding="utf-8")
    monkeypatch.setenv("VRITAN_GOVERNANCE_REPORT_FILE", str(report))
    route = "/admin/governance/integrity"
    assert flow.client.get(route, headers=flow.password_headers).status_code == 403
    evidence = flow.client.get(route, headers=flow.headers).json()
    assert evidence["report"]["orphan_references"] == 87
    assert evidence["report"]["unmatched_medical_relationships"]["technician_id"] == 1
    report.write_text('{"patient_details": "should not be displayed"}', encoding="utf-8")
    assert flow.client.get(route, headers=flow.headers).json()["status"] == "unavailable"


def test_lab_verification_evidence_is_private_and_signature_checked(governance, monkeypatch, tmp_path):
    from services import private_files

    flow = governance
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)
    directory = tmp_path / "verification_documents"
    directory.mkdir()
    proof = directory / "proof.pdf"
    proof.write_bytes(b"%PDF-1.4\nSynthetic proof\n")
    with flow.sessions() as db:
        laboratory = db.query(Laboratory).one()
        laboratory.verification_document_url = "verification_documents/proof.pdf"
        lab_id = laboratory.id
        db.commit()
    route = f"/admin/verification-document/lab/{lab_id}"
    assert flow.client.get(route, headers=flow.password_headers).status_code == 403
    response = flow.client.get(route, headers=flow.headers)
    assert response.content == proof.read_bytes()
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-disposition"].startswith("attachment;")
    proof.write_bytes(b"Not a PDF")
    assert flow.client.get(route, headers=flow.headers).status_code == 415


def test_mariadb_concurrent_suspensions_leave_an_active_admin():
    configured = os.getenv("VRITAN_ISOLATED_GOVERNANCE_URL")
    if not configured:
        pytest.skip("Requires an empty isolated MariaDB governance fixture")
    url = make_url(configured)
    assert url.drivername == "mysql+pymysql" and url.host == "127.0.0.1" and url.port >= 20000
    assert url.database.startswith("vritan_governance_test_")
    database = Path(os.environ["VRITAN_ISOLATED_GOVERNANCE_DATADIR"]).resolve()
    assert database.parent.name.startswith("vritan-governance-")
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.connect() as conn:
            actual, port, path = conn.execute(text("SELECT DATABASE(), @@port, @@datadir")).one()
            assert (actual, port, Path(path).resolve()) == (url.database, url.port, database)
            assert not inspect(conn).get_table_names()
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        app = FastAPI(dependencies=[Depends(enforce_governance_access)])
        app.include_router(admin.router)

        def db():
            with sessions() as session:
                yield session

        app.dependency_overrides[get_db] = db
        with sessions() as session:
            a = Admin(email="a@example.test", password=hash_password("synthetic-admin-passphrase-a"))
            b = Admin(email="b@example.test", password=hash_password("synthetic-admin-passphrase-b"))
            session.add_all([a, b])
            session.commit()
            admin_a, admin_b = a.id, b.id
        gate = Barrier(2, timeout=10)

        def suspend(actor, target):
            with TestClient(app) as client:
                gate.wait()
                return client.post(f"/admin/governance/accounts/admin/{target}/status", headers=bearer(actor, "admin"),
                                   json={"action": "SUSPEND", "reason": "account_security"}).status_code

        with ThreadPoolExecutor(2) as workers:
            calls = [workers.submit(suspend, actor, target) for actor, target in ((admin_a, admin_b), (admin_b, admin_a))]
            outcomes = [call.result(timeout=30) for call in calls]
        assert outcomes.count(200) == 1 and any(code in (401, 403) for code in outcomes)
        with sessions() as session:
            assert session.query(Admin).filter(Admin.is_active.is_(True)).count() == 1
            assert session.query(AuditLog).filter_by(event_type="governance_account_suspended").count() == 1
    finally:
        engine.dispose()


def test_email_policy_endpoints_return_domain_statuses_quotas_and_validation(governance, monkeypatch):
    flow = governance
    monkeypatch.setenv("VRITAN_FULL_STAGING", "1")
    monkeypatch.delenv("EMAIL_POLICY_MODE", raising=False)
    monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "fixture-passphrase")
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")

    # Requires step-up governance privileges
    assert flow.client.post("/admin/governance/email-policy/validate", headers=flow.password_headers,
                            json={"email": "applicant@clinic-domain.org"}).status_code == 403

    res = flow.client.post("/admin/governance/email-policy/domains", headers=flow.headers,
                           json={"domain": "clinic-domain.org"})
    assert res.status_code == 200, res.json()
    body = res.json()
    assert body["policy"]["mode"] == "strict"
    assert body["domains"] == ["clinic-domain.org"]
    assert body["domain_statuses"] == [{
        "domain": "clinic-domain.org",
        "active": False,
        "status_reason": "Inactive while Individual allowlist (strict) mode is active.",
    }]
    assert body["quota"]["daily_limit"] == body["policy"]["daily_limit"]
    assert body["quota"]["daily_used"] == 0

    validated_strict = flow.client.post("/admin/governance/email-policy/validate", headers=flow.headers,
                                        json={"email": "applicant@clinic-domain.org"})
    assert validated_strict.status_code == 200
    assert validated_strict.json()["domain_authorized"] is True
    assert validated_strict.json()["domain_active"] is False
    assert validated_strict.json()["authorized_for_otp"] is False

    switched = flow.client.put("/admin/governance/email-policy", headers=flow.headers,
                               json={"mode": "domains", "daily_limit": 15, "pilot_hours": None})
    assert switched.status_code == 200
    assert switched.json()["policy"]["mode"] == "domains"
    assert switched.json()["domain_statuses"][0]["active"] is True
    assert switched.json()["quota"]["daily_limit"] == 15

    validated_domains = flow.client.post("/admin/governance/email-policy/validate", headers=flow.headers,
                                         json={"email": "applicant@clinic-domain.org"})
    assert validated_domains.status_code == 200
    assert validated_domains.json()["authorized_for_otp"] is True
    assert validated_domains.json()["can_deliver_otp"] is True

    added = flow.client.post("/admin/governance/staging/allowed-recipients", headers=flow.headers,
                             json={"email": "person@gmail.com", "label": "Staff"})
    assert added.status_code == 200
    assert added.json()["recipients"][0]["quota"] == {"used": 0, "limit": 6, "remaining": 6}
