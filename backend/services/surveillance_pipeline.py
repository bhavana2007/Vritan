"""Event-driven durable clinical surveillance processing, episode deduplication & incremental aggregation."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import logging
import threading
from typing import Any, Optional

from sqlalchemy import func, inspect, select, update
from sqlalchemy.orm import Session, sessionmaker

from appointment_models import Appointment
from database import SessionLocal
from lab_models import DiagnosticResultVersion, LabOrder, LabOrderItem, LabResult, ResultVerification
from models import MedicalRecord, Patient, Prescription
from services.geo_registry import (
    match_geo_location,
    resolve_patient_residential_snapshot,
    resolve_treatment_facility_snapshot,
)
from services.surveillance_extractor import ensure_disease_catalog, extract_surveillance_signals
from surveillance_models import (
    ConsultationCompletionOutbox,
    ConsultationReport,
    ConsultationReportRevision,
    SurveillanceAlert,
    SurveillanceAuditLog,
    SurveillanceCase,
    SurveillanceCaseEvent,
    SurveillanceDailyAggregate,
    SurveillanceDisease,
    SurveillanceJob,
)


log = logging.getLogger(__name__)
LEASE = timedelta(minutes=2)
_RECALC_LOCK = threading.Lock()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def upsert_consultation_report(
    db: Session,
    appointment: Appointment,
    doctor_user_id: int,
    payload: dict[str, Any] | None = None,
    *,
    finalize: bool = False,
    change_reason: str | None = None,
    is_synthetic: bool = False,
    scenario_key: str | None = None,
    allow_gemini: bool = False,
    process_immediately: bool = True,
    refresh_aggregates: bool = True,
) -> tuple[ConsultationReport, SurveillanceJob | None]:
    """
    Create or revise a ConsultationReport linked to an Appointment without forcing duplicate entry,
    preserving immutable revisions and queueing a durable surveillance job when finalized or corrected.
    """
    data = payload or {}
    report = db.query(ConsultationReport).filter_by(appointment_id=appointment.id).first()
    now = _utc_now()

    symptoms_val = data.get("symptoms")
    if isinstance(symptoms_val, list):
        symptoms_json = json.dumps(symptoms_val, ensure_ascii=False)
    elif isinstance(symptoms_val, str):
        symptoms_json = symptoms_val
    else:
        symptoms_json = None

    exposure_val = data.get("probable_exposure_location")
    if isinstance(exposure_val, dict):
        exposure_json = json.dumps(exposure_val, ensure_ascii=False)
    elif isinstance(exposure_val, str):
        exposure_json = exposure_val
    else:
        exposure_json = None

    if report is None:
        report = ConsultationReport(
            appointment_id=appointment.id,
            patient_id=appointment.patient_id,
            doctor_id=doctor_user_id,
            prescription_id=data.get("prescription_id"),
            clinical_description=data.get("clinical_description") or data.get("clinical_notes"),
            chief_complaints=data.get("chief_complaints") or data.get("chief_complaint"),
            symptoms_json=symptoms_json,
            clinical_observations=data.get("clinical_observations"),
            preliminary_diagnosis=data.get("preliminary_diagnosis"),
            final_diagnosis=data.get("final_diagnosis") or data.get("diagnosis"),
            differential_diagnosis=data.get("differential_diagnosis"),
            prescribed_investigations=data.get("prescribed_investigations"),
            laboratory_findings=data.get("laboratory_findings"),
            follow_up_recommendations=data.get("follow_up_recommendations") or data.get("follow_up_notes"),
            clinical_outcome=data.get("clinical_outcome") or "Under Treatment",
            probable_exposure_location=exposure_json,
            disease_onset_date=data.get("disease_onset_date"),
            diagnosis_date=data.get("diagnosis_date") or (now.date() if (finalize or data.get("final_diagnosis") or data.get("diagnosis")) else None),
            severity=data.get("severity"),
            is_finalized=bool(finalize),
            finalized_at=now if finalize else None,
            revision_number=1,
            is_synthetic=is_synthetic,
        )
        db.add(report)
        db.flush()
    else:
        report.revision_number += 1
        for key, attr in (
            ("prescription_id", "prescription_id"),
            ("clinical_description", "clinical_description"),
            ("clinical_notes", "clinical_description"),
            ("chief_complaints", "chief_complaints"),
            ("chief_complaint", "chief_complaints"),
            ("clinical_observations", "clinical_observations"),
            ("preliminary_diagnosis", "preliminary_diagnosis"),
            ("final_diagnosis", "final_diagnosis"),
            ("diagnosis", "final_diagnosis"),
            ("differential_diagnosis", "differential_diagnosis"),
            ("prescribed_investigations", "prescribed_investigations"),
            ("laboratory_findings", "laboratory_findings"),
            ("follow_up_recommendations", "follow_up_recommendations"),
            ("follow_up_notes", "follow_up_recommendations"),
            ("clinical_outcome", "clinical_outcome"),
            ("disease_onset_date", "disease_onset_date"),
            ("diagnosis_date", "diagnosis_date"),
            ("severity", "severity"),
        ):
            if key in data and data[key] is not None:
                setattr(report, attr, data[key])
        if symptoms_json is not None:
            report.symptoms_json = symptoms_json
        if exposure_json is not None:
            report.probable_exposure_location = exposure_json
        if finalize and not report.is_finalized:
            report.is_finalized = True
            report.finalized_at = now
        if report.diagnosis_date is None and report.final_diagnosis:
            report.diagnosis_date = now.date()

    snapshot = {
        "clinical_description": report.clinical_description,
        "chief_complaints": report.chief_complaints,
        "symptoms_json": report.symptoms_json,
        "clinical_observations": report.clinical_observations,
        "preliminary_diagnosis": report.preliminary_diagnosis,
        "final_diagnosis": report.final_diagnosis,
        "differential_diagnosis": report.differential_diagnosis,
        "prescribed_investigations": report.prescribed_investigations,
        "laboratory_findings": report.laboratory_findings,
        "follow_up_recommendations": report.follow_up_recommendations,
        "clinical_outcome": report.clinical_outcome,
        "probable_exposure_location": report.probable_exposure_location,
        "severity": report.severity,
        "is_finalized": report.is_finalized,
    }
    db.add(ConsultationReportRevision(
        report_id=report.id,
        revision_number=report.revision_number,
        changed_by_user_id=doctor_user_id,
        change_reason=change_reason or ("finalized" if finalize else "updated"),
        snapshot_json=json.dumps(snapshot, default=str, ensure_ascii=False),
    ))
    db.flush()

    job: SurveillanceJob | None = None
    eff_scenario = scenario_key or ("nipah_449" if (is_synthetic or report.is_synthetic) else "live")
    if report.is_finalized:
        try:
            with db.begin_nested():
                job = enqueue_surveillance_job(
                    db,
                    source_type="consultation_report",
                    source_id=report.id,
                    source_revision=report.revision_number,
                    patient_id=report.patient_id,
                    appointment_id=report.appointment_id,
                    is_synthetic=is_synthetic or report.is_synthetic,
                    scenario_key=eff_scenario,
                )
        except Exception:
            if report.is_synthetic:
                raise
            log.warning("Queued surveillance reconciliation needed for report %s", report.id)
        # Try immediate non-blocking dispatch only when caller permits
        if process_immediately and job and job.status == "queued":
            process_surveillance_job(db, job, allow_gemini=False, refresh_aggregates=refresh_aggregates)
    if report.is_finalized:
        pending = db.get(ConsultationCompletionOutbox, appointment.id)
        if job is None:
            if pending is None:
                pending = ConsultationCompletionOutbox(appointment_id=appointment.id)
                db.add(pending)
            pending.payload_json = json.dumps({"report_id": report.id})
        elif pending:
            db.delete(pending)
    return report, job


def _scenario_for_job(job: SurveillanceJob) -> str:
    key = job.idempotency_key or ""
    if ":scen:" in key:
        return key.split(":scen:", 1)[1].strip() or "live"
    return "nipah_449" if job.is_synthetic else "live"


def enqueue_surveillance_job(
    db: Session,
    *,
    source_type: str,
    source_id: int,
    source_revision: int,
    patient_id: int,
    appointment_id: int | None = None,
    is_synthetic: bool = False,
    scenario_key: str = "live",
) -> SurveillanceJob | None:
    suffix = f":scen:{scenario_key}" if scenario_key and scenario_key != "live" else ""
    key = f"{source_type}:{source_id}:rev:{source_revision}{suffix}"
    existing = db.query(SurveillanceJob).filter_by(idempotency_key=key).first()
    if existing:
        return existing
    job = SurveillanceJob(
        idempotency_key=key,
        source_type=source_type,
        source_id=source_id,
        source_revision=source_revision,
        patient_id=patient_id,
        appointment_id=appointment_id,
        status="queued",
        next_attempt_at=_utc_now(),
        is_synthetic=is_synthetic,
    )
    db.add(job)
    db.flush()
    return job


def _payload_for_job(db: Session, job: SurveillanceJob) -> tuple[dict[str, Any], Appointment | None, int | None, datetime]:
    now = _utc_now()
    apt = db.get(Appointment, job.appointment_id) if job.appointment_id else None
    if job.source_type == "consultation_report":
        report = db.get(ConsultationReport, job.source_id)
        if not report or report.revision_number != job.source_revision:
            return {}, apt, None, now
        if apt is None:
            apt = db.get(Appointment, report.appointment_id)
        exposure = None
        if report.probable_exposure_location:
            try:
                exposure = json.loads(report.probable_exposure_location)
            except ValueError:
                exposure = None
        occurred = (apt.completed_at if apt else None) or report.finalized_at or report.created_at or now
        verified_results = []
        if apt and inspect(db.connection()).has_table(DiagnosticResultVersion.__tablename__):
            latest = db.query(DiagnosticResultVersion.order_id, func.max(DiagnosticResultVersion.version).label("version")).join(
                LabOrder, LabOrder.id == DiagnosticResultVersion.order_id,
            ).filter(
                LabOrder.appointment_id == apt.id, LabOrder.is_deleted.is_(False),
                DiagnosticResultVersion.status == "Finalized", DiagnosticResultVersion.reviewed_by.isnot(None),
            ).group_by(DiagnosticResultVersion.order_id).subquery()
            items = {item.id: item.test_name for item in db.query(LabOrderItem).join(LabOrder).filter(
                LabOrder.appointment_id == apt.id, LabOrderItem.is_deleted.is_(False),
            )}
            for (panels,) in db.query(DiagnosticResultVersion.panels).join(
                latest, (latest.c.order_id == DiagnosticResultVersion.order_id)
                & (latest.c.version == DiagnosticResultVersion.version),
            ):
                for panel in panels:
                    for parameter in panel.get("parameters", []):
                        value = str(parameter.get("text_value") or "").strip().lower()
                        if value in {"positive", "detected", "negative", "not detected"}:
                            verified_results.append(f"{items.get(panel.get('item_id'), '')} {parameter.get('name', '')} {value}")
        if apt and report.is_synthetic:
            verified_results.extend(f"{name} {value}" for name, value in db.query(
                LabResult.parameter_name, LabResult.value,
            ).join(LabOrderItem).join(LabOrder).join(ResultVerification).filter(
                LabOrder.appointment_id == apt.id, ResultVerification.status == "Verified",
            ))
        payload = {
            "clinical_description": report.clinical_description,
            "chief_complaints": report.chief_complaints,
            "clinical_observations": report.clinical_observations,
            "preliminary_diagnosis": report.preliminary_diagnosis,
            "final_diagnosis": report.final_diagnosis,
            "differential_diagnosis": report.differential_diagnosis,
            "prescribed_investigations": report.prescribed_investigations,
            "laboratory_findings": "; ".join(filter(None, [report.laboratory_findings, *verified_results])),
            "follow_up_recommendations": report.follow_up_recommendations,
            "clinical_outcome": report.clinical_outcome,
            "disease_onset_date": report.disease_onset_date,
            "diagnosis_date": report.diagnosis_date or occurred.date(),
            "confirmation_date": occurred.date(),
            "severity": report.severity,
            "probable_exposure_location": exposure,
            "report_id": report.id,
        }
        return payload, apt, report.doctor_id, occurred

    if job.source_type == "prescription":
        rx = db.get(Prescription, job.source_id)
        if not rx:
            return {}, apt, None, now
        occurred = rx.created_at or now
        payload = {
            "final_diagnosis": rx.diagnosis,
            "chief_complaints": rx.chief_complaint or rx.symptoms,
            "clinical_description": rx.notes,
            "clinical_observations": rx.clinical_findings,
            "follow_up_recommendations": rx.follow_up_notes,
            "diagnosis_date": occurred.date(),
            "confirmation_date": occurred.date(),
        }
        return payload, apt, rx.doctor_id, occurred

    if job.source_type == "medical_record":
        rec = db.get(MedicalRecord, job.source_id)
        if not rec:
            return {}, apt, None, now
        occurred = rec.uploaded_at or now
        payload = {
            "final_diagnosis": rec.condition,
            "clinical_description": rec.cleaned_text or rec.extracted_text or rec.notes,
            "diagnosis_date": rec.consultation_date or occurred.date(),
        }
        return payload, apt, None, occurred

    return {}, apt, None, now


def _find_or_create_episode(
    db: Session,
    *,
    patient_id: int,
    disease: SurveillanceDisease,
    ref_date: date,
    res_snap: dict[str, Any],
    treat_snap: dict[str, Any],
    is_synthetic: bool,
    scenario_key: str = "live",
) -> SurveillanceCase:
    """Reuse an open/recent episode within the reinfection window so multiple visits never double-count."""
    patient_cases = db.query(SurveillanceCase).filter(
        SurveillanceCase.patient_id == patient_id, SurveillanceCase.disease_id == disease.id,
    )
    existing_cases = (
        patient_cases.filter(SurveillanceCase.scenario_key == scenario_key,
                             SurveillanceCase.is_synthetic.is_(is_synthetic))
        .order_by(SurveillanceCase.episode_number.desc())
        .all()
    )
    window = timedelta(days=int(disease.reinfection_window_days or 90))
    for case in existing_cases:
        anchor = case.diagnosis_date or case.onset_date or (case.reported_at.date() if case.reported_at else ref_date)
        if abs((ref_date - anchor).days) <= window.days and case.status != "historical":
            return case

    newest = patient_cases.order_by(SurveillanceCase.episode_number.desc()).first()
    next_ep = newest.episode_number + 1 if newest else 1
    case = SurveillanceCase(
        patient_id=patient_id,
        disease_id=disease.id,
        episode_number=next_ep,
        status="suspected",
        clinical_verification_status="pending_verification",
        res_geo_id=res_snap["geo_id"],
        res_country=res_snap["country"],
        res_state=res_snap["state"],
        res_district=res_snap["district"],
        res_mandal=res_snap["mandal"],
        res_locality=res_snap["locality"],
        res_municipality=res_snap["municipality"],
        res_pin_code=res_snap["pin_code"],
        res_geo_status=res_snap["geo_status"],
        treat_org_id=treat_snap["org_id"],
        treat_branch_id=treat_snap["branch_id"],
        treat_facility_name=treat_snap["facility_name"],
        treat_is_independent_clinic=treat_snap["is_independent_clinic"],
        treat_is_teleconsultation=treat_snap["is_teleconsultation"],
        treat_country=treat_snap["country"],
        treat_state=treat_snap["state"],
        treat_district=treat_snap["district"],
        treat_mandal=treat_snap["mandal"],
        treat_locality=treat_snap["locality"],
        treat_pin_code=treat_snap["pin_code"],
        treat_latitude=treat_snap["latitude"],
        treat_longitude=treat_snap["longitude"],
        treat_geo_status=treat_snap["geo_status"],
        is_synthetic=is_synthetic,
        scenario_key=scenario_key,
    )
    db.add(case)
    db.flush()
    return case


def _recompute_case_from_events(db: Session, case: SurveillanceCase):
    active_events = (
        db.query(SurveillanceCaseEvent)
        .filter(SurveillanceCaseEvent.case_id == case.id, SurveillanceCaseEvent.active.is_(True))
        .order_by(SurveillanceCaseEvent.occurred_at.asc(), SurveillanceCaseEvent.id.asc())
        .all()
    )
    if not active_events:
        case.status = "withdrawn"
        case.clinical_verification_status = "withdrawn"
        case.confirmation_date = None
        return
    classes = [e.classification for e in active_events]
    latest_cls = active_events[-1].classification
    if latest_cls == "ruled_out":
        case.status = "ruled_out"
        case.clinical_verification_status = "ruled_out"
        case.confirmation_date = None
        return
    if "ruled_out" in classes:
        classes = classes[len(classes) - classes[::-1].index("ruled_out"):]
    case.confirmation_date = None if "confirmed" not in classes else case.confirmation_date
    if "confirmed" in classes:
        case.status = "confirmed"
        case.clinical_verification_status = "verified"
        if case.confirmation_date is None:
            case.confirmation_date = (case.diagnosis_date or _utc_now().date())
    elif "probable" in classes:
        case.status = "probable"
        case.clinical_verification_status = "pending_verification"
    elif "suspected" in classes:
        case.status = "suspected"
        case.clinical_verification_status = "pending_verification"
    elif "historical" in classes:
        case.status = "historical"
        case.clinical_verification_status = "historical_only"


def process_surveillance_job(
    db: Session,
    job: SurveillanceJob,
    *,
    allow_gemini: bool = False,
    refresh_aggregates: bool = True,
) -> SurveillanceJob:
    """Process one durable surveillance job idempotently, updating cases, aggregates & alerts."""
    if job.status in {"completed", "skipped_no_signal"}:
        return job

    now = _utc_now()
    claimed = db.execute(update(SurveillanceJob)
        .where(SurveillanceJob.id == job.id, SurveillanceJob.status == "queued")
        .values(status="processing", started_at=now, claim_until=now + LEASE,
                attempt_count=SurveillanceJob.attempt_count + 1))
    if claimed.rowcount != 1:
        return job
    db.refresh(job)

    savepoint = db.begin_nested()
    try:
        payload, apt, doctor_id, occurred = _payload_for_job(db, job)
        if not payload:
            job.status = "skipped_no_signal"
            job.claim_until = None
            job.completed_at = _utc_now()
            savepoint.commit()
            return job

        # Free-text clinical reports stay local. Redaction cannot guarantee removal of all identifiers.
        extraction = extract_surveillance_signals(db, payload, allow_gemini=False)
        job.api_used_gemini = bool(extraction.get("used_gemini"))

        # Deactivate prior events from previous revisions of this exact source before applying current revision
        prior_events = (
            db.query(SurveillanceCaseEvent)
            .filter(
                SurveillanceCaseEvent.source_type == job.source_type,
                SurveillanceCaseEvent.source_id == job.source_id,
                SurveillanceCaseEvent.source_revision < job.source_revision,
                SurveillanceCaseEvent.active.is_(True),
            )
            .all()
        )
        affected_cases: set[int] = set()
        for prev in prior_events:
            prev.active = False
            affected_cases.add(prev.case_id)

        signals = extraction.get("signals") or []
        if not signals:
            for cid in affected_cases:
                c = db.get(SurveillanceCase, cid)
                if c:
                    _recompute_case_from_events(db, c)
            if affected_cases and refresh_aggregates:
                recalculate_daily_aggregates(db, is_synthetic=job.is_synthetic)
                _evaluate_alerts(db, is_synthetic=bool(job.is_synthetic), scenario_key=_scenario_for_job(job))
            job.status = "skipped_no_signal"
            job.claim_until = None
            job.completed_at = _utc_now()
            savepoint.commit()
            return job

        patient = db.get(Patient, job.patient_id)
        res_snap = resolve_patient_residential_snapshot(db, patient, at_time=occurred)
        treat_snap = resolve_treatment_facility_snapshot(db, apt, doctor_id=doctor_id)
        ref_date = extraction.get("diagnosis_date") or extraction.get("onset_date") or occurred.date()
        exposure = payload.get("probable_exposure_location") or {}
        scenario_key = _scenario_for_job(job)

        for sig in signals:
            disease = db.get(SurveillanceDisease, sig["disease_id"])
            if not disease:
                continue
            case = _find_or_create_episode(
                db,
                patient_id=job.patient_id,
                disease=disease,
                ref_date=ref_date,
                res_snap=res_snap,
                treat_snap=treat_snap,
                is_synthetic=bool(job.is_synthetic),
                scenario_key=scenario_key,
            )
            affected_cases.add(case.id)

            existing_ev = (
                db.query(SurveillanceCaseEvent)
                .filter_by(
                    case_id=case.id,
                    source_type=job.source_type,
                    source_id=job.source_id,
                    source_revision=job.source_revision,
                )
                .first()
            )
            if not existing_ev:
                db.add(SurveillanceCaseEvent(
                    case_id=case.id,
                    source_type=job.source_type,
                    source_id=job.source_id,
                    source_revision=job.source_revision,
                    classification=sig["classification"],
                    confidence_score=float(sig["confidence_score"]),
                    source_text_snippet=sig.get("source_text"),
                    extracted_json=json.dumps({
                        "disease_code": sig["disease_code"],
                        "source_field": sig["source_field"],
                        "symptoms": extraction.get("symptoms"),
                    }),
                    facility_name=treat_snap["facility_name"],
                    branch_id=treat_snap["branch_id"],
                    occurred_at=now if job.source_revision > 1 else occurred,
                    active=True,
                ))

            # Update episode metadata cleanly
            if extraction.get("onset_date") and not case.onset_date:
                case.onset_date = extraction["onset_date"]
            if extraction.get("diagnosis_date"):
                case.diagnosis_date = extraction["diagnosis_date"]
            if extraction.get("severity"):
                case.severity = extraction["severity"]
            if extraction.get("clinical_outcome"):
                case.clinical_outcome = extraction["clinical_outcome"]
            if extraction.get("lab_evidence_summary"):
                case.lab_evidence_summary = extraction["lab_evidence_summary"]
            if payload.get("report_id"):
                case.primary_report_id = payload["report_id"]
            case.extraction_model = extraction["extraction_model"]
            case.confidence_score = max(float(case.confidence_score or 0.0), float(sig["confidence_score"]))
            case.confidence_methodology = extraction["confidence_methodology"]
            if isinstance(exposure, dict) and exposure.get("verified") is True:
                state, district, mandal = (exposure.get(field) for field in ("state", "district", "mandal"))
                if all(isinstance(value, str) and value.strip() for value in (state, district, mandal)):
                    location = match_geo_location(db, state=state, district=district, mandal=mandal)
                    if location:
                        case.exp_country = location.country
                        case.exp_state = location.state
                        case.exp_district = location.district
                        case.exp_mandal = location.mandal
                        case.exp_locality = location.locality
                        case.exp_verified = True

            db.flush()
            _recompute_case_from_events(db, case)

        # Recompute any previously impacted episodes (e.g. edited report dropped prior diagnosis)
        for cid in affected_cases:
            c = db.get(SurveillanceCase, cid)
            if c:
                _recompute_case_from_events(db, c)

        db.flush()
        if refresh_aggregates:
            recalculate_daily_aggregates(db, is_synthetic=job.is_synthetic)
            _evaluate_alerts(db, is_synthetic=bool(job.is_synthetic), scenario_key=scenario_key)

        job.status = "completed"
        job.claim_until = None
        job.last_error = None
        job.completed_at = _utc_now()
        savepoint.commit()
        return job
    except Exception as exc:
        savepoint.rollback()
        log.warning("Surveillance processing error for job %s: %s", job.id, type(exc).__name__)
        job.claim_until = None
        job.last_error = type(exc).__name__
        if job.attempt_count >= job.max_attempts:
            job.status = "failed"
        else:
            job.status = "queued"
            job.next_attempt_at = _utc_now() + timedelta(seconds=60 * job.attempt_count)
        db.flush()
        return job


def recalculate_daily_aggregates(db: Session, *, is_synthetic: bool | None = None) -> int:
    """Rebuild incremental SurveillanceDailyAggregate rows deterministically from deduplicated cases."""
    with _RECALC_LOCK:
        case_q = db.query(SurveillanceCase).filter(SurveillanceCase.status != "withdrawn")
        agg_del = db.query(SurveillanceDailyAggregate)
        if is_synthetic is not None:
            case_q = case_q.filter(SurveillanceCase.is_synthetic.is_(bool(is_synthetic)))
            agg_del = agg_del.filter(SurveillanceDailyAggregate.is_synthetic.is_(bool(is_synthetic)))
        agg_del.delete(synchronize_session=False)
        db.flush()

        buckets: dict[tuple, dict[str, int]] = {}
        for c in case_q.all():
            metric_date = c.diagnosis_date or c.onset_date or (c.reported_at.date() if c.reported_at else _utc_now().date())
            dims = [
                ("residential", c.res_country or "India", c.res_state or "Unknown", c.res_district or "Unknown", c.res_mandal or "Unknown", c.res_geo_status != "mapped"),
                ("treatment", c.treat_country or "India", c.treat_state or "Unknown", c.treat_district or "Unknown", c.treat_mandal or "Unknown", c.treat_geo_status != "mapped"),
            ]
            if c.exp_verified and c.exp_state:
                dims.append(("exposure", c.exp_country or "India", c.exp_state, c.exp_district or "Unknown", c.exp_mandal or "Unknown", False))

            for dim, country, state, district, mandal, unmapped in dims:
                key = (dim, metric_date, c.disease_id, country, state, district, mandal, bool(c.is_synthetic))
                b = buckets.setdefault(key, {
                    "suspected": 0, "probable": 0, "confirmed": 0, "ruled_out": 0,
                    "pending": 0, "unknown_geo": 0, "recovered": 0, "deceased": 0,
                })
                if c.status == "suspected":
                    b["suspected"] += 1
                elif c.status == "probable":
                    b["probable"] += 1
                elif c.status == "confirmed":
                    b["confirmed"] += 1
                elif c.status == "ruled_out":
                    b["ruled_out"] += 1
                if c.clinical_verification_status == "pending_verification":
                    b["pending"] += 1
                if unmapped:
                    b["unknown_geo"] += 1
                if (c.clinical_outcome or "").lower() == "recovered":
                    b["recovered"] += 1
                elif (c.clinical_outcome or "").lower() == "deceased":
                    b["deceased"] += 1

        rows = [
            SurveillanceDailyAggregate(
                dimension=dim,
                metric_date=mdate,
                disease_id=dis_id,
                country=country,
                state=state,
                district=district,
                mandal=mandal,
                is_synthetic=synth,
                suspected_count=vals["suspected"],
                probable_count=vals["probable"],
                confirmed_count=vals["confirmed"],
                ruled_out_count=vals["ruled_out"],
                pending_verification_count=vals["pending"],
                unknown_geo_count=vals["unknown_geo"],
                recovered_count=vals["recovered"],
                deceased_count=vals["deceased"],
            )
            for (dim, mdate, dis_id, country, state, district, mandal, synth), vals in buckets.items()
        ]
        if rows:
            db.add_all(rows)
        db.flush()
        return len(rows)


def _evaluate_alerts(db: Session, *, is_synthetic: bool, scenario_key: str | None = None):
    ensure_disease_catalog(db)
    diseases = {d.id: d for d in db.query(SurveillanceDisease).all()}
    case_q = db.query(SurveillanceCase).filter(
        SurveillanceCase.is_synthetic.is_(is_synthetic),
        SurveillanceCase.status.in_(["confirmed", "suspected", "probable"]),
    )
    if scenario_key:
        case_q = case_q.filter(SurveillanceCase.scenario_key == scenario_key)
    if not is_synthetic:
        case_q = case_q.filter(SurveillanceCase.diagnosis_date == _utc_now().date())
    cases = case_q.all()

    district_counts: dict[tuple[int, str, str, str], int] = {}
    for c in cases:
        if c.res_state and c.res_state != "Unknown" and c.res_district and c.res_district != "Unknown":
            k_res = (c.disease_id, "residential", c.res_state, c.res_district)
            district_counts[k_res] = district_counts.get(k_res, 0) + (1 if c.status == "confirmed" else 0)
        if c.treat_state and c.treat_state != "Unknown" and c.treat_district and c.treat_district != "Unknown":
            k_tr = (c.disease_id, "treatment", c.treat_state, c.treat_district)
            district_counts[k_tr] = district_counts.get(k_tr, 0) + (1 if c.status == "confirmed" else 0)
        if c.exp_verified and c.exp_state and c.exp_district and c.exp_district != "Unknown":
            key = (c.disease_id, "exposure", c.exp_state, c.exp_district)
            district_counts[key] = district_counts.get(key, 0) + int(c.status == "confirmed")

    eff_scen = scenario_key or ("nipah_449" if is_synthetic else "live")
    # Create/update active threshold alerts cleanly without patient PII
    active_keys = set()
    for (dis_id, dim, state, district), count in district_counts.items():
        dis = diseases.get(dis_id)
        if not dis or not dis.notifiable:
            continue
        thresh = int(dis.alert_threshold_daily or 5)
        if count >= thresh:
            active_keys.add((dis_id, dim, state, district))
            matching_alerts = (
                db.query(SurveillanceAlert)
                .filter_by(disease_id=dis_id, dimension=dim, state=state, district=district, is_synthetic=is_synthetic, scenario_key=eff_scen)
                .filter(SurveillanceAlert.status != "withdrawn_after_correction")
            )
            if not is_synthetic:
                matching_alerts = matching_alerts.filter(func.date(SurveillanceAlert.triggered_at) == _utc_now().date())
            alert = matching_alerts.first()
            prefix = "[SYNTHETIC — NOT A REAL OUTBREAK] " if is_synthetic else ""
            if not alert:
                db.add(SurveillanceAlert(
                    disease_id=dis_id,
                    dimension=dim,
                    country="India",
                    state=state,
                    district=district,
                    severity="CRITICAL" if count >= thresh * 3 else "HIGH",
                    title=f"{prefix}{dis.canonical_name} cluster threshold exceeded in {district}, {state} ({dim})",
                    summary=f"{count} verified/confirmed cases reported (threshold {thresh}); aggregate alert without patient PII.",
                    case_count=count,
                    threshold_used=thresh,
                    status="active",
                    is_synthetic=is_synthetic,
                    scenario_key=eff_scen,
                ))
            else:
                alert.case_count = count
                alert.severity = "CRITICAL" if count >= thresh * 3 else "HIGH"
                alert.summary = f"{count} verified/confirmed cases reported (threshold {thresh}); aggregate alert without patient PII."

    # Withdraw alerts if underlying cases were ruled out or edited below threshold
    existing_alerts = db.query(SurveillanceAlert).filter(
        SurveillanceAlert.is_synthetic.is_(is_synthetic),
        SurveillanceAlert.status == "active",
    ).all()
    for alert in existing_alerts:
        if alert.scenario_key != eff_scen:
            continue
        if not is_synthetic and alert.triggered_at.date() != _utc_now().date():
            continue
        key = (alert.disease_id, alert.dimension, alert.state or "", alert.district or "")
        if district_counts.get(key, 0) < alert.threshold_used:
            alert.status = "withdrawn_after_correction"
            alert.withdrawn_reason = "Corrected/ruled-out clinical reports reduced regional case count below threshold"
    db.flush()


def process_due_surveillance_jobs(factory=SessionLocal, *, limit: int = 8) -> int:
    """Reclaim expired worker leases across Render sleep/restart and process queued surveillance jobs."""
    now = _utc_now()
    processed = 0
    with factory.begin() as db:
        pending_completions = db.query(ConsultationCompletionOutbox).order_by(
            ConsultationCompletionOutbox.created_at, ConsultationCompletionOutbox.appointment_id,
        ).limit(limit).with_for_update().all()
        for pending in pending_completions:
            appointment = db.get(Appointment, pending.appointment_id)
            if appointment and appointment.status == "Completed" and not appointment.is_deleted:
                try:
                    with db.begin_nested():
                        payload = json.loads(pending.payload_json)
                        if payload.get("report_id"):
                            report = db.query(ConsultationReport).filter_by(
                                id=payload["report_id"], appointment_id=appointment.id, is_finalized=True,
                            ).with_for_update().one()
                            enqueue_surveillance_job(
                                db, source_type="consultation_report", source_id=report.id,
                                source_revision=report.revision_number, patient_id=report.patient_id,
                                appointment_id=report.appointment_id,
                            )
                            db.delete(pending)
                        else:
                            for field in ("disease_onset_date", "diagnosis_date"):
                                if payload.get(field):
                                    payload[field] = date.fromisoformat(payload[field])
                            upsert_consultation_report(
                                db, appointment, appointment.doctor_id, payload, finalize=True,
                                change_reason="appointment_completed", process_immediately=False,
                            )
                except Exception:
                    log.warning("Consultation completion recovery deferred for appointment %s", appointment.id)
        db.execute(
            update(SurveillanceJob)
            .where(SurveillanceJob.status == "processing", SurveillanceJob.claim_until <= now)
            .values(status="queued", claim_until=None, next_attempt_at=now)
        )
        db.execute(
            update(SurveillanceJob)
            .where(
                SurveillanceJob.status == "failed",
                SurveillanceJob.attempt_count < SurveillanceJob.max_attempts,
                SurveillanceJob.next_attempt_at <= now,
            )
            .values(status="queued", claim_until=None)
        )
        due_ids = db.scalars(
            select(SurveillanceJob.id)
            .where(SurveillanceJob.status == "queued", SurveillanceJob.next_attempt_at <= _utc_now())
            .order_by(SurveillanceJob.next_attempt_at.asc(), SurveillanceJob.id.asc())
            .limit(limit)
        ).all()
    for job_id in due_ids:
        with factory.begin() as db:
            job = db.get(SurveillanceJob, job_id)
            if job and job.status == "queued":
                process_surveillance_job(db, job, allow_gemini=False)
                processed += 1
    return processed


def run_surveillance_backfill(
    db: Session,
    *,
    include_synthetic_only: bool = True,
    dry_run: bool = False,
    limit: int = 100,
    allow_gemini: bool = False,
    actor_user_id: int | None = None,
) -> dict[str, Any]:
    """
    Controlled, resumable backfill over existing finalized consultation reports.
    Blocks non-synthetic historical patient data unless explicitly authorized.
    """
    if not include_synthetic_only:
        raise ValueError("Processing real historical patient reports requires explicit institutional authorization; set include_synthetic_only=True.")

    reports = (
        db.query(ConsultationReport)
        .filter(
            ConsultationReport.is_finalized.is_(True),
            ConsultationReport.is_synthetic.is_(True),
        )
        .order_by(ConsultationReport.id.asc())
        .limit(limit)
        .all()
    )
    est_api_calls = len(reports) if allow_gemini else 0
    stats = {
        "dry_run": dry_run,
        "reports_scanned": len(reports),
        "estimated_gemini_calls": est_api_calls,
        "jobs_enqueued": 0,
        "jobs_completed": 0,
        "jobs_failed": 0,
        "signals_extracted": 0,
        "pending_review": 0,
        "unmapped_residential": 0,
        "unmapped_facility": 0,
        "api_calls_used": 0,
    }
    if not dry_run:
        for report in reports:
            job = enqueue_surveillance_job(
                db,
                source_type="consultation_report",
                source_id=report.id,
                source_revision=report.revision_number,
                patient_id=report.patient_id,
                appointment_id=report.appointment_id,
                is_synthetic=True,
            )
            if job:
                if job.attempt_count == 0:
                    stats["jobs_enqueued"] += 1
                process_surveillance_job(db, job, allow_gemini=allow_gemini)
                if job.status == "completed":
                    stats["jobs_completed"] += 1
                elif job.status == "failed":
                    stats["jobs_failed"] += 1
                if job.api_used_gemini:
                    stats["api_calls_used"] += 1

    cases = db.query(SurveillanceCase).filter(SurveillanceCase.is_synthetic.is_(True)).all()
    stats["verified_cases"] = sum(1 for c in cases if c.status == "confirmed")
    stats["signals_extracted"] = len(cases)
    stats["pending_review"] = sum(1 for c in cases if c.clinical_verification_status == "pending_verification")
    stats["unmapped_residential"] = sum(1 for c in cases if c.res_geo_status != "mapped")
    stats["unmapped_facility"] = sum(1 for c in cases if c.treat_geo_status != "mapped")
    stats["duplicate_reports_merged"] = max(0, db.query(SurveillanceCaseEvent).filter(SurveillanceCaseEvent.active.is_(True)).count() - len(cases))

    db.add(SurveillanceAuditLog(
        actor_user_id=actor_user_id,
        actor_role="admin",
        action="surveillance_backfill",
        jurisdiction_scope="Synthetic Staging",
        details_json=json.dumps(stats),
    ))
    db.flush()
    return stats
