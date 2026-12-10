"""Safe prescription re-analysis, version snapshots, conflict comparison, and quota/guard helpers."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import os
import re
from typing import Any, Optional

from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from models import MedicalRecord, MedicalRecordExtractionVersion
from services.prescription_reconciler import extract_base_drug_key
from services.provider_budget import get_provider_usage_summary


FAILURE_REASONS = {
    "providers_disabled",
    "unapproved_document",
    "quota_exhausted",
    "ai_quota_exceeded",
    "timeout",
    "ai_timeout",
    "network",
    "ai_network_error",
    "payload_too_large",
    "processing_error",
    "ocr_unreadable",
    "classification_unavailable",
    "ai_provider_unavailable",
    "ai_model_unavailable",
    "ai_parse_error",
    "api_error",
}

CRITICAL_MED_FIELDS = ("strength", "dosage", "route", "formulation", "relationship_type")
TRACKED_MED_FIELDS = ("name", "strength", "dosage", "route", "frequency", "duration", "formulation", "relationship_type")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _json_loads(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return fallback
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _norm_val(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip()).lower()


def _date_iso(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    s = str(val).strip()
    return s[:10] if s else None


def versions_table_available(db: Session) -> bool:
    try:
        return inspect(db.connection()).has_table(MedicalRecordExtractionVersion.__tablename__)
    except SQLAlchemyError:
        return False


def is_professionally_verified_record(record: MedicalRecord) -> bool:
    """Return True if a clinician/doctor has verified this record; must never be overwritten."""
    if (record.verification_status or "").strip().lower() in {
        "clinician_verified",
        "doctor_approved",
        "verified",
    }:
        return True
    structured = _json_loads(record.ai_structured_data, {})
    if isinstance(structured, dict):
        cv = str(structured.get("clinical_verification_status") or "").strip().lower()
        if cv in {"clinician_verified", "doctor_approved"}:
            return True
    return False


def get_daily_patient_reanalyze_limit() -> int:
    raw = os.getenv("VRITAN_PATIENT_REANALYZE_DAILY_LIMIT", "10").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 10


def check_reanalysis_usage_limit(db: Session, *, user_id: int) -> tuple[bool, Optional[str]]:
    """Check global provider quota and per-patient daily re-analysis allowance."""
    try:
        summary = get_provider_usage_summary()
        for prov in ("gemini", "ocr"):
            if summary.get(prov, {}).get("quota_exhausted"):
                return (
                    False,
                    f"Daily {prov.upper()} provider limit reached. Existing records remain preserved; try again later.",
                )
    except Exception:
        pass

    limit = get_daily_patient_reanalyze_limit()
    if versions_table_available(db):
        cutoff = _now_utc() - timedelta(hours=24)
        used = (
            db.query(MedicalRecordExtractionVersion)
            .filter(
                MedicalRecordExtractionVersion.triggered_by_user_id == user_id,
                MedicalRecordExtractionVersion.trigger_source == "patient_reanalyze",
                MedicalRecordExtractionVersion.status != "failed",
                MedicalRecordExtractionVersion.created_at >= cutoff,
            )
            .count()
        )
        if used >= limit:
            return (
                False,
                f"Daily re-analysis limit ({limit} per 24 hours) reached for your account. Your existing extractions remain intact.",
            )
    return True, None


def is_failed_extraction_result(extracted: dict[str, Any]) -> tuple[bool, Optional[str]]:
    """Detect whether an extraction pipeline run failed to produce a usable clinical extraction."""
    ai_status = str(extracted.get("ai_status") or "")
    reason = _json_loads(extracted.get("validation_errors"), "")
    reason_str = str(reason or "").strip().lower()
    if ai_status in {"AI_PROVIDER_UNAVAILABLE", "AI_PARSE_ERROR"}:
        return True, reason_str or ai_status.lower()
    if ai_status == "MANUAL_REVIEW_REQUIRED":
        if reason_str in FAILURE_REASONS:
            return True, reason_str
        if not extracted.get("detected_medicines") and not (extracted.get("extracted_text") or "").strip():
            return True, reason_str or "unreadable_document"
    return False, None


def snapshot_from_record(record: MedicalRecord) -> dict[str, Any]:
    structured = _json_loads(record.ai_structured_data, {})
    if not isinstance(structured, dict):
        structured = {}
    medicines = _json_loads(record.detected_medicines, [])
    if not isinstance(medicines, list):
        medicines = []
    conditions = _json_loads(record.probable_conditions, [])
    if not isinstance(conditions, list):
        conditions = []
    return {
        "ai_status": record.ai_status,
        "confidence_score": record.confidence_score,
        "ocr_quality_score": record.ocr_quality_score,
        "prescription_issue_date": _date_iso(getattr(record, "prescription_issue_date", None)),
        "prescription_date_raw": getattr(record, "prescription_date_raw", None),
        "prescription_date_status": getattr(record, "prescription_date_status", None) or "missing",
        "consultation_date": _date_iso(getattr(record, "consultation_date", None)),
        "document_title": record.document_title,
        "doctor_or_hospital": structured.get("doctor_or_hospital") or "",
        "probable_conditions": conditions,
        "medicines": medicines,
        "treatment_groups": structured.get("treatment_groups") or [],
        "extracted_text": record.extracted_text or "",
        "cleaned_text": record.cleaned_text or "",
    }


def snapshot_from_extracted(extracted: dict[str, Any]) -> dict[str, Any]:
    structured = extracted.get("ai_structured_data") or {}
    if not isinstance(structured, dict):
        structured = {}
    return {
        "ai_status": extracted.get("ai_status"),
        "confidence_score": extracted.get("confidence_score"),
        "ocr_quality_score": extracted.get("ocr_quality_score"),
        "prescription_issue_date": _date_iso(extracted.get("prescription_issue_date")),
        "prescription_date_raw": extracted.get("prescription_date_raw"),
        "prescription_date_status": extracted.get("prescription_date_status") or "missing",
        "consultation_date": _date_iso(extracted.get("consultation_date")),
        "document_title": extracted.get("document_title"),
        "doctor_or_hospital": structured.get("doctor_or_hospital") or "",
        "probable_conditions": extracted.get("final_conditions") or [],
        "medicines": extracted.get("detected_medicines") or [],
        "treatment_groups": structured.get("treatment_groups") or [],
        "extracted_text": extracted.get("extracted_text") or "",
        "cleaned_text": extracted.get("cleaned_text") or "",
    }


def build_extraction_comparison(previous: dict[str, Any], newly_extracted: dict[str, Any]) -> dict[str, Any]:
    """Compare previous vs newly extracted prescription data and flag any clinical conflicts."""
    diffs: list[dict[str, Any]] = []
    medicine_comparisons: list[dict[str, Any]] = []
    has_conflicts = False

    # 1. Compare prescription dates
    prev_issue = previous.get("prescription_issue_date")
    new_issue = newly_extracted.get("prescription_issue_date")
    if _norm_val(prev_issue) != _norm_val(new_issue):
        is_conflict = bool(prev_issue or new_issue)
        if is_conflict:
            has_conflicts = True
        diffs.append({
            "field": "prescription_issue_date",
            "label": "Prescription Issue Date",
            "category": "date",
            "previous_value": prev_issue or "Requires review / missing",
            "new_value": new_issue or "Requires review / missing",
            "severity": "critical",
            "reason": "Prescription issue date changed between extractions and requires review.",
        })

    prev_consult = previous.get("consultation_date")
    new_consult = newly_extracted.get("consultation_date")
    if _norm_val(prev_consult) != _norm_val(new_consult):
        diffs.append({
            "field": "consultation_date",
            "label": "Consultation Date",
            "category": "date",
            "previous_value": prev_consult or "Not recorded",
            "new_value": new_consult or "Not recorded",
            "severity": "warning",
            "reason": "Consultation date differs between extractions.",
        })

    # 2. Match medicines cleanly by (base_drug, formulation_modifier)
    def _group_by_key(meds: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for m in meds:
            if not isinstance(m, dict):
                continue
            name = str(m.get("name") or "").strip()
            if not name:
                continue
            base, mod = extract_base_drug_key(name, str(m.get("formulation") or ""))
            key = (base or _norm_val(name), mod)
            grouped.setdefault(key, []).append(m)
        return grouped

    prev_meds = previous.get("medicines") or []
    new_meds = newly_extracted.get("medicines") or []
    prev_grouped = _group_by_key(prev_meds)
    new_grouped = _group_by_key(new_meds)
    all_keys = list(dict.fromkeys(list(prev_grouped.keys()) + list(new_grouped.keys())))

    for key in all_keys:
        p_list = prev_grouped.get(key, [])
        n_list = new_grouped.get(key, [])
        pair_count = max(len(p_list), len(n_list))
        for idx in range(pair_count):
            p_med = p_list[idx] if idx < len(p_list) else None
            n_med = n_list[idx] if idx < len(n_list) else None
            med_label = (n_med or p_med or {}).get("name") or key[0]

            if p_med is None and n_med is not None:
                has_conflicts = True
                medicine_comparisons.append({
                    "status": "added",
                    "medicine_name": med_label,
                    "base_key": f"{key[0]}|{key[1]}",
                    "previous": None,
                    "current": n_med,
                    "changed_fields": ["added"],
                    "conflict_fields": ["medicine_added"],
                })
                diffs.append({
                    "field": f"medicine.added.{key[0]}",
                    "label": f"Newly Detected Medicine: {med_label}",
                    "category": "medicine",
                    "previous_value": "Not in previous extraction",
                    "new_value": " ".join(
                        str(x) for x in (med_label, n_med.get("strength"), n_med.get("route"), n_med.get("frequency")) if x
                    ),
                    "severity": "critical",
                    "reason": "Re-analysis detected a medicine absent from the previous extraction.",
                })
            elif p_med is not None and n_med is None:
                has_conflicts = True
                medicine_comparisons.append({
                    "status": "removed",
                    "medicine_name": med_label,
                    "base_key": f"{key[0]}|{key[1]}",
                    "previous": p_med,
                    "current": None,
                    "changed_fields": ["removed"],
                    "conflict_fields": ["medicine_removed"],
                })
                diffs.append({
                    "field": f"medicine.removed.{key[0]}",
                    "label": f"Previously Extracted Medicine Missing: {med_label}",
                    "category": "medicine",
                    "previous_value": " ".join(
                        str(x) for x in (med_label, p_med.get("strength"), p_med.get("route"), p_med.get("frequency")) if x
                    ),
                    "new_value": "Not detected in new extraction",
                    "severity": "critical",
                    "reason": "Previously recorded medicine was not matched in re-analysis; confirm before removing.",
                })
            elif p_med is not None and n_med is not None:
                changed_fields: list[str] = []
                conflict_fields: list[str] = []
                for fname in TRACKED_MED_FIELDS:
                    pv = p_med.get(fname)
                    nv = n_med.get(fname)
                    if _norm_val(pv) != _norm_val(nv):
                        changed_fields.append(fname)
                        if fname in CRITICAL_MED_FIELDS:
                            conflict_fields.append(fname)
                            has_conflicts = True
                        diffs.append({
                            "field": f"medicine.{key[0]}.{fname}",
                            "label": f"{med_label} — {fname.replace('_', ' ').title()}",
                            "category": "medicine",
                            "previous_value": str(pv or "Missing / unspecified"),
                            "new_value": str(nv or "Missing / unspecified"),
                            "severity": "critical" if fname in CRITICAL_MED_FIELDS else "warning",
                            "reason": (
                                f"Conflicting {fname.replace('_', ' ')} between previous and new extraction."
                                if fname in CRITICAL_MED_FIELDS
                                else f"{fname.replace('_', ' ').title()} changed between extractions."
                            ),
                        })
                if n_med.get("requires_manual_review") or n_med.get("field_conflicts"):
                    has_conflicts = True
                medicine_comparisons.append({
                    "status": "modified" if changed_fields else "unchanged",
                    "medicine_name": med_label,
                    "base_key": f"{key[0]}|{key[1]}",
                    "previous": p_med,
                    "current": n_med,
                    "changed_fields": changed_fields,
                    "conflict_fields": conflict_fields,
                })

    # 3. Doctor / hospital / diagnosis comparison
    if _norm_val(previous.get("doctor_or_hospital")) != _norm_val(newly_extracted.get("doctor_or_hospital")):
        diffs.append({
            "field": "doctor_or_hospital",
            "label": "Prescriber / Clinic",
            "category": "metadata",
            "previous_value": previous.get("doctor_or_hospital") or "Unspecified",
            "new_value": newly_extracted.get("doctor_or_hospital") or "Unspecified",
            "severity": "info",
            "reason": "Clinician or hospital name text differs.",
        })

    prev_conds = sorted({_norm_val(c) for c in (previous.get("probable_conditions") or []) if _norm_val(c)})
    new_conds = sorted({_norm_val(c) for c in (newly_extracted.get("probable_conditions") or []) if _norm_val(c)})
    if prev_conds != new_conds:
        diffs.append({
            "field": "probable_conditions",
            "label": "Diagnosis / Conditions",
            "category": "clinical",
            "previous_value": ", ".join(previous.get("probable_conditions") or []) or "None",
            "new_value": ", ".join(newly_extracted.get("probable_conditions") or []) or "None",
            "severity": "warning",
            "reason": "Extracted condition terms changed.",
        })

    # Flag conflict if the new extraction itself reports field conflicts or manual review uncertainty
    new_meds_uncertain = any(
        isinstance(m, dict) and (m.get("requires_manual_review") or m.get("field_conflicts"))
        for m in new_meds
    )
    if new_meds_uncertain:
        has_conflicts = True

    return {
        "has_differences": bool(diffs),
        "has_conflicts": has_conflicts,
        "requires_confirmation": bool(diffs) or has_conflicts,
        "conflict_count": sum(1 for d in diffs if d["severity"] == "critical"),
        "difference_count": len(diffs),
        "diffs": diffs,
        "medicine_comparisons": medicine_comparisons,
        "previous_summary": {
            "confidence_score": previous.get("confidence_score"),
            "ai_status": previous.get("ai_status"),
            "prescription_issue_date": prev_issue,
            "prescription_date_status": previous.get("prescription_date_status"),
            "consultation_date": prev_consult,
            "medicine_count": len(prev_meds),
        },
        "new_summary": {
            "confidence_score": newly_extracted.get("confidence_score"),
            "ai_status": newly_extracted.get("ai_status"),
            "prescription_issue_date": new_issue,
            "prescription_date_status": newly_extracted.get("prescription_date_status"),
            "consultation_date": new_consult,
            "medicine_count": len(new_meds),
        },
    }


def ensure_baseline_version(db: Session, record: MedicalRecord) -> Optional[MedicalRecordExtractionVersion]:
    """Ensure version 1 (initial extraction) exists before storing re-analyzed versions."""
    if not versions_table_available(db):
        return None
    existing = (
        db.query(MedicalRecordExtractionVersion)
        .filter(MedicalRecordExtractionVersion.medical_record_id == record.id)
        .order_by(MedicalRecordExtractionVersion.version_number.asc())
        .first()
    )
    if existing:
        return existing

    snap = snapshot_from_record(record)
    baseline = MedicalRecordExtractionVersion(
        medical_record_id=record.id,
        version_number=max(1, int(getattr(record, "extraction_version", None) or 1)),
        triggered_by_user_id=record.uploaded_by,
        trigger_source="initial_upload",
        status="active",
        ai_status=record.ai_status,
        confidence_score=record.confidence_score,
        ocr_quality_score=record.ocr_quality_score,
        prescription_issue_date=getattr(record, "prescription_issue_date", None),
        prescription_date_raw=getattr(record, "prescription_date_raw", None),
        prescription_date_status=getattr(record, "prescription_date_status", None),
        consultation_date=getattr(record, "consultation_date", None),
        detected_medicines_json=_json_dumps(snap["medicines"]),
        treatment_groups_json=_json_dumps(snap["treatment_groups"]),
        structured_data_json=_json_dumps(_json_loads(record.ai_structured_data, {})),
        comparison_diff_json=None,
        created_at=getattr(record, "extraction_date", None) or record.uploaded_at or _now_utc(),
        applied_at=getattr(record, "extraction_date", None) or record.uploaded_at or _now_utc(),
    )
    db.add(baseline)
    db.flush()
    return baseline


def next_version_number(db: Session, record_id: int) -> int:
    latest = (
        db.query(MedicalRecordExtractionVersion.version_number)
        .filter(MedicalRecordExtractionVersion.medical_record_id == record_id)
        .order_by(MedicalRecordExtractionVersion.version_number.desc())
        .first()
    )
    return (int(latest[0]) + 1) if latest else 1


def serialize_extraction_version(ver: MedicalRecordExtractionVersion) -> dict[str, Any]:
    return {
        "id": ver.id,
        "medical_record_id": ver.medical_record_id,
        "version_number": ver.version_number,
        "idempotency_key": ver.idempotency_key,
        "trigger_source": ver.trigger_source,
        "status": ver.status,
        "ai_status": ver.ai_status,
        "confidence_score": ver.confidence_score,
        "ocr_quality_score": ver.ocr_quality_score,
        "prescription_issue_date": _date_iso(ver.prescription_issue_date),
        "prescription_date_raw": ver.prescription_date_raw,
        "prescription_date_status": ver.prescription_date_status,
        "consultation_date": _date_iso(ver.consultation_date),
        "medicines": _json_loads(ver.detected_medicines_json, []),
        "treatment_groups": _json_loads(ver.treatment_groups_json, []),
        "comparison": _json_loads(ver.comparison_diff_json, None),
        "failure_reason": ver.failure_reason,
        "created_at": ver.created_at.isoformat() + "Z" if ver.created_at else None,
        "applied_at": ver.applied_at.isoformat() + "Z" if ver.applied_at else None,
        "reviewed_at": ver.reviewed_at.isoformat() + "Z" if ver.reviewed_at else None,
    }
