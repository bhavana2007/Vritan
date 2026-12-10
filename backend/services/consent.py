from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models import AccessRequest
from services.audit_service import log_privacy_event


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def active_consent(db: Session, *, patient_id: int, doctor_id: int, lock: bool = False) -> AccessRequest | None:
    query = db.query(AccessRequest).filter(
        AccessRequest.patient_id == patient_id,
        AccessRequest.doctor_id == doctor_id,
        AccessRequest.status == "approved",
        AccessRequest.expires_at > utc_now(),
    ).order_by(AccessRequest.id.desc())
    return (query.with_for_update() if lock else query).first()


def consent_status(consent: AccessRequest) -> str:
    if consent.status == "approved" and (not consent.expires_at or consent.expires_at <= utc_now()):
        return "expired"
    return consent.status


def require_record_consent(db: Session, *, patient_id: int, doctor_id: int, action: str, lock: bool = False) -> int:
    consent = active_consent(db, patient_id=patient_id, doctor_id=doctor_id, lock=lock)
    if not consent:
        log_privacy_event(db, actor_id=doctor_id, actor_role="doctor", resource="patient",
                          resource_id=patient_id, action=action, outcome="DENIED")
        raise HTTPException(status_code=403, detail="Active patient approval is required")
    return consent.id
