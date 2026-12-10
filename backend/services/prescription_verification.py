import secrets
from datetime import timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from models import MedicalRecord, Prescription, PrescriptionActivity, PrescriptionVerification, User
from pharmacy_models import Pharmacy, PharmacyOrder, PharmacyPrescriptionOrder
from services.audit_service import log_privacy_event
from services.consent import utc_now


def require_verified_pharmacy(db: Session, user_id: int) -> Pharmacy:
    user = db.get(User, user_id)
    pharmacy = db.query(Pharmacy).filter(
        Pharmacy.user_id == user_id, Pharmacy.is_active.is_(True), Pharmacy.is_deleted.is_(False),
    ).first()
    verified = {"APPROVED", "VERIFIED"}
    if (not user or user.role != "pharmacist" or (user.verification_status or "").upper() not in verified
            or not pharmacy or (pharmacy.verification_status or "").upper() not in verified):
        raise HTTPException(status_code=403, detail="An active, verified pharmacy account is required")
    return pharmacy


def verification_status(verification: PrescriptionVerification) -> str:
    if verification.status != "active":
        return verification.status
    if not verification.expires_at or verification.expires_at <= utc_now():
        return "expired"
    return "active"


def is_fully_dispensed(db: Session, prescription_id: int) -> bool:
    if not inspect(db.connection()).has_table(PharmacyPrescriptionOrder.__tablename__):
        return False
    return db.query(PharmacyOrder.id).join(
        PharmacyPrescriptionOrder, PharmacyPrescriptionOrder.order_id == PharmacyOrder.id,
    ).filter(
        PharmacyPrescriptionOrder.prescription_id == prescription_id,
        PharmacyOrder.status == "Dispensed",
    ).first() is not None


def display_status(db: Session, verification: PrescriptionVerification) -> str:
    effective = verification_status(verification)
    if effective == "active" and verification.prescription_id and is_fully_dispensed(db, verification.prescription_id):
        return "used"
    return effective


def verification_metadata(db: Session, verification: PrescriptionVerification) -> dict:
    return {
        "verification_id": verification.verification_id,
        "status": display_status(db, verification),
        "created_at": verification.created_at.replace(tzinfo=timezone.utc),
        "expires_at": verification.expires_at.replace(tzinfo=timezone.utc) if verification.expires_at else None,
    }


def issue_verification(db: Session, target: Prescription | MedicalRecord, actor_id: int, actor_role: str):
    """Reuse an active token. The caller holds the target row lock and owns the transaction."""
    target_ids = {"prescription_id": target.id} if isinstance(target, Prescription) else {"medical_record_id": target.id}
    active = db.query(PrescriptionVerification).filter_by(status="active", **target_ids).filter(
        PrescriptionVerification.expires_at > utc_now(),
    ).order_by(PrescriptionVerification.id.desc()).with_for_update().first()
    if active:
        return active

    verification = PrescriptionVerification(
        **target_ids, verification_id="vritan-rx-" + secrets.token_urlsafe(24),
        status="active", created_by=actor_id, expires_at=utc_now() + timedelta(days=30),
    )
    db.add(verification)
    db.flush()
    log_privacy_event(db, actor_id=actor_id, actor_role=actor_role, resource="prescription_verification",
                      resource_id=verification.id, action="QR_GENERATED", commit=False)
    return verification


def is_dispensable(db: Session, prescription: Prescription | None) -> bool:
    return bool(
        prescription and not prescription.deleted_at and prescription.status == "ACTIVE"
        and prescription.medicines and all(medicine.quantity > 0 for medicine in prescription.medicines)
        and db.query(PrescriptionActivity.id).filter_by(
            prescription_id=prescription.id, activity_type="FINALIZED_FOR_DISPENSING",
        ).first()
    )
