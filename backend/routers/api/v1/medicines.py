"""Authenticated APIs for medicine matching, prescription alternatives, price comparisons, and substitution approvals."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload, selectinload

from database import get_db
from dependencies.patient_profile import get_active_patient
from medicine_models import (
    PrescriptionAlternativeRequest,
    PrescriptionSubstitutionAudit,
)
from models import Admin, Doctor, MedicalRecord, Patient, Prescription, User
from security import get_current_user
from services.audit_service import log_privacy_event
from services.consent import active_consent
from services.medicine_alternatives import (
    create_alternative_request,
    evaluate_medicine_alternatives,
    evaluate_prescription_alternatives,
    review_alternative_request,
)
from services.medicine_catalog import (
    INDIAN_CATALOG_SOURCE_STATUS,
    seed_staging_medicine_catalog,
    upsert_catalog_entry,
)
from services.prescription_verification import require_verified_pharmacy
from utils.responses import success_response

router = APIRouter(prefix="/api/v1/medicines", tags=["Affordable Medicine Alternatives"])


class AlternativeRequestCreate(BaseModel):
    prescription_id: Optional[int] = Field(default=None, gt=0)
    medical_record_id: Optional[int] = Field(default=None, gt=0)
    original_medicine_name: str = Field(..., min_length=1, max_length=255)
    requested_product_id: int = Field(..., gt=0)
    patient_consent_given: bool = Field(...)
    patient_notes: Optional[str] = Field(default=None, max_length=500)
    confirmed_uncertain: bool = False

    @model_validator(mode="after")
    def require_one_target(self):
        if (self.prescription_id is None) == (self.medical_record_id is None):
            raise ValueError("Specify either prescription_id or medical_record_id")
        return self


class AlternativeReviewPayload(BaseModel):
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    reason: str = Field(..., min_length=3, max_length=500)


class CatalogImportRow(BaseModel):
    canonical_ingredient: str = Field(..., min_length=1)
    active_ingredients: list[dict]
    dosage_form: str = Field(..., min_length=1)
    route: str = Field(default="Oral")
    release_mechanism: str = Field(default="IR")
    strength_display: str = Field(..., min_length=1)
    brand_name: str = Field(..., min_length=1)
    generic_name: str = Field(..., min_length=1)
    manufacturer: str = Field(..., min_length=1)
    pack_size: int = Field(..., gt=0, le=1000)
    pack_unit: str = Field(default="tablets")
    pack_price_inr: Optional[float] = Field(default=None, ge=0)
    source: str = Field(default="VERIFIED_CATALOG_IMPORT")
    source_name: str = Field(default="Verified Catalogue Import")
    source_type: str = Field(default="verified_import")
    is_pmbjp: bool = False
    pmbjp_drug_code: Optional[str] = None
    nppa_ceiling_price_inr: Optional[float] = Field(default=None, ge=0)
    is_nti: bool = False
    is_biologic: bool = False
    is_high_risk: bool = False
    substitution_restricted: bool = False
    restriction_reason: Optional[str] = None
    substitution_allowed: bool = True
    equivalence_evidence: Optional[str] = None
    is_synthetic_staging: bool = False


class CatalogImportRequest(BaseModel):
    rows: list[CatalogImportRow] = Field(..., min_length=1, max_length=500)


def _authorize_prescription_access(db: Session, rx: Prescription, user: User) -> None:
    if isinstance(user, Admin) or user.role == "admin":
        return
    if user.role == "patient":
        if rx.patient and rx.patient.user_id == user.id:
            return
        raise HTTPException(status_code=403, detail="Not authorized to access this prescription")
    if user.role == "doctor":
        doc = db.get(Doctor, user.id)
        if not doc or not doc.is_verified or (doc.verification_status or "").upper() not in ("APPROVED", "VERIFIED"):
            raise HTTPException(status_code=403, detail="Verified doctor account required")
        if rx.doctor_id == user.id or active_consent(db, doctor_id=user.id, patient_id=rx.patient_id):
            return
        raise HTTPException(status_code=403, detail="Patient consent required to access this prescription")
    if user.role == "pharmacist":
        require_verified_pharmacy(db, user.id)
        return
    raise HTTPException(status_code=403, detail="Role not authorized")


def _authorize_record_access(db: Session, record: MedicalRecord, user: User) -> None:
    if isinstance(user, Admin) or user.role == "admin":
        return
    if user.role == "patient":
        if record.patient and record.patient.user_id == user.id:
            return
        raise HTTPException(status_code=403, detail="Not authorized to access this medical record")
    if user.role == "doctor":
        doc = db.get(Doctor, user.id)
        if not doc or not doc.is_verified or (doc.verification_status or "").upper() not in ("APPROVED", "VERIFIED"):
            raise HTTPException(status_code=403, detail="Verified doctor account required")
        if active_consent(db, doctor_id=user.id, patient_id=record.patient_id):
            return
        raise HTTPException(status_code=403, detail="Patient consent required to access this medical record")
    if user.role == "pharmacist":
        require_verified_pharmacy(db, user.id)
        return
    raise HTTPException(status_code=403, detail="Role not authorized")


@router.get("/sources")
def list_catalog_sources(current_user: User = Depends(get_current_user)):
    del current_user
    return success_response({"sources": INDIAN_CATALOG_SOURCE_STATUS}, "Medicine catalogue sources retrieved.")


@router.get("/match")
def match_medicine_alternatives(
    name: str = Query(..., min_length=1, max_length=255),
    dosage: str = Query(default="", max_length=150),
    dosage_form: str = Query(default="", max_length=100),
    route: str = Query(default="", max_length=100),
    release_mechanism: str = Query(default="", max_length=50),
    quantity: Optional[int] = Query(default=None, gt=0, le=10000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user
    result = evaluate_medicine_alternatives(
        db,
        {
            "medicine_name": name,
            "dosage": dosage,
            "dosage_form": dosage_form,
            "route": route,
            "release_mechanism": release_mechanism,
            "quantity": quantity,
        },
    )
    return success_response(result, result.get("message") or "Medicine match evaluated.")


@router.get("/prescriptions/{prescription_ref}/alternatives")
def get_digital_prescription_alternatives(
    prescription_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Prescription).options(
        joinedload(Prescription.patient),
        selectinload(Prescription.medicines),
    ).filter(Prescription.deleted_at.is_(None))
    if prescription_ref.isdigit():
        rx = query.filter(or_(Prescription.id == int(prescription_ref), Prescription.prescription_id == prescription_ref)).first()
    else:
        rx = query.filter(Prescription.prescription_id == prescription_ref).first()

    if not rx:
        raise HTTPException(status_code=404, detail="Prescription not found")
    _authorize_prescription_access(db, rx, current_user)

    result = evaluate_prescription_alternatives(db, prescription=rx)
    log_privacy_event(
        db,
        actor_id=current_user.id,
        actor_role=current_user.role,
        resource="prescription",
        resource_id=rx.id,
        action="prescription_alternatives_viewed",
    )
    return success_response(result, "Prescription alternatives evaluated.")


@router.get("/records/{record_id}/alternatives")
def get_uploaded_prescription_alternatives(
    record_id: int,
    confirmed_uncertain: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    record = db.query(MedicalRecord).options(joinedload(MedicalRecord.patient)).filter(MedicalRecord.id == record_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Medical record not found")
    if (
        (record.record_type or "").lower() != "prescription"
        and (record.document_type or "").lower() != "prescription"
    ):
        raise HTTPException(status_code=400, detail="Affordable medicine alternatives are only available for prescriptions")
    _authorize_record_access(db, record, current_user)

    if confirmed_uncertain and current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Only the patient owner can confirm extracted prescription fields")

    result = evaluate_prescription_alternatives(
        db,
        medical_record=record,
        confirmed_uncertain=confirmed_uncertain,
    )
    log_privacy_event(
        db,
        actor_id=current_user.id,
        actor_role=current_user.role,
        resource="medical_record",
        resource_id=record.id,
        action="record_alternatives_viewed",
    )
    return success_response(result, result.get("catalogue_message") or "Uploaded prescription alternatives evaluated.")


@router.post("/alternatives/requests", status_code=status.HTTP_201_CREATED)
def request_medicine_alternative(
    payload: AlternativeRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Only patients can request prescription alternative reviews")
    patient = get_active_patient(None, current_user, db)

    rx = None
    record = None
    if payload.prescription_id is not None:
        rx = db.query(Prescription).options(
            joinedload(Prescription.patient),
            selectinload(Prescription.medicines),
        ).filter(
            Prescription.id == payload.prescription_id,
            Prescription.deleted_at.is_(None),
        ).first()
        if not rx or rx.patient_id != patient.id:
            raise HTTPException(status_code=404, detail="Prescription not found for active patient profile")
    else:
        record = db.query(MedicalRecord).options(joinedload(MedicalRecord.patient)).filter(
            MedicalRecord.id == payload.medical_record_id,
        ).first()
        if not record or record.patient_id != patient.id:
            raise HTTPException(status_code=404, detail="Uploaded prescription not found for active patient profile")

    try:
        created = create_alternative_request(
            db,
            patient=patient,
            actor_user=current_user,
            prescription=rx,
            medical_record=record,
            original_medicine_name=payload.original_medicine_name,
            requested_product_id=payload.requested_product_id,
            patient_consent_given=payload.patient_consent_given,
            patient_notes=payload.patient_notes,
            confirmed_uncertain=payload.confirmed_uncertain,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    log_privacy_event(
        db,
        actor_id=current_user.id,
        actor_role="patient",
        resource="prescription_alternative_request",
        resource_id=rx.id if rx else record.id,
        action="alternative_review_requested",
    )
    return success_response(created, "Alternative review request submitted to doctor/pharmacist.")


@router.get("/alternatives/requests")
def list_alternative_requests(
    status_filter: Optional[str] = Query(default=None),
    prescription_id: Optional[int] = Query(default=None),
    medical_record_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(PrescriptionAlternativeRequest).order_by(PrescriptionAlternativeRequest.id.desc())
    if status_filter:
        query = query.filter(PrescriptionAlternativeRequest.status == status_filter.strip().upper())
    if prescription_id:
        query = query.filter(PrescriptionAlternativeRequest.prescription_id == prescription_id)
    if medical_record_id:
        query = query.filter(PrescriptionAlternativeRequest.medical_record_id == medical_record_id)

    if current_user.role == "patient":
        patient = get_active_patient(None, current_user, db)
        query = query.filter(PrescriptionAlternativeRequest.patient_id == patient.id)
    elif current_user.role == "doctor":
        doc = db.get(Doctor, current_user.id)
        if not doc or not doc.is_verified or (doc.verification_status or "").upper() not in ("APPROVED", "VERIFIED"):
            raise HTTPException(status_code=403, detail="Verified doctor account required")
        all_reqs = query.limit(200).all()
        visible = []
        for req in all_reqs:
            rx = db.get(Prescription, req.prescription_id) if req.prescription_id else None
            if (rx and rx.doctor_id == current_user.id) or active_consent(db, doctor_id=current_user.id, patient_id=req.patient_id):
                visible.append(req)
        from services.medicine_alternatives import _serialize_request
        return success_response({"items": [_serialize_request(r) for r in visible]}, "Alternative requests retrieved.")
    elif current_user.role == "pharmacist":
        require_verified_pharmacy(db, current_user.id)
    elif current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Role not authorized")

    from services.medicine_alternatives import _serialize_request
    items = [_serialize_request(r) for r in query.limit(200).all()]
    return success_response({"items": items}, "Alternative requests retrieved.")


@router.post("/alternatives/requests/{request_uid}/review")
def review_medicine_alternative(
    request_uid: str,
    payload: AlternativeReviewPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role not in ("doctor", "pharmacist"):
        raise HTTPException(status_code=403, detail="Only verified doctors or pharmacists can review medicine substitutions")

    req = db.query(PrescriptionAlternativeRequest).filter(
        PrescriptionAlternativeRequest.request_uid == request_uid,
    ).with_for_update().first()
    if not req:
        raise HTTPException(status_code=404, detail="Alternative request not found")

    if current_user.role == "doctor":
        doc = db.get(Doctor, current_user.id)
        if not doc or not doc.is_verified or (doc.verification_status or "").upper() not in ("APPROVED", "VERIFIED"):
            raise HTTPException(status_code=403, detail="Verified doctor account required")
        rx = db.get(Prescription, req.prescription_id) if req.prescription_id else None
        if not ((rx and rx.doctor_id == current_user.id) or active_consent(db, doctor_id=current_user.id, patient_id=req.patient_id)):
            raise HTTPException(status_code=403, detail="Active patient consent or issuing doctor authority required")
        reviewer_name = f"Dr. {doc.full_name}" if doc.full_name else "Doctor"
    else:
        pharm = require_verified_pharmacy(db, current_user.id)
        reviewer_name = pharm.registered_pharmacist_name or pharm.name

    try:
        updated = review_alternative_request(
            db,
            req=req,
            reviewer=current_user,
            reviewer_name=reviewer_name,
            decision=payload.decision,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    log_privacy_event(
        db,
        actor_id=current_user.id,
        actor_role=current_user.role,
        resource="prescription_alternative_request",
        resource_id=req.id,
        action=f"alternative_review_{payload.decision.lower()}",
    )
    return success_response(updated, f"Alternative request {payload.decision.lower()}.")


@router.get("/alternatives/requests/{request_uid}/history")
def get_alternative_request_history(
    request_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    req = db.query(PrescriptionAlternativeRequest).filter(
        PrescriptionAlternativeRequest.request_uid == request_uid,
    ).first()
    if not req:
        raise HTTPException(status_code=404, detail="Alternative request not found")

    if current_user.role == "patient":
        patient = get_active_patient(None, current_user, db)
        if req.patient_id != patient.id:
            raise HTTPException(status_code=403, detail="Not authorized")
    elif current_user.role == "doctor":
        rx = db.get(Prescription, req.prescription_id) if req.prescription_id else None
        if not ((rx and rx.doctor_id == current_user.id) or active_consent(db, doctor_id=current_user.id, patient_id=req.patient_id)):
            raise HTTPException(status_code=403, detail="Not authorized")
    elif current_user.role == "pharmacist":
        require_verified_pharmacy(db, current_user.id)
    elif current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")

    audits = db.query(PrescriptionSubstitutionAudit).filter(
        PrescriptionSubstitutionAudit.request_id == req.id,
    ).order_by(PrescriptionSubstitutionAudit.id.asc()).all()

    return success_response({
        "request_uid": req.request_uid,
        "history": [
            {
                "id": a.id,
                "action": a.action,
                "actor_role": a.actor_role,
                "actor_name": a.actor_name,
                "previous_status": a.previous_status,
                "new_status": a.new_status,
                "reason": a.reason,
                "snapshot": a.snapshot_json,
                "created_at": a.created_at.isoformat() + "Z" if a.created_at else None,
            }
            for a in audits
        ],
    }, "Substitution history retrieved.")


@router.post("/catalog/import")
def import_verified_catalog(
    payload: CatalogImportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only administrators can import verified medicine catalogues")
    imported = 0
    for row in payload.rows:
        upsert_catalog_entry(db, **row.model_dump())
        imported += 1
    db.commit()
    return success_response({"imported": imported}, f"Imported {imported} catalogue entries.")


@router.post("/catalog/seed-staging")
def seed_staging_catalog_endpoint(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    added = seed_staging_medicine_catalog(db)
    return success_response({"seeded": added}, f"Seeded {added} synthetic staging medicine fixtures.")
