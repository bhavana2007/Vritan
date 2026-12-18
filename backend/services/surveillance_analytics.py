"""Epidemiological progression, statistical forecasting, resource intelligence & privacy-safe export."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from io import StringIO
import json
import math
from typing import Any

from sqlalchemy import func, inspect
from sqlalchemy.orm import Session

from appointment_models import Appointment
from lab_models import DiagnosticAssignment, DiagnosticResultVersion, LabOrder
from models import Doctor, Laboratory, Patient
from org_models import Branch, Organization
from pharmacy_models import Pharmacy, PharmacyInventoryBatch, PharmacyOrder
from surveillance_models import SurveillanceCase, SurveillanceDisease


def _bucket_period(dval: date | None, granularity: str) -> str:
    if dval is None:
        return "Undated"
    if granularity == "weekly":
        iso = dval.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if granularity == "monthly":
        return dval.strftime("%Y-%m")
    if granularity == "yearly":
        return dval.strftime("%Y")
    return dval.isoformat()


def compute_progression_and_playback(
    filtered_cases: list[tuple[SurveillanceCase, tuple[str, str, str, str, str | None, bool]]],
    *,
    granularity: str,
    date_field: str,
    case_date_fn,
) -> dict[str, Any]:
    """
    Aggregate temporal progression (daily/weekly/monthly/yearly) + playback frames by state/district.
    Never implies geographical progression proves inter-regional transmission.
    """
    buckets: dict[str, dict[str, Any]] = {}
    for c, (_country, c_state, c_dist, mandal, _loc, _unmapped) in filtered_cases:
        dval = case_date_fn(c, date_field)
        period = _bucket_period(dval, granularity)
        b = buckets.setdefault(
            period,
            {
                "period": period,
                "confirmed_cases": 0,
                "suspected_cases": 0,
                "probable_cases": 0,
                "ruled_out_cases": 0,
                "total": 0,
                "by_state": {},
                "by_district": {},
                "state_counts": {},
                "district_counts": {},
                "mandal_counts": {},
            },
        )
        b["total"] += 1
        for field, key in (
            ("state_counts", c_state),
            ("district_counts", f"{c_state}|{c_dist}"),
            ("mandal_counts", f"{c_state}|{c_dist}|{mandal}"),
        ):
            norm_key = key.lower()
            b[field][norm_key] = b[field].get(norm_key, 0) + int(c.status == "confirmed")
        if c.status == "confirmed":
            b["confirmed_cases"] += 1
            b["by_state"][c_state] = b["by_state"].get(c_state, 0) + 1
            dk = f"{c_dist}, {c_state}"
            b["by_district"][dk] = b["by_district"].get(dk, 0) + 1
        elif c.status == "suspected":
            b["suspected_cases"] += 1
        elif c.status == "probable":
            b["probable_cases"] += 1
        elif c.status == "ruled_out":
            b["ruled_out_cases"] += 1

    ordered = [buckets[k] for k in sorted(buckets.keys()) if k != "Undated"]
    timeline_frames = []
    cumulative = 0
    for frame in ordered:
        cumulative += frame["confirmed_cases"]
        frame["cumulative_confirmed_cases"] = cumulative
        timeline_frames.append({
            "period": frame["period"],
            "confirmed_cases": frame["confirmed_cases"],
            "suspected_cases": frame["suspected_cases"],
            "by_state": frame["by_state"],
            "by_district": frame["by_district"],
            "state_counts": frame["state_counts"],
            "district_counts": frame["district_counts"],
            "mandal_counts": frame["mandal_counts"],
        })

    return {
        "granularity": granularity,
        "series": ordered,
        "timeline_frames": timeline_frames,
        "interpretation_notice": (
            "Temporal and geographical playback depicts facility-reported clinical cases over time only; "
            "it does NOT establish person-to-person or inter-regional transmission pathways."
        ),
    }


def add_daily_indicators(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Use only observations with known reporting and preserve gaps in coverage."""
    dated = {date.fromisoformat(row["date"]): row for row in rows if row["date"] != "Undated"}
    cumulative = 0
    for day, row in sorted(dated.items()):
        cumulative += row["confirmed_cases"]
        row["cumulative_confirmed_cases"] = cumulative
        recent = [dated.get(day - timedelta(days=offset)) for offset in range(7)]
        past = [dated.get(day - timedelta(days=offset)) for offset in range(7, 35)]
        previous_day = dated.get(day - timedelta(days=1))
        row["moving_average_7d"] = round(sum(item["confirmed_cases"] for item in recent) / 7, 2) if all(recent) else None
        row["baseline_average_28d"] = round(sum(item["confirmed_cases"] for item in past) / 28, 2) if all(past) else None
        baseline = row["baseline_average_28d"]
        row["baseline_change_pct"] = round(100 * (row["confirmed_cases"] / baseline - 1), 1) if baseline else None
        row["day_over_day_growth_pct"] = (
            round(100 * (row["confirmed_cases"] / previous_day["confirmed_cases"] - 1), 1)
            if previous_day and previous_day["confirmed_cases"] else None
        )
    return rows


def _damped_holt_predict(values: list[float], horizon: int) -> tuple[list[float], float]:
    """Fit lightweight damped-trend double exponential smoothing on non-negative daily counts."""
    if len(values) < 2:
        last = values[-1] if values else 0.0
        return [last] * horizon, 1.0
    alpha, beta, phi = 0.45, 0.25, 0.85
    level = values[0]
    trend = values[1] - values[0]
    residuals = []
    for y in values[1:]:
        pred = max(0.0, level + phi * trend)
        residuals.append(y - pred)
        prev_level = level
        level = alpha * y + (1.0 - alpha) * (level + phi * trend)
        trend = beta * (level - prev_level) + (1.0 - beta) * phi * trend
    rmse = math.sqrt(sum(r * r for r in residuals) / max(1, len(residuals))) if residuals else 1.0
    forecasts = []
    phi_sum = 0.0
    for h in range(1, horizon + 1):
        phi_sum += phi**h
        forecasts.append(max(0.0, level + phi_sum * trend))
    return forecasts, rmse


def compute_short_term_forecast(daily_series: list[dict[str, Any]], *, horizon: int = 7) -> dict[str, Any]:
    """
    Generate calibrated short-horizon statistical forecast strictly separate from confirmed counts,
    including holdout validation (MAE/RMSE) and 95% uncertainty bounds, or explicit insufficient_data status.
    """
    dated = [row for row in daily_series if row.get("date") and row["date"] != "Undated"]
    dated.sort(key=lambda r: r["date"])
    if len(dated) < 7:
        return {
            "status": "insufficient_data",
            "forecast_kind": "STATISTICAL_PROJECTION_SEPARATE_FROM_CONFIRMED",
            "minimum_history_required": 7,
            "available_periods": len(dated),
            "reason": "At least 7 dated reporting periods are required for calibrated historical validation and forecasting.",
            "forecast_points": [],
            "validation": None,
        }

    # Fill calendar dates cleanly between min and max up to 60 days so intervals reflect actual cadence
    start_d = date.fromisoformat(dated[0]["date"])
    end_d = date.fromisoformat(dated[-1]["date"])
    span = min(90, max(len(dated) - 1, (end_d - start_d).days))
    start_d = end_d - timedelta(days=span)
    by_day = {r["date"]: float(r.get("confirmed_cases") or 0) for r in dated}
    ys: list[float] = []
    dates_seq: list[date] = []
    cur = start_d
    while cur <= end_d:
        dates_seq.append(cur)
        ys.append(by_day.get(cur.isoformat(), 0.0))
        cur += timedelta(days=1)

    if any(d.isoformat() not in by_day for d in dates_seq):
        return {
            "status": "insufficient_data", "reason": "The observation window contains days with unavailable reporting.",
            "forecast_points": [], "validation": None,
        }
    if sum(ys) < 3 or len(ys) < 7:
        return {
            "status": "insufficient_data",
            "forecast_kind": "STATISTICAL_PROJECTION_SEPARATE_FROM_CONFIRMED",
            "minimum_history_required": 7,
            "available_periods": len(ys),
            "reason": "Insufficient non-zero confirmed case signal to generate statistically meaningful projections.",
            "forecast_points": [],
            "validation": None,
        }

    # Out-of-sample holdout validation over final 3 days
    holdout_k = min(3, max(2, len(ys) // 5))
    train_y, test_y = ys[:-holdout_k], ys[-holdout_k:]
    val_preds, _ = _damped_holt_predict(train_y, holdout_k)
    abs_errs = [abs(a - p) for a, p in zip(test_y, val_preds)]
    sq_errs = [(a - p) ** 2 for a, p in zip(test_y, val_preds)]
    mae = round(sum(abs_errs) / len(abs_errs), 2)
    rmse = round(math.sqrt(sum(sq_errs) / len(sq_errs)), 2)

    future_preds, fit_rmse = _damped_holt_predict(ys, horizon)
    sigma_base = max(1.0, fit_rmse, rmse)
    points = []
    for step in range(1, horizon + 1):
        d = end_d + timedelta(days=step)
        yhat = future_preds[step - 1]
        margin = 1.96 * math.sqrt(max(yhat, 0.25) + (sigma_base * math.sqrt(step)) ** 2)
        points.append({
            "date": d.isoformat(),
            "projected_cases": round(yhat, 1),
            "lower_bound_95": round(max(0.0, yhat - margin), 1),
            "upper_bound_95": round(yhat + margin, 1),
            "is_projection": True,
        })

    return {
        "status": "available",
        "forecast_kind": "STATISTICAL_PROJECTION_SEPARATE_FROM_CONFIRMED",
        "model_name": "Damped-Trend Exponential Smoothing + 95% Poisson-Normal PI",
        "disclaimer": (
            "Statistical forecast only — represents projected facility reporting bounds and MUST NOT "
            "be interpreted as confirmed cases or deterministic transmission growth."
        ),
        "history_days_used": len(ys),
        "validation": {
            "holdout_days": holdout_k,
            "mae": mae,
            "rmse": rmse,
        },
        "forecast_points": points,
    }


def compute_healthcare_resource_intelligence(
    db: Session,
    scope: dict[str, Any],
    *,
    requested_state: str | None = None,
    requested_district: str | None = None,
) -> dict[str, Any]:
    """
    Aggregate real hospital/branch/doctor/lab/pharmacy counts under strict jurisdiction scoping.
    Explicitly reports 'unavailable' rather than fabricating uncollected bed/ICU/oxygen values.
    """
    conn = db.connection()
    insp = inspect(conn)
    eff_state = scope.get("state") or (requested_state.strip() if requested_state else None)
    eff_dist = scope.get("district") or (requested_district.strip() if requested_district else None)

    regions: dict[tuple[str, str], dict[str, Any]] = {}

    def _slot(st: str | None, dist: str | None) -> dict[str, Any] | None:
        s = (st or "Unknown").strip() or "Unknown"
        d = (dist or "Unknown").strip() or "Unknown"
        if eff_state and s.lower() != eff_state.lower():
            return None
        if eff_dist and d.lower() != eff_dist.lower():
            return None
        return regions.setdefault(
            (s, d),
            {
                "state": s,
                "district": d,
                "hospitals": 0,
                "active_branches": 0,
                "verified_doctors": 0,
                "verified_labs": 0,
                "verified_pharmacies": 0,
                "lab_orders_demand": None,
                "pharmacy_orders_demand": None,
                "appointment_demand": None,
                "medicine_batches_in_stock": None,
                "medicine_units_on_hand": None,
                "medicine_products_without_reported_stock": None,
                "test_positivity_pct": None,
                "hospital_beds_total": None,
                "hospital_beds_occupied": None,
                "icu_beds_available": None,
                "capacity_reporting_status": "unavailable_not_reported",
            },
        )

    organizations = db.query(Organization.id).filter(
        Organization.is_deleted.is_(False), Organization.verification_status == "APPROVED",
        ~func.coalesce(Organization.vritan_id, "").like("VR-SURV-%"),
    )
    for h in db.query(Organization).filter(Organization.id.in_(organizations)).all():
        b = _slot(h.state, h.district)
        if b:
            b["hospitals"] += 1

    for br in db.query(Branch).filter(Branch.is_deleted.is_(False), Branch.is_active.is_(True),
                                     Branch.verification_status == "APPROVED", Branch.organization_id.in_(organizations)).all():
        b = _slot(br.state, br.district)
        if b:
            b["active_branches"] += 1

    for doc in db.query(Doctor).filter(Doctor.verification_status == "APPROVED",
                                       ~Doctor.email.like("%@demo.vritan.internal")).all():
        b = _slot(doc.clinic_state, doc.clinic_district)
        if b:
            b["verified_doctors"] += 1

    lab_geo: dict[int, tuple[str | None, str | None]] = {}
    for lab in db.query(Laboratory).filter(Laboratory.is_active.is_(True), Laboratory.verification_status == "APPROVED").all():
        lab_geo[lab.id] = (lab.state, lab.district)
        b = _slot(lab.state, lab.district)
        if b:
            b["verified_labs"] += 1

    pharm_geo: dict[int, tuple[str | None, str | None]] = {}
    for ph in db.query(Pharmacy).filter(Pharmacy.is_active.is_(True), Pharmacy.verification_status == "APPROVED").all():
        pharm_geo[ph.id] = (ph.state, ph.district)
        b = _slot(ph.state, ph.district)
        if b:
            b["verified_pharmacies"] += 1

    for model, metric, state, district in (
        (Appointment, "appointment_demand", Appointment.booked_state, Appointment.booked_district),
        (LabOrder, "lab_orders_demand", Doctor.clinic_state, Doctor.clinic_district),
        (PharmacyOrder, "pharmacy_orders_demand", Doctor.clinic_state, Doctor.clinic_district),
    ):
        if not insp.has_table(model.__tablename__):
            continue
        query = db.query(state, district, func.count(model.id)).select_from(model).join(
            Patient, Patient.id == model.patient_id,
        ).filter(model.is_deleted.is_(False), ~func.coalesce(Patient.patient_uid, "").like("SYN-%"))
        if model is not Appointment:
            query = query.outerjoin(Doctor, Doctor.user_id == model.doctor_id)
        for st, dist, count in query.group_by(state, district).having(func.count(func.distinct(model.patient_id)) >= 5):
            row = _slot(st, dist)
            if row is not None:
                row[metric] = count

    positives = negatives = 0
    if insp.has_table(DiagnosticResultVersion.__tablename__):
        latest = db.query(DiagnosticResultVersion.order_id, func.max(DiagnosticResultVersion.version).label("version")).filter(
            DiagnosticResultVersion.status == "Finalized", DiagnosticResultVersion.reviewed_by.isnot(None),
        ).group_by(DiagnosticResultVersion.order_id).subquery()
        tests = db.query(DiagnosticResultVersion.panels, DiagnosticAssignment.laboratory_id, LabOrder.patient_id).join(
            latest, (latest.c.order_id == DiagnosticResultVersion.order_id) & (latest.c.version == DiagnosticResultVersion.version),
        ).join(DiagnosticAssignment, DiagnosticAssignment.order_id == DiagnosticResultVersion.order_id).join(
            LabOrder, LabOrder.id == DiagnosticAssignment.order_id,
        ).join(Patient, Patient.id == LabOrder.patient_id).filter(
            LabOrder.is_deleted.is_(False), ~func.coalesce(Patient.patient_uid, "").like("SYN-%"),
        )
        regional_results = {}
        for panels, lab_id, patient_id in tests.yield_per(100):
            if lab_id not in lab_geo:
                continue
            row = _slot(*lab_geo[lab_id])
            outcomes = [str(param.get("text_value") or "").strip().casefold()
                        for panel in panels for param in panel.get("parameters", [])]
            if row is None or len(outcomes) != 1 or outcomes[0] not in {"positive", "detected", "negative", "not detected"}:
                continue
            cohort = regional_results.setdefault((row["state"], row["district"]), [[], []])
            cohort[int(outcomes[0] in {"negative", "not detected"})].append(patient_id)
        for key, (positive, negative) in regional_results.items():
            if min(len(set(positive)), len(set(negative))) < 5:
                continue
            regions[key]["test_positivity_pct"] = round(100 * len(positive) / (len(positive) + len(negative)), 1)
            positives += len(positive)
            negatives += len(negative)

    inventory = {}
    today = datetime.now(timezone.utc).date()
    if insp.has_table(PharmacyInventoryBatch.__tablename__):
        for batch in db.query(PharmacyInventoryBatch).filter(
            PharmacyInventoryBatch.is_deleted.is_(False),
            PharmacyInventoryBatch.expires_on >= today,
        ).yield_per(100):
            if batch.pharmacy_id not in pharm_geo:
                continue
            b = _slot(*pharm_geo[batch.pharmacy_id])
            if b:
                units = int(batch.quantity_on_hand or 0)
                b["medicine_batches_in_stock"] = (b["medicine_batches_in_stock"] or 0) + int(units > 0)
                b["medicine_units_on_hand"] = (b["medicine_units_on_hand"] or 0) + units
                products = inventory.setdefault((b["state"], b["district"]), {})
                products[batch.product_key] = products.get(batch.product_key, 0) + units
        for key, products in inventory.items():
            regions[key]["medicine_products_without_reported_stock"] = sum(units == 0 for units in products.values())

    rows = sorted(regions.values(), key=lambda r: (r["hospitals"] + r["active_branches"] + r["verified_doctors"]), reverse=True)
    def sum_reported(metric):
        values = [row[metric] for row in rows if row[metric] is not None]
        return sum(values) if values else None

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "jurisdiction": scope,
        "summary": {
            "hospitals": sum(r["hospitals"] for r in rows),
            "active_branches": sum(r["active_branches"] for r in rows),
            "verified_doctors": sum(r["verified_doctors"] for r in rows),
            "verified_labs": sum(r["verified_labs"] for r in rows),
            "verified_pharmacies": sum(r["verified_pharmacies"] for r in rows),
            **{metric: sum_reported(metric) for metric in (
                "appointment_demand", "lab_orders_demand", "pharmacy_orders_demand",
                "medicine_batches_in_stock", "medicine_units_on_hand",
            )},
            "test_positivity_pct": round(100 * positives / (positives + negatives), 1) if positives + negatives else None,
            "medicine_shortage_status": ("Coverage is limited to pharmacies reporting inventory"
                                         if inventory else "No inventory reporting available"),
            "hospital_beds_total": None,
            "hospital_beds_occupied": None,
            "icu_beds_available": None,
            "oxygen_units_available": None,
            "capacity_telemetry_status": "Unavailable — live bed/ICU/oxygen feeds have not been reported by facilities",
        },
        "regional_resources": rows[:80],
    }


def generate_privacy_protected_export(
    overview_payload: dict[str, Any],
    *,
    export_format: str = "csv",
) -> tuple[str, str, str]:
    """
    Build a downloadable anonymized government surveillance report (CSV or JSON)
    with full filter/coverage/verification metadata and unmistakable synthetic watermarking.
    """
    synthetic = bool(overview_payload.get("includes_synthetic"))
    watermark = "SYNTHETIC DEMONSTRATION — NOT A REAL OUTBREAK" if synthetic else "VERIFIED CLINICAL SURVEILLANCE EXPORT"
    summary = overview_payload.get("summary") or {}
    meta = {
        "watermark": watermark,
        "generated_at": overview_payload.get("generated_at"),
        "jurisdiction": overview_payload.get("jurisdiction"),
        "dimension": overview_payload.get("dimension"),
        "filters_applied": overview_payload.get("filters_applied"),
        "mapped_case_share_pct": summary.get("reporting_completeness_pct"),
        "includes_privacy_suppression": overview_payload.get("privacy_suppressed", False),
        "verification_status": (
            f"Confirmed={summary.get('confirmed_cases', 0)}, "
            f"PendingVerification={summary.get('pending_verification', 0)}, "
            f"RuledOut={summary.get('ruled_out_cases', 0)}"
        ),
        "minimum_cohort_suppression": overview_payload.get("minimum_cohort", 5),
        "disclaimer": overview_payload.get("disclaimer"),
    }

    if export_format == "json":
        doc = {
            "report_metadata": meta,
            "summary": summary,
            "disease_breakdown": overview_payload.get("disease_breakdown", []),
            "state_breakdown": overview_payload.get("state_breakdown", []),
            "district_breakdown": overview_payload.get("district_breakdown", []),
            "mandal_breakdown": overview_payload.get("mandal_breakdown", []),
            "trends": overview_payload.get("daily_trends", []),
            "period_trends": (overview_payload.get("progression") or {}).get("series", []),
            "locality_breakdown_suppressed": overview_payload.get("locality_breakdown", []),
            "cross_jurisdiction_referrals_suppressed": overview_payload.get("cross_jurisdiction_referrals", []),
        }
        return (
            json.dumps(doc, indent=2, default=str),
            "application/json",
            "vritan_surveillance_report.json",
        )

    buf = StringIO()
    writer = csv.writer(buf)
    writer.writerow(["WATERMARK", watermark])
    writer.writerow(["GENERATED_AT_UTC", meta["generated_at"]])
    writer.writerow(["DIMENSION", meta["dimension"]])
    writer.writerow(["FILTERS", json.dumps(meta["filters_applied"], default=str)])
    writer.writerow(["MAPPED_CASE_SHARE_PCT", meta["mapped_case_share_pct"]])
    writer.writerow(["PRIVACY_SUPPRESSION_APPLIED", meta["includes_privacy_suppression"]])
    writer.writerow(["VERIFICATION_SUMMARY", meta["verification_status"]])
    writer.writerow(["PRIVACY_POLICY", f"Live cohorts require at least {meta['minimum_cohort_suppression']} distinct people"])
    writer.writerow(["DISCLAIMER", meta["disclaimer"]])
    writer.writerow([])
    writer.writerow(["LEVEL", "STATE", "DISTRICT", "MANDAL_OR_LOCALITY", "CONFIRMED_CASES", "SUSPECTED_CASES", "RULED_OUT_CASES", "UNKNOWN_GEO_CASES", "PRIVACY_STATUS"])

    def spreadsheet_cell(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + value
        return value

    for level in ("state", "district", "mandal", "locality"):
        for row in overview_payload.get(f"{level}_breakdown", []):
            fields = [row.get(field) for field in ("state", "district", "locality" if level == "locality" else "mandal")]
            writer.writerow([
                level.title(), *(spreadsheet_cell(field) for field in fields),
                row.get("confirmed_cases"), row.get("suspected_cases"), row.get("ruled_out_cases"),
                row.get("unknown_geo_cases"), "Suppressed" if row.get("suppressed") else "Aggregate",
            ])
    writer.writerow([])
    trend_fields = ("period", "confirmed_cases", "suspected_cases", "probable_cases", "ruled_out_cases", "cumulative_confirmed_cases")
    writer.writerow([name.upper() for name in trend_fields])
    for row in (overview_payload.get("progression") or {}).get("series", []):
        writer.writerow([row.get(field) for field in trend_fields])

    return buf.getvalue(), "text/csv; charset=utf-8", "vritan_surveillance_report.csv"
