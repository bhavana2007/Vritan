"""Firebase patient identity verification and explicitly isolated offline fixtures."""

import base64
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
from secrets import compare_digest, token_urlsafe
import threading

import firebase_admin
import jwt
from firebase_admin import auth, credentials, exceptions
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from requests import RequestException
from settings import app_environment, hosted

logger = logging.getLogger("vritan.firebase")
_init_lock = threading.Lock()
_last_init_error: str | None = None
_OFFLINE_ISSUER = "vritan-isolated-patient-test"
_OFFLINE_PHONE = re.compile(r"\+120255501[0-9]{2}")
_LOCAL_FIREBASE_TEST_PHONE = re.compile(r"(?:\+120255501[0-9]{2}|\+91[6-9][0-9]{9})")


def _parse_service_account_json(raw_json: str) -> dict:
    cleaned = raw_json.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
        cleaned = cleaned[1:-1].strip()
    try:
        data = json.loads(cleaned)
    except ValueError:
        try:
            data = json.loads(base64.b64decode(cleaned, validate=True))
        except ValueError:
            raise ValueError("Invalid Firebase service account configuration") from None
    if not isinstance(data, dict):
        raise ValueError("Invalid Firebase service account configuration")
    if isinstance(data.get("private_key"), str):
        data["private_key"] = data["private_key"].replace("\\n", "\n")
    return data


def _resolve_service_account_file(path_str: str | None = None) -> Path | None:
    if not path_str or not path_str.strip():
        return None
    path = Path(path_str.strip().strip("'\"")).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parent / path
    return path if path.is_file() else None


def patient_auth_mode() -> str:
    mode = os.environ.get("VRITAN_PATIENT_AUTH_MODE", "firebase").strip().lower()
    if mode == "firebase":
        return mode
    if mode == "offline" and app_environment() == "test" and not hosted():
        from database import engine
        key = os.getenv("VRITAN_OFFLINE_PATIENT_KEY", "")
        code = os.getenv("VRITAN_OFFLINE_PATIENT_CODE", "")
        if engine.dialect.name == "sqlite" and len(key.encode()) >= 32 and re.fullmatch(r"[0-9]{6}", code):
            return mode
    raise RuntimeError("Patient phone authentication configuration is unavailable")


def validate_test_phone(phone: str, app: firebase_admin.App) -> None:
    if os.getenv("VRITAN_FIREBASE_TEST_ONLY") != "1":
        return
    if app_environment() != "test" or hosted():
        raise RuntimeError("Local Firebase test settings are unavailable")
    allowed = {number.strip() for number in os.getenv("FIREBASE_TEST_PHONE_NUMBERS", "").split(",")}
    if not _LOCAL_FIREBASE_TEST_PHONE.fullmatch(phone) or phone not in allowed:
        raise ValueError("Use a configured fictional test phone number")

    # The local allowlist specifies which fixtures may be used. Google must still
    # list the number as a test fixture before the browser requests a code.
    try:
        with AuthorizedSession(app.credential.get_credential()) as session:
            config = session.get(
                f"https://identitytoolkit.googleapis.com/admin/v2/projects/{app.project_id}/config",
                timeout=8, allow_redirects=False,
            )
        if config.status_code != 200:
            raise RuntimeError("Could not confirm Firebase test settings")
        phone_settings = config.json().get("signIn", {}).get("phoneNumber", {})
    except (GoogleAuthError, RequestException, ValueError, AttributeError):
        raise RuntimeError("Could not confirm Firebase test settings") from None
    fixtures = phone_settings.get("testPhoneNumbers", {}) if isinstance(phone_settings, dict) else {}
    if not isinstance(fixtures, dict) or phone not in fixtures or phone_settings.get("enabled") is not True:
        raise ValueError("This number is not configured as a Firebase test phone")


def is_firebase_initialized() -> bool:
    try:
        firebase_admin.get_app()
    except ValueError:
        return False
    return True


def initialize_firebase(force: bool = False) -> firebase_admin.App | None:
    global _last_init_error
    with _init_lock:
        _last_init_error = None
        try:
            if patient_auth_mode() != "firebase" or os.getenv("FIREBASE_AUTH_EMULATOR_HOST"):
                raise RuntimeError("Firebase provider configuration is unavailable")
            desired_project = os.getenv("FIREBASE_PROJECT_ID", "").strip()
            if os.getenv("VRITAN_FIREBASE_TEST_ONLY") == "1" and not desired_project:
                raise RuntimeError("A dedicated Firebase test project is required")
            if is_firebase_initialized():
                app = firebase_admin.get_app()
                if desired_project and app.project_id != desired_project:
                    raise ValueError("Firebase project mismatch")
                return app
            raw = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
            path = os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH")
            if raw and path:
                raise ValueError("Configure one Firebase credential source")
            resolved = _resolve_service_account_file(path) if not raw else None
            if not raw and not resolved:
                _last_init_error = "Firebase Admin credentials are missing"
                return None
            data = _parse_service_account_json(raw if raw else resolved.read_text(encoding="utf-8-sig"))
            project = data.get("project_id")
            if not project or (desired_project and desired_project != project):
                raise ValueError("Firebase project mismatch")
            if hosted() and (not raw or not desired_project or data.get("token_uri") != "https://oauth2.googleapis.com/token"):
                raise ValueError("Hosted Firebase requires a Google service account from the configured project")
            return firebase_admin.initialize_app(credentials.Certificate(data), {"projectId": project})
        except Exception as error:
            _last_init_error = "Firebase configuration is invalid or the project does not match"
            logger.warning("Firebase Admin initialization failed (%s)", type(error).__name__)
            return None


def issue_offline_phone_token(phone: str, code: str) -> str:
    if patient_auth_mode() != "offline":
        raise ValueError("Offline authentication is unavailable")
    if (not _OFFLINE_PHONE.fullmatch(phone) or not re.fullmatch(r"[0-9]{6}", code)
            or not compare_digest(code, os.environ["VRITAN_OFFLINE_PATIENT_CODE"])):
        raise ValueError("Invalid synthetic phone or verification code")
    now = datetime.now(timezone.utc)
    fields = {"iss": _OFFLINE_ISSUER, "sub": f"offline:{phone}", "phone_number": phone,
              "exp": now + timedelta(minutes=15), "iat": now, "jti": token_urlsafe(24)}
    return jwt.encode(fields, os.environ["VRITAN_OFFLINE_PATIENT_KEY"], algorithm="HS256")


def verify_firebase_token(id_token: str | None) -> dict:
    if not isinstance(id_token, str) or not id_token.strip() or id_token.startswith("mock_"):
        raise ValueError("Invalid phone verification credential")
    mode = patient_auth_mode()
    if mode == "offline":
        try:
            fields = jwt.decode(id_token, os.environ["VRITAN_OFFLINE_PATIENT_KEY"], algorithms=["HS256"],
                                issuer=_OFFLINE_ISSUER, options={"require": ["exp", "iat", "sub", "jti"]})
        except jwt.InvalidTokenError:
            raise ValueError("Invalid or expired test verification credential") from None
        return {**fields, "uid": fields["sub"], "firebase": {"sign_in_provider": "phone"}}

    app = initialize_firebase()
    if app is None:
        raise RuntimeError("Patient phone authentication is currently unavailable")
    try:
        fields = auth.verify_id_token(id_token, app=app, check_revoked=True)
    except auth.ExpiredIdTokenError:
        raise ValueError("Phone verification expired. Request a new code.") from None
    except (auth.RevokedIdTokenError, auth.InvalidIdTokenError, auth.UserDisabledError, auth.UserNotFoundError, ValueError):
        raise ValueError("Invalid or revoked phone verification credential") from None
    except exceptions.FirebaseError:
        raise RuntimeError("The phone verification provider is temporarily unavailable") from None
    if (fields.get("firebase") or {}).get("sign_in_provider") != "phone":
        raise ValueError("A verified phone sign-in is required")
    validate_test_phone(fields.get("phone_number") or "", app)
    return fields


def verify_firebase_google_token(id_token: str | None) -> dict:
    """Verify a Firebase ID token from a Google sign-in on the configured project."""
    if not isinstance(id_token, str) or not id_token.strip() or id_token.startswith("mock_"):
        raise ValueError("Invalid Google verification credential")
    mode = patient_auth_mode()
    if mode != "firebase":
        raise RuntimeError("Google sign-in requires Firebase authentication")

    app = initialize_firebase()
    if app is None:
        raise RuntimeError("Google authentication is currently unavailable")
    try:
        fields = auth.verify_id_token(id_token, app=app, check_revoked=True)
    except auth.ExpiredIdTokenError:
        raise ValueError("Google session expired. Please sign in again.") from None
    except (auth.RevokedIdTokenError, auth.InvalidIdTokenError, auth.UserDisabledError, auth.UserNotFoundError, ValueError):
        raise ValueError("Invalid or revoked Google verification credential") from None
    except exceptions.FirebaseError:
        raise RuntimeError("The authentication provider is temporarily unavailable") from None

    provider = (fields.get("firebase") or {}).get("sign_in_provider")
    if provider != "google.com":
        raise ValueError("A verified Google sign-in is required")
    if fields.get("aud") != app.project_id or fields.get("iss") != f"https://securetoken.google.com/{app.project_id}":
        raise ValueError("The Google credential belongs to a different Firebase project")
    email, uid = fields.get("email"), fields.get("uid")
    if (not isinstance(uid, str) or not uid.strip() or len(uid) > 128 or fields.get("sub") != uid
            or not isinstance(email, str) or not email.strip() or fields.get("email_verified") is not True):
        raise ValueError("A verified Google email identity is required")
    return fields
