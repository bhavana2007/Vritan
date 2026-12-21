from io import BytesIO
import secrets
from types import SimpleNamespace

import jwt
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.engine import URL

from database import _runtime_engine
from database_connection import mysql_url
from firebase_config import verify_firebase_token
from routers import auth as patient_auth
from services import private_files
from settings import validate_environment
from utils.middleware import AuthRateLimitMiddleware


def _fixture_url(driver, **settings):
    url = URL.create(driver, password=secrets.token_urlsafe(24), **settings)
    return url.render_as_string(hide_password=False)


def test_hosted_runtime_rejects_loopback_root_and_sqlite():
    for value in (
        "sqlite:///test.db",
        URL.create("mysql", username="root", host="database.railway.internal", database="staging").render_as_string(),
        _fixture_url("mysql", username="vritan_runtime", host="127.0.0.1", database="staging"),
    ):
        with pytest.raises(RuntimeError, match="Database connection settings"):
            mysql_url(value, private=True)


def test_staging_runtime_cannot_select_another_schema(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("DATABASE_URL", _fixture_url(
        "mysql+pymysql", username="vritan_runtime",
        host="database.railway.internal", database="other_schema",
    ))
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


def test_hosted_accepts_https_email_transports_and_baseline_covers_all_orm_tables(monkeypatch):
    import re
    from pathlib import Path
    from database import Base
    import main as _app_main  # ensure all models register onto Base.metadata

    for var, val in {
        "VRITAN_HOSTED": "1",
        "APP_ENV": "production",
        "DATABASE_URL": _fixture_url(
            "mysql+pymysql", username="vritan_runtime",
            host="database.railway.internal", database="vritan_production",
        ),
        "MEDILOCKER_JWT_SECRET": "x" * 48,
        "FRONTEND_URL": "https://vritan.example.org",
        "FIREBASE_PROJECT_ID": "vritan-staging",
        "FIREBASE_SERVICE_ACCOUNT_JSON": "{}",
        "S3_ENDPOINT_URL": "https://s3.example.org",
        "S3_BUCKET": "vritan-docs",
        "S3_ACCESS_KEY_ID": "synthetic-key",
        "S3_SECRET_ACCESS_KEY": "synthetic-secret",
    }.items():
        monkeypatch.setenv(var, val)
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_PATH", raising=False)
    monkeypatch.delenv("VRITAN_UPLOAD_ROOT", raising=False)

    for transport in ("brevo", "resend", "gmail_api", "smtp"):
        monkeypatch.setenv("EMAIL_TRANSPORT", transport)
        validate_environment()

    monkeypatch.setenv("EMAIL_TRANSPORT", "mailtrap_sandbox")
    with pytest.raises(RuntimeError, match="Invalid EMAIL_TRANSPORT"):
        validate_environment()

    mig_dir = Path(__file__).resolve().parents[1] / "migrations"
    sql_text = "\n".join(p.read_text(encoding="utf-8") for p in sorted(mig_dir.glob("*.sql")))
    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+`?([a-zA-Z0-9_]+)`?", sql_text, re.I))
    orm_tables = {t.name for t in Base.metadata.sorted_tables}
    assert orm_tables <= created
    assert "MODIFY COLUMN record_type VARCHAR(32)" in sql_text
    assert not re.search(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\b", sql_text, re.I)
    assert not re.search(r"\bADD\s+(?:COLUMN|INDEX|CONSTRAINT)\s+IF\s+NOT\s+EXISTS\b", sql_text, re.I)
    assert not re.search(r"\bDEFAULT\s+now\(\)", sql_text, re.I)


@pytest.mark.parametrize("revision", [1, 2])
def test_portable_migration_preserves_only_known_history(revision):
    import hashlib
    import re
    import staging_migrate

    sql = dict(staging_migrate.BASELINES)[revision].read_text(encoding="utf-8")
    original = re.sub(r"(?m)^(CREATE (?:UNIQUE )?INDEX )", r"\1IF NOT EXISTS ", sql)
    original = original.replace("DEFAULT CURRENT_TIMESTAMP", "DEFAULT now()")
    installed = hashlib.sha256(original.encode()).hexdigest()
    current = hashlib.sha256(sql.encode()).hexdigest()
    assert installed != current
    assert staging_migrate._matches_snapshot(revision, current, current)
    assert staging_migrate._matches_snapshot(revision, installed, current)
    assert not staging_migrate._matches_snapshot(3, installed, current)
    assert not staging_migrate._matches_snapshot(revision, "0" * 64, current)
    assert not staging_migrate._matches_snapshot(revision, installed, "0" * 64)


def test_external_tls_mysql_and_tidb_migration_compatibility(monkeypatch):
    import staging_migrate
    from database_connection import _mysql_ssl_context
    from sqlalchemy import create_engine as sa_create_engine

    ext_url = mysql_url(_fixture_url(
        "mysql+pymysql", username="cluster123.vritan_runtime",
        host="gateway01.ap.prod.aws.tidbcloud.com", port=4000, database="vritan_staging",
    ), private=True)
    assert _mysql_ssl_context(ext_url) is not None

    mig_url = mysql_url(_fixture_url(
        "mysql+pymysql", username="cluster123.vritan_migrator",
        host="gateway01.ap.prod.aws.tidbcloud.com", port=4000, database="vritan_staging",
    ), private=True, migration=True)
    assert mig_url.port == 4000

    for bad in (
        _fixture_url("mysql+pymysql", username="cluster123.root", host="gateway01.ap.prod.aws.tidbcloud.com", port=4000, database="vritan_staging"),
        _fixture_url("mysql+pymysql", username="vritan_runtime", host="localhost", port=3306, database="vritan_staging"),
        _fixture_url("mysql+pymysql", username="vritan_runtime", host="vritan-db.railway.internal", database="vritan_staging", query={"ssl": "false"}),
    ):
        with pytest.raises(RuntimeError, match="Database connection settings"):
            mysql_url(bad, private=True)

    for version in ("11.4.14-MariaDB", "8.0.36", "8.0.11-TiDB-v8.5.0", "8.4.3-0ubuntu0"):
        assert staging_migrate._supported_mysql_family(version) is True
    assert staging_migrate._supported_mysql_family("3.45.0") is False

    # Schema-parity check on duplicate DDL error verifies matching definitions pass and mismatched definitions raise
    eng = sa_create_engine("sqlite:///:memory:")
    with eng.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE sample_tbl (id INTEGER PRIMARY KEY, note VARCHAR(50) NULL)")
        conn.exec_driver_sql("CREATE UNIQUE INDEX ix_sample_note ON sample_tbl (note)")
        staging_migrate._verify_existing_column(conn, "sample_tbl", "note", "VARCHAR(50) NULL")
        staging_migrate._verify_existing_index(conn, "sample_tbl", "ix_sample_note", "note", unique=True)
        with pytest.raises(RuntimeError, match="nullability differs"):
            staging_migrate._verify_existing_column(conn, "sample_tbl", "note", "VARCHAR(50) NOT NULL")
        with pytest.raises(RuntimeError, match="conflicts with intended"):
            staging_migrate._verify_existing_column(conn, "sample_tbl", "note", "VARCHAR(120) NULL")
        with pytest.raises(RuntimeError, match="uniqueness differs"):
            staging_migrate._verify_existing_index(conn, "sample_tbl", "ix_sample_note", "note", unique=False)
    eng.dispose()


def test_private_supabase_storage_abstraction_and_fail_closed_privacy(monkeypatch):
    monkeypatch.setenv("VRITAN_HOSTED", "1")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("STORAGE_PROVIDER", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://syntheticproj.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "synthetic-service-role-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "vritan-private-docs")
    monkeypatch.setenv("DATABASE_URL", _fixture_url(
        "mysql+pymysql", username="vritan_runtime",
        host="db.example.org", port=4000, database="vritan_production",
    ))
    monkeypatch.setenv("MEDILOCKER_JWT_SECRET", "x" * 48)
    monkeypatch.setenv("FRONTEND_URL", "https://vritan.example.org")
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "vritan-staging")
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", "{}")
    monkeypatch.setenv("EMAIL_TRANSPORT", "gmail_api")
    monkeypatch.delenv("S3_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_PATH", raising=False)
    monkeypatch.delenv("VRITAN_UPLOAD_ROOT", raising=False)
    validate_environment()

    objects = {}
    bucket_public = {"value": False}

    class FakeResp:
        def __init__(self, status_code, body=b"", headers=None, json_data=None):
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self.content = body
            self.headers = headers or {}
            self._json = json_data

        def json(self):
            return self._json

        def iter_content(self, chunk_size=65536):
            for i in range(0, len(self.content), chunk_size):
                yield self.content[i:i + chunk_size]

        def close(self):
            pass

    def fake_get(url, headers=None, stream=False, allow_redirects=True, timeout=None):
        assert allow_redirects is False
        assert headers["Authorization"] == "Bearer synthetic-service-role-key"
        if "/bucket/" in url:
            return FakeResp(200, json_data={"id": "vritan-private-docs", "public": bucket_public["value"]})
        key = url.split("/object/vritan-private-docs/", 1)[1]
        if key not in objects:
            return FakeResp(400, json_data={"statusCode": "404", "error": "not_found"})
        data = objects[key]
        if headers.get("Range") == "bytes=0-11":
            return FakeResp(206, body=data[:12], headers={"Content-Range": f"bytes 0-11/{len(data)}"})
        return FakeResp(200, body=data, headers={"Content-Length": str(len(data))})

    def fake_head(url, headers=None, allow_redirects=True, timeout=None):
        key = url.split("/object/vritan-private-docs/", 1)[1]
        if key not in objects:
            return FakeResp(400, json_data={"statusCode": "404", "error": "not_found"})
        return FakeResp(200, headers={"Content-Length": str(len(objects[key]))})

    def fake_post(url, headers=None, data=None, allow_redirects=True, timeout=None):
        key = url.split("/object/vritan-private-docs/", 1)[1]
        objects[key] = data.read()
        return FakeResp(200, json_data={"Key": key})

    def fake_delete(url, headers=None, json=None, allow_redirects=True, timeout=None):
        for k in (json or {}).get("prefixes", []):
            objects.pop(k, None)
        return FakeResp(200, json_data=[])

    monkeypatch.setattr(private_files.requests, "get", fake_get)
    monkeypatch.setattr(private_files.requests, "head", fake_head)
    monkeypatch.setattr(private_files.requests, "post", fake_post)
    monkeypatch.setattr(private_files.requests, "delete", fake_delete)

    private_files.check_storage()
    bucket_public["value"] = True
    with pytest.raises(HTTPException) as err_pub:
        private_files.check_storage()
    assert err_pub.value.status_code == 503
    bucket_public["value"] = False

    pdf = b"%PDF-1.4\nsynthetic supabase payload"
    ref = private_files.store_upload(BytesIO(pdf), ".pdf", "verification_documents")
    resolved = private_files.resolve_upload(ref, "verification_documents")
    private_files.validate_stored_signature(resolved)

    app = FastAPI()

    @app.get("/file")
    def dl():
        return private_files.private_file(resolved, "doc.pdf", attachment=True)

    with TestClient(app) as client:
        out = client.get("/file")
    assert out.status_code == 200 and out.content == pdf
    assert out.headers["cache-control"] == "private, no-store"
    assert "sandbox" in out.headers["content-security-policy"]

    private_files.discard_upload(ref, "verification_documents")
    with pytest.raises(HTTPException) as gone:
        private_files.resolve_upload(ref, "verification_documents")
    assert gone.value.status_code == 404
