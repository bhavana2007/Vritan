from io import BytesIO
import secrets
from types import SimpleNamespace

import jwt
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from database import _runtime_engine
from database_connection import mysql_url
from firebase_config import verify_firebase_token
from routers import auth as patient_auth
from services import private_files
from settings import validate_environment
from utils.middleware import AuthRateLimitMiddleware


def test_hosted_runtime_rejects_loopback_root_and_sqlite():
    for value in ("sqlite:///test.db", "mysql://root@database.railway.internal/staging",
                  "mysql://vritan_runtime:synthetic@127.0.0.1/staging"):
        with pytest.raises(RuntimeError, match="Database connection settings"):
            mysql_url(value, private=True)


def test_staging_runtime_cannot_select_another_schema(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("DATABASE_URL", "mysql+pymysql://vritan_runtime:synthetic@database.railway.internal/other_schema")
    with pytest.raises(RuntimeError, match="dedicated vritan_staging schema"):
        _runtime_engine()


def test_staging_phone_preflight_and_identity_use_the_same_fictional_allowlist(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("STAGING_TEST_PHONES", "+12025550151")
    monkeypatch.delenv("VRITAN_PATIENT_AUTH_MODE", raising=False)
    monkeypatch.delenv("VRITAN_FIREBASE_TEST_ONLY", raising=False)
    monkeypatch.setattr(patient_auth, "initialize_firebase", lambda: SimpleNamespace(project_id="vritan-test-project"))
    monkeypatch.setattr(patient_auth, "verify_firebase_token", lambda _: {
        "uid": "synthetic-provider-identity", "phone_number": "+12025550151",
        "aud": "vritan-test-project",
        "firebase": {"sign_in_provider": "phone"},
    })
    app = FastAPI()
    app.include_router(patient_auth.router)
    with TestClient(app) as client:
        route = "/auth/patient/availability"
        approved = client.post(route, json={"phone": "+12025550151"})
        assert approved.json() == {"mode": "firebase", "project_id": "vritan-test-project"}
        assert client.post(route, json={"phone": "+12025550152"}).status_code == 422
    assert patient_auth.verified_phone_claims("provider-fixture", "12025550151") == (
        "synthetic-provider-identity", "12025550151", "vritan-test-project",
    )
    with pytest.raises(HTTPException) as mismatched:
        patient_auth.verified_phone_claims("provider-fixture", "12025550152")
    assert mismatched.value.status_code == 401


def test_production_authentication_endpoint_rejects_mock_tokens(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("VRITAN_PATIENT_AUTH_MODE", raising=False)
    app = FastAPI()
    app.include_router(patient_auth.router)
    with TestClient(app) as client:
        response = client.post("/login/patient-firebase", json={"mobile": "9876500001", "firebase_id_token": "mock_fixture"})
        assert response.status_code == 401 and "access_token" not in response.json()


def test_hosted_environment_and_firebase_fail_closed(monkeypatch):
    monkeypatch.setenv("VRITAN_HOSTED", "1")
    monkeypatch.setenv("APP_ENV", "test")
    with pytest.raises(RuntimeError, match="Hosted services"):
        validate_environment()
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_JSON", raising=False)
    with pytest.raises(RuntimeError, match="Missing hosted configuration"):
        validate_environment()
    with pytest.raises(ValueError):
        verify_firebase_token("mock_token_0123456789")


def test_hosted_jwt_requires_claims_and_expiry(monkeypatch):
    import security

    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setattr(security, "JWT_SECRET_KEY", secrets.token_urlsafe(36))
    valid = security.create_access_token(user_id=1, role="patient", email="synthetic@example.com",
                                         mobile=None, is_verified=True)
    claims = security.decode_access_token(valid)
    assert claims["aud"] == "vritan-staging" and "email" not in claims
    forged = jwt.encode(claims, secrets.token_urlsafe(36), algorithm="HS256")
    expired = jwt.encode({**claims, "iat": 0, "exp": 1}, security.JWT_SECRET_KEY, algorithm="HS256")
    for invalid in (forged, expired):
        with pytest.raises(jwt.InvalidTokenError):
            security.decode_access_token(invalid)


def test_staging_enrollment_code_and_rate_limit(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    code = secrets.token_urlsafe(36)
    monkeypatch.setenv("STAGING_ENROLLMENT_CODES", code)
    app = FastAPI()
    app.add_middleware(AuthRateLimitMiddleware)

    @app.post("/register")
    def enroll():
        return {"ok": True}

    with TestClient(app) as client:
        denied = client.post("/register")
        assert denied.status_code == 403
        headers = {"X-Staging-Code": code}
        for _ in range(19):
            assert client.post("/register", headers=headers).status_code == 200
        assert client.post("/register", headers=headers).status_code == 429


def test_private_object_stream_survives_backend_reinitialization(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    objects = {}

    class Body(BytesIO):
        def iter_chunks(self, chunk_size):
            while chunk := self.read(chunk_size):
                yield chunk

    def fake_s3(operation, Key, **values):
        if operation == "put_object":
            objects[Key] = values["Body"].read()
            return {}
        elif operation == "head_object":
            return {"ContentLength": len(objects[Key])}
        elif operation == "get_object":
            return {"Body": Body(objects[Key])}
        raise AssertionError((operation, Key))

    data = b"%PDF-1.4\nsynthetic fixture"
    monkeypatch.setattr(private_files, "_request", fake_s3)
    reference = private_files.store_upload(BytesIO(data), ".pdf", "verification_documents")
    assert reference.startswith("/uploads/verification_documents/")
    private_files._s3.cache_clear()

    app = FastAPI()

    @app.get("/file")
    def download():
        return private_files.private_file(private_files.resolve_upload(reference, "verification_documents"),
                                          "../synthetic.pdf", attachment=True)

    with TestClient(app) as client:
        response = client.get("/file")
    assert response.content == data and response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-disposition"].endswith("synthetic.pdf")
    with pytest.raises(HTTPException) as denied:
        private_files.resolve_upload("../synthetic.pdf", "verification_documents")
    assert denied.value.status_code == 404
