"""Deterministic medicine safety & affordable alternative matching engine."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from medicine_models import (
    MedicineProduct,
    PrescriptionAlternativeRequest,
    PrescriptionSubstitutionAudit,
)
from models import Doctor, MedicalRecord, Patient, Prescription, User
from pharmacy_models import Pharmacy
from services.medicine_catalog import (
    DatabaseCatalogProvider,
    INDIAN_CATALOG_SOURCE_STATUS,
    PharmacyInventoryCatalogProvider,
    get_catalog_status,
)
from services.medicine_normalization import (
    NormalizedMedicineSpec,
    normalize_medicine_item,
)

MODIFIED_RELEASE_CODES = {"SR", "XR", "ER", "CR", "MR", "LA"}
HIGH_RISK_FORMULATION_MODIFIERS = {
    "liposomal",
    "lipid_complex",
    "colloidal_dispersion",
    "conventional_deoxycholate",
}

# Defense-in-depth safety list: NTI, biologics, and high-risk drugs excluded from auto-substitution
RESTRICTED_INGREDIENT_KEYWORDS = {
    "amphotericin",
    "warfarin",
    "digoxin",
    "levothyroxine",
    "lithium",
    "phenytoin",
    "carbamazepine",
    "theophylline",
    "cyclosporine",
    "tacrolimus",
    "amiodarone",
    "valproate",
    "valproic acid",
    "clozapine",
    "methotrexate",
    "heparin",
    "enoxaparin",
    "insulin",
    "adalimumab",
    "etanercept",
    "rituximab",
    "trastuzumab",
    "bevacizumab",
    "vancomycin",
    "colistin",
    "polymyxin",
    "doxorubicin",
    "paclitaxel",
}


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _ingredients_match_exact(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> bool:
    if not left or len(left) != len(right):
        return False
    try:
        left_norm = sorted(
            (str(x.get("name") or "").strip().lower(), float(x.get("strength_value") or 0), str(x.get("strength_unit") or "").strip().lower())
            for x in left
        )
        right_norm = sorted(
            (str(x.get("name") or "").strip().lower(), float(x.get("strength_value") or 0), str(x.get("strength_unit") or "").strip().lower())
            for x in right
        )
    except (TypeError, ValueError):
        return False
    for l_item, r_item in zip(left_norm, right_norm):
        if l_item[0] != r_item[0] or l_item[2] != r_item[2]:
            return False
        if abs(l_item[1] - r_item[1]) > 1e-4:
            return False
    return True


def _check_safety_exclusions(
    spec: NormalizedMedicineSpec,
    formulation_meta: Optional[dict[str, Any]] = None,
) -> tuple[bool, Optional[str]]:
    """Return (allowed, restriction_reason). Never auto-suggests NTI, biologic, high-risk, lipid/deoxycholate, or MR."""
    if spec.uncertain:
        return False, "Confirmation required: " + " ".join(spec.uncertainty_reasons)

    if (spec.formulation_modifier or "") in HIGH_RISK_FORMULATION_MODIFIERS:
        return (
            False,
            f"High-risk specialist review required: {spec.canonical_name} ({spec.formulation_modifier.replace('_', ' ')}) "
            "has distinct pharmacokinetics and toxicity — formulations of the same active ingredient are NOT interchangeable.",
        )

    for ing in spec.active_ingredients:
        ing_lower = str(ing.get("name") or "").strip().lower()
        for kw in RESTRICTED_INGREDIENT_KEYWORDS:
            if kw in ing_lower:
                return False, f"Excluded from automatic substitution: {ing.get('name')} is a narrow therapeutic index, biologic, or high-risk medicine requiring specialist review."

    if (spec.release_mechanism or "IR").upper() in MODIFIED_RELEASE_CODES:
        return False, f"Excluded from automatic substitution: modified-release ({spec.release_mechanism}) formulations require clinician review."

    if formulation_meta:
        ing_meta = formulation_meta.get("ingredient") or {}
        if ing_meta.get("is_nti"):
            return False, ing_meta.get("restriction_reason") or "Excluded: Narrow Therapeutic Index (NTI) medicine."
        if ing_meta.get("is_biologic"):
            return False, ing_meta.get("restriction_reason") or "Excluded: Biologic medicine requires physician-led switch."
        if ing_meta.get("is_high_risk") or ing_meta.get("substitution_restricted"):
            return False, ing_meta.get("restriction_reason") or "Excluded: Restricted high-risk medicine."
        if not formulation_meta.get("substitution_allowed", True):
            return False, formulation_meta.get("restriction_note") or "Excluded: Formulation substitution is restricted."
        if not formulation_meta.get("equivalence_evidence"):
            return False, "No verified therapeutic equivalence evidence is available for this formulation."

    return True, None


def _compute_cost_metrics(
    *,
    original_unit_price: Optional[float],
    alt_unit_price: Optional[float],
    prescribed_quantity: Optional[int],
) -> dict[str, Any]:
    alt_treatment_cost = (
        round(alt_unit_price * prescribed_quantity, 2)
        if (alt_unit_price is not None and prescribed_quantity is not None and prescribed_quantity > 0)
        else None
    )
    orig_treatment_cost = (
        round(original_unit_price * prescribed_quantity, 2)
        if (original_unit_price is not None and prescribed_quantity is not None and prescribed_quantity > 0)
        else None
    )

    if original_unit_price is not None and alt_unit_price is not None and original_unit_price > 0:
        qty_factor = prescribed_quantity if (prescribed_quantity and prescribed_quantity > 0) else 1
        savings_per_unit = round(original_unit_price - alt_unit_price, 2)
        savings_inr = round(savings_per_unit * qty_factor, 2)
        savings_pct = round((savings_per_unit / original_unit_price) * 100.0, 1)
    else:
        savings_per_unit = None
        savings_inr = None
        savings_pct = None

    return {
        "original_estimated_treatment_cost_inr": orig_treatment_cost,
        "alternative_estimated_treatment_cost_inr": alt_treatment_cost,
        "savings_per_unit_inr": savings_per_unit,
        "potential_savings_inr": savings_inr,
        "potential_savings_pct": savings_pct,
    }


def evaluate_medicine_alternatives(
    db: Session,
    item: dict[str, Any],
    *,
    record_requires_review: bool = False,
    record_confirmed: bool = True,
    existing_requests: list[PrescriptionAlternativeRequest] | None = None,
    catalog_provider: DatabaseCatalogProvider | None = None,
    inventory_provider: PharmacyInventoryCatalogProvider | None = None,
    catalog_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate one prescribed medicine for clinically safe, cost-transparent alternatives."""
    catalog = catalog_provider or DatabaseCatalogProvider()
    inventory = inventory_provider or PharmacyInventoryCatalogProvider()
    cat_stat = catalog_status or get_catalog_status(db)

    spec = normalize_medicine_item(
        db,
        item,
        record_requires_review=record_requires_review,
        record_confirmed=record_confirmed,
    )

    existing_for_med = [
        req for req in (existing_requests or [])
        if (req.original_medicine_name or "").strip().lower() == spec.original_name.strip().lower()
    ]
    latest_request = existing_for_med[0] if existing_for_med else None
    confirmation_status = latest_request.status if latest_request else "NOT_REQUESTED"

    base_payload: dict[str, Any] = {
        "original_medicine": spec.original_name,
        "canonical_name": spec.canonical_name,
        "verified_active_ingredients": spec.active_ingredients,
        "strength": spec.strength_display or None,
        "dosage_form": spec.dosage_form,
        "route": spec.route,
        "release_mechanism": spec.release_mechanism,
        "formulation_modifier": spec.formulation_modifier or None,
        "prescribed_quantity": spec.prescribed_quantity,
        "frequency": spec.frequency,
        "duration": spec.duration,
        "instructions": spec.instructions,
        "relationship_type": item.get("relationship_type") or "required",
        "treatment_group_id": item.get("treatment_group_id"),
        "uncertain_extraction": spec.uncertain,
        "requires_confirmation": spec.uncertain,
        "uncertainty_reasons": spec.uncertainty_reasons,
        "eligible_for_substitution": False,
        "exclusion_reason": None,
        "status_state": "DETAILS_REQUIRE_REVIEW",
        "original_price": None,
        "alternatives": [],
        "best_alternative": None,
        "confirmation_status": confirmation_status,
        "latest_request": _serialize_request(latest_request) if latest_request else None,
        "message": "",
    }

    if spec.uncertain or not spec.formulation_key:
        base_payload["status_state"] = "DETAILS_REQUIRE_REVIEW"
        base_payload["exclusion_reason"] = (
            " ".join(spec.uncertainty_reasons) if spec.uncertainty_reasons else "Incomplete medicine specification."
        )
        base_payload["message"] = "Extraction uncertain or incomplete. Confirm medicine details before generating alternatives."
        return base_payload

    # Check high-risk / safety exclusions BEFORE catalogue lookup when deterministic keywords/modifiers apply
    pre_allowed, pre_reason = _check_safety_exclusions(spec, None)
    if not pre_allowed:
        base_payload["status_state"] = "HIGH_RISK_SPECIALIST_REVIEW_REQUIRED"
        base_payload["exclusion_reason"] = pre_reason
        base_payload["message"] = "No verified alternative available."
        return base_payload

    if not cat_stat.get("available"):
        base_payload["status_state"] = "CATALOGUE_UNAVAILABLE"
        base_payload["exclusion_reason"] = cat_stat.get("message") or "Medicine catalogue is currently unavailable."
        base_payload["message"] = "Verified medicine catalogue unavailable."
        return base_payload

    products = catalog.find_formulation_products(db, spec.formulation_key)
    formulation_meta = products[0]["formulation"] if products else None

    # Safety & clinical equivalence gate
    allowed, exclusion_reason = _check_safety_exclusions(spec, formulation_meta)
    if not allowed:
        base_payload["status_state"] = "HIGH_RISK_SPECIALIST_REVIEW_REQUIRED"
        base_payload["exclusion_reason"] = exclusion_reason
        base_payload["message"] = "No verified alternative available."
        return base_payload

    if not products:
        base_payload["status_state"] = "NO_VERIFIED_ALTERNATIVES_AVAILABLE"
        base_payload["message"] = "No verified alternative available."
        return base_payload

    # Identify baseline/original product price if present in verified catalogue
    orig_lower = spec.original_name.lower()
    baseline_prod = None
    for p in products:
        b_lower = p["brand_name"].lower()
        if b_lower == orig_lower or b_lower in orig_lower or orig_lower in b_lower:
            if p["unit_price_inr"] is not None:
                baseline_prod = p
                break
    # Fallback baseline: highest verified non-PMBJP brand price for same exact formulation if prescribed brand unknown
    if not baseline_prod:
        non_pmbjp_priced = [p for p in products if not p["is_pmbjp"] and p["unit_price_inr"] is not None]
        if non_pmbjp_priced:
            non_pmbjp_priced.sort(key=lambda x: x["unit_price_inr"], reverse=True)
            baseline_prod = non_pmbjp_priced[0]

    original_unit_price = baseline_prod["unit_price_inr"] if baseline_prod else None
    if baseline_prod:
        orig_cost = (
            round(original_unit_price * spec.prescribed_quantity, 2)
            if (original_unit_price is not None and spec.prescribed_quantity)
            else None
        )
        base_payload["original_price"] = {
            "matched_product": baseline_prod["brand_name"],
            "manufacturer": baseline_prod["manufacturer"],
            "pack_size": baseline_prod["pack_size"],
            "pack_unit": baseline_prod["pack_unit"],
            "pack_price_inr": baseline_prod["pack_price_inr"],
            "unit_price_inr": original_unit_price,
            "estimated_treatment_cost_inr": orig_cost,
            "price_source": baseline_prod["price_source"],
            "price_last_updated": baseline_prod["price_last_updated"],
            "is_synthetic_staging": baseline_prod["is_synthetic_staging"],
        }

    # Build deterministic equivalent alternatives
    alternatives: list[dict[str, Any]] = []
    for p in products:
        # Must match active ingredients, strength, dosage form, route, release mechanism, and formulation modifier strictly
        if not _ingredients_match_exact(spec.active_ingredients, p["formulation"]["active_ingredients"]):
            continue
        if (p["dosage_form"] or "").lower() != (spec.dosage_form or "").lower():
            continue
        if (p["route"] or "").lower() != (spec.route or "").lower():
            continue
        if (p["release_mechanism"] or "IR").upper() != (spec.release_mechanism or "IR").upper():
            continue
        if (p.get("formulation_modifier") or "").lower() != (spec.formulation_modifier or "").lower():
            continue
        if baseline_prod and p["product_id"] == baseline_prod["product_id"]:
            continue
        if p["brand_name"].lower() == orig_lower:
            continue

        # Only propose alternatives that are either cheaper than baseline or PMBJP/generic when baseline unavailable
        alt_unit_price = p["unit_price_inr"]
        if original_unit_price is not None and alt_unit_price is not None and alt_unit_price >= original_unit_price:
            continue

        cost = _compute_cost_metrics(
            original_unit_price=original_unit_price,
            alt_unit_price=alt_unit_price,
            prescribed_quantity=spec.prescribed_quantity,
        )
        pharmacy_stock = inventory.check_pharmacy_availability(
            db,
            product_id=p["product_id"],
            brand_name=p["brand_name"],
            generic_name=p["generic_name"],
            strength_display=p["strength_display"],
        )

        # Match per-product approval status if patient already requested this product
        prod_req = next((r for r in existing_for_med if r.requested_product_id == p["product_id"]), None)

        alternatives.append({
            "product_id": p["product_id"],
            "product_uid": p["product_uid"],
            "product_name": p["brand_name"],
            "generic_name": p["generic_name"],
            "manufacturer": p["manufacturer"],
            "pack_size": p["pack_size"],
            "pack_unit": p["pack_unit"],
            "dosage_form": p["dosage_form"],
            "strength": p["strength_display"],
            "route": p["route"],
            "release_mechanism": p["release_mechanism"],
            "is_pmbjp": p["is_pmbjp"],
            "pmbjp_drug_code": p["pmbjp_drug_code"],
            "therapeutic_equivalence_code": p["formulation"]["therapeutic_equivalence_code"],
            "equivalence_evidence": p["formulation"]["equivalence_evidence"],
            "unit_price_inr": alt_unit_price,
            "pack_price_inr": p["pack_price_inr"],
            "nppa_ceiling_price_inr": p["nppa_ceiling_price_inr"],
            "price_source": p["price_source"] or p["source"],
            "price_last_updated": p["price_last_updated"],
            "is_synthetic_staging": p["is_synthetic_staging"],
            **cost,
            "pharmacy_availability": pharmacy_stock,
            "available_at_verified_pharmacy": len(pharmacy_stock) > 0,
            "confirmation_status": prod_req.status if prod_req else "NOT_REQUESTED",
            "request_uid": prod_req.request_uid if prod_req else None,
        })

    alternatives.sort(
        key=lambda a: (
            0 if a["unit_price_inr"] is not None else 1,
            a["unit_price_inr"] if a["unit_price_inr"] is not None else 999999.0,
        )
    )

    if not alternatives:
        base_payload["status_state"] = "NO_VERIFIED_ALTERNATIVES_AVAILABLE"
        base_payload["message"] = "No verified alternative available."
        return base_payload

    any_priced = any(a.get("unit_price_inr") is not None for a in alternatives)
    base_payload["eligible_for_substitution"] = True
    base_payload["alternatives"] = alternatives
    base_payload["best_alternative"] = alternatives[0]
    if not any_priced:
        base_payload["status_state"] = "PRICE_UNAVAILABLE"
        base_payload["message"] = "Verified equivalent formulation found, but verified pricing is currently unavailable."
    else:
        base_payload["status_state"] = "VERIFIED_ALTERNATIVES_AVAILABLE"
        base_payload["message"] = f"Found {len(alternatives)} verified equivalent alternative(s)."
    return base_payload


def evaluate_prescription_alternatives(
    db: Session,
    *,
    prescription: Optional[Prescription] = None,
    medical_record: Optional[MedicalRecord] = None,
    confirmed_uncertain: bool = False,
) -> dict[str, Any]:
    """Evaluate all medicines in either a digital Prescription or an uploaded prescription MedicalRecord."""
    if not prescription and not medical_record:
        raise ValueError("Provide either prescription or medical_record")

    cat_stat = get_catalog_status(db)
    items: list[dict[str, Any]] = []
    record_requires_review = False
    record_confirmed = True
    prescription_meta: dict[str, Any] = {}
    treatment_groups: list[dict[str, Any]] = []
    existing_requests: list[PrescriptionAlternativeRequest] = []

    if prescription:
        if cat_stat.get("has_requests_table"):
            existing_requests = (
                db.query(PrescriptionAlternativeRequest)
                .filter(PrescriptionAlternativeRequest.prescription_id == prescription.id)
                .order_by(PrescriptionAlternativeRequest.id.desc())
                .all()
            )
        for med in prescription.medicines:
            items.append({
                "medicine_name": med.medicine_name,
                "strength": med.strength,
                "unit": med.unit,
                "quantity": med.quantity,
                "route": med.route,
                "frequency": med.frequency,
                "duration": med.duration,
                "special_instruction": med.special_instruction or med.food_instruction,
            })
        prescription_meta = {
            "source_type": "digital_prescription",
            "prescription_id": prescription.id,
            "prescription_ref": prescription.prescription_id,
            "diagnosis": prescription.diagnosis,
            "created_at": prescription.created_at.isoformat() + "Z" if prescription.created_at else None,
        }
    else:
        assert medical_record is not None
        if cat_stat.get("has_requests_table"):
            existing_requests = (
                db.query(PrescriptionAlternativeRequest)
                .filter(PrescriptionAlternativeRequest.medical_record_id == medical_record.id)
                .order_by(PrescriptionAlternativeRequest.id.desc())
                .all()
            )
        structured = {}
        if medical_record.ai_structured_data:
            try:
                structured = json.loads(medical_record.ai_structured_data) if isinstance(medical_record.ai_structured_data, str) else medical_record.ai_structured_data
            except Exception:
                structured = {}
        evidence = structured.get("extraction_evidence") if isinstance(structured, dict) else None
        review_status = (evidence or {}).get("review_status") if isinstance(evidence, dict) else None
        treatment_groups = (structured.get("treatment_groups") if isinstance(structured, dict) else None) or []
        record_requires_review = (medical_record.ai_status == "MANUAL_REVIEW_REQUIRED")
        record_confirmed = confirmed_uncertain or (review_status == "patient_confirmed")

        parsed_meds = []
        if medical_record.detected_medicines:
            try:
                parsed_meds = json.loads(medical_record.detected_medicines) if isinstance(medical_record.detected_medicines, str) else medical_record.detected_medicines
            except Exception:
                parsed_meds = []
        if isinstance(parsed_meds, list):
            items = [m for m in parsed_meds if isinstance(m, dict)]

        prescription_meta = {
            "source_type": "uploaded_medical_record",
            "medical_record_id": medical_record.id,
            "prescription_ref": f"REC-{medical_record.id}",
            "document_title": medical_record.document_title or medical_record.original_filename,
            "ai_status": medical_record.ai_status,
            "requires_manual_review": record_requires_review,
            "patient_confirmed": bool(review_status == "patient_confirmed"),
            "clinical_verification_status": (
                "patient_confirmed_not_doctor_approved" if review_status == "patient_confirmed" else "unverified"
            ),
            "prescription_issue_date": (
                medical_record.prescription_issue_date.isoformat()
                if getattr(medical_record, "prescription_issue_date", None)
                else None
            ),
            "prescription_date_status": getattr(medical_record, "prescription_date_status", None) or "missing",
            "created_at": medical_record.uploaded_at.isoformat() + "Z" if medical_record.uploaded_at else None,
        }

    evaluated = [
        evaluate_medicine_alternatives(
            db,
            item,
            record_requires_review=record_requires_review,
            record_confirmed=record_confirmed,
            existing_requests=existing_requests,
            catalog_status=cat_stat,
        )
        for item in items
    ]

    # Prescription-level savings summary (strictly from verified priced non-mutually-exclusive items)
    total_original_cost = 0.0
    total_alternative_cost = 0.0
    total_savings_inr = 0.0
    priced_items_with_savings = 0
    uncertain_count = 0
    excluded_count = 0

    for entry in evaluated:
        if entry["uncertain_extraction"]:
            uncertain_count += 1
        elif entry["exclusion_reason"]:
            excluded_count += 1
        # Do NOT sum mutually exclusive OR alternative options as if taken together
        if entry.get("relationship_type") == "alternative_option":
            continue
        best = entry.get("best_alternative")
        if best and best.get("potential_savings_inr") is not None and best["potential_savings_inr"] > 0:
            priced_items_with_savings += 1
            qty = entry.get("prescribed_quantity") or 1
            orig_unit = (entry.get("original_price") or {}).get("unit_price_inr")
            alt_unit = best.get("unit_price_inr")
            if orig_unit is not None and alt_unit is not None:
                total_original_cost += orig_unit * qty
                total_alternative_cost += alt_unit * qty
                total_savings_inr += (orig_unit - alt_unit) * qty

    total_original_cost = round(total_original_cost, 2)
    total_alternative_cost = round(total_alternative_cost, 2)
    total_savings_inr = round(total_savings_inr, 2)
    total_savings_pct = (
        round((total_savings_inr / total_original_cost) * 100.0, 1)
        if total_original_cost > 0
        else None
    )

    # Determine prescription-level overall status_state
    item_states = {e.get("status_state") for e in evaluated}
    if not items or record_requires_review and not record_confirmed and uncertain_count == len(evaluated):
        overall_state = "DETAILS_REQUIRE_REVIEW"
    elif "VERIFIED_ALTERNATIVES_AVAILABLE" in item_states:
        overall_state = "VERIFIED_ALTERNATIVES_AVAILABLE"
    elif "PRICE_UNAVAILABLE" in item_states:
        overall_state = "PRICE_UNAVAILABLE"
    elif not cat_stat.get("available"):
        overall_state = "CATALOGUE_UNAVAILABLE"
    elif item_states == {"HIGH_RISK_SPECIALIST_REVIEW_REQUIRED"} or ("HIGH_RISK_SPECIALIST_REVIEW_REQUIRED" in item_states and not (item_states - {"HIGH_RISK_SPECIALIST_REVIEW_REQUIRED"})):
        overall_state = "HIGH_RISK_SPECIALIST_REVIEW_REQUIRED"
    elif "DETAILS_REQUIRE_REVIEW" in item_states and not (item_states - {"DETAILS_REQUIRE_REVIEW"}):
        overall_state = "DETAILS_REQUIRE_REVIEW"
    else:
        overall_state = "NO_VERIFIED_ALTERNATIVES_AVAILABLE"

    return {
        **prescription_meta,
        "status_state": overall_state,
        "catalogue_available": bool(cat_stat.get("available")),
        "catalogue_status": cat_stat.get("status"),
        "catalogue_message": cat_stat.get("message"),
        "treatment_groups": treatment_groups,
        "summary": {
            "total_medicines": len(evaluated),
            "medicines_with_verified_alternatives": sum(1 for e in evaluated if e["alternatives"]),
            "priced_savings_items": priced_items_with_savings,
            "uncertain_items": uncertain_count,
            "excluded_items": excluded_count,
            "estimated_original_cost_inr": total_original_cost if priced_items_with_savings else None,
            "estimated_alternative_cost_inr": total_alternative_cost if priced_items_with_savings else None,
            "potential_savings_inr": total_savings_inr if priced_items_with_savings else None,
            "potential_savings_pct": total_savings_pct,
            "preserves_original_prescription": True,
            "note": (
                "Potential savings compare verified unit prices. Actual savings depend on prescribed quantity, "
                "pharmacy availability, and doctor or pharmacist approval."
            ),
        },
        "items": evaluated,
        "requests": [_serialize_request(r) for r in existing_requests],
        "catalog_sources": INDIAN_CATALOG_SOURCE_STATUS,
    }


def _serialize_request(req: Optional[PrescriptionAlternativeRequest]) -> Optional[dict[str, Any]]:
    if not req:
        return None
    return {
        "request_uid": req.request_uid,
        "patient_id": req.patient_id,
        "prescription_id": req.prescription_id,
        "medical_record_id": req.medical_record_id,
        "original_medicine_name": req.original_medicine_name,
        "original_strength": req.original_strength,
        "original_dosage_form": req.original_dosage_form,
        "original_quantity": req.original_quantity,
        "original_unit_price_inr": req.original_unit_price_inr,
        "requested_product_id": req.requested_product_id,
        "proposed_product_name": req.proposed_product_name,
        "proposed_manufacturer": req.proposed_manufacturer,
        "proposed_pack_size": req.proposed_pack_size,
        "proposed_unit_price_inr": req.proposed_unit_price_inr,
        "estimated_savings_inr": req.estimated_savings_inr,
        "estimated_savings_pct": req.estimated_savings_pct,
        "status": req.status,
        "patient_consent_given": req.patient_consent_given,
        "patient_notes": req.patient_notes,
        "reviewer_role": req.reviewer_role,
        "reviewer_name": req.reviewer_name,
        "review_reason": req.review_reason,
        "reviewed_at": req.reviewed_at.isoformat() + "Z" if req.reviewed_at else None,
        "created_at": req.created_at.isoformat() + "Z" if req.created_at else None,
    }


def create_alternative_request(
    db: Session,
    *,
    patient: Patient,
    actor_user: User,
    prescription: Optional[Prescription],
    medical_record: Optional[MedicalRecord],
    original_medicine_name: str,
    requested_product_id: int,
    patient_consent_given: bool,
    patient_notes: Optional[str] = None,
    confirmed_uncertain: bool = False,
) -> dict[str, Any]:
    """Create an auditable patient request for doctor/pharmacist review of a verified alternative."""
    if not patient_consent_given:
        raise ValueError("Explicit patient consent is required to request a medicine alternative review.")

    evaluation = evaluate_prescription_alternatives(
        db,
        prescription=prescription,
        medical_record=medical_record,
        confirmed_uncertain=confirmed_uncertain,
    )
    matched_item = next(
        (
            item for item in evaluation["items"]
            if item["original_medicine"].strip().lower() == original_medicine_name.strip().lower()
        ),
        None,
    )
    if not matched_item:
        raise ValueError("The specified medicine does not belong to this prescription.")
    if matched_item["uncertain_extraction"]:
        raise ValueError("Cannot request alternatives for uncertain extraction before confirmation.")
    if matched_item["exclusion_reason"] or not matched_item["eligible_for_substitution"]:
        raise ValueError(matched_item["exclusion_reason"] or "No verified alternative available for this medicine.")

    chosen_alt = next(
        (alt for alt in matched_item["alternatives"] if alt["product_id"] == requested_product_id),
        None,
    )
    if not chosen_alt:
        raise ValueError("Selected product is not a clinically verified equivalent alternative for this medicine.")

    req = PrescriptionAlternativeRequest(
        patient_id=patient.id,
        prescription_id=prescription.id if prescription else None,
        medical_record_id=medical_record.id if medical_record else None,
        original_medicine_name=matched_item["original_medicine"],
        original_strength=matched_item.get("strength"),
        original_dosage_form=matched_item.get("dosage_form"),
        original_quantity=matched_item.get("prescribed_quantity"),
        original_unit_price_inr=(matched_item.get("original_price") or {}).get("unit_price_inr"),
        requested_product_id=chosen_alt["product_id"],
        proposed_product_name=chosen_alt["product_name"],
        proposed_manufacturer=chosen_alt["manufacturer"],
        proposed_pack_size=chosen_alt["pack_size"],
        proposed_unit_price_inr=chosen_alt["unit_price_inr"],
        estimated_savings_inr=chosen_alt.get("potential_savings_inr"),
        estimated_savings_pct=chosen_alt.get("potential_savings_pct"),
        status="PENDING_REVIEW",
        patient_consent_given=True,
        patient_notes=(patient_notes or "").strip() or None,
    )
    db.add(req)
    db.flush()

    audit = PrescriptionSubstitutionAudit(
        request_id=req.id,
        prescription_id=req.prescription_id,
        medical_record_id=req.medical_record_id,
        action="REQUESTED",
        actor_user_id=actor_user.id,
        actor_role="patient",
        actor_name=patient.full_name or "Patient",
        previous_status=None,
        new_status="PENDING_REVIEW",
        reason=req.patient_notes or "Patient requested affordable alternative review",
        snapshot_json={
            "original_medicine": req.original_medicine_name,
            "proposed_product": req.proposed_product_name,
            "estimated_savings_inr": req.estimated_savings_inr,
        },
    )
    db.add(audit)
    db.commit()
    db.refresh(req)
    return _serialize_request(req)


def review_alternative_request(
    db: Session,
    *,
    req: PrescriptionAlternativeRequest,
    reviewer: User,
    reviewer_name: str,
    decision: str,
    reason: str,
) -> dict[str, Any]:
    """Approve or reject an alternative request without mutating the original prescription."""
    norm_decision = decision.strip().upper()
    if norm_decision not in ("APPROVED", "REJECTED"):
        raise ValueError("Decision must be APPROVED or REJECTED.")
    if not (reason or "").strip():
        raise ValueError("Review reason is required.")
    if req.status != "PENDING_REVIEW":
        raise ValueError(f"Request is already {req.status}.")

    previous_status = req.status
    req.status = norm_decision
    req.reviewer_user_id = reviewer.id
    req.reviewer_role = reviewer.role
    req.reviewer_name = reviewer_name
    req.review_reason = reason.strip()
    req.reviewed_at = _utc_now_naive()

    db.add(
        PrescriptionSubstitutionAudit(
            request_id=req.id,
            prescription_id=req.prescription_id,
            medical_record_id=req.medical_record_id,
            action=norm_decision,
            actor_user_id=reviewer.id,
            actor_role=reviewer.role,
            actor_name=reviewer_name,
            previous_status=previous_status,
            new_status=norm_decision,
            reason=req.review_reason,
            snapshot_json={
                "original_medicine": req.original_medicine_name,
                "proposed_product": req.proposed_product_name,
            },
        )
    )
    db.commit()
    db.refresh(req)
    return _serialize_request(req)
