from datetime import timedelta
import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from main import app
from models import Admin, Doctor, EmailVerificationToken, GovernmentAuthority, Laboratory, LabTechnician, User
from org_models import Branch, HospitalVerificationHistory, Organization, OrganizationMembership
from pharmacy_models import Pharmacy
from security import create_access_token, hash_password
from services import otp_service
from services.identity import utc_now

PASSWORD = "AuditSecurePassword123!"
PDF_FILE = ("license.pdf", b"%PDF-1.4\nAudit PDF\n%%EOF\n", "application/pdf")
PNG_FILE = (
    "identity.png",
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82",
    "image/png",
)


@pytest.fixture
def audit_env(monkeypatch, tmp_path):
    from routers.auth import clear_application_status_rate_limits
    clear_application_status_rate_limits()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)

    def override_db():
        with Session(engine, autoflush=False) as db:
            yield db

    sent_codes: dict[str, list[str]] = {}

    def capture_otp(email: str, code: str, **_kwargs):
        sent_codes.setdefault(email, []).append(code)
        return True

    monkeypatch.setattr(otp_service, "send_otp_email", capture_otp)
    from services import email_service, private_files
    monkeypatch.setattr(email_service, "_send_email", lambda *args, **kwargs: True)
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)

    app.dependency_overrides[get_db] = override_db
    try:
        with Session(engine) as db:
            admin = Admin(email="audit.superadmin@example.test", password=hash_password(PASSWORD), is_active=True)
            db.add(admin)
            db.commit()
        with TestClient(app, client=("127.0.0.1", 39001)) as client:
            yield client, engine, sent_codes
    finally:
        clear_application_status_rate_limits()
        app.dependency_overrides.clear()
        engine.dispose()


def _admin_headers(client: TestClient) -> dict[str, str]:
    resp = client.post("/admin/login", json={"identifier": "audit.superadmin@example.test", "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_otp_expiration_cooldown_attempt_limit_and_replay(audit_env):
    client, engine, sent_codes = audit_env
    email = "gov.otp.audit@example.test"

    reg = client.post("/register-gov-authority", json={
        "agency_name": "Audit Health Directorate",
        "jurisdiction_level": "State",
        "jurisdiction_region": "Karnataka",
        "state": "Karnataka",
        "official_email": email,
        "authorized_officer_name": "Audit Officer",
        "designation": "Director",
        "gov_employee_id": "GOV-AUD-001",
        "password": PASSWORD,
    })
    assert reg.status_code == 200, reg.text
    first_code = sent_codes[email][-1]

    # 1. Resend cooldown (< 60s) must return 429 with Retry-After
    cooldown = client.post("/resend-email-otp", json={"email": email, "role": "government_authority"})
    assert cooldown.status_code == 429
    assert int(cooldown.headers.get("Retry-After", "0")) > 0

    # 2. Incorrect OTP rejection up to attempt limit (5 attempts locks the token)
    for attempt in range(5):
        bad = client.post("/verify-email-otp", json={
            "email": email,
            "otp": "000000" if first_code != "000000" else "999999",
            "role": "government_authority",
        })
        assert bad.status_code == 400

    # Even the real first_code must fail now because attempt limit invalidated the token
    locked = client.post("/verify-email-otp", json={
        "email": email,
        "otp": first_code,
        "role": "government_authority",
    })
    assert locked.status_code == 400

    # 3. Backdate previous token so resend succeeds, verify new OTP invalidates old & expires cleanly
    with Session(engine) as db:
        tokens = db.query(EmailVerificationToken).filter_by(email=email).all()
        for t in tokens:
            t.created_at = utc_now() - timedelta(minutes=2)
        db.commit()

    resend = client.post("/resend-email-otp", json={"email": email, "role": "government_authority"})
    assert resend.status_code == 200, resend.text
    second_code = sent_codes[email][-1]

    # Expire the newly issued OTP and verify rejection
    with Session(engine) as db:
        latest = db.query(EmailVerificationToken).filter_by(email=email, is_used=False).order_by(
            EmailVerificationToken.id.desc()
        ).first()
        assert latest is not None
        latest.expires_at = utc_now() - timedelta(seconds=5)
        db.commit()

    expired = client.post("/verify-email-otp", json={
        "email": email,
        "otp": second_code,
        "role": "government_authority",
    })
    assert expired.status_code == 400
    assert "expired" in expired.json()["detail"].lower()

    # Re-issue a fresh OTP, verify success, and verify replay is rejected
    with Session(engine) as db:
        for t in db.query(EmailVerificationToken).filter_by(email=email).all():
            t.created_at = utc_now() - timedelta(minutes=5)
        db.commit()
    resend2 = client.post("/resend-email-otp", json={"email": email, "role": "government_authority"})
    assert resend2.status_code == 200
    third_code = sent_codes[email][-1]

    verified = client.post("/verify-email-otp", json={
        "email": email,
        "otp": third_code,
        "role": "government_authority",
    })
    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "PENDING_ADMIN_APPROVAL"

    # Replay must be rejected
    replay = client.post("/verify-email-otp", json={
        "email": email,
        "otp": third_code,
        "role": "government_authority",
    })
    assert replay.status_code == 400


def test_application_status_prevents_enumeration_and_requires_proof(audit_env):
    client, engine, sent_codes = audit_env
    from routers.auth import clear_application_status_rate_limits
    import json

    reg_email = "hosp.audit@example.test"
    payload = {
        "name": "Audit Privacy Hospital",
        "legal_name": "Audit Privacy Healthcare Ltd",
        "organization_type": "HOSPITAL",
        "registration_number": "REG-AUD-2026-01",
        "country": "India",
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "city": "Bengaluru",
        "pincode": "560001",
        "address": "100 Audit Way",
        "admin_name": "Hospital Rep",
        "admin_designation": "Director",
        "admin_email": reg_email,
        "admin_phone": "9876543210",
        "password": PASSWORD,
    }
    resp = client.post("/register-hospital", data={"payload": json.dumps(payload)}, files={
        "reg_cert": PDF_FILE,
        "hospital_license": PDF_FILE,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    app_id = body["application_id"]
    org_id = body["organization_id"]

    # Must generate opaque non-sequential application_id (not VR-APP-YYYY-NNNNNN)
    assert re.fullmatch(r"VR-APP-[A-F0-9]{12}", app_id), app_id

    # Add internal admin notes in history to verify raw admin_notes are never leaked publicly
    with Session(engine) as db:
        db.add(HospitalVerificationHistory(
            organization_id=org_id,
            from_status="PENDING_EMAIL_VERIFICATION",
            to_status="PENDING_ADMIN_APPROVAL",
            admin_notes="INTERNAL_SENSITIVE_REVIEW_NOTE",
        ))
        db.commit()

    # 1. Predictable legacy ID without proof must return uniform 404 (no enumeration)
    legacy_id = f"VR-APP-2026-{org_id:06d}"
    missing_legacy = "VR-APP-2026-999999"
    r_leg_unauth = client.get(f"/application-status?app_id={legacy_id}")
    r_leg_missing = client.get(f"/application-status?app_id={missing_legacy}")
    assert r_leg_unauth.status_code == 404
    assert r_leg_missing.status_code == 404
    assert r_leg_unauth.json()["detail"] == r_leg_missing.json()["detail"]

    # 2. Opaque ID without ownership proof exposes ONLY minimal non-identifying fields
    r_pub = client.get(f"/application-status?app_id={app_id}")
    assert r_pub.status_code == 200, r_pub.text
    pub_json = r_pub.json()
    assert pub_json["proof_required"] is True
    assert pub_json["otp_required"] is True
    assert pub_json["status_code"] == "PENDING_EMAIL_VERIFICATION"
    assert "organization_name" not in pub_json
    assert "organization_type" not in pub_json
    assert "vritan_id" not in pub_json
    assert "submitted_at" not in pub_json
    assert "timeline" not in pub_json

    # 3. Matching registered email ALONE must NEVER disclose sensitive details (403 on both GET and POST)
    r_email_only = client.post("/application-status", json={"app_id": app_id, "email": reg_email})
    assert r_email_only.status_code == 403
    r_legacy_email_only = client.post("/application-status", json={"app_id": legacy_id, "email": reg_email})
    assert r_legacy_email_only.status_code == 403
    r_get_email_only = client.get(f"/application-status?app_id={app_id}&email={reg_email}")
    assert r_get_email_only.status_code == 403

    # 4. Wrong email on /request-otp sends zero emails & returns uniform 200; cooldown enforces 429 identically
    pre_count = len(sent_codes.get(reg_email, []))
    r_req_wrong = client.post("/application-status/request-otp", json={"app_id": app_id, "email": "wrong@example.test"})
    assert r_req_wrong.status_code == 200
    assert r_req_wrong.json()["otp_sent"] is True
    assert "wrong@example.test" not in sent_codes
    assert len(sent_codes.get(reg_email, [])) == pre_count
    # Second rapid request for same app_id triggers 429 Retry-After even on wrong email (zero oracle)
    r_req_cooldown = client.post("/application-status/request-otp", json={"app_id": app_id, "email": "wrong@example.test"})
    assert r_req_cooldown.status_code == 429
    assert int(r_req_cooldown.headers.get("Retry-After", "0")) > 0

    clear_application_status_rate_limits()

    # 5. Request status OTP for real email -> must not invalidate registration OTP; verify wrong email+OTP returns uniform 401
    r_req_ok = client.post("/application-status/request-otp", json={"app_id": app_id, "email": reg_email})
    assert r_req_ok.status_code == 200
    assert r_req_ok.json() == r_req_wrong.json()
    first_status_otp = sent_codes[reg_email][-1]

    r_wrong_email_otp = client.post("/application-status", json={"app_id": app_id, "email": "wrong@example.test", "otp": first_status_otp})
    assert r_wrong_email_otp.status_code == 401

    # 5 wrong OTP attempts lock the active APP_STATUS token -> even correct OTP fails afterward (with uniform 401)
    bad_guess = "000000" if first_status_otp != "000000" else "999999"
    for _ in range(5):
        r_bad_otp = client.post("/application-status", json={"app_id": app_id, "email": reg_email, "otp": bad_guess})
        assert r_bad_otp.status_code == 401
        assert r_bad_otp.json()["detail"] == r_wrong_email_otp.json()["detail"]

    r_locked_otp = client.post("/application-status", json={"app_id": app_id, "email": reg_email, "otp": first_status_otp})
    assert r_locked_otp.status_code == 401

    # 6. Expired OTP rejected (uniform 401)
    clear_application_status_rate_limits()
    with Session(engine) as db:
        for t in db.query(EmailVerificationToken).filter_by(email=reg_email, token_type=f"APP_STATUS:{org_id}").all():
            t.created_at = utc_now() - timedelta(minutes=2)
        db.commit()

    r_req_exp = client.post("/application-status/request-otp", json={"app_id": app_id, "email": reg_email})
    assert r_req_exp.status_code == 200
    expired_code = sent_codes[reg_email][-1]

    with Session(engine) as db:
        latest = db.query(EmailVerificationToken).filter_by(
            email=reg_email, token_type=f"APP_STATUS:{org_id}", is_used=False
        ).order_by(EmailVerificationToken.id.desc()).first()
        assert latest is not None
        latest.expires_at = utc_now() - timedelta(seconds=5)
        db.commit()

    r_exp = client.post("/application-status", json={"app_id": app_id, "email": reg_email, "otp": expired_code})
    assert r_exp.status_code == 401

    # 7. Valid OTP unlocks full details on opaque ID (without raw admin_notes), then replay fails (401)
    clear_application_status_rate_limits()
    with Session(engine) as db:
        for t in db.query(EmailVerificationToken).filter_by(email=reg_email, token_type=f"APP_STATUS:{org_id}").all():
            t.created_at = utc_now() - timedelta(minutes=5)
        db.commit()

    r_req_fresh = client.post("/application-status/request-otp", json={"app_id": app_id, "email": reg_email})
    assert r_req_fresh.status_code == 200
    valid_otp = sent_codes[reg_email][-1]

    r_owned = client.post("/application-status", json={"app_id": app_id, "email": reg_email, "otp": valid_otp})
    assert r_owned.status_code == 200, r_owned.text
    owned_json = r_owned.json()
    assert owned_json["proof_required"] is False
    assert owned_json["proof_method"] == "email_otp"
    assert owned_json["organization_name"] == "Audit Privacy Hospital"
    assert owned_json["vritan_id"] is None
    assert "INTERNAL_SENSITIVE_REVIEW_NOTE" not in str(owned_json)

    # Replay must be rejected
    r_replay = client.post("/application-status", json={"app_id": app_id, "email": reg_email, "otp": valid_otp})
    assert r_replay.status_code == 401

    # 8. Existing applicant with legacy ID (VR-APP-YYYY-NNNNNN) can still retrieve status AFTER proving OTP ownership
    clear_application_status_rate_limits()
    with Session(engine) as db:
        for t in db.query(EmailVerificationToken).filter_by(email=reg_email, token_type=f"APP_STATUS:{org_id}").all():
            t.created_at = utc_now() - timedelta(minutes=10)
        db.commit()

    r_leg_req = client.post("/application-status/request-otp", json={"app_id": legacy_id, "email": reg_email})
    assert r_leg_req.status_code == 200
    legacy_otp = sent_codes[reg_email][-1]
    r_leg_owned = client.post("/application-status", json={"app_id": legacy_id, "email": reg_email, "otp": legacy_otp})
    assert r_leg_owned.status_code == 200, r_leg_owned.text
    assert r_leg_owned.json()["proof_required"] is False
    assert r_leg_owned.json()["proof_method"] == "email_otp"
    assert r_leg_owned.json()["organization_name"] == "Audit Privacy Hospital"

    # 9. Verification-attempt brute-force rate limiting triggers 429 Retry-After after 10 failures
    clear_application_status_rate_limits()
    for i in range(10):
        r_fail = client.post("/application-status", json={"app_id": legacy_id, "email": reg_email, "otp": f"1234{i % 10}9"})
        assert r_fail.status_code == 401
    r_rate_limited = client.post("/application-status", json={"app_id": legacy_id, "email": reg_email, "otp": "123456"})
    assert r_rate_limited.status_code == 429
    assert int(r_rate_limited.headers.get("Retry-After", "0")) > 0

    # 10. /validate/email must not disclose existing organization name
    val_email = client.get(f"/validate/email?email={reg_email}")
    assert val_email.status_code == 200
    assert val_email.json()["available"] is False
    assert "Audit Privacy Hospital" not in val_email.json()["message"]


def test_application_status_session_ownership_and_unauthorized_users(audit_env):
    client, engine, sent_codes = audit_env
    import json

    # Register Hospital A, Hospital B, and an unrelated Doctor
    hosp_a_res = client.post("/register-hospital", data={"payload": json.dumps({
        "name": "Session Owner Hospital",
        "legal_name": "Session Owner Hospital Pvt Ltd",
        "registration_number": "REG-SESS-A",
        "country": "India",
        "state": "Karnataka",
        "district": "Bengaluru",
        "city": "Bengaluru",
        "pincode": "560001",
        "address": "1 Owner St",
        "admin_name": "Owner Admin",
        "admin_designation": "Director",
        "admin_email": "owner.hosp@example.test",
        "admin_phone": "9876500001",
        "password": PASSWORD,
    })}, files={"reg_cert": PDF_FILE, "hospital_license": PDF_FILE})
    assert hosp_a_res.status_code == 200, hosp_a_res.text
    org_a_id = hosp_a_res.json()["organization_id"]
    app_a_id = hosp_a_res.json()["application_id"]
    legacy_a_id = f"VR-APP-2026-{org_a_id:06d}"

    hosp_b_res = client.post("/register-hospital", data={"payload": json.dumps({
        "name": "Other Hospital",
        "legal_name": "Other Hospital Pvt Ltd",
        "registration_number": "REG-SESS-B",
        "country": "India",
        "state": "Karnataka",
        "district": "Bengaluru",
        "city": "Bengaluru",
        "pincode": "560002",
        "address": "2 Other St",
        "admin_name": "Other Admin",
        "admin_designation": "Director",
        "admin_email": "other.hosp@example.test",
        "admin_phone": "9876500002",
        "password": PASSWORD,
    })}, files={"reg_cert": PDF_FILE, "hospital_license": PDF_FILE})
    assert hosp_b_res.status_code == 200, hosp_b_res.text
    org_b_id = hosp_b_res.json()["organization_id"]

    # Verify email OTP for Hospital A so its unified account & approved admin login can be tested
    assert client.post("/verify-email-otp", json={
        "email": "owner.hosp@example.test",
        "otp": sent_codes["owner.hosp@example.test"][-1],
        "role": "hospital_admin",
    }).status_code == 200

    # Approve both hospitals via Super Admin so JWT logins can also be exercised
    admin_hdrs = _admin_headers(client)
    assert client.post(f"/admin/organizations/hospital/{org_a_id}/action", headers=admin_hdrs, json={
        "action": "APPROVE",
        "reason": "eligibility_verified",
    }).status_code == 200
    assert client.post("/verify-email-otp", json={
        "email": "other.hosp@example.test",
        "otp": sent_codes["other.hosp@example.test"][-1],
        "role": "hospital_admin",
    }).status_code == 200
    assert client.post(f"/admin/organizations/hospital/{org_b_id}/action", headers=admin_hdrs, json={
        "action": "APPROVE",
        "reason": "eligibility_verified",
    }).status_code == 200

    # Unauthorised Other Hospital admin trying to view Hospital A's status must be denied full disclosure
    other_login = client.post("/login/hospital", json={"identifier": "other.hosp@example.test", "password": PASSWORD})
    assert other_login.status_code == 200
    other_hdrs = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
    assert client.post("/application-status", headers=other_hdrs, json={"app_id": legacy_a_id}).status_code == 404
    r_other_opaque = client.post("/application-status", headers=other_hdrs, json={"app_id": app_a_id})
    assert r_other_opaque.status_code == 200
    assert r_other_opaque.json()["proof_required"] is True
    assert "organization_name" not in r_other_opaque.json()

    # Authorised owning Hospital A session unlocks BOTH opaque and legacy IDs (including vritan_id after approval)
    owner_login = client.post("/login/hospital", json={"identifier": "owner.hosp@example.test", "password": PASSWORD})
    assert owner_login.status_code == 200
    owner_hdrs = {"Authorization": f"Bearer {owner_login.json()['access_token']}"}
    for candidate_id in (app_a_id, legacy_a_id):
        r_ok = client.post("/application-status", headers=owner_hdrs, json={"app_id": candidate_id})
        assert r_ok.status_code == 200, r_ok.text
        assert r_ok.json()["proof_required"] is False
        assert r_ok.json()["proof_method"] == "session"
        assert r_ok.json()["organization_name"] == "Session Owner Hospital"
        assert r_ok.json()["vritan_id"]

    # Authorised unified Account session (X-Account-Authorization) also unlocks legacy and opaque IDs
    acc_login = client.post("/account/password", json={"identifier": "owner.hosp@example.test", "password": PASSWORD})
    assert acc_login.status_code == 200, acc_login.text
    acc_token = acc_login.json()["account_token"]
    for candidate_id in (app_a_id, legacy_a_id):
        r_acc = client.post(
            "/application-status",
            headers={"X-Account-Authorization": f"Bearer {acc_token}"},
            json={"app_id": candidate_id},
        )
        assert r_acc.status_code == 200, r_acc.text
        assert r_acc.json()["proof_required"] is False
        assert r_acc.json()["proof_method"] == "session"
        assert r_acc.json()["organization_name"] == "Session Owner Hospital"

    from sqlalchemy.orm import Session
    from org_models import OrganizationMembership

    with Session(engine) as db:
        membership = db.query(OrganizationMembership).filter_by(organization_id=org_a_id, role="admin").one()
        membership.status = "ENDED"
        db.commit()
    for stale in (owner_hdrs, {"X-Account-Authorization": f"Bearer {acc_token}"}):
        result = client.post("/application-status", headers=stale, json={"app_id": app_a_id})
        assert result.status_code in {200, 403}
        assert "organization_name" not in result.json()
        if result.status_code == 200:
            assert result.json()["proof_required"] is True


def test_email_verification_and_non_approved_stakeholders_blocked_from_all_portals(audit_env):
    client, engine, sent_codes = audit_env
    import json

    # Register all 5 non-patient password stakeholder roles
    assert client.post("/register-doctor", data={
        "name": "Dr Audit",
        "email": "doc.audit@example.test",
        "phone": "9876543211",
        "medical_license_number": "MCI-AUD-1",
        "years_of_experience": "5",
        "password": PASSWORD,
        "specialization": "General Medicine",
        "qualification": "MBBS",
        "registration_council": "NMC",
        "practice_type": "Telemedicine Only",
    }, files={"file": PDF_FILE, "identity_proof": PNG_FILE}).status_code == 200

    hosp_res = client.post("/register-hospital", data={"payload": json.dumps({
        "name": "Audit General Hospital",
        "legal_name": "Audit General Hospital Pvt Ltd",
        "registration_number": "REG-AUD-2",
        "country": "India",
        "state": "Karnataka",
        "district": "Bengaluru",
        "city": "Bengaluru",
        "pincode": "560001",
        "address": "1 Main St",
        "admin_name": "Hosp Rep",
        "admin_designation": "Director",
        "admin_email": "hosp.role.audit@example.test",
        "admin_phone": "9876543212",
        "password": PASSWORD,
    })}, files={"reg_cert": PDF_FILE, "hospital_license": PDF_FILE})
    assert hosp_res.status_code == 200
    org_id = hosp_res.json()["organization_id"]

    assert client.post("/register-pharmacy", json={
        "pharmacy_name": "Audit Pharmacy",
        "license_number": "DL-AUD-1",
        "address": "2 Main St",
        "email": "pharm.audit@example.test",
        "password": PASSWORD,
    }).status_code == 200

    assert client.post("/register-lab", data={
        "lab_name": "Audit Lab",
        "lab_license_number": "LAB-AUD-1",
        "lab_address": "3 Main St",
        "tech_name": "Lab Rep",
        "tech_employee_id": "EMP-AUD-1",
        "tech_email": "lab.audit@example.test",
        "password": PASSWORD,
    }, files={"file": PDF_FILE}).status_code == 200

    gov_reg = client.post("/register-gov-authority", json={
        "agency_name": "Audit Gov",
        "jurisdiction_level": "State",
        "jurisdiction_region": "Karnataka",
        "state": "Karnataka",
        "official_email": "gov.role.audit@example.test",
        "authorized_officer_name": "Gov Rep",
        "designation": "Director",
        "gov_employee_id": "GOV-AUD-002",
        "password": PASSWORD,
    })
    assert gov_reg.status_code == 200, gov_reg.text
    ev_token = gov_reg.json()["evidence_upload_token"]
    ev_res = client.post(
        "/register-gov-authority/evidence",
        data={"evidence_upload_token": ev_token},
        files={"gov_id_card": PDF_FILE, "authorization_letter": PDF_FILE},
    )
    assert ev_res.status_code == 200, ev_res.text

    role_cases = [
        ("doctor", "doc.audit@example.test", "/login/doctor", "/doctor/me"),
        ("hospital_admin", "hosp.role.audit@example.test", "/login/hospital", f"/api/v1/organizations/{org_id}/branches"),
        ("pharmacist", "pharm.audit@example.test", "/login/pharmacy", "/api/v1/pharmacy/queue"),
        ("lab_tech", "lab.audit@example.test", "/login", "/lab/me"),
        ("government_authority", "gov.role.audit@example.test", "/login/government", "/api/v1/government/analytics"),
    ]

    # Before email OTP: login returns 403, direct API requests with direct JWT return 403
    with Session(engine) as db:
        users_by_email = {u.email: u for u in db.query(User).all() if u.email}

    for role, email, login_path, protected_path in role_cases:
        assert client.post(login_path, json={"identifier": email, "password": PASSWORD}).status_code == 403
        u = users_by_email[email]
        direct_token = create_access_token(user_id=u.id, role=u.role, email=u.email, mobile=None, is_verified=False)
        assert client.get(protected_path, headers={"Authorization": f"Bearer {direct_token}"}).status_code == 403

    # Verify email OTP for each role -> status must become PENDING_ADMIN_APPROVAL, NOT APPROVED
    for role, email, login_path, protected_path in role_cases:
        code = sent_codes[email][-1]
        v = client.post("/verify-email-otp", json={"email": email, "otp": code, "role": role})
        assert v.status_code == 200, v.text
        assert v.json()["status"] == "PENDING_ADMIN_APPROVAL"
        assert client.post(login_path, json={"identifier": email, "password": PASSWORD}).status_code == 403
        u = users_by_email[email]
        direct_token = create_access_token(user_id=u.id, role=u.role, email=u.email, mobile=None, is_verified=True)
        assert client.get(protected_path, headers={"Authorization": f"Bearer {direct_token}"}).status_code == 403

    # Approve all 5 via Super Admin
    admin_hdrs = _admin_headers(client)
    with Session(engine) as db:
        doc_id = db.query(User).filter_by(email="doc.audit@example.test").one().id
        pharm_id = db.query(Pharmacy).filter_by(official_email="pharm.audit@example.test").one().id
        lab_id = db.query(Laboratory).filter_by(license_number="LAB-AUD-1").one().id
        gov_id = db.query(GovernmentAuthority).filter_by(official_email="gov.role.audit@example.test").one().id

    for kind, target_id in [
        ("doctor", doc_id),
        ("hospital", org_id),
        ("pharmacy", pharm_id),
        ("lab", lab_id),
        ("government", gov_id),
    ]:
        r = client.post(f"/admin/organizations/{kind}/{target_id}/action", headers=admin_hdrs, json={
            "action": "APPROVE",
            "reason": "eligibility_verified",
        })
        assert r.status_code == 200, (kind, r.text)

    # Approved logins succeed and protected endpoints return 200
    tokens = {}
    for role, email, login_path, protected_path in role_cases:
        if role == "lab_tech":
            l_resp = client.post("/lab/login", json={"email": email, "password": PASSWORD})
        else:
            l_resp = client.post(login_path, json={"identifier": email, "password": PASSWORD})
        assert l_resp.status_code == 200, (role, l_resp.text)
        tok = l_resp.json()["access_token"]
        tokens[role] = tok
        assert client.get(protected_path, headers={"Authorization": f"Bearer {tok}"}).status_code == 200

    # Suspend all 5 -> previously issued active JWTs must immediately fail with 403
    for kind, target_id in [
        ("doctor", doc_id),
        ("hospital", org_id),
        ("pharmacy", pharm_id),
        ("lab", lab_id),
        ("government", gov_id),
    ]:
        s = client.post(f"/admin/organizations/{kind}/{target_id}/action", headers=admin_hdrs, json={
            "action": "SUSPEND",
            "reason": "policy_violation",
        })
        assert s.status_code == 200, (kind, s.text)

    for role, email, login_path, protected_path in role_cases:
        assert client.get(protected_path, headers={"Authorization": f"Bearer {tokens[role]}"}).status_code == 403
        assert client.post(login_path, json={"identifier": email, "password": PASSWORD}).status_code == 403
