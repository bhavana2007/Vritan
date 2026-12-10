import hashlib
import re
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from ipaddress import ip_address
from pathlib import Path
from socketserver import StreamRequestHandler, TCPServer
from threading import Thread
from types import SimpleNamespace
from contextlib import contextmanager

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import main as app_main
from database import Base, get_db
from models import (
    Admin,
    Doctor,
    EmailVerificationToken,
    LabTechnician,
    Laboratory,
    Patient,
    User,
    VerificationState,
)
from org_models import Branch, BranchDoctorAffiliation, Organization, OrganizationInvitation, InvitationStatus, StaffRole
from pharmacy_models import Pharmacy
from security import create_access_token, hash_password
from services import email_service, otp_service, provider_budget
from services.identity import utc_now
from services.nationwide_synthetic_seed import seed_nationwide_ecosystem


@pytest.fixture
def isolated_staging_db(monkeypatch, tmp_path):
    db_file = tmp_path / "staging_test.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(test_engine)

    monkeypatch.setattr(provider_budget, "engine", test_engine)
    monkeypatch.setattr(email_service, "engine", test_engine)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("VRITAN_MANUAL_SQLITE", str(db_file))
    monkeypatch.setenv("VRITAN_FULL_STAGING", "1")
    monkeypatch.setenv("VRITAN_SYNTHETIC_PROVIDERS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyntheticTestKeyForUnitTestsOnly12345")
    monkeypatch.setenv("OCR_SPACE_API_KEY", "K1234567890synthetic")
    monkeypatch.setenv("VRITAN_PATIENT_AUTH_MODE", "firebase")
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "vritan-staging")

    def override_get_db():
        with Session(test_engine) as s:
            yield s

    app_main.app.dependency_overrides[get_db] = override_get_db
    try:
        yield test_engine, tmp_path
    finally:
        app_main.app.dependency_overrides.clear()
        test_engine.dispose()


def test_full_staging_document_attestation_and_strict_hash_policy(isolated_staging_db):
    _, tmp_path = isolated_staging_db
    doc = tmp_path / "synthetic_rx.png"
    doc.write_bytes(b"synthetic-image-payload-1")

    # 1. Without attestation and without approved hash -> blocked cleanly
    with provider_budget.allow_staging_document(doc, attested=False):
        assert provider_budget.provider_block_reason("ocr", document=True) == "unapproved_document"

    # 2. With user attestation under default full staging policy -> approved & persisted in DB
    with provider_budget.allow_staging_document(doc, attested=True, actor="patient:1", label="synthetic_rx.png"):
        assert provider_budget.provider_block_reason("ocr", document=True) is None
        assert provider_budget.provider_block_reason("gemini", document=True) is None
        assert provider_budget.take_provider_request("ocr", document=True) is True
        assert provider_budget.take_provider_request("gemini", document=True) is True

    # Subsequent Retry Extraction even without passing attested=True recognizes stored digest
    with provider_budget.allow_staging_document(doc, attested=False):
        assert provider_budget.provider_block_reason("ocr", document=True) is None

    # 3. Switching policy to require_hash_only=True blocks new un-hashed attested uploads
    provider_budget.set_document_policy(allow_attested_uploads=False, require_hash_only=True, updated_by="admin:1")
    doc2 = tmp_path / "new_unhashed.png"
    doc2.write_bytes(b"synthetic-image-payload-2")
    with provider_budget.allow_staging_document(doc2, attested=True, actor="patient:1"):
        assert provider_budget.provider_block_reason("ocr", document=True) == "unapproved_document"

    usage = provider_budget.get_provider_usage_summary()
    assert usage["ocr"]["daily_used"] == 1
    assert usage["gemini"]["daily_used"] == 1


def test_compromised_smtp_password_and_recipient_allowlist(isolated_staging_db, monkeypatch):
    # Exposed credential from historical repo (.env) must be blocked by hash check without storing plaintext in code
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if line.startswith("SMTP_PASSWORD="):
                old_pw = line.split("=", 1)[1].strip()
                monkeypatch.setenv("SMTP_USERNAME", "staging@gmail.com")
                monkeypatch.setenv("SMTP_PASSWORD", old_pw)
                assert email_service._is_compromised_password(old_pw) is True
                st = email_service.get_smtp_status()
                assert st["compromised_blocked"] is True
                assert st["available"] is False
                break

    # Fresh rotated credential becomes available, but enforces recipient allowlist
    monkeypatch.setenv("SMTP_USERNAME", "vritan.staging.sender@gmail.com")
    monkeypatch.setenv("FROM_EMAIL", "vritan.staging.sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "fresh-rotated-app-pass-9999")
    assert email_service.get_smtp_status()["available"] is True

    assert email_service.is_recipient_authorized("nobody@example.com") is False
    assert email_service.is_recipient_authorized("unapproved.user@gmail.com") is False

    email_service.add_allowed_recipient("authorized.tester@gmail.com", label="Owner Test", added_by="admin:1")
    assert email_service.is_recipient_authorized("authorized.tester@gmail.com") is True
    email_service.remove_allowed_recipient("authorized.tester@gmail.com")
    assert email_service.is_recipient_authorized("authorized.tester@gmail.com") is False


def test_smtp_transport_reports_sanitized_failures(isolated_staging_db, monkeypatch):
    events = []
    attempted = []
    monkeypatch.setenv("SMTP_USERNAME", "fixture-sender@sample.org")
    monkeypatch.setenv("SMTP_PASSWORD", "isolated-fixture-secret")
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")
    monkeypatch.delenv("SMTP_EMAIL", raising=False)
    monkeypatch.setattr(email_service, "record_integration_event", lambda *args, **details: events.append(details))
    exception = None

    @contextmanager
    def transport(_cfg, timeout):
        if exception:
            raise exception
        yield SimpleNamespace(send_message=lambda message, **envelope: attempted.append((message, envelope)) or {})

    monkeypatch.setattr(email_service, "_smtp_connection", transport)
    assert not email_service.send_otp_email("unlisted@sample.org", "234568")
    assert events[-1]["error"] == "unauthorized_recipient"
    assert not email_service.send_otp_email("fixture@demo.vritan.internal", "234568")
    assert attempted == []

    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", "unlisted@sample.org")
    assert email_service.send_otp_email("unlisted@sample.org", "234568")
    assert attempted[-1][1]["to_addrs"] == ["unlisted@sample.org"]
    for error, reason in (
        (smtplib.SMTPAuthenticationError(535, b"sensitive provider response"), "authentication_failed"),
        (TimeoutError("sensitive network response"), "network_failure"),
        (smtplib.SMTPDataError(550, b"sensitive provider response"), "provider_rejection"),
    ):
        exception = error
        assert not email_service.send_otp_email("unlisted@sample.org", "234568")
        assert events[-1]["error"] == reason
    exception = None
    monkeypatch.setenv("APP_ENV", "production")
    assert email_service.send_otp_email("new-registration@sample.org", "234568")
    assert not email_service.send_otp_email("fixture@example.test", "234568")
    assert "sensitive" not in str(events)


def test_notice_smtp_distinguishes_rejected_data_from_uncertain_submission(isolated_staging_db, monkeypatch):
    monkeypatch.setenv("SMTP_USERNAME", "fixture-sender@sample.org")
    monkeypatch.setenv("SMTP_PASSWORD", "isolated-fixture-secret")
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")
    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", "notice-recipient@sample.org")
    error = smtplib.SMTPDataError(451, b"ignored temporary failure")

    def submit(*args, **kwargs):
        raise error

    @contextmanager
    def transport(_cfg, timeout):
        yield SimpleNamespace(send_message=submit)

    monkeypatch.setattr(email_service, "_smtp_connection", transport)
    result = email_service._send_email("notice-recipient@sample.org", "Fixture", "<p>HTML</p>", plain_text="Text")
    assert (result.code, result.retryable) == ("provider_rejection", True)
    error = smtplib.SMTPServerDisconnected("ignored uncertain outcome")
    result = email_service._send_email("notice-recipient@sample.org", "Fixture", "<p>HTML</p>", plain_text="Text")
    assert (result.code, result.retryable) == ("smtp_outcome_unknown", False)


def test_email_policy_modes_and_expiry(isolated_staging_db, monkeypatch):
    engine, _ = isolated_staging_db
    monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "fixture")
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")
    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", "tester@gmail.com")
    monkeypatch.delenv("EMAIL_POLICY_MODE", raising=False)
    messages = []

    @contextmanager
    def transport(_cfg, timeout):
        yield SimpleNamespace(send_message=lambda msg, **env: messages.append(env["to_addrs"][0]) or {})

    monkeypatch.setattr(email_service, "_smtp_connection", transport)
    recipient = "applicant@hospital.org"
    assert email_service.send_otp_email(recipient, "234568").code == "unauthorized_recipient"
    assert email_service.send_otp_email("fixture@sub.example.com", "234568").code == "reserved_recipient"
    email_service.add_allowed_domain("hospital.org", added_by="admin:1")
    assert not email_service.is_recipient_authorized(recipient)
    email_service.set_email_policy("domains", 10, None, updated_by="admin:1")
    assert email_service.is_recipient_authorized(recipient)
    assert not email_service.is_recipient_authorized("applicant@sub.hospital.org")
    assert email_service.send_otp_email(recipient, "234568")
    assert email_service.remove_allowed_domain("hospital.org")

    with pytest.raises(ValueError):
        email_service.set_email_policy("production", 10, None, updated_by="admin:1")
    email_service.set_email_policy("pilot", 10, 24, updated_by="admin:1")
    assert email_service.send_otp_email(recipient, "234568")
    assert email_service.send_approval_email(recipient).code == "unauthorized_recipient"
    with Session(engine) as db:
        db.add(User(role="doctor", email=recipient, verification_status="APPROVED"))
        db.commit()
    assert email_service.send_approval_email(recipient)
    probe = email_service._send_email(recipient, "Probe", "Fixture", require_delivery=True, test_probe=True)
    assert probe.code == "unauthorized_recipient"
    assert email_service._send_email("tester@gmail.com", "Probe", "Fixture", require_delivery=True, test_probe=True)
    monkeypatch.setenv("EMAIL_POLICY_MODE", "strict")
    assert not email_service.send_otp_email(recipient, "234568")
    monkeypatch.delenv("EMAIL_POLICY_MODE")
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text("UPDATE vritan_staging_policies SET policy_value = :policy WHERE policy_key = 'email_delivery'"),
                     {"policy": '{"mode":"pilot","daily_limit":10,"pilot_until":"2020-01-01T00:00:00+00:00"}'})
    assert email_service.get_email_policy()["mode"] == "strict"
    assert not email_service.send_otp_email(recipient, "234568")
    assert len(messages) == 4


def test_email_quota_across_aliases_and_workflows(isolated_staging_db, monkeypatch):
    monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "fixture")
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")
    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", "test.user@gmail.com,testuser+work@googlemail.com,other@gmail.com")
    email_service.set_email_policy("strict", 7, None, updated_by="admin:1")

    @contextmanager
    def transport(_cfg, timeout):
        yield SimpleNamespace(send_message=lambda msg, **env: {})

    monkeypatch.setattr(email_service, "_smtp_connection", transport)
    for _ in range(6):
        assert email_service.send_password_reset_otp_email("test.user@gmail.com", "234568")
    denied = email_service.send_approval_email("testuser+work@googlemail.com")
    assert denied.code == "recipient_rate_limited" and denied.retry_after > 0
    assert email_service.send_otp_email("other@gmail.com", "234568")
    denied = email_service.send_otp_email("other@gmail.com", "234568")
    assert denied.code == "email_budget_exhausted" and denied.retry_after > 0
    assert provider_budget.get_provider_usage_summary()["email"]["daily_used"] == 7


def test_smtp_wire_delivery_verification_and_approval(isolated_staging_db, monkeypatch):
    engine, folder = isolated_staging_db
    smtp_inbox = []
    address = "approved-tester@sample.org"
    password = "Fixture-Registration-82"
    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", address)
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_USERNAME", "fixture-sender@sample.org")
    monkeypatch.setenv("SMTP_PASSWORD", "loopback-only-fixture")
    monkeypatch.delenv("SMTP_EMAIL", raising=False)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = folder / "smtp.pem", folder / "smtp-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert_path, key_path)
    client_context = ssl.create_default_context(cafile=str(cert_path))
    monkeypatch.setattr(email_service.ssl, "create_default_context", lambda: client_context)

    class CapturingSMTP(StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(5)
            secured = False
            self.wfile.write(b"220 isolated test mail\r\n")
            while command := self.rfile.readline():
                verb = command.split()[0].upper()
                if verb == b"EHLO":
                    capability = b"AUTH PLAIN" if secured else b"STARTTLS"
                    self.wfile.write(b"250-loopback\r\n250 " + capability + b"\r\n")
                elif verb == b"STARTTLS":
                    self.wfile.write(b"220 begin TLS\r\n")
                    self.connection = server_context.wrap_socket(self.connection, server_side=True)
                    self.rfile = self.connection.makefile("rb")
                    self.wfile = self.connection.makefile("wb", buffering=0)
                    secured = True
                elif verb == b"AUTH" and secured:
                    self.wfile.write(b"235 authenticated\r\n")
                elif verb == b"DATA" and secured:
                    self.wfile.write(b"354 end with dot\r\n")
                    payload = bytearray()
                    while line := self.rfile.readline():
                        if line == b".\r\n":
                            break
                        payload.extend(line)
                    if not line:
                        return
                    smtp_inbox.append(BytesParser(policy=policy.default).parsebytes(bytes(payload)))
                    self.wfile.write(b"250 accepted\r\n")
                elif verb == b"QUIT":
                    self.wfile.write(b"221 closing\r\n")
                    self.connection.close()
                    return
                else:
                    self.wfile.write(b"250 ok\r\n" if secured else b"530 TLS required\r\n")

    with TCPServer(("127.0.0.1", 0), CapturingSMTP) as server:
        runner = Thread(target=server.serve_forever, daemon=True)
        runner.start()
        try:
            monkeypatch.setenv("SMTP_PORT", str(server.server_address[1]))
            with Session(engine) as db:
                admin = Admin(email="fixture-admin@sample.org", password=hash_password(password), is_active=True)
                db.add(admin)
                db.commit()
                admin_token = create_access_token(user_id=admin.id, role="admin", email=admin.email, mobile=None, is_verified=True)
            client = TestClient(app_main.app)
            registration = client.post("/register-pharmacy", json={
                "pharmacy_name": "SMTP Fixture", "license_number": "SMTP-WIRE-01", "email": address, "password": password,
            })
            assert registration.is_success and registration.json()["email_sent"] is True
            message = smtp_inbox[0]
            assert message["To"] == address
            code = re.search(r">([0-9]{6})</p>", message.get_body(preferencelist=("html",)).get_content())[1]
            assert client.post("/verify-email-otp", json={"email": address, "otp": code}).is_success
            with Session(engine) as db:
                pharmacy_id = db.query(Pharmacy.id).filter_by(official_email=address).scalar()
            decision = client.post(f"/admin/organizations/pharmacy/{pharmacy_id}/action",
                                   headers={"Authorization": f"Bearer {admin_token}"},
                                   json={"action": "APPROVE", "reason": "eligibility_verified"})
            assert decision.is_success and decision.json()["email_sent"] is True
            assert smtp_inbox[1]["To"] == address
            assert client.post("/login", json={"identifier": address, "password": password}).is_success
        finally:
            server.shutdown()
            runner.join(timeout=5)


def test_pharmacy_and_lab_otp_verification_and_honest_failure(isolated_staging_db, monkeypatch):
    test_engine, _ = isolated_staging_db

    # Ensure honest failure when SMTP delivery fails
    monkeypatch.setattr(otp_service, "send_otp_email", lambda *a, **k: False)
    with Session(test_engine) as db:
        u_lab = User(email="ownerlab@gmail.com", role="lab_tech", password=hash_password("Secret123!"),
                     verification_status=VerificationState.PENDING_EMAIL_VERIFICATION.value)
        db.add(u_lab)
        db.flush()
        lab = Laboratory(name="Owner Staging Lab", license_number="LAB-999",
                         verification_status=VerificationState.PENDING_EMAIL_VERIFICATION.value, is_active=False)
        db.add(lab)
        db.flush()
        db.add(LabTechnician(user_id=u_lab.id, laboratory_id=lab.id, full_name="Owner Tech",
                             employee_id="EMP1", email="ownerlab@gmail.com", is_active=False))

        u_phar = User(email="ownerphar@gmail.com", role="pharmacist", password=hash_password("Secret123!"),
                      verification_status=VerificationState.PENDING_EMAIL_VERIFICATION.value)
        db.add(u_phar)
        db.flush()
        phar = Pharmacy(user_id=u_phar.id, name="Owner Pharmacy", drug_license_number="DL-999",
                        official_email="ownerphar@gmail.com",
                        verification_status=VerificationState.PENDING_EMAIL_VERIFICATION.value, is_active=False)
        db.add(phar)
        db.commit()

        res_failed = otp_service.generate_verification_otp_with_status(db, u_lab.id, "ownerlab@gmail.com")
        assert res_failed["email_sent"] is False
        # Failed send must not leave an active un-sent token usable
        assert db.query(EmailVerificationToken).filter_by(email="ownerlab@gmail.com", is_used=False).count() == 0

        # Succeed when email delivery works
        codes = {}
        monkeypatch.setattr(otp_service, "send_otp_email", lambda email, code: not codes.update({email: code}))
        cooldown = TestClient(app_main.app).post("/resend-email-otp", json={"email": u_lab.email})
        assert cooldown.status_code == 429
        db.query(EmailVerificationToken).filter_by(user_id=u_lab.id).update({"created_at": utc_now() - timedelta(minutes=2)})
        db.commit()
        res_ok_lab = otp_service.generate_verification_otp_with_status(db, u_lab.id, "ownerlab@gmail.com")
        res_ok_phar = otp_service.generate_verification_otp_with_status(db, u_phar.id, "ownerphar@gmail.com")
        assert res_ok_lab["email_sent"] is True and res_ok_phar["email_sent"] is True

        otp_service.verify_verification_otp(db, "ownerlab@gmail.com", codes["ownerlab@gmail.com"])
        otp_service.verify_verification_otp(db, "ownerphar@gmail.com", codes["ownerphar@gmail.com"])

        db.refresh(lab)
        db.refresh(u_lab)
        db.refresh(phar)
        db.refresh(u_phar)
        assert lab.verification_status == VerificationState.PENDING_ADMIN_APPROVAL.value
        assert u_lab.verification_status == VerificationState.PENDING_ADMIN_APPROVAL.value
        assert phar.verification_status == VerificationState.PENDING_ADMIN_APPROVAL.value
        assert u_phar.verification_status == VerificationState.PENDING_ADMIN_APPROVAL.value


def test_nationwide_seed_integrations_and_gov_analytics_endpoints(isolated_staging_db):
    test_engine, _ = isolated_staging_db
    with Session(test_engine) as db:
        first = seed_nationwide_ecosystem(db, demo_password="TestDemoPassword!2026")
        second = seed_nationwide_ecosystem(db, demo_password="TestDemoPassword!2026")
        assert first["hubs"] == 7
        assert first["created"]["hospitals"] == 7
        assert first["created"]["doctors"] == 7
        assert first["created"]["patients"] == 7
        # Idempotent second run inserts zero duplicates
        assert sum(second["created"].values()) == 0

        admin = Admin(email="superadmin@vritan.internal", password=hash_password("SuperPass!2026"),
                      is_active=True)
        db.add(admin)
        db.commit()
        admin_token = create_access_token(user_id=admin.id, role="admin", email=admin.email, mobile=None, is_verified=True)
        gov_user = db.query(User).filter(User.role == "government_authority").first()
        gov_token = create_access_token(user_id=gov_user.id, role="government_authority",
                                        email=gov_user.email, mobile=None, is_verified=True)

    with TestClient(app_main.app) as client:
        caps = client.get("/public/staging-capabilities")
        assert caps.status_code == 200
        assert caps.json()["full_staging"] is True
        assert caps.json()["ai_configured"] is True
        assert caps.json()["ocr_configured"] is True

        health = client.get("/admin/governance/integrations", headers={"Authorization": f"Bearer {admin_token}"})
        assert health.status_code == 200
        svcs = {s["service"]: s for s in health.json()["services"]}
        assert svcs["database"]["status"] == "available"
        assert svcs["gemini"]["status"] == "available"
        assert svcs["ocr"]["status"] == "available"
        assert "budget" in svcs["gemini"]

        gov = client.get("/api/v1/government/analytics", headers={"Authorization": f"Bearer {gov_token}"})
        assert gov.status_code == 200
        body = gov.json()
        assert body["anonymized"] is True
        assert body["overview"]["hospitals"] >= 7
        assert len(body["regional_infrastructure"]) >= 7
        assert body["minimum_patient_cohort"] == 10
        assert body["disease_surveillance"] == []


def test_email_policy_diagnostics_domain_statuses_quotas_and_validation(isolated_staging_db, monkeypatch):
    monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "fixture-passphrase")
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")
    monkeypatch.delenv("EMAIL_POLICY_MODE", raising=False)
    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", "tester@gmail.com")

    email_service.set_email_policy("strict", 12, None, updated_by="admin:1")
    email_service.add_allowed_domain("clinic-domain.org", added_by="admin:1")
    email_service.add_allowed_recipient("vip@college.org", label="Tester", added_by="admin:1")

    statuses_strict = email_service.get_domain_statuses()
    assert statuses_strict == [{
        "domain": "clinic-domain.org",
        "active": False,
        "status_reason": "Inactive while Individual allowlist (strict) mode is active.",
    }]

    # Inactive domain warning/dry-run validation in strict mode (does not consume quota)
    v_strict = email_service.validate_email_delivery_policy("applicant@clinic-domain.org")
    assert v_strict["valid"] is True
    assert v_strict["mode"] == "strict"
    assert v_strict["domain_authorized"] is True
    assert v_strict["domain_active"] is False
    assert v_strict["authorized_for_otp"] is False
    assert v_strict["can_deliver_otp"] is False
    assert v_strict["match"] == "inactive_domain"
    assert v_strict["global_quota"]["daily_used"] == 0
    assert v_strict["global_quota"]["daily_limit"] == 12
    assert v_strict["recipient_quota"] == {"used": 0, "limit": 6, "remaining": 6}

    # Blocked synthetic domain rejected clearly
    v_blocked = email_service.validate_email_delivery_policy("fake@example.com")
    assert v_blocked["valid"] is False
    assert v_blocked["blocked_domain"] is True
    assert v_blocked["authorized_for_otp"] is False

    v_invalid = email_service.validate_email_delivery_policy("fake@example.test")
    assert v_invalid["valid"] is False
    assert v_invalid["authorized_for_otp"] is False

    # Individual allowlist works in strict mode
    v_vip = email_service.validate_email_delivery_policy("vip@college.org")
    assert v_vip["authorized_for_otp"] is True
    assert v_vip["authorized_for_transactional"] is True
    assert v_vip["can_deliver_otp"] is True
    assert v_vip["match"] == "recipient_allowlist"

    # Switching to domains activates clinic-domain.org and updates validation
    email_service.set_email_policy("domains", 12, None, updated_by="admin:1")
    statuses_domains = email_service.get_domain_statuses()
    assert statuses_domains[0]["active"] is True
    v_domains = email_service.validate_email_delivery_policy("applicant@clinic-domain.org")
    assert v_domains["authorized_for_otp"] is True
    assert v_domains["domain_active"] is True
    assert v_domains["can_deliver_otp"] is True
    assert v_domains["match"] == "authorized_domain"

    # Consuming 1 email increments both global and recipient quota and reflects in list_allowed_recipients
    @contextmanager
    def transport(_cfg, timeout):
        yield SimpleNamespace(send_message=lambda msg, **env: {})

    monkeypatch.setattr(email_service, "_smtp_connection", transport)
    assert email_service.send_otp_email("vip@college.org", "123456")
    assert email_service.get_recipient_email_quota("vip@college.org") == {"used": 1, "limit": 6, "remaining": 5}
    recipients = {item["email"]: item for item in email_service.list_allowed_recipients(include_quota=True)}
    assert recipients["vip@college.org"]["quota"] == {"used": 1, "limit": 6, "remaining": 5}
