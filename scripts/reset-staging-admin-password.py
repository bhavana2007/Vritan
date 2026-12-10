"""Reset one administrator in the running, local staging SQLite sandbox."""

import hmac
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def run(payload):
    database_path = Path(payload["database"]).resolve(strict=True)
    port = int(payload["port"])
    identifier = payload["email"].strip().lower()
    password = payload["password"]
    confirmation = payload["confirmation"]
    if (database_path.name != "test_vritan.db" or not database_path.parent.name.startswith("Vritan-Manual-Test-")
            or (database_path.parent / ".env").exists() or not 1024 <= port <= 65535):
        return "invalid_target"
    with database_path.open("rb") as source:
        if source.read(16) != b"SQLite format 3\x00":
            return "invalid_target"
    if not hmac.compare_digest(password.encode("utf-8"), confirmation.encode("utf-8")):
        return "mismatch"
    if not 8 <= len(password) <= 128:
        return "length"

    opener = build_opener(ProxyHandler({}), NoRedirect())
    origin = f"http://127.0.0.1:{port}"

    def request(path, body=None, bearer=None):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        try:
            with opener.open(Request(origin + path, data=data, headers=headers), timeout=10) as response:
                return response.status, json.loads(response.read(65536))
        except HTTPError as exc:
            exc.close()
            return exc.code, {}

    try:
        health, _ = request("/health")
        ready, _ = request("/ready")
        status, capabilities = request("/public/staging-capabilities")
        if (health, ready, status) != (200, 200, 200) or capabilities.get("full_staging") is not True:
            return "not_ready"
    except (OSError, ValueError):
        return "not_ready"

    os.environ.pop("RAILWAY_ENVIRONMENT_ID", None)
    os.environ.pop("VRITAN_HOSTED", None)
    os.environ["APP_ENV"] = "test"
    os.environ["VRITAN_MANUAL_SQLITE"] = str(database_path)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

    from sqlalchemy import select
    from database import SessionLocal, engine
    from models import Admin
    from security import DEVELOPMENT_ADMIN_PASSWORD, hash_password, session_time_us, verify_password
    from services.audit_service import log_privacy_event
    from services.governance import ADMIN_PASSWORD_RESET_EVENT

    if password == DEVELOPMENT_ADMIN_PASSWORD:
        return "default_password"
    if engine.dialect.name != "sqlite" or Path(engine.url.database).resolve() != database_path:
        return "invalid_target"
    updated_hash = hash_password(password)
    with SessionLocal.begin() as db:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        admin = db.scalar(select(Admin).where(Admin.email == identifier, Admin.is_active.is_(True)))
        if admin is None:
            return "unknown_admin"
        if verify_password(password, admin.password):
            return "unchanged"
        admin_id = admin.id
        admin.password = updated_hash
        log_privacy_event(
            db, actor_id=admin_id, actor_role="admin", resource="administrator_account",
            resource_id=admin_id, action=ADMIN_PASSWORD_RESET_EVENT,
            reason="local_staging_recovery", session_cutoff_us=session_time_us(), commit=False,
        )

    try:
        status, login = request("/admin/login", {"identifier": identifier, "password": password})
        profile = login.get("user") or {}
        if status != 200 or profile.get("id") != admin_id or profile.get("role") != "admin":
            return "login_unverified"
        status, policy = request("/admin/governance/email-policy", bearer=login["access_token"])
        if status != 200 or "policy" not in policy:
            return "policy_unverified"
    except (KeyError, OSError, TypeError, ValueError):
        return "verification_unavailable"
    return "verified"


if __name__ == "__main__":
    try:
        result = run(json.loads(sys.stdin.buffer.read(16384)))
    except Exception:
        result = "failed"
    print(result)
    sys.exit(0 if result == "verified" else 1)
