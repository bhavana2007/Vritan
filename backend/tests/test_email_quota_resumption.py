from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

import main as app_main
from models import User
from pharmacy_models import Pharmacy
from services import email_service, otp_service, provider_budget
from services.email_service import EmailDelivery

pytest_plugins = ["tests.test_full_featured_staging"]


def test_delivery_response_reports_quota_exhausted():
    payload = otp_service.delivery_response(EmailDelivery("email_budget_exhausted", retry_after=1800))
    assert payload["email_sent"] is False
    assert payload["email_status"] == "quota_exhausted"
    assert payload["email_error_code"] == "email_budget_exhausted"
    assert payload["retry_after"] == 1800
    assert payload["email_error"]


def test_registration_quota_exhaustion_preserves_pending_app_and_resumes(isolated_staging_db, monkeypatch):
    engine, _ = isolated_staging_db
    monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "fixture")
    monkeypatch.setenv("EMAIL_TRANSPORT", "smtp")
    address = "quota-resume@sample.org"
    monkeypatch.setenv("STAGING_ALLOWED_EMAIL_RECIPIENTS", address)
    email_service.set_email_policy("strict", 1, None, updated_by="admin:1")

    sent_codes = []

    @contextmanager
    def transport(_cfg, timeout):
        def _send(msg, **env):
            sent_codes.append(msg.as_string())
            return {}
        yield SimpleNamespace(send_message=_send)

    monkeypatch.setattr(email_service, "_smtp_connection", transport)

    client = TestClient(app_main.app)
    headers = {"X-Staging-Code": "staging-code-test-fixture-value-123456"}

    # Consume the sole daily email slot
    assert email_service.send_otp_email(address, "111111")
    assert provider_budget.get_provider_usage_summary()["email"]["daily_used"] == 1

    # Registration saves the pending application and reports quota exhaustion clearly
    reg = client.post(
        "/register-pharmacy",
        json={
            "pharmacy_name": "Quota Resume Pharmacy",
            "license_number": "LIC-QR-001",
            "address": "10 Test Lane",
            "email": address,
            "password": "Strong-Password-123!",
            "representative_name": "Quota Tester",
            "phone": "+919800000099",
        },
        headers=headers,
    )
    assert reg.status_code == 200
    body = reg.json()
    assert body["email_sent"] is False
    assert body["email_status"] == "quota_exhausted"
    assert body["email_error_code"] == "email_budget_exhausted"
    assert body["retry_after"] > 0

    # Repeated resend returns 429 with Retry-After and does not duplicate or consume quota
    for _ in range(2):
        resend = client.post("/resend-email-otp", json={"email": address, "role": "pharmacist"})
        assert resend.status_code == 429
        assert int(resend.headers["Retry-After"]) > 0

    with engine.connect() as conn:
        from sqlalchemy.orm import Session
        with Session(conn) as db:
            assert db.query(User).filter(User.email == address).count() == 1
            assert db.query(Pharmacy).filter(Pharmacy.license_number == "LIC-QR-001").count() == 1
    assert provider_budget.get_provider_usage_summary()["email"]["daily_used"] == 1

    # Simulate quota reset / recovery after cooldown window and resume on the preserved application
    from datetime import timedelta
    from models import EmailVerificationToken
    from sqlalchemy import update
    with engine.begin() as conn:
        conn.execute(update(EmailVerificationToken).values(created_at=EmailVerificationToken.created_at - timedelta(minutes=2)))
    email_service.set_email_policy("strict", 5, None, updated_by="admin:1")
    resumed = client.post("/resend-email-otp", json={"email": address, "role": "pharmacist"})
    assert resumed.status_code == 200
    assert resumed.json()["email_sent"] is True
    assert len(sent_codes) == 2
