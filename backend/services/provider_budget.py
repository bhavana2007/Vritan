from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import logging
import os
import re
from typing import Optional

from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from database import engine
from settings import app_environment, configured_values, full_staging_enabled, hosted

logger = logging.getLogger(__name__)
DAILY_LIMITS = {"gemini": 40, "ocr": 20, "email": 10}
EMAIL_MONTHLY_LIMIT = 45
approved_document = ContextVar("approved_staging_document", default=False)

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


def isolated_provider_test() -> bool:
    return app_environment() == "test" and bool(os.getenv("VRITAN_MANUAL_SQLITE"))


def _redact_error_text(value: str) -> str:
    text_val = (value or "").strip()
    if not text_val:
        return ""
    text_val = re.sub(r"(AIza[0-9A-Za-z_-]{10,}|K[0-9A-Za-z]{8,}|Bearer\s+[A-Za-z0-9._-]+)", "[REDACTED]", text_val)
    return text_val[:480]


def ensure_provider_tables(conn=None) -> bool:
    """Create staging provider governance/usage tables idempotently for SQLite or MySQL."""
    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS vritan_provider_usage (
            provider VARCHAR(64) NOT NULL,
            period DATE NOT NULL,
            used INT NOT NULL DEFAULT 0,
            PRIMARY KEY (provider, period)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS vritan_approved_documents (
            sha256 VARCHAR(64) PRIMARY KEY,
            label VARCHAR(255),
            approved_by VARCHAR(255),
            source VARCHAR(64) NOT NULL DEFAULT 'admin',
            created_at DATETIME NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS vritan_staging_policies (
            policy_key VARCHAR(64) PRIMARY KEY,
            policy_value VARCHAR(255) NOT NULL,
            updated_by VARCHAR(255),
            updated_at DATETIME NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS vritan_allowed_test_recipients (
            email VARCHAR(255) PRIMARY KEY,
            label VARCHAR(255),
            added_by VARCHAR(255),
            created_at DATETIME NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS vritan_allowed_email_domains (
            domain VARCHAR(253) PRIMARY KEY,
            added_by VARCHAR(255) NOT NULL,
            created_at DATETIME NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS vritan_integration_events (
            service VARCHAR(64) PRIMARY KEY,
            last_status VARCHAR(32) NOT NULL,
            last_operation VARCHAR(128),
            last_success_at DATETIME,
            last_error_at DATETIME,
            last_error VARCHAR(500),
            updated_at DATETIME NOT NULL
        )
        """,
    ]
    try:
        # Migration installs these tables for hosted runtime users with DML-only grants.
        # Isolated SQLite fixtures can provision absent tables without altering existing data.
        if conn is not None:
            if hosted():
                return {stmt.split()[5] for stmt in ddl_statements} <= set(inspect(conn).get_table_names())
            for stmt in ddl_statements:
                conn.execute(text(stmt))
            return True
        with engine.begin() as connection:
            return ensure_provider_tables(connection)
    except SQLAlchemyError as exc:
        logger.warning("Could not ensure staging provider tables: %s", exc)
        return False


def _upsert_sql(dialect_name: str, table: str, key_cols: list[str], all_cols: list[str], update_cols: list[str]) -> str:
    placeholders = ", ".join(f":{col}" for col in all_cols)
    cols_sql = ", ".join(all_cols)
    if dialect_name == "sqlite":
        conflict = ", ".join(key_cols)
        if not update_cols:
            return f"INSERT OR IGNORE INTO {table} ({cols_sql}) VALUES ({placeholders})"
        updates = ", ".join(f"{col} = excluded.{col}" for col in update_cols)
        return f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders}) ON CONFLICT({conflict}) DO UPDATE SET {updates}"
    if not update_cols:
        first = key_cols[0]
        return f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {first} = {first}"
    updates = ", ".join(f"{col} = VALUES({col})" for col in update_cols)
    return f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {updates}"


def get_document_policy() -> dict:
    """Return current staging document processing approval policy."""
    default_allow_attested = True if full_staging_enabled() else False
    policy = {
        "allow_attested_uploads": default_allow_attested,
        "require_hash_only": False,
    }
    try:
        ensure_provider_tables()
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT policy_key, policy_value FROM vritan_staging_policies WHERE policy_key IN ('allow_attested_uploads', 'require_hash_only')")
            ).fetchall()
        for key, val in rows:
            if key in policy:
                policy[key] = str(val).strip().lower() in {"1", "true", "yes", "on"}
    except SQLAlchemyError:
        pass
    return policy


def set_document_policy(*, allow_attested_uploads: bool, require_hash_only: bool, updated_by: str = "admin") -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ensure_provider_tables()
    with engine.begin() as conn:
        for key, val in (
            ("allow_attested_uploads", "1" if allow_attested_uploads else "0"),
            ("require_hash_only", "1" if require_hash_only else "0"),
        ):
            sql = _upsert_sql(
                conn.dialect.name,
                "vritan_staging_policies",
                ["policy_key"],
                ["policy_key", "policy_value", "updated_by", "updated_at"],
                ["policy_value", "updated_by", "updated_at"],
            )
            conn.execute(
                text(sql),
                {"policy_key": key, "policy_value": val, "updated_by": updated_by, "updated_at": now},
            )
    return get_document_policy()


def approve_document_hash(sha256: str, *, label: Optional[str] = None, approved_by: str = "admin", source: str = "admin") -> bool:
    digest = (sha256 or "").strip().lower()
    if not _SHA256_RE.match(digest):
        raise ValueError("Document digest must be a 64-character lowercase SHA-256 hex string")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if not ensure_provider_tables():
        return False
    try:
        with engine.begin() as conn:
            sql = _upsert_sql(
                conn.dialect.name,
                "vritan_approved_documents",
                ["sha256"],
                ["sha256", "label", "approved_by", "source", "created_at"],
                ["label", "approved_by", "source"],
            )
            conn.execute(
                text(sql),
                {
                    "sha256": digest,
                    "label": (label or "Approved test document")[:255],
                    "approved_by": (approved_by or "admin")[:255],
                    "source": (source or "admin")[:64],
                    "created_at": now,
                },
            )
        return True
    except SQLAlchemyError as exc:
        logger.warning("Failed to record approved document hash: %s", exc)
        return False


def revoke_document_hash(sha256: str) -> bool:
    digest = (sha256 or "").strip().lower()
    ensure_provider_tables()
    try:
        with engine.begin() as conn:
            res = conn.execute(text("DELETE FROM vritan_approved_documents WHERE sha256 = :sha"), {"sha": digest})
            return res.rowcount > 0
    except SQLAlchemyError:
        return False


def is_document_hash_approved(sha256: str) -> bool:
    digest = (sha256 or "").strip().lower()
    if not digest:
        return False
    env_hashes = configured_values("VRITAN_SYNTHETIC_DOCUMENT_SHA256") | configured_values("STAGING_AI_OCR_DOCUMENT_SHA256")
    if digest in {h.lower() for h in env_hashes}:
        return True
    if not full_staging_enabled():
        return False
    try:
        ensure_provider_tables()
        with engine.connect() as conn:
            row = conn.execute(text("SELECT 1 FROM vritan_approved_documents WHERE sha256 = :sha"), {"sha": digest}).fetchone()
            return row is not None
    except SQLAlchemyError:
        return False


def list_approved_documents() -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    try:
        ensure_provider_tables()
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT sha256, label, approved_by, source, created_at FROM vritan_approved_documents ORDER BY created_at DESC LIMIT 100")
            ).fetchall()
        for sha, label, approved_by, source, created_at in rows:
            seen.add(sha)
            items.append(
                {
                    "sha256": sha,
                    "label": label or "",
                    "approved_by": approved_by or "",
                    "source": source or "admin",
                    "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or ""),
                }
            )
    except SQLAlchemyError:
        pass
    for env_hash in sorted(configured_values("VRITAN_SYNTHETIC_DOCUMENT_SHA256") | configured_values("STAGING_AI_OCR_DOCUMENT_SHA256")):
        low = env_hash.lower()
        if low not in seen:
            items.append(
                {
                    "sha256": low,
                    "label": "Static environment allowlist",
                    "approved_by": "env_config",
                    "source": "environment",
                    "created_at": "",
                }
            )
    return items


@contextmanager
def allow_staging_document(path, *, attested: bool = False, actor: Optional[str] = None, label: Optional[str] = None):
    if app_environment() != "staging" and not isolated_provider_test() and not full_staging_enabled():
        yield
        return

    with path.open("rb") as source:
        sha256 = hashlib.file_digest(source, "sha256").hexdigest().lower()

    # Preserve strict isolated test semantics when full staging mode is not active.
    if isolated_provider_test() and not full_staging_enabled():
        is_allowed = sha256 in {h.lower() for h in configured_values("VRITAN_SYNTHETIC_DOCUMENT_SHA256")}
        marker = approved_document.set(is_allowed)
        try:
            yield
        finally:
            approved_document.reset(marker)
        return

    is_allowed = is_document_hash_approved(sha256)
    if not is_allowed and attested:
        policy = get_document_policy()
        if policy.get("allow_attested_uploads") and not policy.get("require_hash_only"):
            is_allowed = True
            approve_document_hash(
                sha256,
                label=label or getattr(path, "name", "Attested synthetic/de-identified document"),
                approved_by=actor or "owner_attested_upload",
                source="user_attested",
            )

    marker = approved_document.set(is_allowed)
    try:
        yield
    finally:
        approved_document.reset(marker)


def _ai_ocr_explicitly_disabled() -> bool:
    if os.getenv("STAGING_ENABLE_AI_OCR") == "0":
        return True
    if os.getenv("VRITAN_SYNTHETIC_PROVIDERS") == "0":
        return True
    return False


def document_provider_enabled() -> bool:
    if isolated_provider_test() and not full_staging_enabled():
        return os.getenv("VRITAN_SYNTHETIC_PROVIDERS") == "1" and approved_document.get()
    if full_staging_enabled():
        return (not _ai_ocr_explicitly_disabled()) and approved_document.get()
    return True


def provider_block_reason(provider: str, *, document: bool = False) -> str | None:
    """Return why a provider call is disallowed before quota tracking, or None if allowed."""
    if isolated_provider_test() and not full_staging_enabled():
        if provider not in {"gemini", "ocr"} or os.getenv("VRITAN_SYNTHETIC_PROVIDERS") != "1":
            return "providers_disabled"
        if document and not approved_document.get():
            return "unapproved_document"
        return None
    if full_staging_enabled():
        if provider in {"gemini", "ocr"} and _ai_ocr_explicitly_disabled():
            return "providers_disabled"
        if provider == "email" and os.getenv("STAGING_ENABLE_EMAIL") == "0":
            return "providers_disabled"
        if document and not approved_document.get():
            return "unapproved_document"
        return None
    if not hosted():
        return None
    if app_environment() == "staging" and provider in {"gemini", "ocr"}:
        if _ai_ocr_explicitly_disabled():
            return "providers_disabled"
        if document and not approved_document.get():
            return "unapproved_document"
    return None


def record_integration_event(service: str, status: str, *, operation: str = "", error: str = "") -> None:
    """Persist last integration status and redacted diagnostics without failing callers."""
    svc = (service or "").strip().lower()[:64]
    if not svc:
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    redacted_err = _redact_error_text(error)
    try:
        if not ensure_provider_tables():
            return
        with engine.begin() as conn:
            existing = conn.execute(
                text("SELECT last_success_at, last_error_at, last_error FROM vritan_integration_events WHERE service = :svc"),
                {"svc": svc},
            ).fetchone()
            last_success = now if status == "success" else (existing[0] if existing else None)
            last_err_at = now if status != "success" else (existing[1] if existing else None)
            last_err_msg = redacted_err if status != "success" else None
            sql = _upsert_sql(
                conn.dialect.name,
                "vritan_integration_events",
                ["service"],
                ["service", "last_status", "last_operation", "last_success_at", "last_error_at", "last_error", "updated_at"],
                ["last_status", "last_operation", "last_success_at", "last_error_at", "last_error", "updated_at"],
            )
            conn.execute(
                text(sql),
                {
                    "service": svc,
                    "last_status": status[:32],
                    "last_operation": (operation or "")[:128],
                    "last_success_at": last_success,
                    "last_error_at": last_err_at,
                    "last_error": last_err_msg,
                    "updated_at": now,
                },
            )
    except SQLAlchemyError as exc:
        logger.debug("Could not persist integration event for %s: %s", svc, exc)


def get_integration_events() -> dict[str, dict]:
    events: dict[str, dict] = {}
    try:
        ensure_provider_tables()
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT service, last_status, last_operation, last_success_at, last_error_at, last_error, updated_at FROM vritan_integration_events")
            ).fetchall()
        for svc, last_status, last_op, last_ok, last_err_at, last_err, updated_at in rows:
            events[svc] = {
                "last_status": last_status,
                "last_operation": last_op or "",
                "last_success_at": last_ok.isoformat() if hasattr(last_ok, "isoformat") else (str(last_ok) if last_ok else None),
                "last_error_at": last_err_at.isoformat() if hasattr(last_err_at, "isoformat") else (str(last_err_at) if last_err_at else None),
                "last_error": last_err or None,
                "updated_at": updated_at.isoformat() if hasattr(updated_at, "isoformat") else (str(updated_at) if updated_at else None),
            }
    except SQLAlchemyError:
        pass
    return events


def get_provider_usage_summary() -> dict[str, dict]:
    from services.email_service import get_email_policy

    try:
        email_limit = get_email_policy()["daily_limit"]
    except (SQLAlchemyError, RuntimeError, ValueError):
        email_limit = 200 if app_environment() == "production" else DAILY_LIMITS["email"]
    limits = {**DAILY_LIMITS, "email": email_limit}
    email_month_limit = EMAIL_MONTHLY_LIMIT if app_environment() != "production" else None
    now = datetime.now(timezone.utc).date()
    month_start = now.replace(day=1)
    summary: dict[str, dict] = {}
    for provider, limit in limits.items():
        summary[provider] = {
            "daily_limit": limit,
            "daily_used": 0,
            "daily_remaining": limit,
            "monthly_limit": email_month_limit if provider == "email" else None,
            "monthly_used": 0 if provider == "email" and email_month_limit else None,
            "monthly_remaining": email_month_limit if provider == "email" else None,
            "quota_exhausted": False,
        }
    try:
        ensure_provider_tables()
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT provider, period, used FROM vritan_provider_usage WHERE period IN (:today, :month_start)"),
                {"today": now, "month_start": month_start},
            ).fetchall()
        for prov_key, period, used in rows:
            used_int = int(used or 0)
            period_str = period.isoformat() if hasattr(period, "isoformat") else str(period)
            if prov_key in limits and period_str == now.isoformat():
                summary[prov_key]["daily_used"] = used_int
                rem = max(0, limits[prov_key] - used_int)
                summary[prov_key]["daily_remaining"] = rem
                if rem <= 0:
                    summary[prov_key]["quota_exhausted"] = True
            elif prov_key == "email_month" and email_month_limit and period_str == month_start.isoformat():
                summary["email"]["monthly_used"] = used_int
                rem_m = max(0, email_month_limit - used_int)
                summary["email"]["monthly_remaining"] = rem_m
                if rem_m <= 0:
                    summary["email"]["quota_exhausted"] = True
    except SQLAlchemyError:
        pass
    return summary


def take_provider_request(provider: str, *, document: bool = False) -> bool:
    if isolated_provider_test() and not full_staging_enabled():
        return (
            provider in {"gemini", "ocr"}
            and os.getenv("VRITAN_SYNTHETIC_PROVIDERS") == "1"
            and (not document or document_provider_enabled())
        )
    if not hosted() and not full_staging_enabled():
        return True
    reason = provider_block_reason(provider, document=document)
    if reason is not None:
        return False
    now = datetime.now(timezone.utc).date()
    periods = [(provider, now, DAILY_LIMITS[provider])]
    if provider == "email":
        # A separate monthly bucket keeps traffic below sandbox allowances.
        periods.append(("email_month", now.replace(day=1), EMAIL_MONTHLY_LIMIT))
    return reserve_provider_usage(periods) is None


def reserve_provider_usage(periods) -> str | None:
    """Reserve all buckets atomically. Return the exhausted bucket or quota_unavailable."""
    try:
        if not ensure_provider_tables():
            return "quota_unavailable"
        with engine.connect() as connection, connection.begin() as transaction:
            insert_sql = _upsert_sql(
                connection.dialect.name,
                "vritan_provider_usage",
                ["provider", "period"],
                ["provider", "period", "used"],
                [],
            )
            for provider, period, limit in periods:
                values = {"provider": provider, "period": period, "used": 0, "limit": limit}
                connection.execute(text(insert_sql), values)
                result = connection.execute(
                    text(
                        "UPDATE vritan_provider_usage SET used = used + 1 "
                        "WHERE provider = :provider AND period = :period AND used < :limit"
                    ),
                    values,
                )
                if result.rowcount != 1:
                    transaction.rollback()
                    return provider
    except SQLAlchemyError:
        logger.warning("Provider quota check unavailable")
        return "quota_unavailable"
    return None
