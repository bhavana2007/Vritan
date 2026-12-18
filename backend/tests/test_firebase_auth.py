import base64
import inspect
import json
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from types import SimpleNamespace
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import firebase_admin
from firebase_admin import auth

from main import app
from database import Base, get_db
from models import User as UserModel, Patient, Doctor, VerificationState, Admin
import firebase_config
from security import hash_password


@pytest.mark.parametrize("override", [
    {"firebase": {"sign_in_provider": "password"}}, {"email_verified": False},
    {"uid": "different"}, {"aud": "another-project"}, {"iss": "https://securetoken.google.com/another-project"},
])
def test_google_requires_verified_provider_email_uid_and_project(monkeypatch, override):
    app = SimpleNamespace(project_id="identity-test")
    monkeypatch.setattr(firebase_config, "patient_auth_mode", lambda: "firebase")
    monkeypatch.setattr(firebase_config, "initialize_firebase", lambda: app)
    claims = {"aud": app.project_id, "iss": "https://securetoken.google.com/identity-test", "uid": "example-uid",
              "sub": "example-uid", "firebase": {"sign_in_provider": "google.com"}, "email_verified": True,
              "email": "verified@example.com"}

    def verify(_token, *, app, check_revoked):
        assert app.project_id == "identity-test" and check_revoked
        return claims

    monkeypatch.setattr(auth, "verify_id_token", verify)
    assert firebase_config.verify_firebase_google_token("fixture-token") is claims
    claims.update(override)
    with pytest.raises(ValueError):
        firebase_config.verify_firebase_google_token("fixture-token")


# SQLite in-memory test database fixture
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine
)


@pytest.fixture(name="db_session")
def fixture_db_session():
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


def _make_client(asgi_app, peer):
    """Build TestClient with a deterministic client peer across Starlette versions."""
    if "client" in inspect.signature(TestClient.__init__).parameters:
        return TestClient(asgi_app, client=peer)

    async def pinned_client_app(scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            scope = {**scope, "client": peer}
        await asgi_app(scope, receive, send)

    return TestClient(pinned_client_app)


@pytest.fixture(name="client")
def fixture_client(db_session):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with _make_client(app, ("127.0.0.1", 10123)) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def isolated_firebase(monkeypatch):
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_JSON", raising=False)
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_PATH", raising=False)
    monkeypatch.setattr(firebase_admin, "_apps", {})
    monkeypatch.setattr(firebase_config, "_last_init_error", None)
    yield
    for app_instance in list(firebase_admin._apps.values()):
        firebase_admin.delete_app(app_instance)


@pytest.fixture
def service_account_file(tmp_path, isolated_firebase):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    path = tmp_path / "service-account.json"
    path.write_text(json.dumps({
        "type": "service_account",
        "project_id": "vritan-test",
        "private_key_id": "test-key",
        "private_key": pem,
        "client_email": "firebase-test@vritan-test.iam.gserviceaccount.com",
        "token_uri": "https://oauth2.googleapis.com/token",
    }), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Firebase Admin Initialization Tests
# ---------------------------------------------------------------------------


def test_firebase_init_from_file_path(monkeypatch, service_account_file):
    """Test initializing Firebase Admin from an absolute service account file path."""
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_PATH", str(service_account_file))

    app_instance = firebase_config.initialize_firebase(force=True)
    assert app_instance is not None
    assert firebase_config.is_firebase_initialized() is True
    assert app_instance.project_id == "vritan-test"


def test_firebase_init_from_json_env(monkeypatch, service_account_file):
    """Test initializing Firebase Admin from FIREBASE_SERVICE_ACCOUNT_JSON string."""
    raw_json = service_account_file.read_text(encoding="utf-8")
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", raw_json)

    app_instance = firebase_config.initialize_firebase(force=True)
    assert app_instance is not None
    assert firebase_config.is_firebase_initialized() is True
    assert app_instance.project_id == "vritan-test"


def test_firebase_init_from_base64_json_env(monkeypatch, service_account_file):
    """Test initializing Firebase Admin from Base64-encoded FIREBASE_SERVICE_ACCOUNT_JSON."""
    raw_bytes = service_account_file.read_bytes()
    b64_str = base64.b64encode(raw_bytes).decode("utf-8")

    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", b64_str)

    app_instance = firebase_config.initialize_firebase(force=True)
    assert app_instance is not None
    assert firebase_config.is_firebase_initialized() is True
    assert app_instance.project_id == "vritan-test"


def test_firebase_init_duplicate_app_protection(monkeypatch, service_account_file):
    """Ensure calling initialize_firebase multiple times returns the same app without duplicate error."""
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_PATH", str(service_account_file))

    app1 = firebase_config.initialize_firebase()
    app2 = firebase_config.initialize_firebase()
    app3 = firebase_config.initialize_firebase()

    assert app1 is not None
    assert app1 is app2
    assert app2 is app3
    assert app1.project_id == "vritan-test"


def test_firebase_init_missing_credentials(monkeypatch, isolated_firebase):
    """Test graceful handling when no credentials are provided or discoverable."""
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_PATH", "non_existent_path.json")

    # Patch _resolve_service_account_file to return None
    monkeypatch.setattr(firebase_config, "_resolve_service_account_file", lambda p=None: None)

    app_instance = firebase_config.initialize_firebase(force=True)
    assert app_instance is None
    assert firebase_config.is_firebase_initialized() is False


# ---------------------------------------------------------------------------
# Firebase ID Token Verification Tests
# ---------------------------------------------------------------------------


def test_verify_firebase_token_valid(monkeypatch):
    """Test valid Firebase ID token verification."""
    monkeypatch.setattr(firebase_config, "initialize_firebase", lambda: SimpleNamespace(project_id="vritan-test"))
    expected_decoded = {
        "uid": "fb_uid_12345",
        "phone_number": "+919876543210",
        "firebase": {"sign_in_provider": "phone"},
    }
    monkeypatch.setattr(auth, "verify_id_token", lambda token, **kwargs: expected_decoded)

    result = firebase_config.verify_firebase_token("real_jwt_token_abc")
    assert result == expected_decoded
    assert result["uid"] == "fb_uid_12345"
    assert result["phone_number"] == "+919876543210"


def test_verify_firebase_token_expired(monkeypatch):
    """Test expired Firebase ID token raises ValueError."""
    monkeypatch.setattr(firebase_config, "initialize_firebase", lambda: SimpleNamespace(project_id="vritan-test"))

    def mock_expired(token, **kwargs):
        raise auth.ExpiredIdTokenError("Token has expired", None)

    monkeypatch.setattr(auth, "verify_id_token", mock_expired)

    with pytest.raises(ValueError, match="expired"):
        firebase_config.verify_firebase_token("expired_token_123")


def test_verify_firebase_token_invalid(monkeypatch):
    """Test invalid Firebase ID token raises ValueError."""
    monkeypatch.setattr(firebase_config, "initialize_firebase", lambda: SimpleNamespace(project_id="vritan-test"))

    def mock_invalid(token, **kwargs):
        raise auth.InvalidIdTokenError("Invalid token signature")

    monkeypatch.setattr(auth, "verify_id_token", mock_invalid)

    with pytest.raises(ValueError, match="Invalid or revoked"):
        firebase_config.verify_firebase_token("corrupt_token_123")


def test_verify_firebase_token_empty_raises_value_error():
    """Empty or whitespace token must raise ValueError immediately."""
    with pytest.raises(ValueError, match="Invalid phone verification"):
        firebase_config.verify_firebase_token("")

    with pytest.raises(ValueError, match="Invalid phone verification"):
        firebase_config.verify_firebase_token("   ")


def test_verify_firebase_token_uninitialized_raises_runtime_error(monkeypatch):
    """When SDK is uninitialized, verify_firebase_token must raise RuntimeError."""
    monkeypatch.setattr(firebase_config, "is_firebase_initialized", lambda: False)
    monkeypatch.setattr(firebase_config, "initialize_firebase", lambda: None)

    with pytest.raises(RuntimeError, match="currently unavailable"):
        firebase_config.verify_firebase_token("some_token")


# ---------------------------------------------------------------------------
# Patient Firebase Login Endpoint Tests (/login/patient-firebase)
# ---------------------------------------------------------------------------


def test_patient_firebase_login_unavailable_backend_503(client, monkeypatch):
    """When Firebase Admin SDK is uninitialized, POST /login/patient-firebase returns HTTP 503."""
    def mock_verify(token):
        raise RuntimeError("Firebase Admin SDK is not initialized on the backend. Please configure FIREBASE_SERVICE_ACCOUNT_PATH in your .env file.")

    monkeypatch.setattr("routers.auth.verify_firebase_token", mock_verify)

    resp = client.post("/login/patient-firebase", json={
        "firebase_id_token": "some_token",
        "mobile": "9876543210",
    })
    assert resp.status_code == 503
    assert resp.json()["detail"] == "Phone verification is currently unavailable. Please try again."


def test_patient_firebase_login_invalid_token_401(client, monkeypatch):
    """Invalid or expired Firebase token returns HTTP 401."""
    def mock_verify(token):
        raise ValueError("Invalid Firebase ID token: Token is malformed")

    monkeypatch.setattr("routers.auth.verify_firebase_token", mock_verify)

    resp = client.post("/login/patient-firebase", json={
        "firebase_id_token": "malformed_token",
        "mobile": "9876543210",
    })
    assert resp.status_code == 401
    assert "Invalid Firebase ID token" in resp.json()["detail"]


def test_patient_firebase_login_unregistered_returns_404(client, monkeypatch):
    """Valid Firebase token for unknown patient returns HTTP 404 NO_ACCOUNT."""
    mock_token_data = {
        "uid": "new_patient_uid_777",
        "phone_number": "+919876500001",
    }
    monkeypatch.setattr("routers.auth.verify_firebase_token", lambda token: mock_token_data)

    resp = client.post("/login/patient-firebase", json={
        "firebase_id_token": "valid_token_new",
        "mobile": "9876500001",
    })
    assert resp.status_code == 404
    assert resp.json()["detail"] == "NO_ACCOUNT"


@pytest.mark.parametrize("claims", [
    {"uid": "synthetic-email-identity"},
    {"phone_number": "+919876510001"},
    {"uid": "another-verified-identity", "phone_number": "+919876510001"},
])
def test_firebase_login_requires_matching_verified_phone_identity(client, db_session, monkeypatch, claims):
    actor = UserModel(role="patient", phone_number="9876510001", firebase_uid="patient-verified-identity")
    db_session.add(actor)
    db_session.flush()
    db_session.add(Patient(user_id=actor.id, full_name="Synthetic Patient", mobile="9876510001"))
    db_session.commit()
    monkeypatch.setattr("routers.auth.verify_firebase_token", lambda _: claims)
    response = client.post("/login/patient-firebase", json={
        "mobile": "9876510001", "firebase_id_token": "synthetic-provider-token",
    })
    assert response.status_code == 401
    assert "access_token" not in response.json()


def test_firebase_login_preserves_legacy_international_phone_format(client, db_session, monkeypatch):
    actor = UserModel(role="patient", phone_number="+919876510001", firebase_uid="legacy-identity")
    db_session.add(actor)
    db_session.flush()
    db_session.add(Patient(user_id=actor.id, full_name="Synthetic Patient", mobile="+91 9876510001"))
    db_session.commit()
    monkeypatch.setattr("routers.auth.verify_firebase_token", lambda _: {
        "uid": "legacy-identity", "phone_number": "+919876510001",
    })
    result = client.post("/login/patient-firebase", json={
        "mobile": "9876510001", "firebase_id_token": "synthetic-provider-token",
    })
    assert result.status_code == 200 and result.json()["user"]["id"] == actor.id
    db_session.refresh(actor)
    assert actor.phone_number == "+919876510001"


def test_production_disables_development_otp_and_mail_endpoints(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    response = client.post("/send-otp", json={"mobile": "9876510001", "purpose": "register"})
    assert response.status_code == 404
    response = client.post("/verify-otp", json={"mobile": "9876510001", "otp": "000000", "purpose": "register"})
    assert response.status_code == 404
    assert client.post("/test-email").status_code == 404


@pytest.mark.parametrize("app_env", [None, "production", "staging"])
def test_hosted_firebase_requires_the_provider_and_checks_revocation(monkeypatch, app_env):
    if app_env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setattr(firebase_config, "initialize_firebase", lambda: SimpleNamespace(project_id="vritan-test"))

    def reject(id_token, *, app, check_revoked):
        assert check_revoked is True
        raise auth.RevokedIdTokenError(f"details for {id_token}")

    monkeypatch.setattr(auth, "verify_id_token", reject)
    with pytest.raises(ValueError, match="Invalid or revoked") as rejected:
        firebase_config.verify_firebase_token("revoked-provider-token")
    assert "mock_test_" not in str(rejected.value)


def test_patient_firebase_registration_and_login_roundtrip(client, db_session, monkeypatch):
    """Full roundtrip: 404 on unknown -> register -> 200 on login with JWT access token."""
    mock_token_data = {
        "uid": "registered_patient_uid_888",
        "phone_number": "+919876500002",
    }
    monkeypatch.setattr("routers.auth.verify_firebase_token", lambda token: mock_token_data)

    login_payload = {
        "firebase_id_token": "valid_token_roundtrip",
        "mobile": "9876500002",
    }

    # Step 1: Initial login attempt returns 404 NO_ACCOUNT
    resp1 = client.post("/login/patient-firebase", json=login_payload)
    assert resp1.status_code == 404
    assert resp1.json()["detail"] == "NO_ACCOUNT"

    # Step 2: Register patient
    reg_payload = {
        "role": "patient",
        "name": "Aarav Sharma",
        "mobile": "9876500002",
        "firebase_id_token": "valid_token_roundtrip",
        "date_of_birth": "1994-06-20",
        "gender": "Male",
        "consent_status": True,
        "consent_terms": True,
        "consent_privacy": True,
        "consent_medical_storage": True,
        "consent_analytics": True,
    }
    reg_resp = client.post("/register", json=reg_payload)
    assert reg_resp.status_code == 200
    assert "registered successfully" in reg_resp.json()["message"]

    assert reg_resp.json()["access_token"]
    assert client.post("/login/patient-firebase", json=login_payload).status_code == 409
    # A fresh proof can sign in once.
    fresh_login = {**login_payload, "firebase_id_token": "fresh_synthetic_provider_token"}
    login_resp = client.post("/login/patient-firebase", json=fresh_login)
    assert client.post("/login/patient-firebase", json=fresh_login).status_code == 409
    assert login_resp.status_code == 200
    data = login_resp.json()
    assert "access_token" in data
    assert data["user"]["role"] == "patient"
    assert data["user"]["name"] == "Aarav Sharma"
    assert data["user"]["mobile"] == "9876500002"
    assert len(data["user"]["profiles"]) >= 1


def test_patient_firebase_login_links_firebase_uid(client, db_session, monkeypatch):
    """If a patient user exists with phone number but without firebase_uid, login links the uid."""
    # Create user in db with phone number but no firebase_uid
    user = UserModel(
        role="patient",
        phone_number="9876500003",
        firebase_uid=None,
    )
    db_session.add(user)
    db_session.flush()

    patient = Patient(
        user_id=user.id,
        patient_uid="VR-P-TEST-003",
        firebase_uid=None,
        full_name="Priya Patel",
        mobile="9876500003",
        is_primary=True,
    )
    db_session.add(patient)
    db_session.commit()

    # Login with Firebase token containing the uid
    mock_token_data = {
        "uid": "firebase_uid_priya_123",
        "phone_number": "+919876500003",
    }
    monkeypatch.setattr("routers.auth.verify_firebase_token", lambda token: mock_token_data)

    resp = client.post("/login/patient-firebase", json={
        "firebase_id_token": "token_for_priya",
        "mobile": "9876500003",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["user"]["name"] == "Priya Patel"

    # Verify db was updated with the linked firebase_uid
    db_session.refresh(user)
    db_session.refresh(patient)
    assert user.firebase_uid == "firebase_uid_priya_123"
    assert patient.firebase_uid == "firebase_uid_priya_123"


# ---------------------------------------------------------------------------
# Existing Stakeholder Authentication Tests (Doctor, Hospital, Admin)
# ---------------------------------------------------------------------------


def test_doctor_login_still_works(client, db_session):
    """Confirm doctor password authentication remains functional."""
    doctor_user = UserModel(
        role="doctor",
        password=hash_password("DoctorSecret123!"),
    )
    db_session.add(doctor_user)
    db_session.flush()

    doc = Doctor(
        user_id=doctor_user.id,
        full_name="Dr. Sameer Khan",
        email="doctor.test@example.com",
        phone="9876500099",
        medical_license_number="LIC-12345",
        specialization="Cardiology",
        hospital="City Hospital",
        verification_status=VerificationState.APPROVED.value,
        is_verified=True,
    )
    db_session.add(doc)
    db_session.commit()

    resp = client.post("/login/doctor", json={
        "identifier": "doctor.test@example.com",
        "password": "DoctorSecret123!",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["user"]["role"] == "doctor"
    assert data["user"]["name"] == "Dr. Sameer Khan"


def test_admin_login_still_works(client, db_session):
    """Confirm super admin authentication remains functional."""
    admin_account = Admin(
        email="admin.vritan@example.com",
        password=hash_password("AdminSecurePass999!"),
        is_active=True,
    )
    db_session.add(admin_account)
    db_session.commit()

    resp = client.post("/admin/login", json={
        "identifier": "admin.vritan@example.com",
        "password": "AdminSecurePass999!",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["user"]["email"] == "admin.vritan@example.com"



def test_availability_refuses_missing_credentials_without_sending_a_code(client, monkeypatch, isolated_firebase):
    monkeypatch.setenv("VRITAN_PATIENT_AUTH_MODE", "firebase")
    response = client.post("/auth/patient/availability", json={"phone": "+919876500001"})
    assert response.status_code == 503 and "No code was requested" in response.json()["detail"]


def test_local_firebase_phone_requires_both_allowlists(monkeypatch):
    phone = "+919999000001"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("VRITAN_FIREBASE_TEST_ONLY", "1")
    monkeypatch.setenv("FIREBASE_TEST_PHONE_NUMBERS", phone)
    fixtures = {}

    class ProjectConfig:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def get(self, url, *, timeout, allow_redirects):
            assert url.endswith("/projects/isolated-staging/config") and timeout and not allow_redirects
            return SimpleNamespace(status_code=200, json=lambda: {
                "signIn": {"phoneNumber": {"enabled": True, "testPhoneNumbers": fixtures}},
            })

    monkeypatch.setattr(firebase_config, "AuthorizedSession", lambda _: ProjectConfig())
    app = SimpleNamespace(project_id="isolated-staging", credential=SimpleNamespace(get_credential=lambda: None))
    with pytest.raises(ValueError, match="not configured"):
        firebase_config.validate_test_phone(phone, app)
    fixtures[phone] = "unused-test-placeholder"
    firebase_config.validate_test_phone(phone, app)
    with pytest.raises(ValueError, match="configured fictional"):
        firebase_config.validate_test_phone("+919999000002", app)
    monkeypatch.setenv("APP_ENV", "staging")
    with pytest.raises(RuntimeError, match="unavailable"):
        firebase_config.validate_test_phone(phone, app)


def test_online_project_mismatch_fails_closed(monkeypatch, service_account_file):
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_PATH", str(service_account_file))
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "another-synthetic-project")
    assert firebase_config.initialize_firebase() is None


def test_offline_fixture_is_explicit_and_cannot_enter_hosted_auth(client, monkeypatch):
    phone = "+12025550147"
    code = "456789"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("VRITAN_PATIENT_AUTH_MODE", "offline")
    monkeypatch.setenv("VRITAN_OFFLINE_PATIENT_KEY", "synthetic-test-signing-key-for-otp-only")
    monkeypatch.setenv("VRITAN_OFFLINE_PATIENT_CODE", code)
    assert client.post("/auth/patient/availability", json={"phone": phone}).json() == {"mode": "offline"}
    assert client.post("/auth/patient/availability", json={"phone": "+919876500001"}).status_code == 422
    assert client.post("/auth/patient/offline", json={"phone": phone, "code": "000000"}).status_code == 401
    proof = client.post("/auth/patient/offline", json={"phone": phone, "code": code}).json()["verification_token"]
    assert firebase_config.verify_firebase_token(proof)["phone_number"] == phone
    wrong_phone = {"mobile": "12025550148", "firebase_id_token": proof}
    assert client.post("/login/patient-firebase", json=wrong_phone).status_code == 401
    with pytest.raises(ValueError):
        firebase_config.verify_firebase_token(proof[:-2] + "zz")
    with pytest.raises(ValueError):
        firebase_config.verify_firebase_token("mock_token_9876500001")
    monkeypatch.setenv("APP_ENV", "production")
    assert client.post("/auth/patient/offline", json={"phone": phone, "code": code}).status_code == 404
    with pytest.raises(RuntimeError):
        firebase_config.verify_firebase_token(proof)
