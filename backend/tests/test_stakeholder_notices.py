from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database import Base
from identity_models import Identity, IdentityRole
from models import Doctor, GovernmentAuthority, User
from notification_models import Notification, StakeholderMailAttempt, StakeholderNotice
from services import email_service, stakeholder_notices as notices
from services.notice_templates import COPY, ROLES, render_notice


@pytest.fixture
def outbox(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'notice.db').as_posix()}")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("FRONTEND_URL", "https://vritan.sample.org")
    monkeypatch.setenv("VRITAN_SUPPORT_EMAIL", "support@sample.org")
    monkeypatch.setenv("APP_ENV", "test")
    factory = sessionmaker(engine)
    now = datetime(2026, 12, 10, 6, 4)
    monkeypatch.setattr(notices, "utc_now", lambda: now)
    with factory.begin() as db:
        identity = Identity()
        doctor = User(role="doctor", email="notice-recipient@sample.org")
        officer = User(role="government_authority", email="notice-recipient@sample.org")
        db.add_all([identity, doctor, officer])
        db.flush()
        db.add_all([
            Doctor(user_id=doctor.id, vritan_id="VR-DOC-NOTICE", full_name="A & B"),
            GovernmentAuthority(user_id=officer.id, official_email=officer.email, vritan_id="VR-GOV-NOTICE",
                                agency_name="Sample department", authorized_officer_name="Government officer",
                                designation="Officer"),
            IdentityRole(user_id=doctor.id, identity_id=identity.id, role=doctor.role),
            IdentityRole(user_id=officer.id, identity_id=identity.id, role=officer.role),
        ])
        ids = doctor.id, officer.id, identity.id
    yield factory, now, *ids
    engine.dispose()


@pytest.mark.parametrize("role", tuple(ROLES))
@pytest.mark.parametrize("event", tuple(COPY))
def test_both_email_templates_for_all_roles(outbox, role, event):
    _, now, *_ = outbox
    item = SimpleNamespace(id=1, event=event, stakeholder_role=role, applicant_name='A <B> & "Co"',
                           public_id="VR-REF", application_id=1, decision_at=now, reason_code="internal note",
                           is_test=False)
    result = render_notice(item)
    for version in (result["html"], result["plain_text"]):
        assert ROLES[role] in version and "VR-REF" in version and "11:34 AM IST" in version
        assert "https://vritan.sample.org/" in version and "support@sample.org" in version
        assert "internal note" not in version and "localhost" not in version
    assert "<B>" not in result["html"] and "<B>" in result["plain_text"]
    assert 'https://vritan.sample.org/logo.png' in result["html"]


def test_commit_scope_deduplication_and_account_resolution(outbox, monkeypatch):
    factory, _, doctor_id, officer_id, identity_id = outbox
    calls = []

    def sender(address, subject, html, **options):
        with factory() as db:
            assert db.scalar(select(StakeholderNotice).where(StakeholderNotice.event == "approved")) is not None
        calls.append((address, subject, html, options))
        return email_service.EmailDelivery()

    monkeypatch.setattr(email_service, "_send_email", sender)
    with factory.begin() as db:
        user = db.get(User, doctor_id)
        item = notices.enqueue_for_user(db, user, "approved", audit_id=40)
        assert item.id == notices.enqueue_for_user(db, user, "approved", audit_id=40).id
        notice_id = item.id
        notices.enqueue_for_user(db, db.get(User, officer_id), "resubmission_received", audit_id=41)
        assert calls == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: notices.dispatch_notice(notice_id, factory), range(2)))
    assert len(calls) == 1 and calls[0][3]["plain_text"]
    with factory() as db:
        data = notices.account_notices(db, identity_id)
        assert {(item["role"], item["public_id"]) for item in data} == {
            ("doctor", "VR-DOC-NOTICE"), ("government_authority", "VR-GOV-NOTICE"),
        }
        assert db.query(Notification).count() == 2
        assert db.query(StakeholderMailAttempt).count() == 1
        assert db.get(StakeholderNotice, notice_id).email_status == "accepted"
    with pytest.raises(RuntimeError):
        with factory.begin() as db:
            notices.enqueue_for_user(db, db.get(User, doctor_id), "rejected", audit_id=42)
            raise RuntimeError("decision rollback")
    with factory() as db:
        assert db.query(StakeholderNotice).filter_by(event="rejected").count() == 0
        assert db.query(Notification).count() == 2


@pytest.mark.parametrize(("code", "retryable", "state", "policy"), [
    ("unauthorized_recipient", False, "blocked", "blocked"),
    ("authentication_failed", False, "failed", "authorized"),
    ("provider_rejection", False, "failed", "authorized"),
    ("provider_rejection", True, "queued", "authorized"),
    ("smtp_outcome_unknown", False, "unknown", "unknown"),
    ("email_budget_exhausted", False, "queued", "authorized"),
    ("captured", False, "captured", "authorized"),
])
def test_attempt_outcomes_and_resend_policy(outbox, monkeypatch, code, retryable, state, policy):
    factory, now, doctor_id, *_ = outbox
    with factory.begin() as db:
        notice_id = notices.enqueue_for_user(db, db.get(User, doctor_id), "rejected", audit_id=1).id
    retry_after = 1000 if code == "email_budget_exhausted" else None
    monkeypatch.setattr(email_service, "_send_email", lambda *args, **kwargs: email_service.EmailDelivery(code, retry_after, retryable))
    notices.dispatch_notice(notice_id, factory)
    with factory.begin() as db:
        item = db.get(StakeholderNotice, notice_id)
        attempt = db.query(StakeholderMailAttempt).one()
        assert (item.email_status, attempt.recipient_policy, attempt.inbox_confirmed_at) == (state, policy, None)
        if state == "queued":
            assert item.next_attempt_at >= now + timedelta(seconds=retry_after or 60)
        else:
            assert item.next_attempt_at is None
        if state == "unknown":
            with pytest.raises(HTTPException) as caught:
                notices.queue_resend(db, item)
            assert caught.value.status_code == 409


def test_retry_limit_manual_cooldown_and_lease_expiry(outbox, monkeypatch):
    factory, now, doctor_id, *_ = outbox
    with factory.begin() as db:
        notice_id = notices.enqueue_for_user(db, db.get(User, doctor_id), "approved", audit_id=2).id
    monkeypatch.setattr(email_service, "_send_email", lambda *a, **k: email_service.EmailDelivery("network_failure", retryable=True))
    for step in (0, 60, 180):
        monkeypatch.setattr(notices, "utc_now", lambda: now + timedelta(seconds=step))
        notices.process_due(factory)
    with factory.begin() as db:
        item = db.get(StakeholderNotice, notice_id)
        assert item.email_status == "failed" and item.attempt_count == 3
        with pytest.raises(HTTPException) as caught:
            notices.queue_resend(db, item)
        assert caught.value.status_code == 429
    monkeypatch.setattr(notices, "utc_now", lambda: now + timedelta(minutes=8))
    with factory.begin() as db:
        notices.queue_resend(db, db.get(StakeholderNotice, notice_id))
    assert notices._claim(factory, notice_id) == 4
    monkeypatch.setattr(notices, "utc_now", lambda: now + timedelta(minutes=12))
    notices.process_due(factory)
    with factory() as db:
        item = db.get(StakeholderNotice, notice_id)
        assert item.email_status == "unknown"
        assert db.query(StakeholderMailAttempt).filter_by(number=4).one().failure_reason == "worker_lease_expired"


def test_all_stakeholder_events_patient_isolation_and_smtp_failure_preserves_decision(outbox, monkeypatch):
    from fastapi.testclient import TestClient
    import main as app_main
    from database import get_db
    from models import Admin, Laboratory, LabTechnician, Patient, User
    from org_models import Branch, Organization, OrganizationMembership
    from pharmacy_models import Pharmacy
    from security import create_access_token, hash_password

    factory, now, doctor_id, officer_id, identity_id = outbox
    with factory.begin() as db:
        admin = Admin(email="notice-admin@sample.org", password=hash_password("NoticeAdminPass!2026"), is_active=True)
        org = Organization(name="Notice Care Hospital", registration_number="REG-NOTICE-1", country="India",
                           state="TS", district="Hyd", city="Hyd", pincode="500001", address="Road 1",
                           email="hosp-notice@sample.org", official_email="hosp-notice@sample.org",
                           representative_name="Hospital Rep", verification_status="PENDING_ADMIN_APPROVAL")
        hosp_user = User(role="hospital_admin", email="hosp-notice@sample.org", verification_status="PENDING_ADMIN_APPROVAL")
        branch = Branch(name="North Wing", organization_id=1, admin_email="branch-notice@sample.org",
                        admin_name="Branch Admin", admin_mobile="9876543210", email_verified=True,
                        verification_status="PENDING_ADMIN_APPROVAL", status="PENDING_VERIFICATION")
        phar_user = User(role="pharmacist", email="phar-notice@sample.org", verification_status="PENDING_ADMIN_APPROVAL")
        lab_user = User(role="lab_tech", email="lab-notice@sample.org", verification_status="PENDING_ADMIN_APPROVAL")
        lab = Laboratory(name="Notice Lab", license_number="LAB-NOTICE-1", verification_status="PENDING_ADMIN_APPROVAL")
        patient_user = User(role="patient", phone_number="+919999900011", verification_status="APPROVED")
        db.add_all([admin, org, hosp_user, phar_user, lab_user, lab, patient_user])
        db.flush()
        branch.organization_id = org.id
        db.add(branch)
        db.add(OrganizationMembership(user_id=hosp_user.id, organization_id=org.id, role="admin", status="ACTIVE"))
        phar = Pharmacy(user_id=phar_user.id, name="Notice Pharmacy", official_email="phar-notice@sample.org",
                        drug_license_number="DL-NOTICE-1", owner_name="Pharmacist Owner",
                        verification_status="PENDING_ADMIN_APPROVAL")
        db.add(phar)
        db.add(LabTechnician(user_id=lab_user.id, laboratory_id=lab.id, full_name="Lab Rep",
                             employee_id="EMP-NOTICE-1", email="lab-notice@sample.org", phone="9876543211"))
        db.add(Patient(user_id=patient_user.id, full_name="Patient Notice", patient_uid="VR-PAT-NOTICE", is_primary=True))
        db.get(User, doctor_id).verification_status = "PENDING_ADMIN_APPROVAL"
        db.get(Doctor, doctor_id).verification_status = "PENDING_ADMIN_APPROVAL"
        db.get(User, officer_id).verification_status = "PENDING_ADMIN_APPROVAL"
        gov = db.scalar(select(GovernmentAuthority).where(GovernmentAuthority.user_id == officer_id))
        gov.verification_status = "PENDING_ADMIN_APPROVAL"
        gov.gov_employee_id = "SYN-NOTICE-OFFICER"
        gov.gov_id_card_url = "/uploads/verification_documents/synthetic-notice-id.pdf"
        gov.gov_authorization_letter_url = "/uploads/verification_documents/synthetic-notice-authorization.pdf"
        admin_token = create_access_token(user_id=admin.id, role="admin", email=admin.email, mobile=None, is_verified=True)
        hosp_token = create_access_token(user_id=hosp_user.id, role="hospital_admin", email=hosp_user.email,
                                         mobile=None, organization_id=org.id, is_verified=True)
        ids = {
            "admin_id": admin.id, "org_id": org.id, "phar_id": phar.id, "lab_id": lab.id,
            "gov_id": gov.id, "patient_user_id": patient_user.id,
        }
        db.flush()
        ids["branch_id"] = branch.id

    def override_db():
        with factory() as db:
            yield db

    app_main.app.dependency_overrides[get_db] = override_db
    # Force SMTP failure so we verify decision commits are never rolled back on mail failure.
    monkeypatch.setattr(email_service, "_send_email",
                        lambda *a, **k: email_service.EmailDelivery("provider_rejection", retryable=False))
    headers = {"Authorization": f"Bearer {admin_token}"}
    try:
        with TestClient(app_main.app) as client:
            # 1) Doctor: start_review -> reject -> request_resubmission -> approve -> suspend -> reinstate -> revoke
            for body, expected_status in [
                ({"action": "START_REVIEW", "reason": "application_received"}, "UNDER_REVIEW"),
                ({"action": "REJECT", "reason": "documents_invalid"}, "REJECTED"),
                ({"action": "REQUEST_RESUBMISSION", "reason": "documents_need_correction"}, "RESUBMISSION_REQUIRED"),
            ]:
                resp = client.post(f"/admin/organizations/doctor/{doctor_id}/action", headers=headers, json=body)
                assert resp.status_code == 200 and resp.json()["status"] == expected_status
                assert resp.json()["email_sent"] is False

            with factory.begin() as db:
                doc = db.get(Doctor, doctor_id)
                doc.verification_status = "PENDING_ADMIN_APPROVAL"
                db.get(User, doctor_id).verification_status = "PENDING_ADMIN_APPROVAL"

            for body, expected_status in [
                ({"action": "APPROVE", "reason": "eligibility_verified"}, "APPROVED"),
                ({"action": "SUSPEND", "reason": "account_security"}, "SUSPENDED"),
                ({"action": "REACTIVATE", "reason": "issue_resolved"}, "APPROVED"),
                ({"action": "REVOKE", "reason": "eligibility_lost"}, "REVOKED"),
            ]:
                resp = client.post(f"/admin/organizations/doctor/{doctor_id}/action", headers=headers, json=body)
                assert resp.status_code == 200 and resp.json()["status"] == expected_status

            doc_notices = client.get(f"/admin/governance/registrations/doctor/{doctor_id}/notices", headers=headers).json()["notices"]
            assert [n["event"] for n in doc_notices][:4] == ["revoked", "reinstated", "suspended", "approved"]
            assert all(n["email_status"] == "failed" and n["attempts"][0]["failure_reason"] == "provider_rejection" for n in doc_notices)

            # 2) Hospital, Pharmacy, Lab, Government approval + Branch resubmission workflow
            for kind, tid in [("hospital", ids["org_id"]), ("pharmacy", ids["phar_id"]),
                              ("lab", ids["lab_id"]), ("government", ids["gov_id"])]:
                r = client.post(f"/admin/organizations/{kind}/{tid}/action", headers=headers,
                                json={"action": "APPROVE", "reason": "eligibility_verified"})
                assert r.status_code == 200 and r.json()["status"] == "APPROVED"

            r_req = client.post(f"/admin/organizations/branch/{ids['branch_id']}/action", headers=headers,
                                json={"action": "REQUEST_RESUBMISSION", "reason": "authorization_letter_required"})
            assert r_req.status_code == 200 and r_req.json()["status"] == "RESUBMISSION_REQUIRED"
            r_resub = client.post(f"/api/v1/organizations/{ids['org_id']}/branches/{ids['branch_id']}/resubmit",
                                  headers={"Authorization": f"Bearer {hosp_token}"})
            assert r_resub.status_code == 200 and r_resub.json()["data"]["verification_status"] == "PENDING_ADMIN_APPROVAL"
            notices.process_due(factory)
            branch_notices = client.get(f"/admin/governance/registrations/branch/{ids['branch_id']}/notices", headers=headers).json()["notices"]
            assert {n["event"] for n in branch_notices} >= {"resubmission_requested", "resubmission_received"}

            # 3) Patient account suspension creates in-app Notification cleanly without external email when unlinked
            pat_susp = client.post(f"/admin/governance/accounts/user/{ids['patient_user_id']}/status", headers=headers,
                                   json={"action": "SUSPEND", "reason": "account_security"})
            assert pat_susp.status_code == 200
            with factory() as db:
                pat_notice = db.scalar(select(StakeholderNotice).where(StakeholderNotice.user_id == ids["patient_user_id"]))
                assert pat_notice is not None and pat_notice.email_status == "no_recipient"
                assert db.query(Notification).filter_by(user_id=ids["patient_user_id"], recipient_role="patient").count() == 1
    finally:
        app_main.app.dependency_overrides.pop(get_db, None)
