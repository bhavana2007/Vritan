# backend/services/email_service.py

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
from contextlib import contextmanager
from settings import app_environment, configured_values, full_staging_enabled
import os
import smtplib
import ssl
import requests
from html import escape
from email_validator import EmailNotValidError, validate_email
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formataddr
from typing import Optional
from urllib.parse import quote

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from database import engine
from services.provider_budget import (
    DAILY_LIMITS,
    EMAIL_MONTHLY_LIMIT,
    ensure_provider_tables,
    record_integration_event,
    reserve_provider_usage,
    _upsert_sql,
)


logger = logging.getLogger(__name__)

# Historical credential exposed in earlier git history; never reuse in staging or hosted environments.
_COMPROMISED_CREDENTIAL_SHA256 = frozenset({
    "a1d301b7e62d791f5dec2c4708f8966f68d21ff4dac8d47b15daa394d23d42f3",
})
_BLOCKED_SYNTHETIC_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "example.edu",
    "example.test",
    "invalid",
    "test.invalid",
    "localhost",
    "demo.vritan.internal",
    "home.arpa",
}


@dataclass(frozen=True)
class EmailDelivery:
    code: str = "accepted"
    retry_after: int | None = None
    retryable: bool = False

    def __bool__(self):
        return self.code in {"accepted", "captured"}

    @property
    def message(self):
        return {
            "unauthorized_recipient": "This address is outside the email delivery policy. Contact your administrator or use an authorized address.",
            "reserved_recipient": "Enter a real email address that can receive mail.",
            "authentication_failed": "The mail server rejected VRITAN’s SMTP credentials. Contact support.",
            "provider_rejection": "The mail provider rejected the message. Check the address or contact support.",
            "network_failure": "The mail provider could not be reached. Try again later.",
            "smtp_protocol_failure": "The mail provider could not complete delivery. Try again later.",
            "smtp_outcome_unknown": "The connection ended during submission. SMTP acceptance could not be confirmed.",
            "recipient_rate_limited": "This address has reached its daily email limit. Try again after the limit resets.",
            "otp_rate_limited": "Code request limit reached. Wait before requesting another code.",
            "email_budget_exhausted": "VRITAN’s email quota has been reached. Try again after it resets.",
            "quota_unavailable": "VRITAN could not check email limits. Try again later.",
            "policy_unavailable": "VRITAN could not check the email policy. Try again later.",
        }.get(self.code, "We could not send an email. Try again later or contact support.")


def _smtp_config() -> dict:
    host = os.getenv("SMTP_HOST") or os.getenv("SMTP_SERVER") or "smtp.gmail.com"
    try:
        port = int(os.getenv("SMTP_PORT") or "587")
    except ValueError:
        port = 0
    username = os.getenv("SMTP_EMAIL") or os.getenv("SMTP_USERNAME") or ""
    password = os.getenv("SMTP_PASSWORD") or ""
    explicit_sender = os.getenv("FROM_EMAIL", "").strip()
    from_email = explicit_sender or username
    from_name = os.getenv("FROM_NAME", "").strip() or "VRITAN"
    mailtrap_inbox = os.getenv("MAILTRAP_SANDBOX_ID", "").strip()
    mailtrap_token = os.getenv("MAILTRAP_SANDBOX_TOKEN", "").strip()
    resend_api_key = os.getenv("RESEND_API_KEY", "").strip()
    brevo_api_key = os.getenv("BREVO_API_KEY", "").strip()
    gmail_client_id = os.getenv("GMAIL_API_CLIENT_ID", "").strip()
    gmail_client_secret = os.getenv("GMAIL_API_CLIENT_SECRET", "").strip()
    gmail_refresh_token = os.getenv("GMAIL_API_REFRESH_TOKEN", "").strip()
    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "from_email": from_email,
        "from_name": from_name,
        "gmail_sender": explicit_sender,
        "mailtrap_inbox": mailtrap_inbox,
        "mailtrap_token": mailtrap_token,
        "resend_api_key": resend_api_key,
        "brevo_api_key": brevo_api_key,
        "gmail_client_id": gmail_client_id,
        "gmail_client_secret": gmail_client_secret,
        "gmail_refresh_token": gmail_refresh_token,
    }


def _is_compromised_password(password: str) -> bool:
    if not password:
        return False
    digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
    return digest in _COMPROMISED_CREDENTIAL_SHA256


def _is_synthetic_email(email: str) -> bool:
    addr = (email or "").strip().lower()
    if "@" not in addr:
        return True
    return _blocked_domain(addr.rsplit("@", 1)[1].rstrip("."))


def _blocked_domain(domain: str) -> bool:
    if "." not in domain or domain.endswith((".invalid", ".test", ".internal", ".example", ".localhost", ".local", ".onion", ".lan")):
        return True
    blocked = _BLOCKED_SYNTHETIC_DOMAINS | {
        value.rstrip(".").lower() for value in configured_values("EMAIL_BLOCKED_DOMAINS")
    }
    return any(domain == entry or domain.endswith("." + entry) for entry in blocked)


def _recipient_usage_map(conn, today) -> dict[str, int]:
    rows = conn.execute(
        text("SELECT provider, used FROM vritan_provider_usage WHERE period = :today AND provider LIKE 'er:%'"),
        {"today": today},
    ).fetchall()
    return {str(provider): int(used or 0) for provider, used in rows}


def list_allowed_recipients(*, include_quota: bool = False) -> list[dict]:
    items: list[dict] = []
    environment = {
        recipient[0] for value in configured_values("STAGING_ALLOWED_EMAIL_RECIPIENTS")
        if (recipient := _recipient(value)) is not None
    }
    seen = set(environment)
    usage_by_bucket: dict[str, int] = {}
    recipient_limit = 6
    try:
        ensure_provider_tables()
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT email, label, added_by, created_at FROM vritan_allowed_test_recipients "
                     "WHERE added_by IS NULL OR added_by <> 'staging_seed' ORDER BY created_at DESC")
            ).fetchall()
            if include_quota:
                recipient_limit = _email_policy(conn)["recipient_daily_limit"]
                usage_by_bucket = _recipient_usage_map(conn, datetime.now(timezone.utc).date())
        for em, label, added_by, created_at in rows:
            low = (em or "").strip().lower()
            if not low or low in seen or _recipient(low) is None:
                continue
            seen.add(low)
            items.append({
                "email": low,
                "label": label or "",
                "added_by": added_by or "admin",
                "source": "database",
                "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or ""),
            })
    except SQLAlchemyError:
        pass
    for address in sorted(environment):
        items.append({"email": address, "label": "Environment allowlist", "added_by": "env_config", "source": "environment", "created_at": ""})
    if include_quota:
        for item in items:
            parsed = _recipient(item["email"])
            if parsed is None:
                continue
            bucket = _recipient_quota_bucket(*parsed)
            used = usage_by_bucket.get(bucket, 0)
            item["quota"] = {
                "used": used,
                "limit": recipient_limit,
                "remaining": max(0, recipient_limit - used),
            }
    return items


def add_allowed_recipient(email: str, *, label: Optional[str] = None, added_by: str = "admin") -> bool:
    try:
        addr = validate_email(email.strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        raise ValueError("Enter a valid email address") from None
    if _is_synthetic_email(addr):
        raise ValueError("Only real non-synthetic email addresses can be authorized for test delivery")
    if not ensure_provider_tables():
        return False
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        sql = _upsert_sql(
            conn.dialect.name,
            "vritan_allowed_test_recipients",
            ["email"],
            ["email", "label", "added_by", "created_at"],
            ["label", "added_by"],
        )
        conn.execute(text(sql), {
            "email": addr,
            "label": (label or "Authorized test recipient")[:255],
            "added_by": (added_by or "admin")[:255],
            "created_at": now,
        })
        stored = conn.execute(text("SELECT email FROM vritan_allowed_test_recipients WHERE email = :email"),
                              {"email": addr}).scalar_one()
        if stored.lower() != addr:
            raise ValueError("This address conflicts with an existing authorization.")
    return True


def remove_allowed_recipient(email: str) -> bool:
    addr = (email or "").strip().lower()
    with _connect_policy() as conn, conn.begin():
        stored = conn.execute(text("SELECT email FROM vritan_allowed_test_recipients WHERE email = :email"),
                              {"email": addr}).scalar_one_or_none()
        if stored is None or stored.lower() != addr:
            return False
        res = conn.execute(text("DELETE FROM vritan_allowed_test_recipients WHERE email = :em"), {"em": addr})
        return res.rowcount > 0


def _email_policy(conn) -> dict:
    production = app_environment() == "production"
    locked = (os.getenv("EMAIL_POLICY_MODE", "").strip().lower() == "strict"
              or (app_environment() == "test" and not full_staging_enabled()))
    modes = ["strict"] if locked else ["strict", "domains"]
    if not locked:
        modes.append("production" if production else "pilot")
    default_mode = "production" if production and not locked else "strict"
    maximum = 10000 if production else 25
    row = conn.execute(text(
        "SELECT policy_value, updated_by FROM vritan_staging_policies WHERE policy_key = 'email_delivery'"
    )).first()
    configured = json.loads(row[0]) if row else {}
    mode = configured.get("mode", default_mode)
    expires = configured.get("pilot_until") if mode == "pilot" else None
    if mode not in modes or (mode == "pilot" and (
        not expires or datetime.fromisoformat(expires) <= datetime.now(timezone.utc)
    )):
        mode, expires = "strict", None
    return {
        "mode": mode,
        "allowed_modes": modes,
        "pilot_until": expires,
        "daily_limit": min(maximum, max(1, configured.get("daily_limit", 200 if production else DAILY_LIMITS["email"]))),
        "max_daily_limit": maximum,
        "recipient_daily_limit": 6,
        "updated_by": row[1] if row else None,
    }


def _connect_policy():
    if not ensure_provider_tables():
        raise RuntimeError("Email policy storage unavailable")
    return engine.connect()


def get_email_policy() -> dict:
    with _connect_policy() as conn:
        return _email_policy(conn)


def set_email_policy(mode: str, daily_limit: int, pilot_hours: int | None, *, updated_by: str) -> dict:
    now = datetime.now(timezone.utc)
    with _connect_policy() as conn, conn.begin():
        current = _email_policy(conn)
        if mode not in current["allowed_modes"]:
            raise ValueError("That email mode is unavailable in this environment.")
        if not 1 <= daily_limit <= current["max_daily_limit"]:
            raise ValueError("Daily limit is outside the allowed range.")
        if mode == "pilot" and (pilot_hours is None or not 1 <= pilot_hours <= 168):
            raise ValueError("Choose a pilot duration from 1 to 168 hours.")
        value = {"mode": mode, "daily_limit": daily_limit}
        if mode == "pilot":
            value["pilot_until"] = (now + timedelta(hours=pilot_hours)).isoformat()
        sql = _upsert_sql(
            conn.dialect.name, "vritan_staging_policies", ["policy_key"],
            ["policy_key", "policy_value", "updated_by", "updated_at"],
            ["policy_value", "updated_by", "updated_at"],
        )
        conn.execute(text(sql), {"policy_key": "email_delivery", "policy_value": json.dumps(value),
                                 "updated_by": updated_by, "updated_at": now.replace(tzinfo=None)})
        return _email_policy(conn)


def _approved_domain(value: str) -> str:
    try:
        domain = validate_email("policy@" + value.strip(), check_deliverability=False).ascii_domain
    except EmailNotValidError:
        raise ValueError("Enter one exact email domain, without a wildcard or mailbox.") from None
    if _blocked_domain(domain):
        raise ValueError("Use a real, non-reserved email domain.")
    return domain


def list_allowed_domains() -> list[str]:
    with _connect_policy() as conn:
        return list(conn.execute(text("SELECT domain FROM vritan_allowed_email_domains ORDER BY domain")).scalars())


def add_allowed_domain(domain: str, *, added_by: str) -> None:
    domain = _approved_domain(domain)
    with _connect_policy() as conn, conn.begin():
        sql = _upsert_sql(conn.dialect.name, "vritan_allowed_email_domains", ["domain"],
                          ["domain", "added_by", "created_at"], [])
        conn.execute(text(sql), {"domain": domain, "added_by": added_by,
                                 "created_at": datetime.now(timezone.utc).replace(tzinfo=None)})


def remove_allowed_domain(domain: str) -> bool:
    # Permit removal of a previously approved domain even if it is now blocked.
    with _connect_policy() as conn, conn.begin():
        return bool(conn.execute(text("DELETE FROM vritan_allowed_email_domains WHERE domain = :domain"),
                                 {"domain": domain.strip().lower()}).rowcount)


def _recipient(to_email: str):
    try:
        parsed = validate_email((to_email or "").strip(), check_deliverability=False)
    except EmailNotValidError:
        return None
    if _blocked_domain(parsed.ascii_domain):
        return None
    return parsed.normalized.lower(), parsed.ascii_domain


def _authorized(conn, addr: str, domain: str, mode: str, registration: bool) -> bool:
    if mode == "production":
        return True
    if any(_recipient(value) == (addr, domain) for value in configured_values("STAGING_ALLOWED_EMAIL_RECIPIENTS")):
        return True
    exact_recipient = conn.execute(text(
        "SELECT email FROM vritan_allowed_test_recipients WHERE email = :address "
        "AND (added_by IS NULL OR added_by <> 'staging_seed')"
    ), {"address": addr}).scalar_one_or_none()
    if exact_recipient and exact_recipient.lower() == addr:
        return True
    if mode in {"domains", "pilot"} and conn.execute(text(
        "SELECT 1 FROM vritan_allowed_email_domains WHERE domain = :domain"
    ), {"domain": domain}).first():
        return True
    if mode != "pilot":
        return False
    if registration:
        # Callers mark only verification requests issued by a persisted registration workflow.
        return True
    # Continue transactional mail to verifiably registered addresses during the pilot.
    addresses = conn.execute(text(
        "SELECT email FROM users WHERE LOWER(email) = :address AND verification_status IN "
        "('PENDING_ADMIN_APPROVAL', 'APPROVED', 'REJECTED', 'SUSPENDED') UNION ALL "
        "SELECT admin_email FROM branches WHERE LOWER(admin_email) = :address AND email_verified = TRUE"
    ), {"address": addr}).scalars()
    return any(address.lower() == addr for address in addresses)


def is_recipient_authorized(to_email: str) -> bool:
    recipient = _recipient(to_email)
    if recipient is None:
        return False
    try:
        with _connect_policy() as conn:
            return _authorized(conn, *recipient, _email_policy(conn)["mode"], False)
    except (SQLAlchemyError, RuntimeError, ValueError):
        return False


def _recipient_quota_bucket(addr: str, domain: str) -> str:
    from security import JWT_SECRET_KEY

    # Gmail plus aliases, dots and googlemail.com share a mailbox quota.
    if domain in {"gmail.com", "googlemail.com"}:
        local = addr.rsplit("@", 1)[0].split("+", 1)[0].replace(".", "")
        addr = local + "@gmail.com"
    digest = hmac.new(JWT_SECRET_KEY.encode(), ("email-quota:" + addr).encode(), hashlib.sha256).hexdigest()
    return "er:" + digest[:20]


def get_recipient_email_quota(to_email: str, *, policy: dict | None = None) -> dict | None:
    parsed = _recipient(to_email)
    if parsed is None:
        return None
    bucket = _recipient_quota_bucket(*parsed)
    today = datetime.now(timezone.utc).date()
    resolved_policy = policy or get_email_policy()
    limit = resolved_policy["recipient_daily_limit"]
    used = 0
    try:
        with _connect_policy() as conn:
            row = conn.execute(
                text("SELECT used FROM vritan_provider_usage WHERE provider = :provider AND period = :today"),
                {"provider": bucket, "today": today},
            ).scalar_one_or_none()
            used = int(row or 0)
    except (SQLAlchemyError, RuntimeError):
        used = 0
    return {"used": used, "limit": limit, "remaining": max(0, limit - used)}


def get_domain_statuses(domains: list[str] | None = None, policy: dict | None = None) -> list[dict]:
    resolved_policy = policy or get_email_policy()
    mode = resolved_policy["mode"]
    domain_list = domains if domains is not None else list_allowed_domains()
    active = mode in {"domains", "pilot", "production"}
    if mode == "strict":
        reason = "Inactive while Individual allowlist (strict) mode is active."
    elif mode == "production":
        reason = "Active (all real non-blocked domains are permitted in Production mode)."
    else:
        reason = "Active under current delivery mode."
    return [{"domain": d, "active": active, "status_reason": reason} for d in domain_list]


def validate_email_delivery_policy(to_email: str) -> dict:
    from services.provider_budget import get_provider_usage_summary

    raw = (to_email or "").strip()
    policy = get_email_policy()
    global_quota = get_provider_usage_summary()["email"]
    smtp = get_smtp_status()

    try:
        parsed = validate_email(raw, check_deliverability=False)
        addr = parsed.normalized.lower()
        domain = parsed.ascii_domain
    except EmailNotValidError:
        return {
            "email": raw,
            "valid": False,
            "blocked_domain": False,
            "domain": None,
            "mode": policy["mode"],
            "authorized_for_otp": False,
            "authorized_for_transactional": False,
            "can_deliver_otp": False,
            "reason": "Enter a valid email address.",
            "match": None,
            "domain_authorized": False,
            "domain_active": False,
            "global_quota": global_quota,
            "recipient_quota": None,
            "smtp": {"available": smtp["available"], "transport": smtp["transport"], "reason": smtp.get("reason")},
        }

    if _blocked_domain(domain):
        return {
            "email": addr,
            "valid": False,
            "blocked_domain": True,
            "domain": domain,
            "mode": policy["mode"],
            "authorized_for_otp": False,
            "authorized_for_transactional": False,
            "can_deliver_otp": False,
            "reason": "Synthetic, reserved, or blocked domains cannot receive mail.",
            "match": "blocked_domain",
            "domain_authorized": False,
            "domain_active": False,
            "global_quota": global_quota,
            "recipient_quota": None,
            "smtp": {"available": smtp["available"], "transport": smtp["transport"], "reason": smtp.get("reason")},
        }

    mode = policy["mode"]
    with _connect_policy() as conn:
        env_match = any(_recipient(value) == (addr, domain) for value in configured_values("STAGING_ALLOWED_EMAIL_RECIPIENTS"))
        db_row = conn.execute(text(
            "SELECT email FROM vritan_allowed_test_recipients WHERE email = :address "
            "AND (added_by IS NULL OR added_by <> 'staging_seed')"
        ), {"address": addr}).scalar_one_or_none()
        db_match = bool(db_row and db_row.lower() == addr)
        domain_listed = bool(conn.execute(
            text("SELECT 1 FROM vritan_allowed_email_domains WHERE domain = :domain"),
            {"domain": domain},
        ).first())
        auth_otp = _authorized(conn, addr, domain, mode, True)
        auth_tx = _authorized(conn, addr, domain, mode, False)

    domain_active = domain_listed and mode in {"domains", "pilot", "production"}
    recipient_quota = get_recipient_email_quota(addr, policy=policy)
    quota_ok = (not global_quota["quota_exhausted"]) and bool(recipient_quota and recipient_quota["remaining"] > 0)

    if mode == "production":
        match, reason = "production", "Permitted in Production delivery mode."
    elif env_match:
        match, reason = "environment_allowlist", "Authorized via configured environment allowlist."
    elif db_match:
        match, reason = "recipient_allowlist", "Authorized in the individual recipient allowlist."
    elif domain_active:
        match, reason = "authorized_domain", f"Authorized via active domain {domain} under {mode} mode."
    elif mode == "pilot":
        match = "pilot_registration" if auth_tx else "pilot_otp_only"
        reason = (
            "Permitted during Pilot mode for verified registrations and OTP verification."
            if auth_tx
            else "Permitted for registration OTP verification during Pilot mode; non-OTP transactional mail requires verification or allowlist."
        )
    elif domain_listed and mode == "strict":
        match = "inactive_domain"
        reason = f"Domain {domain} is listed, but domain-based delivery is inactive under strict mode."
    else:
        match = "unauthorized"
        reason = "Not authorized under current delivery policy. Authorize the recipient or domain (with domains/pilot mode)."

    if auth_otp and not quota_ok:
        reason = f"{reason} Blocked because daily/monthly or recipient quota is exhausted."
    elif auth_otp and not smtp["available"]:
        reason = f"{reason} Blocked because mail transport is unavailable ({smtp.get('reason') or 'not configured'})."

    return {
        "email": addr,
        "valid": True,
        "blocked_domain": False,
        "domain": domain,
        "mode": mode,
        "authorized_for_otp": auth_otp,
        "authorized_for_transactional": auth_tx,
        "can_deliver_otp": bool(auth_otp and quota_ok and smtp["available"]),
        "reason": reason,
        "match": match,
        "domain_authorized": domain_listed,
        "domain_active": domain_active,
        "global_quota": global_quota,
        "recipient_quota": recipient_quota,
        "smtp": {"available": smtp["available"], "transport": smtp["transport"], "reason": smtp.get("reason")},
    }


def _reserve_email(addr: str, domain: str, policy: dict) -> EmailDelivery:
    now = datetime.now(timezone.utc)
    today = now.date()
    recipient_key = _recipient_quota_bucket(addr, domain)
    buckets = [("email", today, policy["daily_limit"])]
    if app_environment() != "production":
        buckets.append(("email_month", today.replace(day=1), EMAIL_MONTHLY_LIMIT))
    buckets.append((recipient_key, today, policy["recipient_daily_limit"]))
    exhausted = reserve_provider_usage(buckets)
    if exhausted == "quota_unavailable":
        return EmailDelivery(exhausted)
    if exhausted:
        reset = today + timedelta(days=1)
        if exhausted == "email_month":
            reset = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        retry = int((datetime.combine(reset, datetime.min.time(), tzinfo=timezone.utc) - now).total_seconds()) + 1
        return EmailDelivery("recipient_rate_limited" if exhausted == recipient_key else "email_budget_exhausted", retry)
    return EmailDelivery()


_LIVE_TRANSPORTS = frozenset({"smtp", "resend", "brevo", "gmail_api"})
_HTTPS_API_TRANSPORTS = frozenset({"resend", "brevo", "gmail_api"})


def _build_mime_message(from_email: str, to_email: str, subject: str, html_content: str,
                        plain_text: str | None = None, message_id: str | None = None) -> MIMEMultipart:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = to_email
    if message_id:
        msg["Message-ID"] = message_id
    if plain_text:
        msg.attach(MIMEText(plain_text, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))
    return msg


def _gmail_sender(cfg: dict) -> str | None:
    """A Gmail grant may only send as the explicitly configured mailbox."""
    address = cfg["gmail_sender"]
    if not address or any(c in cfg["from_name"] for c in "\r\n"):
        return None
    try:
        parsed = validate_email(address, check_deliverability=False, allow_smtputf8=False)
    except EmailNotValidError:
        return None
    return parsed.ascii_email


def _gmail_access_token(cfg: dict, timeout: tuple[int, int] | int = (3, 8)) -> tuple[str | None, str | None, bool]:
    """Exchange a configured OAuth2 refresh token for a short-lived Gmail API access token."""
    try:
        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": cfg["gmail_client_id"],
                "client_secret": cfg["gmail_client_secret"],
                "refresh_token": cfg["gmail_refresh_token"],
                "grant_type": "refresh_token",
            },
            allow_redirects=False,
            timeout=timeout,
        )
    except requests.RequestException:
        return None, "network_failure", True
    if resp.status_code in {400, 401, 403}:
        return None, "authentication_failed", False
    if resp.status_code >= 500 or resp.status_code == 429:
        return None, "provider_rejection", True
    if not resp.ok:
        return None, "provider_rejection", False
    try:
        token = resp.json().get("access_token")
    except ValueError:
        return None, "provider_rejection", False
    if not token:
        return None, "authentication_failed", False
    return token, None, False


def _send_https_email(transport: str, cfg: dict, to_email: str, subject: str, html_content: str,
                      plain_text: str | None = None, message_id: str | None = None) -> EmailDelivery:
    """Send live email via HTTPS APIs compatible with Railway Free/Trial/Hobby outbound firewall rules."""
    headers_map = {"Message-ID": message_id} if message_id else None
    try:
        if transport == "brevo":
            payload = {
                "sender": {"email": cfg["from_email"], "name": cfg["from_name"]},
                "to": [{"email": to_email}],
                "subject": subject,
                "htmlContent": html_content,
                **({"textContent": plain_text} if plain_text else {}),
                **({"headers": headers_map} if headers_map else {}),
            }
            resp = requests.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={"api-key": cfg["brevo_api_key"], "Content-Type": "application/json"},
                json=payload,
                allow_redirects=False,
                timeout=(3, 8),
            )
        elif transport == "resend":
            from_header = f"{cfg['from_name']} <{cfg['from_email']}>" if "<" not in cfg["from_email"] else cfg["from_email"]
            payload = {
                "from": from_header,
                "to": [to_email],
                "subject": subject,
                "html": html_content,
                **({"text": plain_text} if plain_text else {}),
                **({"headers": headers_map} if headers_map else {}),
            }
            resp = requests.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {cfg['resend_api_key']}", "Content-Type": "application/json"},
                json=payload,
                allow_redirects=False,
                timeout=(3, 8),
            )
        elif transport == "gmail_api":
            sender = _gmail_sender(cfg)
            if not sender:
                return EmailDelivery("transport_unavailable")
            token, err, retryable = _gmail_access_token(cfg)
            if err:
                _delivery_event("error", "gmail_api_auth", err)
                return EmailDelivery(err, retryable=retryable)
            msg = _build_mime_message(formataddr((cfg["from_name"], sender)), to_email, subject,
                                      html_content, plain_text, message_id)
            raw_mime = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
            resp = requests.post(
                # Never use "me": a mistakenly granted personal token must fail, not change the sender.
                f"https://gmail.googleapis.com/gmail/v1/users/{quote(sender, safe='')}/messages/send",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"raw": raw_mime},
                allow_redirects=False,
                timeout=(3, 8),
            )
        else:
            return EmailDelivery("transport_unavailable")
    except requests.RequestException:
        _delivery_event("error", f"{transport}_send", "network_failure")
        return EmailDelivery("network_failure", retryable=True)

    if 200 <= resp.status_code < 300:
        _delivery_event("success", f"{transport}_send")
        return EmailDelivery()
    if resp.status_code in {401, 403}:
        _delivery_event("error", f"{transport}_send", "authentication_failed")
        return EmailDelivery("authentication_failed", retryable=False)
    retryable = resp.status_code == 429 or resp.status_code >= 500
    _delivery_event("error", f"{transport}_send", "provider_rejection")
    return EmailDelivery("provider_rejection", retryable=retryable)


def get_smtp_status() -> dict:
    cfg = _smtp_config()
    compromised = _is_compromised_password(cfg["password"])
    smtp_ready = bool(cfg["username"] and cfg["password"] and not compromised and 1 <= cfg["port"] <= 65535)
    brevo_ready = bool(cfg["brevo_api_key"] and cfg["from_email"])
    resend_ready = bool(cfg["resend_api_key"] and cfg["from_email"])
    gmail_credentials = (cfg["gmail_client_id"], cfg["gmail_client_secret"], cfg["gmail_refresh_token"])
    gmail_api_ready = all(gmail_credentials) and bool(_gmail_sender(cfg))
    sandbox_ready = bool(cfg["mailtrap_inbox"].isascii() and cfg["mailtrap_inbox"].isdecimal()
                         and cfg["mailtrap_token"] and cfg["from_email"] and app_environment() != "production")
    transport = os.getenv("EMAIL_TRANSPORT", "").strip().lower()
    if not transport:
        # Never silently switch to legacy SMTP credentials on an incomplete Gmail configuration.
        if any(gmail_credentials):
            transport = "gmail_api"
        elif cfg["password"]:
            transport = "smtp"
        elif brevo_ready:
            transport = "brevo"
        elif resend_ready:
            transport = "resend"
        elif sandbox_ready:
            transport = "mailtrap_sandbox"
        else:
            transport = "smtp"
    info = {"transport": transport, "compromised_blocked": compromised}
    if app_environment() != "production" and os.getenv("STAGING_ENABLE_EMAIL") == "0":
        return {**info, "configured": False, "available": False, "transport": "disabled",
                "reason": "Email delivery disabled by STAGING_ENABLE_EMAIL=0"}
    if transport == "mailtrap_sandbox":
        return {**info, "configured": sandbox_ready, "available": sandbox_ready,
                "reason": None if sandbox_ready else "Mailtrap Sandbox unavailable"}
    if transport == "brevo":
        return {**info, "configured": brevo_ready, "available": brevo_ready, "mode": "https_api",
                "reason": None if brevo_ready else "BREVO_API_KEY or FROM_EMAIL not configured"}
    if transport == "resend":
        return {**info, "configured": resend_ready, "available": resend_ready, "mode": "https_api",
                "reason": None if resend_ready else "RESEND_API_KEY or FROM_EMAIL not configured"}
    if transport == "gmail_api":
        return {**info, "configured": gmail_api_ready, "available": gmail_api_ready, "mode": "https_api",
                "reason": None if gmail_api_ready else "Gmail API OAuth credentials or sender settings missing or invalid"}
    if transport != "smtp":
        return {**info, "configured": False, "available": False, "reason": "Unsupported email transport"}
    reason = None
    if compromised:
        reason = "Historically exposed SMTP credential rejected"
    elif not smtp_ready:
        reason = "SMTP credentials or port not configured"
    return {**info, "configured": smtp_ready, "available": smtp_ready,
            "host": cfg["host"], "port": cfg["port"], "reason": reason}


@contextmanager
def _smtp_connection(cfg, timeout):
    context = ssl.create_default_context()
    port = cfg["port"]
    if port == 465:
        server = smtplib.SMTP_SSL(host=cfg["host"], port=port, timeout=timeout, context=context)
    else:
        server = smtplib.SMTP(host=cfg["host"], port=port, timeout=timeout)
    try:
        server.ehlo()
        if port != 465:
            server.starttls(context=context)
            server.ehlo()
        server.login(cfg["username"], cfg["password"])
        yield server
    finally:
        try:
            server.quit()
        except (smtplib.SMTPException, OSError):
            server.close()


def _smtp_failure(exc):
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "authentication_failed"
    if isinstance(exc, (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)):
        return "network_failure"
    if isinstance(exc, (smtplib.SMTPRecipientsRefused, smtplib.SMTPResponseException)):
        return "provider_rejection"
    if isinstance(exc, OSError) and not isinstance(exc, smtplib.SMTPException):
        return "network_failure"
    return "smtp_protocol_failure"


def _delivery_event(status, operation, error=""):
    if status != "success":
        logger.warning("Mail operation=%s status=%s reason=%s", operation, status, error)
    record_integration_event("smtp", status, operation=operation, error=error)


def test_smtp_connection() -> dict:
    """Check mail transport credentials without sending email."""
    info = get_smtp_status()
    if not info["available"]:
        _delivery_event("unavailable", "health_check", info["reason"])
        return {"ok": False, **info}
    if info["transport"] == "mailtrap_sandbox":
        return {"ok": True, **info, "message": "Mailtrap Sandbox configured (capture only)"}
    cfg = _smtp_config()
    if info["transport"] in _HTTPS_API_TRANSPORTS:
        try:
            if info["transport"] == "brevo":
                resp = requests.get("https://api.brevo.com/v3/account",
                                    headers={"api-key": cfg["brevo_api_key"]},
                                    allow_redirects=False, timeout=(3, 8))
            elif info["transport"] == "resend":
                resp = requests.get("https://api.resend.com/domains",
                                    headers={"Authorization": f"Bearer {cfg['resend_api_key']}"},
                                    allow_redirects=False, timeout=(3, 8))
            else:
                token, err, _ = _gmail_access_token(cfg)
                if err or not token:
                    _delivery_event("error", "gmail_api_handshake", err or "authentication_failed")
                    return {"ok": False, **info, "available": False, "reason": err or "authentication_failed"}
                _delivery_event("success", "gmail_api_handshake")
                return {"ok": True, **info, "message": "Gmail API OAuth token verified over HTTPS"}
        except requests.RequestException:
            _delivery_event("error", f"{info['transport']}_handshake", "network_failure")
            return {"ok": False, **info, "available": False, "reason": "network_failure"}
        if not resp.ok:
            reason = "authentication_failed" if resp.status_code in {401, 403} else "provider_rejection"
            _delivery_event("error", f"{info['transport']}_handshake", reason)
            return {"ok": False, **info, "available": False, "reason": reason}
        _delivery_event("success", f"{info['transport']}_handshake")
        return {"ok": True, **info, "message": f"{info['transport'].title()} HTTPS API authenticated"}
    try:
        with _smtp_connection(cfg, timeout=10):
            pass
    except (smtplib.SMTPException, OSError) as exc:
        reason = _smtp_failure(exc)
        _delivery_event("error", "smtp_handshake_login", reason)
        return {"ok": False, **info, "available": False, "reason": reason}
    _delivery_event("success", "smtp_handshake_login")
    return {"ok": True, **info, "message": "SMTP authenticated over TLS"}


def _send_email(to_email: str, subject: str, html_content: str, *, require_delivery: bool = False,
                registration: bool = False, test_probe: bool = False,
                plain_text: str | None = None, message_id: str | None = None) -> EmailDelivery:
    """Send live mail over TLS or capture staging mail in the configured sandbox."""
    recipient = _recipient(to_email)
    if recipient is None:
        _delivery_event("blocked", "send_email", "reserved_recipient")
        return EmailDelivery("reserved_recipient")
    to_email, domain = recipient
    try:
        with _connect_policy() as conn:
            policy = _email_policy(conn)
            authorized = _authorized(conn, to_email, domain, "strict" if test_probe else policy["mode"], registration)
    except (SQLAlchemyError, RuntimeError, ValueError):
        _delivery_event("unavailable", "send_email", "policy_unavailable")
        return EmailDelivery("policy_unavailable")
    if not authorized:
        _delivery_event("blocked", "send_email", "unauthorized_recipient")
        return EmailDelivery("unauthorized_recipient")
    # An isolated offline fixture cannot submit to a provider even if mail settings are inherited.
    if app_environment() == "test" and os.getenv("VRITAN_MANUAL_SQLITE") and not full_staging_enabled():
        return EmailDelivery("transport_unavailable")
    info = get_smtp_status()
    if not info["available"]:
        _delivery_event("unavailable", "send_email", info["reason"])
        return EmailDelivery("transport_unavailable")
    if require_delivery and info["transport"] not in _LIVE_TRANSPORTS:
        _delivery_event("unavailable", "send_email", "live_smtp_required")
        return EmailDelivery("transport_unavailable")
    reservation = _reserve_email(to_email, domain, policy)
    if not reservation:
        _delivery_event("quota_exhausted" if reservation.retry_after else "unavailable", "send_email", reservation.code)
        return reservation
    cfg = _smtp_config()
    if info["transport"] in _HTTPS_API_TRANSPORTS:
        return _send_https_email(info["transport"], cfg, to_email, subject, html_content, plain_text, message_id)
    if info["transport"] == "mailtrap_sandbox":
        try:
            result = requests.post(
                f"https://sandbox.api.mailtrap.io/api/send/{cfg['mailtrap_inbox']}",
                headers={"Authorization": f"Bearer {cfg['mailtrap_token']}"},
                allow_redirects=False,
                timeout=(3, 8),
                json={"from": {"email": cfg["from_email"]}, "to": [{"email": to_email}],
                      "subject": subject, "html": html_content, **({"text": plain_text} if plain_text else {})},
            )
            ok = result.ok and result.json().get("success") is True
            reason = "authentication_failed" if result.status_code in {401, 403} else "provider_rejection"
        except requests.RequestException:
            ok, reason = False, "network_failure"
        except ValueError:
            ok, reason = False, "provider_rejection"
        _delivery_event("success" if ok else "error", "mailtrap_capture", "" if ok else reason)
        return EmailDelivery("captured" if ok else reason)

    submitting = False
    try:
        msg = _build_mime_message(cfg["from_email"], to_email, subject, html_content, plain_text, message_id)
        with _smtp_connection(cfg, timeout=10) as server:
            submitting = True
            refused = server.send_message(msg, from_addr=cfg["from_email"], to_addrs=[to_email])
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        reason = _smtp_failure(exc)
        retryable = not submitting and reason == "network_failure"
        if isinstance(exc, smtplib.SMTPRecipientsRefused):
            retryable = bool(exc.recipients) and all(400 <= item[0] < 500 for item in exc.recipients.values())
        elif isinstance(exc, smtplib.SMTPResponseException) and reason == "provider_rejection":
            retryable = 400 <= exc.smtp_code < 500
        elif submitting and reason in {"network_failure", "smtp_protocol_failure"}:
            reason = "smtp_outcome_unknown"
            retryable = False
        _delivery_event("error", "smtp_send", reason)
        return EmailDelivery(reason, retryable=retryable)
    if refused:
        _delivery_event("error", "smtp_send", "provider_rejection")
        return EmailDelivery("provider_rejection", retryable=all(400 <= item[0] < 500 for item in refused.values()))
    _delivery_event("success", "smtp_send")
    return EmailDelivery()


def send_doctor_verification_request_to_admin(
    doctor_name: str,
    doctor_email: str,
    doctor_phone: str,
    medical_license_number: str,
    hospital: str,
    specialization: Optional[str] = None,
    years_of_experience: Optional[int] = None,
) -> EmailDelivery:
    recipient = (os.getenv("ADMIN_EMAIL") or "").strip()
    if not recipient:
        if app_environment() == "production":
            _delivery_event("unavailable", "registration_notification", "admin_recipient_unconfigured")
            return EmailDelivery("transport_unavailable")
        recipient = "medilockeradmin@gmail.com"
    """Send email to admin about new doctor verification request."""
    
    subject = "Doctor Verification Request - Vritan"
    
    html_content = f"""
    <html>
    <body>
        <h2>New Doctor Registration Verification Request</h2>
        <p>A new doctor has registered and requires verification:</p>
        
        <table border="1" cellpadding="10" cellspacing="0" style="border-collapse: collapse;">
            <tr>
                <td><strong>Doctor Name:</strong></td>
                <td>{doctor_name}</td>
            </tr>
            <tr>
                <td><strong>Email:</strong></td>
                <td>{doctor_email}</td>
            </tr>
            <tr>
                <td><strong>Phone:</strong></td>
                <td>{doctor_phone}</td>
            </tr>
            <tr>
                <td><strong>Medical License Number:</strong></td>
                <td>{medical_license_number}</td>
            </tr>
            <tr>
                <td><strong>Hospital:</strong></td>
                <td>{hospital}</td>
            </tr>
            <tr>
                <td><strong>Specialization:</strong></td>
                <td>{specialization or 'Not specified'}</td>
            </tr>
            <tr>
                <td><strong>Years of Experience:</strong></td>
                <td>{years_of_experience or 'Not specified'}</td>
            </tr>
        </table>
        
        <p>Please review the verification document and approve or reject this request through the admin panel.</p>
        
        <hr>
        <p style="color: gray; font-size: 12px;">This is an automated email from Vritan.</p>
    </body>
    </html>
    """
    
    return _send_email(recipient, subject, html_content)


def send_doctor_approval_email(
    doctor_email: str,
    doctor_name: str,
) -> EmailDelivery:
    """Send approval email to doctor."""
    
    subject = "Your Vritan Account Has Been Approved"
    
    html_content = f"""
    <html>
    <body>
        <h2>Congratulations, {doctor_name}!</h2>
        <p>Your Vritan doctor account has been approved.</p>
        
        <p>You can now:</p>
        <ul>
            <li>Search for patients using their Patient ID</li>
            <li>Request access to patient medical records</li>
            <li>View and analyze prescription data</li>
        </ul>
        
        <p>Please log in to your account to get started.</p>
        
        <hr>
        <p style="color: gray; font-size: 12px;">This is an automated email from Vritan.</p>
    </body>
    </html>
    """
    
    return _send_email(doctor_email, subject, html_content)


def send_doctor_rejection_email(
    doctor_email: str,
    doctor_name: str,
) -> EmailDelivery:
    """Send rejection email to doctor."""
    
    subject = "Your Vritan Account Registration Status"
    
    html_content = f"""
    <html>
    <body>
        <h2>Registration Update</h2>
        <p>Dear {doctor_name},</p>
        
        <p>We regret to inform you that your Vritan doctor account registration has been rejected.</p>
        
        <p>If you believe this is an error or would like to submit additional verification documents, please contact our support team.</p>
        
        <hr>
        <p style="color: gray; font-size: 12px;">This is an automated email from Vritan.</p>
    </body>
    </html>
    """
    
    return _send_email(doctor_email, subject, html_content)


def send_prescription_notification_email(
    patient_email: str,
    patient_name: str,
    doctor_name: str,
    diagnosis: str,
    prescription_id: str,
) -> EmailDelivery:
    """Send email to patient about a new digital prescription."""
    subject = "New Prescription Created - Vritan"
    
    html_content = f"""
    <html>
    <body>
        <h2>New Prescription Created</h2>
        <p>Dear {patient_name},</p>
        <p>Dr. {doctor_name} has created a new digital prescription for you on Vritan.</p>
        <p><strong>Prescription ID:</strong> {prescription_id}</p>
        <p><strong>Diagnosis:</strong> {diagnosis}</p>
        <p>You can view the full details and download/print this prescription by logging into your Vritan Patient Portal.</p>
        <hr>
        <p style="color: gray; font-size: 12px;">This is an automated email from Vritan.</p>
    </body>
    </html>
    """
    
    return _send_email(patient_email, subject, html_content)


_OTP_ROLE_LABELS = {
    "doctor": "Doctor Registration",
    "hospital_admin": "Hospital Registration",
    "branch_admin": "Branch Registration",
    "pharmacist": "Pharmacy Registration",
    "lab_tech": "Laboratory Registration",
    "government_authority": "Government Authority Registration",
}


def send_otp_email(to_email: str, otp: str, role: Optional[str] = None) -> EmailDelivery:
    """Send the 6-digit verification code scoped to the stakeholder's application role."""
    role_label = _OTP_ROLE_LABELS.get((role or "").strip().lower())
    subject = f"Your Vritan verification code ({role_label})" if role_label else "Your Vritan verification code"
    # Plain text representation of the required email format:
    # Your Vritan verification code
    # XXXXXX
    # Expires in 10 minutes.
    purpose_html = f'<p style="font-size: 13px; color: #475569; margin: 0 0 8px;">Application: <strong>{escape(role_label)}</strong></p>' if role_label else ""

    html_content = f"""
    <html>
    <body style="font-family: sans-serif; padding: 20px; color: #333;">
        <p>Your Vritan verification code</p>
        {purpose_html}
        <p style="font-size: 24px; font-weight: bold; font-family: monospace; letter-spacing: 2px; color: #059669; margin: 15px 0;">{otp}</p>
        <p>Expires in 10 minutes.</p>
    </body>
    </html>
    """
    return _send_email(to_email, subject, html_content, require_delivery=True, registration=True)


def send_approval_email(to_email: str) -> EmailDelivery:
    """Send approval email when stakeholder registration is approved."""
    subject = "Your Vritan Account Has Been Approved"
    _frontend = os.getenv("FRONTEND_URL", "http://localhost:5173")
    html_content = f"""
    <html>
    <body style="font-family: sans-serif; padding: 20px; color: #333;">
        <p>Congratulations!</p>
        <p>Your organization has been approved.</p>
        <p>You can now log in to Vritan.</p>
        <p><a href="{_frontend}/login" style="display: inline-block; padding: 10px 20px; background-color: #059669; color: white; text-decoration: none; border-radius: 6px; font-weight: bold; margin-top: 15px;">Login</a></p>
    </body>
    </html>
    """
    return _send_email(to_email, subject, html_content)


def send_stakeholder_status_email(to_email: str, status: str) -> EmailDelivery:
    messages = {
        "SUSPENDED": "Your workspace access has been suspended.",
        "REVOKED": "Your workspace access has been revoked.",
        "APPROVED": "Your workspace access has been reactivated.",
        "RESUBMISSION_REQUIRED": "Your application requires corrected evidence. Sign in to your account to resubmit it.",
    }
    message = messages.get(status)
    return _send_email(to_email, "Vritan workspace status", f"<p>{message}</p>") if message else EmailDelivery("status_unavailable")


def send_rejection_email(to_email: str, reason: str) -> EmailDelivery:
    """Send rejection email when stakeholder registration is rejected."""
    subject = "Your Vritan Account Registration Status"
    html_content = f"""
    <html>
    <body style="font-family: sans-serif; padding: 20px; color: #333;">
        <p>Your registration has been rejected.</p>
        <p><strong>Reason:</strong></p>
        <p style="background-color: #fef2f2; border: 1px solid #fca5a5; padding: 10px; border-radius: 6px; color: #991b1b;">{reason}</p>
        <p>Contact Support</p>
    </body>
    </html>
    """
    return _send_email(to_email, subject, html_content)


def send_workspace_approval_email(to_email: str, role_name: str) -> EmailDelivery:
    origin = escape(os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/"), quote=True)
    return _send_email(to_email, "Your VRITAN application was approved",
                       f"<p>Your application for {escape(role_name)} was approved.</p>"
                       f'<p><a href="{origin}/account">Sign in to your VRITAN account</a> to open the workspace.</p>',
                       require_delivery=True)


def send_hospital_approval_email(
    to_email: str,
    org_name: str,
    admin_name: str,
    vritan_id: str,
    setup_link: str,
) -> EmailDelivery:
    """Send branded approval email to hospital admin with Vritan ID and password setup link."""
    subject = f"🎉 Congratulations! {org_name} has been approved on Vritan"
    year = __import__('datetime').datetime.now().year

    html_content = f"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Welcome to Vritan</title>
</head>
<body style="margin:0;padding:0;background:#f0fdf4;font-family:'Segoe UI',Arial,sans-serif;color:#1e293b;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0fdf4;padding:40px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:16px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,0.08);">

        <!-- Header -->
        <tr>
          <td style="background:linear-gradient(135deg,#059669 0%,#047857 100%);padding:40px 48px;text-align:center;">
            <div style="font-size:32px;font-weight:900;color:#ffffff;letter-spacing:-0.5px;margin-bottom:4px;">🏥 Vritan</div>
            <div style="font-size:13px;color:#a7f3d0;font-weight:600;letter-spacing:1px;text-transform:uppercase;">Healthcare Network</div>
          </td>
        </tr>

        <!-- Congratulations Banner -->
        <tr>
          <td style="background:#ecfdf5;padding:32px 48px;text-align:center;border-bottom:1px solid #d1fae5;">
            <div style="font-size:40px;margin-bottom:12px;">🎉</div>
            <h1 style="margin:0;font-size:26px;font-weight:800;color:#065f46;">Application Approved!</h1>
            <p style="margin:8px 0 0;font-size:15px;color:#047857;font-weight:600;">{org_name} is now part of the Vritan Healthcare Network</p>
          </td>
        </tr>

        <!-- Body -->
        <tr>
          <td style="padding:40px 48px;">
            <p style="font-size:15px;margin:0 0 20px;">Dear <strong>{admin_name}</strong>,</p>
            <p style="font-size:15px;margin:0 0 24px;line-height:1.6;">We are delighted to inform you that your organization's registration has been verified and approved by the Vritan Super Administration team. Welcome to India's unified healthcare data network.</p>

            <!-- Credential Card -->
            <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;margin:0 0 28px;">
              <tr><td style="padding:20px 24px;border-bottom:1px solid #e2e8f0;">
                <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:#64748b;margin-bottom:4px;">Organization</div>
                <div style="font-size:16px;font-weight:700;color:#0f172a;">{org_name}</div>
              </td></tr>
              <tr><td style="padding:20px 24px;border-bottom:1px solid #e2e8f0;">
                <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:#64748b;margin-bottom:4px;">Administrator</div>
                <div style="font-size:16px;font-weight:700;color:#0f172a;">{admin_name}</div>
              </td></tr>
              <tr><td style="padding:20px 24px;border-bottom:1px solid #e2e8f0;">
                <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:#64748b;margin-bottom:4px;">Login Email</div>
                <div style="font-size:16px;font-weight:700;color:#0f172a;">{to_email}</div>
              </td></tr>
              <tr><td style="padding:20px 24px;background:#ecfdf5;">
                <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:#047857;margin-bottom:4px;">Your Vritan ID</div>
                <div style="font-size:22px;font-weight:900;color:#065f46;font-family:monospace;letter-spacing:1px;">{vritan_id}</div>
                <div style="font-size:12px;color:#059669;margin-top:4px;">Keep this ID safe — it is your unique identifier on the Vritan platform.</div>
              </td></tr>
            </table>

            <!-- CTA Button -->
            <div style="text-align:center;margin:0 0 28px;">
              <a href="{setup_link}" style="display:inline-block;background:linear-gradient(135deg,#059669,#047857);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:10px;letter-spacing:0.3px;">🔐 Set Your Password &amp; Get Started</a>
            </div>
            <p style="font-size:13px;color:#64748b;text-align:center;margin:0 0 28px;">This setup link is valid for <strong>24 hours</strong>. If it expires, contact <a href="mailto:support@vritan.in" style="color:#059669;">support@vritan.in</a>.</p>

            <!-- Security Notice -->
            <table width="100%" cellpadding="0" cellspacing="0" style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;margin:0 0 28px;">
              <tr><td style="padding:16px 20px;">
                <div style="font-size:13px;font-weight:700;color:#92400e;margin-bottom:6px;">🔒 Security Recommendations</div>
                <ul style="margin:0;padding:0 0 0 18px;font-size:13px;color:#78350f;line-height:1.7;">
                  <li>Choose a strong password (min. 8 characters, mixed case, numbers &amp; symbols)</li>
                  <li>Do not share your credentials with anyone</li>
                  <li>Always log out when using shared devices</li>
                  <li>Contact support immediately if you suspect unauthorized access</li>
                </ul>
              </td></tr>
            </table>

            <!-- What's Next -->
            <div style="font-size:15px;font-weight:700;color:#0f172a;margin-bottom:12px;">What happens next?</div>
            <table width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
              <tr>
                <td style="padding:8px 12px;background:#f0fdf4;border-radius:8px;margin-bottom:8px;font-size:13px;color:#065f46;" valign="top">
                  <span style="font-weight:700;">1.</span> Click the button above to set your password.<br/>
                  <span style="font-weight:700;">2.</span> Log in at <a href="https://vritan.in/login" style="color:#059669;">vritan.in/login</a> using your email and new password.<br/>
                  <span style="font-weight:700;">3.</span> Complete your organization profile and start managing your healthcare network.
                </td>
              </tr>
            </table>

            <p style="font-size:14px;margin:0;">Congratulations once again. We look forward to building a healthier India together.</p>
            <p style="font-size:14px;margin:16px 0 0;">Warm regards,<br/><strong>The Vritan Team</strong></p>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:24px 48px;text-align:center;">
            <p style="margin:0;font-size:12px;color:#94a3b8;">Vritan Healthcare Network &bull; Hyderabad, India</p>
            <p style="margin:6px 0 0;font-size:12px;color:#94a3b8;">&copy; {year} Vritan. All rights reserved. &bull; <a href="mailto:support@vritan.in" style="color:#059669;text-decoration:none;">support@vritan.in</a></p>
            <p style="margin:6px 0 0;font-size:11px;color:#cbd5e1;">This is an automated notification. Do not reply to this email.</p>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>
"""
    return _send_email(to_email, subject, html_content, require_delivery=True)


def send_member_invitation_email(
    to_email: str,
    org_name: str,
    org_vritan_id: str,
    branch_name: str,
    department_name: str,
    designation: str,
    role: str,
    invite_link: str,
    employment_type: str = "",
    custom_message: str = "",
) -> EmailDelivery:
    """Send branded email to invited staff member with details of organization and registration link."""
    role_title = str(role or "").replace("_", " ").title()
    subject = f"🏥 Invitation to join {org_name} on Vritan as a {role_title}"
    year = __import__('datetime').datetime.now().year

    dept_html = ""
    if department_name:
        dept_html = f"""
              <tr>
                <td style="padding:16px 20px;border-bottom:1px solid #e2e8f0;font-size:14px;">
                  <strong style="color:#64748b;display:block;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:2px;">Department</strong>
                  <span style="color:#0f172a;font-weight:700;">{department_name}</span>
                </td>
              </tr>
        """

    from html import escape
    designation_html = ""
    if designation:
        designation_html = f"""
              <tr>
                <td style="padding:16px 20px;border-bottom:1px solid #e2e8f0;font-size:14px;">
                  <strong style="color:#64748b;display:block;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:2px;">Designation</strong>
                  <span style="color:#0f172a;font-weight:700;">{escape(str(designation))}</span>
                </td>
              </tr>
        """

    emp_type_html = ""
    if employment_type:
        emp_type_html = f"""
              <tr>
                <td style="padding:16px 20px;border-bottom:1px solid #e2e8f0;font-size:14px;">
                  <strong style="color:#64748b;display:block;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:2px;">Employment Type</strong>
                  <span style="color:#0f172a;font-weight:700;">{escape(str(employment_type))}</span>
                </td>
              </tr>
        """

    custom_msg_html = ""
    if custom_message:
        custom_msg_html = f"""
              <tr>
                <td style="padding:16px 20px;font-size:14px;">
                  <strong style="color:#64748b;display:block;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:2px;">Invitation Message</strong>
                  <span style="color:#0f172a;">{escape(str(custom_message))}</span>
                </td>
              </tr>
        """

    html_content = f"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Vritan Organization Invitation</title>
</head>
<body style="margin:0;padding:0;background:#f8fafc;font-family:'Segoe UI',Arial,sans-serif;color:#1e293b;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;padding:40px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:16px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,0.06);border:1px solid #e2e8f0;">

        <!-- Header -->
        <tr>
          <td style="background:linear-gradient(135deg,#059669 0%,#047857 100%);padding:36px 48px;text-align:center;">
            <div style="font-size:30px;font-weight:900;color:#ffffff;letter-spacing:-0.5px;margin-bottom:4px;">🏥 Vritan</div>
            <div style="font-size:12px;color:#a7f3d0;font-weight:600;letter-spacing:1px;text-transform:uppercase;">Healthcare Collaboration Platform</div>
          </td>
        </tr>

        <!-- Greeting Banner -->
        <tr>
          <td style="padding:40px 48px 20px;">
            <h1 style="margin:0 0 16px;font-size:22px;font-weight:800;color:#0f172a;">Join {org_name}</h1>
            <p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#475569;">
              You have been invited to join the Vritan platform as a **{role_title}** under <strong>{org_name}</strong>. Here are the details of the invitation:
            </p>
          </td>
        </tr>

        <!-- Org Details Card -->
        <tr>
          <td style="padding:0 48px 30px;">
            <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
              <tr>
                <td style="padding:16px 20px;border-bottom:1px solid #e2e8f0;font-size:14px;">
                  <strong style="color:#64748b;display:block;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:2px;">Hospital / Organization</strong>
                  <span style="color:#0f172a;font-weight:700;">{org_name}</span>
                </td>
              </tr>
              <tr>
                <td style="padding:16px 20px;border-bottom:1px solid #e2e8f0;font-size:14px;">
                  <strong style="color:#64748b;display:block;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:2px;">Vritan ID</strong>
                  <span style="color:#0f172a;font-weight:700;font-family:monospace;">{org_vritan_id}</span>
                </td>
              </tr>
              <tr>
                <td style="padding:16px 20px;border-bottom:1px solid #e2e8f0;font-size:14px;">
                  <strong style="color:#64748b;display:block;font-size:11px;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:2px;">Assigned Branch</strong>
                  <span style="color:#0f172a;font-weight:700;">{branch_name}</span>
                </td>
              </tr>
              {dept_html}
              {designation_html}
              {emp_type_html}
              {custom_msg_html}
            </table>
          </td>
        </tr>

        <!-- Action Button -->
        <tr>
          <td style="padding:0 48px 30px;text-align:center;">
            <a href="{invite_link}" style="display:inline-block;background:linear-gradient(135deg,#059669,#047857);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:10px;box-shadow:0 4px 12px rgba(5,150,105,0.2);">🏥 Accept &amp; Create Vritan Account</a>
            <p style="margin:16px 0 0;font-size:12px;color:#94a3b8;">This invitation link will expire in <strong>7 days</strong>.</p>
          </td>
        </tr>

        <!-- Info Notice -->
        <tr>
          <td style="padding:0 48px 40px;">
            <div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:16px;font-size:13px;color:#1e3a8a;line-height:1.5;">
              ℹ️ **Note:** Opening this link does not grant access automatically. You must sign in with your verified invited email account (or complete credential verification if registering) and explicitly accept the affiliation.
            </div>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:24px 48px;text-align:center;">
            <p style="margin:0;font-size:12px;color:#94a3b8;">Vritan Healthcare Platform &bull; Hyderabad, India</p>
            <p style="margin:6px 0 0;font-size:12px;color:#94a3b8;">&copy; {year} Vritan. All rights reserved. &bull; <a href="mailto:support@vritan.in" style="color:#059669;text-decoration:none;">support@vritan.in</a></p>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>
"""
    return _send_email(to_email, subject, html_content)


def send_member_affiliation_notification_email(
    to_email: str,
    member_name: str,
    org_name: str,
    role: str,
) -> EmailDelivery:
    """Send branded email to staff member notifying them about instant affiliation."""
    role_title = str(role or "").replace("_", " ").title()
    subject = f"🏥 You have been affiliated with {org_name} on Vritan as a {role_title}"
    year = __import__('datetime').datetime.now().year
    _frontend = os.getenv("FRONTEND_URL", "http://localhost:5173")

    html_content = f"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Vritan Affiliation Notification</title>
</head>
<body style="margin:0;padding:0;background:#f8fafc;font-family:'Segoe UI',Arial,sans-serif;color:#1e293b;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;padding:40px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:16px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,0.06);border:1px solid #e2e8f0;">

        <!-- Header -->
        <tr>
          <td style="background:linear-gradient(135deg,#059669 0%,#047857 100%);padding:36px 48px;text-align:center;">
            <div style="font-size:30px;font-weight:900;color:#ffffff;letter-spacing:-0.5px;margin-bottom:4px;">🏥 Vritan</div>
            <div style="font-size:12px;color:#a7f3d0;font-weight:600;letter-spacing:1px;text-transform:uppercase;">Healthcare Collaboration Platform</div>
          </td>
        </tr>

        <!-- Greeting Banner -->
        <tr>
          <td style="padding:40px 48px 20px;">
            <h1 style="margin:0 0 16px;font-size:22px;font-weight:800;color:#0f172a;">Welcome, {member_name},</h1>
            <p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:#475569;">
              You have been successfully affiliated with <strong>{org_name}</strong> as a **{role_title}**.
            </p>
            <p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#475569;">
              Log in to Vritan to access your organization dashboard and start collaborating.
            </p>
          </td>
        </tr>

        <!-- Action Button -->
        <tr>
          <td style="padding:0 48px 40px;text-align:center;">
            <a href="{_frontend}/sign-in" style="display:inline-block;background:linear-gradient(135deg,#059669,#047857);color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;padding:16px 40px;border-radius:10px;box-shadow:0 4px 12px rgba(5,150,105,0.2);">🔓 Login to Vritan Dashboard</a>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:24px 48px;text-align:center;">
            <p style="margin:0;font-size:12px;color:#94a3b8;">Vritan Healthcare Platform &bull; Hyderabad, India</p>
            <p style="margin:6px 0 0;font-size:12px;color:#94a3b8;">&copy; {year} Vritan. All rights reserved. &bull; <a href="mailto:support@vritan.in" style="color:#059669;text-decoration:none;">support@vritan.in</a></p>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>
"""
    return _send_email(to_email, subject, html_content)


def send_password_reset_otp_email(to_email: str, otp: str, recipient_name: str = "User") -> EmailDelivery:
    """Send password reset OTP email."""
    subject = "Vritan Password Reset Verification Code"
    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1e293b; background: #f8fafc; padding: 24px;">
      <div style="max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 12px; padding: 32px; border: 1px solid #e2e8f0;">
        <h2 style="margin-top: 0; color: #0f172a;">Password Reset Verification</h2>
        <p>Hello {recipient_name},</p>
        <p>Use the verification code below to reset your Vritan account password. This code expires in 10 minutes.</p>
        <div style="margin: 24px 0; padding: 16px; background: #f1f5f9; border-radius: 8px; text-align: center; font-size: 28px; font-weight: 800; letter-spacing: 6px; color: #0f172a;">
          {otp}
        </div>
        <p style="font-size: 13px; color: #64748b;">If you did not request a password reset, you can safely ignore this message.</p>
      </div>
    </body>
    </html>
    """
    return _send_email(to_email, subject, html_content, require_delivery=True)


def send_appointment_confirmation_email(
    to_email: str,
    recipient_name: str,
    appointment_uid: str,
    doctor_name: str,
    branch_name: str,
    slot_display: str,
    patient_name: str = "",
) -> EmailDelivery:
    """Send appointment booking confirmation email."""
    subject = f"Appointment Confirmed ({appointment_uid}) - Vritan"
    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1e293b; background: #f8fafc; padding: 24px;">
      <div style="max-width: 560px; margin: 0 auto; background: #ffffff; border-radius: 12px; padding: 32px; border: 1px solid #e2e8f0;">
        <h2 style="margin-top: 0; color: #047857;">Appointment Confirmed</h2>
        <p>Hello {recipient_name},</p>
        <p>Your appointment on Vritan has been confirmed with the following details:</p>
        <table cellpadding="8" cellspacing="0" style="width: 100%; border-collapse: collapse; border: 1px solid #e2e8f0; margin: 16px 0;">
          <tr><td style="font-weight: 600; background: #f8fafc;">Reference ID</td><td>{appointment_uid}</td></tr>
          {"<tr><td style='font-weight: 600; background: #f8fafc;'>Patient</td><td>" + patient_name + "</td></tr>" if patient_name else ""}
          <tr><td style="font-weight: 600; background: #f8fafc;">Doctor</td><td>{doctor_name}</td></tr>
          <tr><td style="font-weight: 600; background: #f8fafc;">Facility / Branch</td><td>{branch_name}</td></tr>
          <tr><td style="font-weight: 600; background: #f8fafc;">Scheduled Time</td><td>{slot_display}</td></tr>
        </table>
        <p style="font-size: 13px; color: #64748b;">Log in to your Vritan portal to view or manage this appointment.</p>
      </div>
    </body>
    </html>
    """
    return _send_email(to_email, subject, html_content)


def send_appointment_cancellation_email(
    to_email: str,
    recipient_name: str,
    appointment_uid: str,
    doctor_name: str,
    branch_name: str,
    slot_display: str,
    reason: str = "",
) -> EmailDelivery:
    """Send appointment cancellation email."""
    subject = f"Appointment Cancelled ({appointment_uid}) - Vritan"
    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1e293b; background: #f8fafc; padding: 24px;">
      <div style="max-width: 560px; margin: 0 auto; background: #ffffff; border-radius: 12px; padding: 32px; border: 1px solid #e2e8f0;">
        <h2 style="margin-top: 0; color: #b91c1c;">Appointment Cancelled</h2>
        <p>Hello {recipient_name},</p>
        <p>The following appointment on Vritan has been cancelled:</p>
        <table cellpadding="8" cellspacing="0" style="width: 100%; border-collapse: collapse; border: 1px solid #e2e8f0; margin: 16px 0;">
          <tr><td style="font-weight: 600; background: #f8fafc;">Reference ID</td><td>{appointment_uid}</td></tr>
          <tr><td style="font-weight: 600; background: #f8fafc;">Doctor</td><td>{doctor_name}</td></tr>
          <tr><td style="font-weight: 600; background: #f8fafc;">Facility / Branch</td><td>{branch_name}</td></tr>
          <tr><td style="font-weight: 600; background: #f8fafc;">Original Time</td><td>{slot_display}</td></tr>
          {"<tr><td style='font-weight: 600; background: #f8fafc;'>Reason</td><td>" + reason + "</td></tr>" if reason else ""}
        </table>
      </div>
    </body>
    </html>
    """
    return _send_email(to_email, subject, html_content)
