import inspect as py_inspect
import json
from datetime import date, timedelta

import bcrypt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from identity_models import IdentityRole
from main import app
from models import Admin, Doctor, EmailVerificationToken, Patient, User
from org_models import Branch, BranchDoctorAffiliation, Organization, OrganizationMembership
from routers import account, auth
from security import hash_password, verify_password
from services import email_service, otp_service, private_files
from services.identity import utc_now


PASSWORD = "Isolated-Identity-123!"
PDF = ("evidence.pdf", b"%PDF-1.4\nSynthetic evidence\n%%EOF\n", "application/pdf")


def bearer(token, name="Authorization"):
    return {name: f"Bearer {token}"}


def good(response):
    assert response.is_success, response.text
    return response.json()


def _make_client(asgi_app, peer):
    """Build TestClient with a deterministic client peer across Starlette versions."""
    if "client" in py_inspect.signature(TestClient.__init__).parameters:
        return TestClient(asgi_app, client=peer)

    async def pinned_client_app(scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            scope = {**scope, "client": peer}
        await asgi_app(scope, receive, send)

    return TestClient(pinned_client_app)


@pytest.fixture
def identity_env(monkeypatch, tmp_path):
    db_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(db_engine)

    def db_override():
        with Session(db_engine, autoflush=False) as db:
            yield db

    codes = {}
    monkeypatch.setattr(otp_service, "send_otp_email", lambda email, otp: not codes.update({email: otp}))
    monkeypatch.setattr(email_service, "_send_email", lambda *args, **kwargs: True)
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)
    identities = {}
    monkeypatch.setattr(account, "verify_firebase_google_token", lambda key: identities[key])

    def phone(token):
        uid, digits, _nonce = token.split(":")
        return {"uid": uid, "aud": "identity-fixtures", "phone_number": f"+{digits}", "firebase": {"sign_in_provider": "phone"}}

    monkeypatch.setattr(auth, "verify_firebase_token", phone)
    app.dependency_overrides[get_db] = db_override
    try:
        with _make_client(app, ("127.0.0.1", 35421)) as client:
            yield client, db_engine, codes, identities
    finally:
        app.dependency_overrides.pop(get_db, None)
        db_engine.dispose()


def google_fixture(identities, token, email, uid=None):
    identities[token] = {"aud": "identity-fixtures", "uid": uid or token, "email": email, "name": "Synthetic Owner"}


def new_patient(client):
    return good(client.post("/register", json={"role": "patient", "name": "Prior Patient",
                                              "mobile": "12025550166", "firebase_id_token": "patient-uid:12025550166:registration"}))


def admin_token(client, db_engine):
    with Session(db_engine) as db:
        db.add(Admin(email="identity-admin@example.com", password=hash_password(PASSWORD), is_active=True))
        db.commit()
    return good(client.post("/admin/login", json={"identifier": "identity-admin@example.com", "password": PASSWORD}))["access_token"]


def doctor_form(phone="12025550166"):
    return {"name": "Fixture Doctor", "email": "doctor@example.com", "phone": phone, "password": PASSWORD,
            "medical_license_number": "ISO-DOC-33", "years_of_experience": 6, "specialization": "Internal Medicine",
            "qualification": "MBBS", "registration_council": "Fixture Council", "practice_type": "Independent"}


def test_patient_adds_doctor_and_keeps_patient_access_after_suspension(identity_env):
    client, engine, codes, identities = identity_env
    patient = new_patient(client)
    account_headers = bearer(patient["account_token"])
    owner_id, patient_uid = patient["user"]["id"], patient["user"]["patient_uid"]
    google_fixture(identities, "linked-google", "person@example.com", uid="patient-uid")
    good(client.post("/account/link/google", headers=account_headers, json={"firebase_id_token": "linked-google"}))
    assert client.get("/patient/me", headers=account_headers).status_code == 403
    good(client.put("/account/drafts/doctor", headers=account_headers, json={"fields": {"fullName": "Fixture Doctor"}}))
    assert good(client.get("/account/drafts/doctor", headers=account_headers))["fields"]["fullName"] == "Fixture Doctor"
    enrollment = bearer(patient["account_token"], "X-Account-Authorization")
    good(client.post("/register-doctor", headers=enrollment, data=doctor_form(), files={"file": PDF, "identity_proof": PDF}))
    assert good(client.get("/account/drafts/doctor", headers=account_headers))["fields"] == {}
    assert client.post("/account/switch", headers=account_headers, json={"role": "doctor"}).status_code == 403
    assert client.post("/account/switch", headers=account_headers, json={"role": "admin"}).status_code == 403
    good(client.post("/verify-email-otp", json={"email": "doctor@example.com", "otp": codes["doctor@example.com"]}))
    assert client.post("/verify-email-otp", json={"email": "doctor@example.com", "otp": codes["doctor@example.com"]}).status_code == 400
    with Session(engine) as db:
        doctor_id = db.query(Doctor).filter_by(email="doctor@example.com").one().user_id
        patient_role, doctor_role = db.get(IdentityRole, owner_id), db.get(IdentityRole, doctor_id)
        assert patient_role.identity_id == doctor_role.identity_id
        assert db.get(User, doctor_id).password is None
    admin = bearer(admin_token(client, engine))
    action = f"/admin/organizations/doctor/{doctor_id}/action"
    good(client.post(action, headers=admin, json={"action": "REJECT", "reason": "documents_invalid"}))
    assert client.post("/account/switch", headers=account_headers, json={"role": "doctor"}).status_code == 403
    assert client.post("/account/roles/doctor/evidence", headers=account_headers, files={"document": PDF}).status_code == 409
    good(client.post(action, headers=admin, json={"action": "REQUEST_RESUBMISSION", "reason": "documents_need_correction"}))
    good(client.post("/account/roles/doctor/evidence", headers=account_headers, files={"document": PDF}))
    assert client.get(f"/admin/verification-document/account_doctor/{doctor_id}", headers=admin).status_code == 200
    good(client.post(action, headers=admin, json={"action": "APPROVE", "reason": "eligibility_verified"}))
    doctor = good(client.post("/account/switch", headers=account_headers, json={"role": "doctor"}))
    assert good(client.get("/doctor/me", headers=bearer(doctor["access_token"])))
    assert client.get("/patient/me", headers=bearer(doctor["access_token"])).status_code == 403
    good(client.post(action, headers=admin, json={"action": "SUSPEND", "reason": "policy_violation"}))
    assert client.get("/doctor/me", headers=bearer(doctor["access_token"])).status_code == 403
    patient_workspace = good(client.post("/account/switch", headers=account_headers, json={"role": "patient"}))
    assert patient_workspace["user"]["patient_uid"] == patient_uid
    assert client.post("/account/logout", headers=account_headers).status_code == 204
    assert client.get("/patient/me", headers=bearer(patient_workspace["access_token"])).status_code == 401
    returning = good(client.post("/login/google", json={"firebase_id_token": "linked-google", "expected_role": "patient"}))
    assert returning["user"]["patient_uid"] == patient_uid


def test_doctor_password_adds_patient_and_collision_fails_closed(identity_env):
    client, engine, _, identities = identity_env
    legacy_hash = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    with Session(engine) as db:
        user = User(role="doctor", email="existing@example.com", password=legacy_hash, verification_status="APPROVED")
        db.add(user)
        db.flush()
        db.add(Doctor(user_id=user.id, email=user.email, phone="9876500123", full_name="Existing Doctor", is_verified=True,
                      medical_license_number="LEGACY-33", verification_status="APPROVED"))
        db.commit()
        doctor_id = user.id
    google_fixture(identities, "unlinked-matching-email", "existing@example.com")
    assert client.post("/account/google", json={"firebase_id_token": "unlinked-matching-email", "enroll": True}).status_code == 409
    doctor = good(client.post("/login", json={"identifier": "existing@example.com", "password": PASSWORD}))
    good(client.post("/account/link/google", headers=bearer(doctor["account_token"]), json={"firebase_id_token": "unlinked-matching-email"}))
    old_patient = new_patient(client)
    data = {"role": "patient", "name": "New Patient", "date_of_birth": "1988-02-01", "gender": "Other", "pin_code": "500001",
            "mobile": "12025550166", "firebase_id_token": "different:12025550166:conflict",
            "consent_terms": True, "consent_privacy": True, "consent_medical_storage": True}
    headers = bearer(doctor["account_token"], "X-Account-Authorization")
    assert client.post("/register", headers=headers, json=data).status_code == 409
    data.update(mobile="12025550167", firebase_id_token="doctor-phone:12025550167:new")
    patient = good(client.post("/register", headers=headers, json=data))
    assert patient["user"]["patient_uid"] != old_patient["user"]["patient_uid"]
    assert good(client.get("/account/roles", headers=bearer(patient["account_token"])))["phone"] == "12025550167"
    with Session(engine) as db:
        assert db.get(User, doctor_id).password == legacy_hash
        assert db.query(Patient).filter_by(patient_uid=old_patient["user"]["patient_uid"]).one().user_id == old_patient["user"]["id"]

    signed_in = good(client.post("/account/password", json={"identifier": "existing@example.com", "password": PASSWORD}))
    shared = bearer(signed_in["account_token"])
    assert good(client.post("/account/switch", headers=shared, json={"role": "patient"}))["user"]["role"] == "patient"
    generated = "🧪" * 30 + "-Generated-91"
    good(client.post("/account/change-password", headers=shared, json={"current_password": PASSWORD, "new_password": generated}))
    assert client.get("/account/roles", headers=bearer(doctor["account_token"])).status_code == 401
    assert client.post("/account/password", json={"identifier": "existing@example.com", "password": PASSWORD}).status_code == 401
    good(client.post("/account/password", json={"identifier": "existing@example.com", "password": generated}))
    with Session(engine) as db:
        stored = db.get(User, doctor_id).password
        assert stored.startswith("bcrypt-sha256:") and verify_password(generated, stored)
        assert not verify_password(generated[:-1], stored)


def test_failed_delivery_can_be_corrected_and_still_needs_approval(identity_env, monkeypatch):
    from pharmacy_models import Pharmacy

    client, engine, codes, _ = identity_env
    original, corrected = "typo@example.com", "corrected@example.com"
    # Exercise correction with synthetic addresses while the mail transport is stubbed.
    is_synthetic = email_service._is_synthetic_email
    monkeypatch.setattr(email_service, "_is_synthetic_email", lambda email: email not in {original, corrected} and is_synthetic(email))
    send = otp_service.send_otp_email
    monkeypatch.setattr(otp_service, "send_otp_email", lambda _email, _otp: False)
    registration = good(client.post("/register-pharmacy", json={
        "pharmacy_name": "Correctable Pharmacy", "license_number": "VR-CORRECTION",
        "email": original, "password": PASSWORD,
    }))
    assert registration["email_sent"] is False
    assert client.post("/login", json={"identifier": original, "password": PASSWORD}).status_code == 403
    not_owner = {"email": original, "new_email": corrected, "password": "wrong"}
    assert client.post("/correct-verification-email", json=not_owner).status_code == 403
    updated = good(client.post("/correct-verification-email", json={**not_owner, "password": PASSWORD}))
    assert updated["email"] == corrected and updated["email_sent"] is False and updated["retry_after"] > 0
    with Session(engine) as db:
        user = db.query(User).filter_by(email=corrected).one()
        pharmacy_id = db.query(Pharmacy).filter_by(user_id=user.id, official_email=corrected).one().id
        record = db.query(EmailVerificationToken).filter_by(user_id=user.id).one()
        assert record.is_used
        record.created_at = utc_now() - timedelta(minutes=2)
        db.commit()
    monkeypatch.setattr(otp_service, "send_otp_email", send)
    good(client.post("/resend-email-otp", json={"email": corrected}))
    assert client.post("/verify-email-otp", json={"email": original, "otp": codes[corrected]}).status_code == 400
    admin = bearer(admin_token(client, engine))
    endpoint = f"/admin/organizations/pharmacy/{pharmacy_id}/action"
    decision = {"action": "APPROVE", "reason": "eligibility_verified"}
    assert client.post(endpoint, headers=admin, json=decision).status_code == 409
    good(client.post("/verify-email-otp", json={"email": corrected, "otp": codes[corrected]}))
    assert client.post("/login", json={"identifier": corrected, "password": PASSWORD}).status_code == 403
    good(client.post(endpoint, headers=admin, json=decision))
    good(client.post("/login", json={"identifier": corrected, "password": PASSWORD}))


def test_reset_requires_fresh_code_and_revokes_sessions(identity_env, monkeypatch):
    client, engine, codes, _ = identity_env
    email = "resettable@example.com"
    monkeypatch.setattr(email_service, "send_password_reset_otp_email", lambda address, code: not codes.update({address: code}))
    with Session(engine) as db:
        db.add(User(role="pharmacist", email=email, password=hash_password(PASSWORD), verification_status="APPROVED"))
        db.commit()

    sign_in = good(client.post("/account/password", json={"identifier": email, "password": PASSWORD}))
    session = bearer(sign_in["account_token"])
    send = "/auth/password-reset/send-otp"
    confirm = "/auth/password-reset/confirm"
    assert good(client.post(send, json={"email": email}))["email_sent"] is True
    assert client.post(send, json={"email": email}).status_code == 429
    expired = codes[email]
    with Session(engine) as db:
        token = db.query(EmailVerificationToken).filter_by(email=email, token_type="PWD_RESET").one()
        assert expired not in token.token
        token.created_at = utc_now() - timedelta(minutes=11)
        token.expires_at = utc_now() - timedelta(minutes=1)
        db.commit()
    generated = "Browser generated-0123456789-Secret!"
    payload = {"email": email, "otp": expired, "new_password": generated}
    assert client.post(confirm, json=payload).status_code == 400
    good(client.post(send, json={"email": email}))
    payload["otp"] = codes[email]
    good(client.post(confirm, json=payload))
    assert client.post(confirm, json=payload).status_code == 400
    assert client.get("/account/roles", headers=session).status_code == 401
    assert client.post("/account/password", json={"identifier": email, "password": PASSWORD}).status_code == 401
    good(client.post("/account/password", json={"identifier": email, "password": generated}))


@pytest.mark.parametrize("role", ["doctor", "hospital_admin", "pharmacist", "lab_tech", "government_authority"])
@pytest.mark.parametrize("method", ["google", "conventional"])
def test_professional_registration_requires_email_otp_and_approval(identity_env, role, method):
    client, engine, codes, identities = identity_env
    google = method == "google"
    enrollment = {}
    credentials = {"identifier": "professional@example.com", "password": PASSWORD}
    if google:
        google_fixture(identities, "new-google", "personal@example.com")
        session = good(client.post("/account/google", json={"firebase_id_token": "new-google", "enroll": True}))
        assert session["user"]["role"] == "account"
        account_headers = bearer(session["account_token"])
        enrollment = bearer(session["account_token"], "X-Account-Authorization")
    email = "professional@example.com"
    phone = "12025550172" if google else "9876501932"
    if role == "doctor":
        path, options = "/register-doctor", {"data": {**doctor_form(phone), "email": email}, "files": {"file": PDF, "identity_proof": PDF}}
    elif role == "hospital_admin":
        body = {"name": "Synthetic Hospital", "legal_name": "Synthetic Hospital Ltd", "registration_number": "H11074",
                "admin_name": "Synthetic Owner", "admin_email": email, "admin_phone": phone, "admin_designation": "Director",
                "state": "Telangana", "district": "Hyderabad", "address": "Synthetic Address", "password": PASSWORD,
                "accept_declaration": True}
        path, options = "/register-hospital", {"data": {"payload": json.dumps(body)}, "files": {"reg_cert": PDF, "hospital_license": PDF}}
    elif role == "pharmacist":
        path, options = "/register-pharmacy", {"json": {"pharmacy_name": "Synthetic Pharmacy", "license_number": "LIC-501",
            "email": email, "phone": phone, "password": PASSWORD, "address": "Synthetic Address"}}
    elif role == "lab_tech":
        path, options = "/register-lab", {"data": {"lab_name": "Synthetic Lab", "lab_license_number": "LAB-501",
            "tech_name": "Synthetic Owner", "tech_email": email, "tech_phone": phone, "password": PASSWORD,
            "lab_address": "Synthetic Address", "tech_employee_id": "EMP-22"}, "files": {"file": PDF}}
    else:
        path, options = "/register-gov-authority", {"json": {"agency_name": "Synthetic Authority", "official_email": email,
            "official_phone": phone, "jurisdiction_level": "National", "jurisdiction_region": "India",
            "authorized_officer_name": "Synthetic Officer", "designation": "Commissioner",
            "gov_employee_id": "EMP-GOV-501", "password": PASSWORD}}
    if google:
        assert client.post(path, headers=enrollment, **options).status_code == 422
        good(client.post("/account/link/phone", headers=account_headers,
                         json={"mobile": phone, "firebase_id_token": f"{role}-phone:{phone}:new"}))
        if role in {"pharmacist", "government_authority"}:
            assert client.post(path, headers=enrollment, **options).status_code == 422
            good(client.post(f"/account/roles/{role}/evidence", headers=account_headers, files={"document": PDF}))
    registration = good(client.post(path, headers=enrollment, **options))
    assert list(codes) == [email]
    if not google:
        assert client.post("/login", json=credentials).status_code == 403
        account_headers = bearer(good(client.post("/account/password", json=credentials))["account_token"])
    assert client.post("/account/switch", headers=account_headers, json={"role": role}).status_code == 403
    assert client.post("/resend-email-otp", json={"email": email}).status_code == 429
    good(client.post("/verify-email-otp", json={"email": email, "otp": codes[email]}))
    assert good(client.get("/account/roles", headers=account_headers))["roles"][0]["status"] == "PENDING_ADMIN_APPROVAL"
    with Session(engine) as db:
        applicant = db.query(User).filter_by(email=email, role=role).one()
        target = account.application_target(db, applicant)
        target_id = target.user_id if role == "doctor" else target.id
    kind = {"doctor": "doctor", "hospital_admin": "hospital", "pharmacist": "pharmacy",
            "lab_tech": "lab", "government_authority": "government"}[role]
    admin_headers = bearer(admin_token(client, engine))
    if role == "government_authority":
        decision_path = f"/admin/organizations/{kind}/{target_id}/action"
        assert client.post(decision_path, headers=admin_headers,
                           json={"action": "APPROVE", "reason": "eligibility_verified"}).status_code == 409
        evidence_path = "/register-gov-authority/evidence"
        files = {"gov_id_card": PDF, "authorization_letter": PDF}
        assert client.post(evidence_path, data={"evidence_upload_token": "invalid"}, files=files).status_code == 403
        good(client.post(evidence_path, data={"evidence_upload_token": registration["evidence_upload_token"]}, files=files))
        assert client.get(f"/admin/verification-document/government_identity/{target_id}", headers=admin_headers).status_code == 200
        assert client.get(f"/admin/verification-document/government_authorization/{target_id}", headers=admin_headers).status_code == 200
    good(client.post(f"/admin/organizations/{kind}/{target_id}/action", headers=admin_headers,
                     json={"action": "APPROVE", "reason": "eligibility_verified"}))
    assert good(client.post("/account/switch", headers=account_headers, json={"role": role}))["user"]["role"] == role
    if not google:
        assert good(client.post("/login", json=credentials))["user"]["role"] == role


def test_google_patient_enrollment_requires_phone_and_patient_details(identity_env):
    client, _, _, identities = identity_env
    google_fixture(identities, "patient-google", "patient-google@example.com")
    session = good(client.post("/account/google", json={"firebase_id_token": "patient-google", "enroll": True}))
    assert session["access_token"] == session["account_token"]
    headers = bearer(session["account_token"], "X-Account-Authorization")
    payload = {"role": "patient", "name": "Client Supplied", "mobile": "12025550154", "firebase_id_token": "patient-phone:12025550154:signup"}
    assert client.post("/register", headers=headers, json=payload).status_code == 422
    payload.update(date_of_birth="1990-04-12", gender="Other", pin_code="500001", consent_terms=True,
                   consent_privacy=True, consent_medical_storage=True)
    patient = good(client.post("/register", headers=headers, json=payload))
    assert patient["user"]["name"] == "Synthetic Owner"
    assert patient["user"]["patient_uid"]


def test_identity_hold_revokes_every_session(identity_env):
    client, engine, _, identities = identity_env
    patient = new_patient(client)
    google_fixture(identities, "held-google", "held@example.com")
    good(client.post("/account/link/google", headers=bearer(patient["account_token"]), json={"firebase_id_token": "held-google"}))
    with Session(engine) as db:
        identity_id = db.get(IdentityRole, patient["user"]["id"]).identity_id
    administrator = bearer(admin_token(client, engine))
    endpoint = f"/admin/governance/identities/{identity_id}/status"
    good(client.post(endpoint, headers=administrator, json={"action": "SUSPEND", "reason": "account_security"}))
    assert client.get("/patient/me", headers=bearer(patient["access_token"])).status_code == 401
    assert client.post("/account/google", json={"firebase_id_token": "held-google"}).status_code == 403
    good(client.post(endpoint, headers=administrator, json={"action": "REACTIVATE", "reason": "issue_resolved"}))
    assert client.get("/patient/me", headers=bearer(patient["access_token"])).status_code == 401
    relogin = good(client.post("/login/google", json={"firebase_id_token": "held-google", "expected_role": "patient"}))
    assert relogin["user"]["patient_uid"] == patient["user"]["patient_uid"]


def test_hospital_affiliation_waits_for_approved_doctor_to_accept(identity_env):
    client, engine, _, _ = identity_env
    with Session(engine) as db:
        org = Organization(name="Invitation Hospital", status="ACTIVE", is_active=True, verification_status="APPROVED")
        representative = User(role="hospital_admin", email="invite-hospital@example.com", password=hash_password(PASSWORD),
                              verification_status="APPROVED")
        clinician = User(role="doctor", email="invite-doctor@example.com", password=hash_password(PASSWORD),
                         verification_status="APPROVED")
        db.add_all([org, representative, clinician])
        db.flush()
        branch = Branch(organization_id=org.id, name="Invitation Branch", status="ACTIVE", is_active=True)
        db.add_all([branch, OrganizationMembership(organization_id=org.id, user_id=representative.id, role="admin", status="ACTIVE"),
                    Doctor(user_id=clinician.id, email=clinician.email, phone="9876503014", full_name="Independent Doctor",
                           medical_license_number="INVITE-512", is_verified=True, verification_status="APPROVED")])
        db.flush()
        org_id, branch_id, doctor_id = org.id, branch.id, clinician.id
        db.commit()
    hospital = good(client.post("/login", json={"identifier": "invite-hospital@example.com", "password": PASSWORD}))
    doctor = good(client.post("/login", json={"identifier": "invite-doctor@example.com", "password": PASSWORD}))
    invited = good(client.post(f"/api/v1/organizations/{org_id}/invite-member", headers=bearer(hospital["access_token"]),
                               json={"email_or_id": "invite-doctor@example.com", "role": "doctor", "branch_id": branch_id}))["data"]
    assert invited["invitation_status"] == "PENDING"
    with Session(engine) as db:
        assert not db.query(BranchDoctorAffiliation).filter_by(doctor_id=doctor_id).first()
    assert client.post(f"/account/doctor-invitations/{invited['id']}/accept", headers=bearer(hospital["account_token"])).status_code == 403
    headers = bearer(doctor["account_token"])
    assert good(client.get("/account/doctor-invitations", headers=headers))[0]["id"] == invited["id"]
    accepted = good(client.post(f"/account/doctor-invitations/{invited['id']}/accept", headers=headers))
    assert accepted["status"] == "ACCEPTED"
    with Session(engine) as db:
        assert db.query(BranchDoctorAffiliation).filter_by(doctor_id=doctor_id, branch_id=branch_id).one().status == "ACTIVE"
        assert db.get(Doctor, doctor_id).verification_status == "APPROVED"


@pytest.mark.parametrize("method", ["google", "conventional"])
def test_invited_branch_setup_and_scope(identity_env, method):
    client, engine, _, identities = identity_env
    with Session(engine) as db:
        org = Organization(name="Synthetic Hospital A", is_active=True, verification_status="APPROVED")
        outsider = Organization(name="Synthetic Hospital B", is_active=True, verification_status="APPROVED")
        user = User(role="branch_admin", email="branch@example.com", password=hash_password(PASSWORD), verification_status="APPROVED")
        db.add_all([user, org, outsider])
        db.flush()
        branch = Branch(organization_id=org.id, name="Synthetic Branch A", admin_mobile="12025550153", is_active=True, status="ACTIVE")
        other_branch = Branch(organization_id=outsider.id, name="Synthetic Branch B", is_active=True, status="ACTIVE")
        db.add_all([branch, other_branch])
        db.flush()
        db.add(OrganizationMembership(user_id=user.id, organization_id=org.id, branch_id=branch.id, role="branch_admin", status="ACTIVE"))
        db.add(EmailVerificationToken(token="test-branch-only", user_id=user.id, email=user.email, token_type="PASSWORD_SETUP",
                                      expires_at=utc_now() + timedelta(minutes=10)))
        org_id, branch_id, other_org, outside_id = org.id, branch.id, outsider.id, other_branch.id
        db.commit()
    claim = {"token": "test-branch-only", "mobile": "12025550153", "firebase_id_token": "branch-phone:12025550153:first"}
    if method == "google":
        google_fixture(identities, "branch-google", "branch-owner@example.com")
        data = good(client.post("/account/google", json={"firebase_id_token": "branch-google", "enroll": True}))
        headers = bearer(data["account_token"])
        good(client.post("/account/branch-invitation", headers=headers, json=claim))
        assert client.post("/account/branch-invitation", headers=headers, json=claim).status_code == 400
    else:
        good(client.post("/complete-setup-password", json={"token": claim["token"], "new_password": PASSWORD}))
        assert client.post("/complete-setup-password", json={"token": claim["token"], "new_password": PASSWORD}).status_code == 400
        session = good(client.post("/login", json={"identifier": "branch@example.com", "password": PASSWORD}))
        headers = bearer(session["account_token"])
    assert client.post("/account/switch", headers=headers, json={"role": "branch_admin", "organization_id": other_org, "branch_id": outside_id}).status_code == 403
    workspace = good(client.post("/account/switch", headers=headers, json={"role": "branch_admin", "organization_id": org_id, "branch_id": branch_id}))
    assert workspace["user"]["organization_id"] == org_id
    assert workspace["user"]["branch_id"] == branch_id
    assert workspace["user"]["branch_name"] == "Synthetic Branch A"
    assert client.get(f"/api/v1/organizations/{other_org}", headers=bearer(workspace["access_token"])).status_code == 403


def test_branch_approval_adds_an_assignment_without_replacing_existing_administrators(identity_env):
    client, engine, _, _ = identity_env
    with Session(engine) as db:
        org = Organization(name="Synthetic Network", verification_status="APPROVED")
        representative = User(role="hospital_admin", email="representative@example.test", password=hash_password(PASSWORD),
                              verification_status="APPROVED")
        branch_admin = User(role="branch_admin", email="shared@example.test", password=hash_password(PASSWORD),
                            verification_status="APPROVED")
        co_admin = User(role="branch_admin", email="co-admin@example.test", password=hash_password(PASSWORD),
                        verification_status="APPROVED")
        db.add_all([org, representative, branch_admin, co_admin])
        db.flush()
        first = Branch(organization_id=org.id, name="First branch", status="ACTIVE")
        second = Branch(organization_id=org.id, name="Second branch", admin_email=branch_admin.email,
                        status="PENDING_ADMIN_APPROVAL", verification_status="PENDING_ADMIN_APPROVAL",
                        email_verified=True, is_active=False)
        db.add_all([first, second])
        db.flush()
        db.add_all([
            OrganizationMembership(organization_id=org.id, user_id=representative.id, role="admin"),
            OrganizationMembership(organization_id=org.id, branch_id=first.id, user_id=branch_admin.id, role="branch_admin"),
            OrganizationMembership(organization_id=org.id, branch_id=second.id, user_id=co_admin.id, role="branch_admin"),
            OrganizationMembership(organization_id=org.id, branch_id=second.id, user_id=representative.id, role="doctor"),
        ])
        org_id, first_id, second_id, shared_id = org.id, first.id, second.id, branch_admin.id
        db.commit()

    def sign_in(email):
        return good(client.post("/login/hospital", json={"identifier": email, "password": PASSWORD}))

    admin = bearer(admin_token(client, engine))
    account = sign_in("shared@example.test")
    account_headers = bearer(account["account_token"])
    base = f"/api/v1/organizations/{org_id}"
    action = f"/admin/organizations/branch/{second_id}/action"

    def switch(branch_id):
        return client.post("/account/switch", headers=account_headers,
                           json={"role": "branch_admin", "organization_id": org_id, "branch_id": branch_id})

    assert switch(second_id).status_code == 403
    assert client.post("/login/hospital", json={"identifier": "co-admin@example.test", "password": PASSWORD}).status_code == 403
    good(client.post(action, headers=admin, json={"action": "APPROVE", "reason": "eligibility_verified"}))
    roles = good(client.get("/account/roles", headers=account_headers))["roles"]
    assert [item["branch_id"] for item in roles[0]["workspaces"]] == [first_id, second_id]
    first_token = bearer(good(switch(first_id))["access_token"])
    second_token = bearer(good(switch(second_id))["access_token"])
    assert [branch["id"] for branch in good(client.get(base + "/branches", headers=first_token))["data"]] == [first_id]
    second_branch, = good(client.get(base + "/branches", headers=second_token))["data"]
    assert second_branch["id"] == second_id
    assert {admin["email"] for admin in second_branch["branch_admins"]} == {"shared@example.test", "co-admin@example.test"}
    assert client.put(f"{base}/branches/{first_id}/location", headers=second_token,
                      json={"address": "Outside selected workspace"}).status_code == 403
    good(client.put(f"{base}/branches/{second_id}/location", headers=second_token, json={"address": "Approved branch"}))
    co_admin_token = bearer(sign_in("co-admin@example.test")["access_token"])
    assert [branch["id"] for branch in good(client.get(base + "/branches", headers=co_admin_token))["data"]] == [second_id]
    rep_token = bearer(sign_in("representative@example.test")["access_token"])
    assert {branch["id"] for branch in good(client.get(base + "/branches", headers=rep_token))["data"]} == {first_id, second_id}
    assert client.get(base + "/metrics", headers=rep_token).status_code == 200

    good(client.post(action, headers=admin, json={"action": "SUSPEND", "reason": "policy_violation"}))
    assert client.get(base + "/branches", headers=second_token).status_code == 403
    assert client.get(base + "/branches", headers=co_admin_token).status_code == 403
    assert client.get(base + "/branches", headers=first_token).status_code == 200
    with Session(engine) as db:
        assert db.get(User, shared_id).verification_status == "APPROVED"
        assert db.query(OrganizationMembership).filter_by(user_id=shared_id, role="branch_admin").count() == 2
        db.get(User, shared_id).verification_status = "SUSPENDED"  # Legacy branch suspension behavior.
        db.commit()
    good(client.post(action, headers=admin, json={"action": "REACTIVATE", "reason": "issue_resolved"}))
    assert sign_in("shared@example.test")["user"]["id"] == shared_id
    assert switch(second_id).status_code == 200


def test_additive_sqlite_migration_and_passwords(tmp_path):
    db_engine = create_engine(f"sqlite:///{tmp_path / 'isolated.sqlite'}")
    old_tables = [table for table in Base.metadata.sorted_tables if not table.name.startswith(("account_", "admin_google_"))]
    Base.metadata.create_all(db_engine, tables=old_tables)
    with Session(db_engine) as db:
        db.add(User(id=301, role="patient"))
        db.add(Patient(id=622, user_id=301, patient_uid="PAT-ORIGINAL-622", date_of_birth=date(1991, 3, 2)))
        db.commit()
    Base.metadata.create_all(db_engine)
    Base.metadata.create_all(db_engine)
    assert "account_credentials" in inspect(db_engine).get_table_names()
    with Session(db_engine) as db:
        assert db.get(Patient, 622).patient_uid == "PAT-ORIGINAL-622"
        assert db.get(Patient, 622).user_id == 301
    original = bcrypt.hashpw(b"existing password", bcrypt.gensalt(rounds=4)).decode()
    assert verify_password("existing password", original)
    assert not verify_password("incorrect", original)
    new = hash_password("a" * 80 + "x")
    assert verify_password("a" * 80 + "x", new)
    assert not verify_password("a" * 80 + "y", new)


def test_same_email_multi_role_application_and_role_bound_otps(identity_env, monkeypatch):
    client, engine, _, _ = identity_env
    shared_email = "multi-role-owner@example.com"
    role_codes = {}
    monkeypatch.setattr(
        otp_service,
        "send_otp_email",
        lambda address, otp, role=None: not role_codes.update({(address, role): otp}),
    )

    # 1. Existing pending government authority application using shared_email
    gov_reg = good(client.post("/register-gov-authority", json={
        "agency_name": "Shared Email Health Agency",
        "official_email": shared_email,
        "official_phone": "9876543210",
        "jurisdiction_level": "State",
        "state": "Andhra Pradesh",
        "jurisdiction_region": "Andhra Pradesh",
        "authorized_officer_name": "Test Officer",
        "designation": "Health Officer",
        "gov_employee_id": "EMP-GOV-502",
        "password": PASSWORD,
    }))
    assert gov_reg["status"] == "PENDING_EMAIL_VERIFICATION"
    good(client.post("/register-gov-authority/evidence",
                     data={"evidence_upload_token": gov_reg["evidence_upload_token"]},
                     files={"gov_id_card": PDF, "authorization_letter": PDF}))
    gov_otp = role_codes[(shared_email, "government_authority")]

    # 2. Unauthenticated doctor registration with the same email requires account ownership proof
    unauth_doc = client.post(
        "/register-doctor",
        data={**doctor_form("9876543211"), "email": shared_email},
        files={"file": PDF, "identity_proof": PDF},
    )
    assert unauth_doc.status_code == 409
    assert "/account" in unauth_doc.json()["detail"]

    # 3. Sign in to Account with password to prove ownership of the pending government account
    account_session = good(client.post("/account/password", json={"identifier": shared_email, "password": PASSWORD}))
    account_headers = bearer(account_session["account_token"])
    enrollment_headers = bearer(account_session["account_token"], "X-Account-Authorization")
    profile = good(client.get("/account/roles", headers=account_headers))
    assert profile["has_password"] is True
    assert profile["primary_email"] == shared_email

    # 4. Authenticated identity applies for Doctor role with the SAME email
    doc_reg = good(client.post(
        "/register-doctor",
        headers=enrollment_headers,
        data={**doctor_form("9876543211"), "email": shared_email},
        files={"file": PDF, "identity_proof": PDF},
    ))
    assert doc_reg["status"] == "PENDING_EMAIL_VERIFICATION"
    doc_otp = role_codes[(shared_email, "doctor")]
    assert doc_otp != gov_otp

    # Duplicate application for the same role is rejected
    dup_doc = client.post(
        "/register-doctor",
        headers=enrollment_headers,
        data={**doctor_form("9876543212"), "email": shared_email, "medical_license_number": "ISO-DOC-99"},
        files={"file": PDF, "identity_proof": PDF},
    )
    assert dup_doc.status_code == 409

    # 5. OTPs are strictly bound to role & application:
    # Ambiguous OTP call without role fails when two pending applications share an email
    assert client.post("/verify-email-otp", json={"email": shared_email, "otp": doc_otp}).status_code == 409
    assert client.post("/resend-email-otp", json={"email": shared_email}).status_code == 409
    # Government OTP must NEVER verify the doctor application (and vice versa)
    assert client.post("/verify-email-otp", json={"email": shared_email, "otp": gov_otp, "role": "doctor"}).status_code == 400
    assert client.post("/verify-email-otp", json={"email": shared_email, "otp": doc_otp, "role": "government_authority"}).status_code == 400

    # Verify doctor OTP independently while government_authority remains PENDING_EMAIL_VERIFICATION
    good(client.post("/verify-email-otp", headers=enrollment_headers, json={"email": shared_email, "otp": doc_otp, "role": "doctor"}))
    roles_after_doc_otp = {item["role"]: item["status"] for item in good(client.get("/account/roles", headers=account_headers))["roles"]}
    assert roles_after_doc_otp["doctor"] == "PENDING_ADMIN_APPROVAL"
    assert roles_after_doc_otp["government_authority"] == "PENDING_EMAIL_VERIFICATION"

    # 6. Admin approves doctor while government_authority is STILL pending email verification
    with Session(engine) as db:
        doc_user_id = db.query(Doctor).filter_by(email=shared_email).one().user_id
        from models import GovernmentAuthority
        gov_id = db.query(GovernmentAuthority).filter_by(official_email=shared_email).one().id
    admin = bearer(admin_token(client, engine))
    approve_doc = good(client.post(
        f"/admin/organizations/doctor/{doc_user_id}/action",
        headers=admin,
        json={"action": "APPROVE", "reason": "eligibility_verified"},
    ))
    assert approve_doc["status"] == "APPROVED"

    # Doctor login (/login/doctor AND /login) succeeds even though government_authority is still pending
    doc_login = good(client.post("/login/doctor", json={"identifier": shared_email, "password": PASSWORD}))
    assert doc_login["user"]["role"] == "doctor"
    generic_login = good(client.post("/login", json={"identifier": shared_email, "password": PASSWORD}))
    assert generic_login["user"]["role"] == "doctor"
    assert client.post("/login/government", json={"identifier": shared_email, "password": PASSWORD}).status_code == 403

    # 7. Independently verify and approve the preserved government_authority application
    good(client.post("/verify-email-otp", headers=enrollment_headers, json={
        "email": shared_email, "otp": gov_otp, "role": "government_authority",
    }))
    good(client.post(
        f"/admin/organizations/government/{gov_id}/action",
        headers=admin,
        json={"action": "APPROVE", "reason": "eligibility_verified"},
    ))
    gov_login = good(client.post("/login/government", json={"identifier": shared_email, "password": PASSWORD}))
    assert gov_login["user"]["role"] == "government_authority"


def test_admin_and_stakeholder_google_status_and_secure_unlink(identity_env):
    client, engine, _, identities = identity_env
    admin = bearer(admin_token(client, engine))
    assert good(client.get("/admin/google/status", headers=admin)) == {
        "linked": False, "email": None, "has_password": True,
    }
    google_fixture(identities, "adm-google-1", "identity-admin@example.com", uid="adm-uid-1")
    assert client.post("/admin/google/unlink", headers=admin, json={"password": PASSWORD}).status_code == 404
    good(client.post("/admin/google/link", headers=admin, json={"firebase_id_token": "adm-google-1", "password": PASSWORD}))
    assert good(client.get("/admin/google/status", headers=admin)) == {
        "linked": True, "email": "identity-admin@example.com", "has_password": True,
    }
    assert client.post("/admin/google/unlink", headers=admin, json={"password": "WrongPassword99!"}).status_code == 401
    assert good(client.get("/admin/google/status", headers=admin))["linked"] is True
    assert good(client.post("/admin/google/unlink", headers=admin, json={"password": PASSWORD})) == {"linked": False}
    assert good(client.get("/admin/google/status", headers=admin)) == {
        "linked": False, "email": None, "has_password": True,
    }
    assert client.post("/admin/login/google", json={"firebase_id_token": "adm-google-1"}).status_code == 404
    assert client.post("/admin/login", json={"identifier": "identity-admin@example.com", "password": PASSWORD}).status_code == 200

    # Patient with phone + Google can unlink only after Google reauth; Google-only account cannot unlink.
    patient = new_patient(client)
    pat_headers = bearer(patient["account_token"])
    google_fixture(identities, "pat-google-1", "pat-google@example.com", uid="pat-uid-1")
    good(client.post("/account/link/google", headers=pat_headers, json={"firebase_id_token": "pat-google-1"}))
    assert good(client.get("/account/roles", headers=pat_headers))["email"] == "pat-google@example.com"
    assert client.post("/account/unlink/google", headers=pat_headers, json={}).status_code == 401
    google_fixture(identities, "pat-google-other", "other@example.com", uid="pat-uid-other")
    assert client.post("/account/unlink/google", headers=pat_headers, json={"firebase_id_token": "pat-google-other"}).status_code == 403
    assert good(client.post("/account/unlink/google", headers=pat_headers, json={"firebase_id_token": "pat-google-1"})) == {"linked": False}
    assert good(client.get("/account/roles", headers=pat_headers))["email"] is None

    # Google-only identity with no phone/password cannot unlink Google.
    google_fixture(identities, "sole-google-1", "sole@example.com", uid="sole-uid-1")
    sole = good(client.post("/account/google", json={"firebase_id_token": "sole-google-1", "enroll": True}))
    sole_headers = bearer(sole["account_token"])
    assert client.post("/account/unlink/google", headers=sole_headers, json={"firebase_id_token": "sole-google-1"}).status_code == 409

    # Password stakeholder can unlink Google with password reauthentication.
    with Session(engine) as db:
        u = User(role="doctor", email="pw-doc@example.com", password=hash_password(PASSWORD), verification_status="APPROVED")
        db.add(u)
        db.flush()
        db.add(Doctor(user_id=u.id, email=u.email, phone="9876543299", full_name="PW Doc", is_verified=True,
                      medical_license_number="PW-DOC-1", verification_status="APPROVED"))
        db.commit()
    doc_acc = good(client.post("/account/password", json={"identifier": "pw-doc@example.com", "password": PASSWORD}))
    doc_headers = bearer(doc_acc["account_token"])
    google_fixture(identities, "doc-google-1", "pw-doc@example.com", uid="doc-uid-1")
    good(client.post("/account/link/google", headers=doc_headers, json={"firebase_id_token": "doc-google-1"}))
    assert client.post("/account/unlink/google", headers=doc_headers, json={"password": "WrongPassword99!"}).status_code == 401
    assert good(client.post("/account/unlink/google", headers=doc_headers, json={"password": PASSWORD})) == {"linked": False}
    assert good(client.get("/account/roles", headers=doc_headers))["email"] is None
