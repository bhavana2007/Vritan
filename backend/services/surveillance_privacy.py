"""Jurisdiction enforcement, k-anonymity cohort & complementary suppression, and query audit guard."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import Admin, GovernmentAuthority, User
from surveillance_models import SurveillanceAuditLog


DEFAULT_MIN_COHORT = 5
MAX_NARROW_QUERIES_PER_5MIN = 40
DEMO_SCENARIOS = ("nipah_449", "hyd_356_ap", "multi_disease_2026")


def has_government_evidence(gov: GovernmentAuthority) -> bool:
    return all(str(value or "").strip() for value in (
        gov.authorized_officer_name, gov.agency_name, gov.designation, gov.official_email,
        gov.gov_employee_id, gov.gov_id_card_url, gov.gov_authorization_letter_url,
    ))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def resolve_government_scope(db: Session, current_user: Admin | User, *, synthetic: bool = False) -> dict[str, Any]:
    if isinstance(current_user, Admin):
        return {"level": "National", "country": "India", "state": None, "district": None, "label": "National (Super Admin)"}
    gov = db.query(GovernmentAuthority).filter(GovernmentAuthority.user_id == current_user.id).first()
    if not gov or not gov.is_active:
        raise HTTPException(status_code=403, detail="Government authority profile is required")
    if not synthetic and (not has_government_evidence(gov) or not gov.is_verified
                          or (gov.verification_status or "").upper() != "APPROVED"):
        raise HTTPException(status_code=403, detail="Government identification and authorization evidence must be approved for live access")
    if (gov.country or "").strip().casefold() != "india":
        raise HTTPException(status_code=403, detail="An assigned India jurisdiction is required")
    level = (gov.authority_level or "").strip().title()
    if level not in {"National", "State", "District"} or (gov.jurisdiction_level or "").strip().title() != level:
        raise HTTPException(status_code=403, detail="Valid government jurisdiction is required")
    state = (gov.state or "").strip() or None
    district = (gov.district or "").strip() or None
    if level == "District" and (not state or not district):
        raise HTTPException(status_code=403, detail="District authority requires assigned state and district")
    if level == "State" and not state:
        raise HTTPException(status_code=403, detail="State authority requires assigned state")
    if level == "District":
        label = f"District: {district}, {state}"
    elif level == "State":
        label = f"State: {state}"
    else:
        level = "National"
        label = f"National: {gov.country or 'India'}"
    return {
        "level": level,
        "country": (gov.country or "India").strip() or "India",
        "state": state if level in {"State", "District"} else None,
        "district": district if level == "District" else None,
        "label": label,
    }


def enforce_dimension_jurisdiction(
    scope: dict[str, Any],
    *,
    requested_state: str | None = None,
    requested_district: str | None = None,
) -> tuple[str | None, str | None]:
    """Validate requested filters against the caller's authorized jurisdiction."""
    req_state = (requested_state or "").strip() or None
    req_district = (requested_district or "").strip() or None
    level = scope["level"]
    if level == "National":
        return req_state, req_district
    if level == "State":
        if req_state and req_state.lower() != scope["state"].lower():
            raise HTTPException(status_code=403, detail="Access denied: requested state is outside your assigned jurisdiction")
        return scope["state"], req_district
    # District level
    if req_state and req_state.lower() != scope["state"].lower():
        raise HTTPException(status_code=403, detail="Access denied: requested state is outside your assigned jurisdiction")
    if req_district and req_district.lower() != scope["district"].lower():
        raise HTTPException(status_code=403, detail="Access denied: requested district is outside your assigned jurisdiction")
    return scope["state"], scope["district"]


def record_and_guard_query(
    db: Session,
    *,
    current_user: Admin | User,
    scope: dict[str, Any],
    action: str,
    filters: dict[str, Any],
) -> None:
    """Log query fingerprint and throttle repeated narrow filter-differencing attempts."""
    fp_raw = json.dumps({k: v for k, v in sorted(filters.items()) if v is not None}, sort_keys=True)
    fingerprint = hashlib.sha256(fp_raw.encode("utf-8")).hexdigest()
    cutoff = _utc_now() - timedelta(minutes=5)
    is_narrow = any(filters.get(field) for field in (
        "mandal", "locality", "district", "date_from", "date_to", "facility_name",
        "classification", "outcome", "verification_status",
    ))
    admin = isinstance(current_user, Admin)
    if not admin and is_narrow:
        recent_narrow = (
            db.query(SurveillanceAuditLog)
            .filter(
                SurveillanceAuditLog.actor_user_id == current_user.id,
                SurveillanceAuditLog.action.in_(("surveillance_overview", "surveillance_resources")),
                SurveillanceAuditLog.created_at >= cutoff,
            )
            .count()
        )
        if recent_narrow >= MAX_NARROW_QUERIES_PER_5MIN:
            raise HTTPException(
                status_code=429,
                detail="Too many narrow surveillance queries in a short window. Broaden filters or wait before retrying.",
            )
    db.add(SurveillanceAuditLog(
        actor_user_id=None if admin else current_user.id,
        actor_role="admin" if admin else current_user.role,
        action=action,
        jurisdiction_scope=scope["label"],
        filter_fingerprint=fingerprint,
        details_json=json.dumps({"narrow": is_narrow, "admin_id": current_user.id if admin else None}),
    ))
    db.flush()


def apply_cohort_suppression(
    rows: list[dict[str, Any]],
    *,
    count_field: str = "confirmed_cases",
    min_cohort: int = DEFAULT_MIN_COHORT,
) -> list[dict[str, Any]]:
    """
    Apply primary and complementary small-cohort suppression to granular rows so small groups
    (1 .. min_cohort-1) cannot be exposed directly or derived via subtraction from totals.
    """
    if not rows:
        return []
    out = [dict(row) for row in rows]
    small_indices = [i for i, r in enumerate(out) if 0 < int(r.get(count_field) or 0) < min_cohort]
    for i in small_indices:
        out[i]["suppressed"] = True
        out[i]["suppression_reason"] = f"cohort_below_{min_cohort}"
        out[i][count_field] = None
    # Complementary suppression: if exactly ONE row was suppressed and another >= min_cohort row exists,
    # also mask the next-smallest positive peer row to prevent additive differencing.
    if len(small_indices) == 1:
        candidates = [(i, int(r.get(count_field) or 0)) for i, r in enumerate(out) if not r.get("suppressed") and int(r.get(count_field) or 0) >= min_cohort]
        if candidates:
            victim_idx = min(candidates, key=lambda item: item[1])[0]
            out[victim_idx]["suppressed"] = True
            out[victim_idx]["suppression_reason"] = "complementary_suppression"
            out[victim_idx][count_field] = None
    for row in out:
        row.setdefault("suppressed", False)
    return out
