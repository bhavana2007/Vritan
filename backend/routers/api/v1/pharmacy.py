import hashlib
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, inspect, or_
from sqlalchemy.orm import Session

from appointment_utils import IST, get_current_ist_time
from database import get_db
from medicine_models import PrescriptionAlternativeRequest, PrescriptionSubstitutionAudit
from models import Prescription, PrescriptionVerification, User
from pharmacy_models import (
    PHARMACY_FULFILLMENT_TABLES, Pharmacy, PharmacyDispenseReceipt, PharmacyInventoryBatch,
    PharmacyOrder, PharmacyOrderItem, PharmacyPrescriptionOrder,
)
from security import get_current_user
from services.audit_service import log_privacy_event
from services.consent import utc_now
from services.prescription_verification import is_dispensable, require_verified_pharmacy, verification_status
from utils.responses import success_response

router = APIRouter(prefix="/api/v1/pharmacy", tags=["Pharmacy"])

Quantity = Annotated[int, Field(gt=0, le=100000)]


class ManualPrescriptionItem(BaseModel):
    medicine_name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    strength: str | None = Field(default=None, max_length=50)
    dosage: str = Field(min_length=1, max_length=100, pattern=r"\S")
    frequency: str = Field(min_length=1, max_length=100, pattern=r"\S")
    duration_days: Quantity
    quantity_prescribed: Quantity
    instructions: str | None = None


class ManualPrescriptionRequest(BaseModel):
    external_patient_name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    external_doctor_name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    external_hospital_name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    notes: str | None = None
    items: list[ManualPrescriptionItem] = Field(min_length=1)


class ClaimPrescription(BaseModel):
    verification_id: str = Field(min_length=1, max_length=100)


class StockBatch(BaseModel):
    medicine_name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    strength: str = Field(min_length=1, max_length=100, pattern=r"\S")
    batch_number: str = Field(min_length=1, max_length=80, pattern=r"\S")
    expires_on: date
    quantity: Quantity


class DispensePrescription(BaseModel):
    request_id: UUID
    quantities: dict[Annotated[int, Field(gt=0)], Quantity] = Field(min_length=1, max_length=100)
    substitutions: dict[Annotated[int, Field(gt=0)], str] = Field(default_factory=dict)


def current_pharmacy(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Pharmacy:
    return require_verified_pharmacy(db, user.id)


def _fulfillment_enabled(db: Session) -> bool:
    schema = inspect(db.connection())
    return all(schema.has_table(table) for table in PHARMACY_FULFILLMENT_TABLES)


def _require_fulfillment(db: Session, pharmacy: Pharmacy):
    if not _fulfillment_enabled(db):
        raise HTTPException(status_code=503, detail="Inventory and dispensing are awaiting database setup")
    # All inventory intake and dispensing at this pharmacy acquire the same lock first.
    locked = db.query(Pharmacy).filter_by(id=pharmacy.id).populate_existing().with_for_update().one()
    if not locked.is_active or locked.is_deleted or (locked.verification_status or "").upper() not in ("APPROVED", "VERIFIED"):
        raise HTTPException(status_code=403, detail="The pharmacy account is inactive")


def _product_key(name: str, strength: str) -> str:
    canonical = "\\n".join(" ".join(part.casefold().split()) for part in (name, strength))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _stock_query(db: Session, pharmacy_id: int, key: str):
    return db.query(PharmacyInventoryBatch).filter(
        PharmacyInventoryBatch.pharmacy_id == pharmacy_id,
        PharmacyInventoryBatch.product_key == key,
        PharmacyInventoryBatch.expires_on >= get_current_ist_time().date(),
        PharmacyInventoryBatch.quantity_on_hand > 0,
        PharmacyInventoryBatch.is_deleted.is_(False),
    )


def _order_data(db: Session, order: PharmacyOrder, link: PharmacyPrescriptionOrder | None = None) -> dict:
    state = order.status
    if link and state != "Dispensed":
        current = db.get(PrescriptionVerification, link.verification_id)
        rx = db.get(Prescription, link.prescription_id)
        if not current or not rx or rx.deleted_at or rx.status != "ACTIVE":
            state = "Unavailable"
        elif verification_status(current) != "active":
            state = verification_status(current).capitalize()

    alt_requests = []
    if link:
        alt_requests = db.query(PrescriptionAlternativeRequest).filter(
            PrescriptionAlternativeRequest.prescription_id == link.prescription_id,
        ).order_by(PrescriptionAlternativeRequest.id.desc()).all()

    items = []
    for item in order.items:
        available = None
        if link:
            batches = _stock_query(db, link.pharmacy_id, _product_key(item.medicine_name, item.strength or "")).all()
            available = sum(batch.quantity_on_hand for batch in batches)
        matched_alts = [
            {
                "request_uid": req.request_uid,
                "proposed_product_name": req.proposed_product_name,
                "proposed_manufacturer": req.proposed_manufacturer,
                "status": req.status,
                "reviewer_role": req.reviewer_role,
                "reviewer_name": req.reviewer_name,
                "review_reason": req.review_reason,
            }
            for req in alt_requests
            if req.original_medicine_name.strip().lower() == item.medicine_name.strip().lower()
        ]
        approved_alt = next((a for a in matched_alts if a["status"] == "APPROVED"), None)
        approved_stock = None
        if link and approved_alt:
            alt_batches = _stock_query(db, link.pharmacy_id, _product_key(approved_alt["proposed_product_name"], item.strength or "")).all()
            approved_stock = sum(batch.quantity_on_hand for batch in alt_batches)
        items.append({
            "id": item.id, "name": item.medicine_name, "strength": item.strength, "dosage": item.dosage,
            "frequency": item.frequency, "duration_days": item.duration_days, "instructions": item.instructions,
            "prescribed": item.quantity_prescribed, "dispensed": item.quantity_dispensed, "available": available,
            "approved_substitution": approved_alt,
            "approved_substitution_available": approved_stock,
            "substitution_requests": matched_alts,
        })
    return {
        "order_uid": order.order_uid, "source": order.source, "status": state,
        "created_at": order.created_at, "dispensed_at": order.dispensed_at, "items": items,
        "external_patient_name": order.external_patient_name if order.source == "External" else None,
        "external_doctor_name": order.external_doctor_name if order.source == "External" else None,
        "external_hospital_name": order.external_hospital_name if order.source == "External" else None,
    }


@router.post("/orders/manual")
def create_manual_prescription(
    request: ManualPrescriptionRequest,
    db: Session = Depends(get_db),
    pharmacy: Pharmacy = Depends(current_pharmacy),
):
    order = PharmacyOrder(
        source="External", created_by=pharmacy.user_id, external_patient_name=request.external_patient_name,
        external_doctor_name=request.external_doctor_name, external_hospital_name=request.external_hospital_name,
        notes=request.notes, status="Pending",
        items=[PharmacyOrderItem(**item.model_dump()) for item in request.items],
    )
    db.add(order)
    db.commit()
    return success_response({"order_uid": order.order_uid}, "External prescription recorded")


@router.put("/orders/{order_uid}/verify")
def verify_manual_order(
    order_uid: str,
    db: Session = Depends(get_db),
    pharmacy: Pharmacy = Depends(current_pharmacy),
):
    order = db.query(PharmacyOrder).filter_by(
        order_uid=order_uid, source="External", created_by=pharmacy.user_id, is_deleted=False,
    ).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != "Pending":
        raise HTTPException(status_code=409, detail="Only pending manual orders can be verified")
    order.status = "Verified"
    log_privacy_event(db, actor_id=pharmacy.user_id, actor_role="pharmacist", resource="pharmacy_order",
                      resource_id=order.id, action="pharmacy_manual_review")
    return success_response({"order_uid": order_uid, "status": order.status}, "Manual order reviewed")


def _visible_orders(db: Session, pharmacy: Pharmacy, fulfillment_enabled: bool):
    query = db.query(PharmacyOrder).filter(PharmacyOrder.is_deleted.is_(False))
    manual = (PharmacyOrder.source == "External") & (PharmacyOrder.created_by == pharmacy.user_id)
    if fulfillment_enabled:
        return query.outerjoin(PharmacyPrescriptionOrder, PharmacyPrescriptionOrder.order_id == PharmacyOrder.id).filter(
            or_(manual, PharmacyPrescriptionOrder.pharmacy_id == pharmacy.id),
        )
    return query.filter(manual)


@router.get("/queue")
def get_pharmacy_queue(db: Session = Depends(get_db), pharmacy: Pharmacy = Depends(current_pharmacy)):
    enabled = _fulfillment_enabled(db)
    query = _visible_orders(db, pharmacy, enabled).order_by(
        case((PharmacyOrder.status == "Dispensed", 1), else_=0), PharmacyOrder.id.desc(),
    ).limit(100)
    rows = query.add_entity(PharmacyPrescriptionOrder).all() if enabled else [(order, None) for order in query.all()]
    return success_response({
        "items": [_order_data(db, order, link) for order, link in rows],
        "fulfillment_enabled": enabled,
    }, "Pharmacy orders retrieved")


@router.get("/dashboard")
def get_dashboard_stats(db: Session = Depends(get_db), pharmacy: Pharmacy = Depends(current_pharmacy)):
    today_ist = datetime.combine(get_current_ist_time().date(), time.min, tzinfo=IST)
    start = today_ist.astimezone(timezone.utc).replace(tzinfo=None)
    end = start + timedelta(days=1)
    query = _visible_orders(db, pharmacy, _fulfillment_enabled(db))
    totals = dict(query.with_entities(PharmacyOrder.status, func.count(PharmacyOrder.id)).group_by(PharmacyOrder.status).all())
    return success_response({
        "pending": totals.get("Pending", 0) + totals.get("Verified", 0),
        "preparing": totals.get("Preparing", 0) + totals.get("Partially Dispensed", 0),
        "ready": totals.get("Ready", 0),
        "dispensed_today": query.filter(
            PharmacyOrder.status == "Dispensed", PharmacyOrder.dispensed_at >= start, PharmacyOrder.dispensed_at < end,
        ).count(),
    }, "Pharmacy counts retrieved")


@router.post("/orders/claim")
def claim_prescription(
    request: ClaimPrescription,
    db: Session = Depends(get_db),
    pharmacy: Pharmacy = Depends(current_pharmacy),
):
    _require_fulfillment(db, pharmacy)
    entry = db.query(PrescriptionVerification.id, PrescriptionVerification.prescription_id).filter_by(
        verification_id=request.verification_id,
    ).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Verification token was not found")
    if not entry.prescription_id:
        raise HTTPException(status_code=409, detail="This uploaded prescription requires manual review")

    rx = db.query(Prescription).filter_by(id=entry.prescription_id).populate_existing().with_for_update().first()
    if not rx:
        raise HTTPException(status_code=404, detail="Prescription not found")
    link = db.query(PharmacyPrescriptionOrder).filter_by(prescription_id=rx.id).with_for_update().first()
    verification = db.query(PrescriptionVerification).filter_by(id=entry.id).populate_existing().with_for_update().one()
    state = verification_status(verification)
    if state != "active":
        raise HTTPException(status_code=409, detail=f"The verification token is {state}")
    if verification.medical_record_id is not None or not is_dispensable(db, rx):
        raise HTTPException(status_code=409, detail="The prescription has no signed dispensing quantities")

    if link:
        order = db.get(PharmacyOrder, link.order_id)
        if order.status == "Dispensed":
            raise HTTPException(status_code=409, detail="This prescription has already been dispensed")
        if link.pharmacy_id != pharmacy.id:
            raise HTTPException(status_code=409, detail="This prescription has already been claimed by another pharmacy")
        link.verification_id = verification.id
    else:
        order = PharmacyOrder(
            source="Digital", status="Verified", patient_id=rx.patient_id, doctor_id=rx.doctor_id,
            created_by=pharmacy.user_id,
            items=[PharmacyOrderItem(
                medicine_name=item.medicine_name, strength=item.strength, dosage=item.dosage, frequency=item.frequency,
                quantity_prescribed=item.quantity,
                instructions=" · ".join(value for value in (item.route, item.special_instruction or item.food_instruction) if value),
            ) for item in rx.medicines],
        )
        db.add(order)
        db.flush()
        link = PharmacyPrescriptionOrder(
            order_id=order.id, prescription_id=rx.id, pharmacy_id=pharmacy.id, verification_id=verification.id,
        )
        db.add(link)
        log_privacy_event(db, actor_id=pharmacy.user_id, actor_role="pharmacist", resource="pharmacy_order",
                          resource_id=order.id, action="pharmacy_prescription_claim", commit=False)
    db.commit()
    return success_response(_order_data(db, order, link), "Prescription added to the pharmacy queue")


@router.get("/inventory/batches")
def list_inventory(db: Session = Depends(get_db), pharmacy: Pharmacy = Depends(current_pharmacy)):
    _require_fulfillment(db, pharmacy)
    batches = db.query(PharmacyInventoryBatch).filter_by(pharmacy_id=pharmacy.id, is_deleted=False).order_by(
        PharmacyInventoryBatch.expires_on, PharmacyInventoryBatch.id,
    ).limit(200).all()
    return success_response({"items": [_batch_data(batch) for batch in batches]}, "Inventory retrieved")


def _batch_data(batch: PharmacyInventoryBatch) -> dict:
    return {
        "id": batch.id, "medicine_name": batch.medicine_name, "strength": batch.strength,
        "batch_number": batch.batch_number, "expires_on": batch.expires_on, "quantity": batch.quantity_on_hand,
    }


@router.post("/inventory/batches")
def receive_batch(
    request: StockBatch,
    db: Session = Depends(get_db),
    pharmacy: Pharmacy = Depends(current_pharmacy),
):
    _require_fulfillment(db, pharmacy)
    if request.expires_on < get_current_ist_time().date():
        raise HTTPException(status_code=400, detail="Expired batches cannot be added to stock")
    key = _product_key(request.medicine_name, request.strength)
    number = request.batch_number.strip()
    batch = db.query(PharmacyInventoryBatch).filter_by(
        pharmacy_id=pharmacy.id, product_key=key, batch_number=number,
    ).with_for_update().first()
    if batch:
        if batch.is_deleted or batch.received_quantity != request.quantity or batch.expires_on != request.expires_on:
            raise HTTPException(status_code=409, detail="This batch has already been registered with different details")
    else:
        batch = PharmacyInventoryBatch(
            pharmacy_id=pharmacy.id, product_key=key, batch_number=number, expires_on=request.expires_on,
            medicine_name=request.medicine_name.strip(), strength=request.strength.strip(),
            quantity_on_hand=request.quantity, received_quantity=request.quantity, created_by=pharmacy.user_id,
        )
        db.add(batch)
        db.flush()
        log_privacy_event(db, actor_id=pharmacy.user_id, actor_role="pharmacist", resource="pharmacy_batch",
                          resource_id=batch.id, action="pharmacy_stock_received")
    return success_response(_batch_data(batch), "Batch recorded")


def _receipt_data(receipt: PharmacyDispenseReceipt) -> dict:
    return {
        "id": receipt.id, "request_id": receipt.request_id, "status": receipt.order_status,
        "quantities": receipt.quantities, "batches": receipt.batch_allocations, "created_at": receipt.created_at,
    }


def _owned_order(db: Session, pharmacy: Pharmacy, order_uid: str):
    pair = db.query(PharmacyOrder, PharmacyPrescriptionOrder).join(
        PharmacyPrescriptionOrder, PharmacyPrescriptionOrder.order_id == PharmacyOrder.id,
    ).filter(
        PharmacyOrder.order_uid == order_uid, PharmacyOrder.is_deleted.is_(False),
        PharmacyPrescriptionOrder.pharmacy_id == pharmacy.id,
    ).first()
    if not pair:
        raise HTTPException(status_code=404, detail="Order not found")
    return pair


@router.get("/orders/{order_uid}/receipts")
def dispense_history(
    order_uid: str,
    db: Session = Depends(get_db),
    pharmacy: Pharmacy = Depends(current_pharmacy),
):
    _require_fulfillment(db, pharmacy)
    order, _ = _owned_order(db, pharmacy, order_uid)
    receipts = db.query(PharmacyDispenseReceipt).filter_by(order_id=order.id).order_by(
        PharmacyDispenseReceipt.id.desc(),
    ).limit(100).all()
    return success_response({"items": [_receipt_data(receipt) for receipt in receipts]}, "Dispensing history retrieved")


@router.post("/orders/{order_uid}/dispense")
def dispense_order(
    order_uid: str,
    request: DispensePrescription,
    db: Session = Depends(get_db),
    pharmacy: Pharmacy = Depends(current_pharmacy),
):
    _require_fulfillment(db, pharmacy)
    order, link = _owned_order(db, pharmacy, order_uid)
    quantities = {str(item_id): quantity for item_id, quantity in request.quantities.items()}
    receipt = db.query(PharmacyDispenseReceipt).filter_by(
        order_id=order.id, request_id=str(request.request_id),
    ).with_for_update().first()
    if receipt:
        if receipt.quantities != quantities:
            raise HTTPException(status_code=409, detail="This confirmation was already used for different quantities")
        return success_response(_receipt_data(receipt), "Dispensing already confirmed")

    rx = db.query(Prescription).filter_by(id=link.prescription_id).populate_existing().with_for_update().one()
    link = db.query(PharmacyPrescriptionOrder).filter_by(order_id=order.id).populate_existing().with_for_update().one()
    verification = db.query(PrescriptionVerification).filter_by(id=link.verification_id).populate_existing().with_for_update().one()
    order = db.query(PharmacyOrder).filter_by(id=order.id).populate_existing().with_for_update().one()
    state = verification_status(verification)
    if verification.prescription_id != rx.id or verification.medical_record_id is not None or state != "active":
        raise HTTPException(status_code=409, detail="An active verification token for this prescription is required")
    if order.status not in ("Verified", "Partially Dispensed") or not is_dispensable(db, rx):
        raise HTTPException(status_code=409, detail="This order cannot be dispensed")

    items = {
        item.id: item for item in db.query(PharmacyOrderItem).filter_by(order_id=order.id).populate_existing().with_for_update()
    }
    allocations = []
    for item_id, quantity in sorted(request.quantities.items()):
        item = items.get(item_id)
        if not item or quantity > item.quantity_prescribed - item.quantity_dispensed:
            raise HTTPException(status_code=409, detail="Quantity exceeds the remaining prescription")

        requested_sub = (request.substitutions.get(item_id) or "").strip()
        stock_medicine_name = item.medicine_name
        if requested_sub and requested_sub.lower() != item.medicine_name.strip().lower():
            from sqlalchemy import or_
            approved_req = db.query(PrescriptionAlternativeRequest).filter(
                PrescriptionAlternativeRequest.prescription_id == rx.id,
                PrescriptionAlternativeRequest.status == "APPROVED",
                func.lower(PrescriptionAlternativeRequest.original_medicine_name) == item.medicine_name.strip().lower(),
                or_(
                    PrescriptionAlternativeRequest.request_uid == requested_sub,
                    func.lower(PrescriptionAlternativeRequest.proposed_product_name) == requested_sub.lower(),
                ),
            ).first()
            if not approved_req:
                db.add(PrescriptionSubstitutionAudit(
                    request_id=None,
                    prescription_id=rx.id,
                    action="DISPENSE_BLOCKED_UNAPPROVED",
                    actor_user_id=pharmacy.user_id,
                    actor_role="pharmacist",
                    actor_name=pharmacy.registered_pharmacist_name or pharmacy.name,
                    previous_status="UNAPPROVED",
                    new_status="BLOCKED",
                    reason=f"Blocked unapproved substitution '{requested_sub}' for '{item.medicine_name}' during QR fulfillment.",
                    snapshot_json={"order_uid": order.order_uid, "item_id": item_id, "requested_substitute": requested_sub},
                ))
                db.commit()
                raise HTTPException(
                    status_code=409,
                    detail="Unapproved medicine substitution is blocked during QR fulfillment. Doctor or pharmacist approval is required.",
                )
            stock_medicine_name = approved_req.proposed_product_name
            db.add(PrescriptionSubstitutionAudit(
                request_id=approved_req.id,
                prescription_id=rx.id,
                action="DISPENSED_WITH_APPROVED_SUBSTITUTION",
                actor_user_id=pharmacy.user_id,
                actor_role="pharmacist",
                actor_name=pharmacy.registered_pharmacist_name or pharmacy.name,
                previous_status="APPROVED",
                new_status="DISPENSED",
                reason=f"Dispensed approved substitute '{stock_medicine_name}' for '{item.medicine_name}'.",
            ))

        batches = _stock_query(db, pharmacy.id, _product_key(stock_medicine_name, item.strength or "")).order_by(
            PharmacyInventoryBatch.expires_on, PharmacyInventoryBatch.id,
        ).with_for_update().all()
        remaining = quantity
        for batch in batches:
            taken = min(remaining, batch.quantity_on_hand)
            if taken:
                batch.quantity_on_hand -= taken
                allocations.append({
                    "item_id": item_id, "batch_id": batch.id, "batch_number": batch.batch_number,
                    "expires_on": batch.expires_on.isoformat(), "quantity": taken,
                })
                remaining -= taken
            if not remaining:
                break
        if remaining:
            raise HTTPException(status_code=409, detail="Insufficient unexpired stock for this confirmation")
        item.quantity_dispensed += quantity

    complete = all(item.quantity_dispensed == item.quantity_prescribed for item in items.values())
    order.status = "Dispensed" if complete else "Partially Dispensed"
    if complete:
        order.dispensed_at = utc_now()
    receipt = PharmacyDispenseReceipt(
        order_id=order.id, request_id=str(request.request_id), actor_id=pharmacy.user_id,
        quantities=quantities, batch_allocations=allocations, order_status=order.status,
    )
    db.add(receipt)
    db.flush()
    log_privacy_event(db, actor_id=pharmacy.user_id, actor_role="pharmacist", resource="pharmacy_dispense_receipt",
                      resource_id=receipt.id, action="pharmacy_dispense_confirmed")
    return success_response(_receipt_data(receipt), "Dispensing confirmed")
