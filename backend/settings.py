import os
import re
from urllib.parse import urlsplit

from dotenv import load_dotenv


if not os.getenv("RAILWAY_ENVIRONMENT_ID") and os.getenv("VRITAN_HOSTED") != "1":
    if os.getenv("APP_ENV", "").strip().lower() not in {"staging", "production", "test"}:
        load_dotenv()


def app_environment() -> str:
    mode = os.getenv("APP_ENV", "").strip().lower()
    return "development" if mode == "dev" else mode


def hosted() -> bool:
    return app_environment() in {"staging", "production"} or bool(
        os.getenv("RAILWAY_ENVIRONMENT_ID") or os.getenv("VRITAN_HOSTED") == "1"
    )


def full_staging_enabled() -> bool:
    return app_environment() == "staging" or os.getenv("VRITAN_FULL_STAGING") == "1"


def local_development() -> bool:
    return not hosted() and app_environment() in {"development", "test"}


def local_debug(*args, **kwargs):
    if not hosted():
        print(*args, **kwargs)


def allowed_origins() -> list[str]:
    frontend = os.getenv("FRONTEND_URL", "").strip().rstrip("/")
    if hosted() or app_environment() == "local":
        return [frontend] if frontend else []
    origins = [f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (5173, 3000)]
    if frontend:
        origins.append(frontend)
    return list(dict.fromkeys(origins))


def https_origin(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == "https" and parsed.hostname is not None
                and re.search(r"\.[a-z][a-z0-9-]*$", parsed.hostname) is not None
                and not parsed.hostname.endswith((".local", ".internal", ".localhost"))
                and parsed.username is None and parsed.port in {None, 443}
                and not any((parsed.path, parsed.query, parsed.fragment)))
    except ValueError:
        return False


def https_endpoint(value: str) -> bool:
    """Validate an HTTPS service URL that may include a base API path (e.g. Supabase Storage)."""
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == "https" and parsed.hostname is not None
                and re.search(r"\.[a-z][a-z0-9-]*$", parsed.hostname) is not None
                and not parsed.hostname.endswith((".local", ".internal", ".localhost"))
                and parsed.username is None and parsed.port in {None, 443}
                and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


def storage_provider() -> str:
    explicit = os.getenv("STORAGE_PROVIDER", "").strip().lower()
    if explicit:
        return explicit
    if os.getenv("SUPABASE_URL", "").strip() and not os.getenv("S3_ENDPOINT_URL", "").strip():
        return "supabase"
    return "s3"


def configured_values(name: str) -> set[str]:
    return {value.strip() for value in os.getenv(name, "").split(",") if value.strip()}


def validate_environment():
    mode = app_environment()
    if mode not in {"development", "test", "local", "staging", "production"}:
        raise RuntimeError("Set APP_ENV to a supported application environment")
    if os.getenv("EMAIL_POLICY_MODE", "").strip().lower() not in {"", "strict"}:
        raise RuntimeError("EMAIL_POLICY_MODE accepts strict; other modes are managed in System Health")
    if not hosted():
        return
    if mode not in {"staging", "production"}:
        raise RuntimeError("Hosted services require APP_ENV=staging or production")
    provider = storage_provider()
    if provider not in {"s3", "supabase"}:
        raise RuntimeError("STORAGE_PROVIDER must be s3 or supabase")
    storage_required = (
        ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_STORAGE_BUCKET")
        if provider == "supabase"
        else ("S3_ENDPOINT_URL", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY")
    )
    required = ("DATABASE_URL", "MEDILOCKER_JWT_SECRET", "FRONTEND_URL", "FIREBASE_PROJECT_ID",
                "FIREBASE_SERVICE_ACCOUNT_JSON", *storage_required)
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        raise RuntimeError("Missing hosted configuration: " + ", ".join(missing))
    storage_url = os.getenv("SUPABASE_URL" if provider == "supabase" else "S3_ENDPOINT_URL", "").rstrip("/")
    if not https_origin(allowed_origins()[0]) or not https_endpoint(storage_url):
        raise RuntimeError("FRONTEND_URL and private storage URL must use HTTPS")
    if any(os.getenv(name) for name in ("FIREBASE_AUTH_EMULATOR_HOST", "FIREBASE_SERVICE_ACCOUNT_PATH",
                                        "VRITAN_UPLOAD_ROOT")):
        raise RuntimeError("Hosted configuration contains local or unsupported credential settings")
    transport = os.getenv("EMAIL_TRANSPORT", "").strip().lower()
    if transport not in {"", "smtp", "mailtrap_sandbox", "resend", "brevo", "gmail_api"} or (
        mode == "production" and transport == "mailtrap_sandbox"
    ):
        raise RuntimeError("Invalid EMAIL_TRANSPORT for the hosted environment")
    if os.getenv("DEV_MODE", "").lower() == "true":
        raise RuntimeError("DEV_MODE must be disabled on hosted services")
    if os.getenv("VRITAN_PATIENT_AUTH_MODE", "firebase").strip().lower() != "firebase":
        raise RuntimeError("Hosted services require real Firebase verification")
    if provider == "s3" and os.getenv("S3_ADDRESSING_STYLE", "path") not in {"path", "virtual"}:
        raise RuntimeError("S3_ADDRESSING_STYLE must be path or virtual")
    if mode == "staging":
        phones = configured_values("STAGING_TEST_PHONES")
        codes = configured_values("STAGING_ENROLLMENT_CODES")
        if not phones or any(not re.fullmatch(r"\+120255501[0-9]{2}", phone) for phone in phones):
            raise RuntimeError("STAGING_TEST_PHONES must list staging Firebase fictional numbers")
        if not codes or any(not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", code) for code in codes):
            raise RuntimeError("STAGING_ENROLLMENT_CODES must contain random tester codes")
        digests = configured_values("STAGING_AI_OCR_DOCUMENT_SHA256")
        if any(not re.fullmatch(r"[a-f0-9]{64}", digest) for digest in digests):
            raise RuntimeError("STAGING_AI_OCR_DOCUMENT_SHA256 requires lowercase SHA-256 digests")


def upload_workspace():
    from pathlib import Path
    from tempfile import gettempdir

    if hosted():
        return Path(gettempdir()) / "vritan-uploads"
    if app_environment() == "test":
        if os.getenv("VRITAN_MANUAL_SQLITE"):
            return Path(os.environ["VRITAN_MANUAL_SQLITE"]).resolve().parent / "uploads"
        return Path(os.getenv("VRITAN_UPLOAD_ROOT") or gettempdir()) / f"vritan-test-uploads-{os.getpid()}"
    return Path(__file__).resolve().parent / "uploads"
