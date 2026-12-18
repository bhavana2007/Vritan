"""Automated Clinical Disease Surveillance & Public Health Intelligence ORM models."""

import uuid
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from database import Base


class GeoLocation(Base):
    """Standardized cascading geographical reference hierarchy (LGD-aligned)."""

    __tablename__ = "geo_locations"

    id = Column(Integer, primary_key=True, index=True)
    lgd_code = Column(String(64), unique=True, nullable=False, index=True)
    country = Column(String(100), nullable=False, default="India")
    state = Column(String(100), nullable=False, index=True)
    state_code = Column(String(16), nullable=False)
    district = Column(String(100), nullable=False, index=True)
    mandal = Column(String(100), nullable=False, index=True)
    locality = Column(String(120), nullable=False)
    municipality = Column(String(120), nullable=True)
    pin_code = Column(String(20), nullable=True, index=True)
    urban_rural = Column(String(20), nullable=True)
    latitude = Column(String(50), nullable=True)
    longitude = Column(String(50), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        Index("ix_geo_hierarchy_lookup", "country", "state", "district", "mandal"),
    )


class PatientAddressHistory(Base):
    """Immutable residential address history preserving historical disease-episode snapshots."""

    __tablename__ = "patient_address_histories"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    geo_location_id = Column(Integer, ForeignKey("geo_locations.id", ondelete="SET NULL"), nullable=True)
    country = Column(String(100), nullable=False, default="India")
    state = Column(String(100), nullable=True)
    district = Column(String(100), nullable=True)
    mandal = Column(String(100), nullable=True)
    city = Column(String(100), nullable=True)
    municipality = Column(String(100), nullable=True)
    ward = Column(String(100), nullable=True)
    pin_code = Column(String(20), nullable=True)
    address_line = Column(Text, nullable=True)
    verification_status = Column(String(32), nullable=False, default="UNVERIFIED")
    effective_from = Column(DateTime, nullable=False, server_default=func.now())
    effective_to = Column(DateTime, nullable=True)
    updated_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ConsultationReport(Base):
    """Finalized and editable doctor appointment clinical report linked to appointments & surveillance."""

    __tablename__ = "consultation_reports"

    id = Column(Integer, primary_key=True, index=True)
    report_uid = Column(String(48), unique=True, nullable=False, index=True, default=lambda: f"VR-CR-{uuid.uuid4().hex[:12].upper()}")
    appointment_id = Column(Integer, ForeignKey("appointments.id", ondelete="CASCADE"), unique=True, nullable=False)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    doctor_id = Column(Integer, ForeignKey("doctors.user_id", ondelete="CASCADE"), nullable=False, index=True)
    prescription_id = Column(Integer, ForeignKey("prescriptions.id", ondelete="SET NULL"), nullable=True)

    clinical_description = Column(Text, nullable=True)
    chief_complaints = Column(Text, nullable=True)
    symptoms_json = Column(Text, nullable=True)
    clinical_observations = Column(Text, nullable=True)
    preliminary_diagnosis = Column(Text, nullable=True)
    final_diagnosis = Column(Text, nullable=True)
    differential_diagnosis = Column(Text, nullable=True)
    prescribed_investigations = Column(Text, nullable=True)
    laboratory_findings = Column(Text, nullable=True)
    follow_up_recommendations = Column(Text, nullable=True)
    clinical_outcome = Column(String(64), nullable=False, default="Under Treatment")
    probable_exposure_location = Column(Text, nullable=True)
    disease_onset_date = Column(Date, nullable=True)
    diagnosis_date = Column(Date, nullable=True)
    severity = Column(String(32), nullable=True)

    is_finalized = Column(Boolean, nullable=False, default=False)
    finalized_at = Column(DateTime, nullable=True)
    revision_number = Column(Integer, nullable=False, default=1)
    is_synthetic = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class ConsultationReportRevision(Base):
    """Immutable audit revision snapshots whenever a doctor saves or corrects a consultation report."""

    __tablename__ = "consultation_report_revisions"

    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(Integer, ForeignKey("consultation_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    revision_number = Column(Integer, nullable=False)
    changed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    change_reason = Column(String(255), nullable=True)
    snapshot_json = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("report_id", "revision_number", name="uq_consult_report_revision"),
    )


class ConsultationCompletionOutbox(Base):
    __tablename__ = "consultation_completion_outbox"

    appointment_id = Column(Integer, ForeignKey("appointments.id", ondelete="CASCADE"), primary_key=True)
    payload_json = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class SurveillanceDisease(Base):
    """Standardized notifiable and monitored disease catalog with multilingual aliases & confirmation rules."""

    __tablename__ = "surveillance_diseases"

    id = Column(Integer, primary_key=True, index=True)
    disease_code = Column(String(32), unique=True, nullable=False, index=True)
    canonical_name = Column(String(120), unique=True, nullable=False)
    category = Column(String(64), nullable=False)
    synonyms_json = Column(Text, nullable=False)
    notifiable = Column(Boolean, nullable=False, default=True)
    verification_rule_json = Column(Text, nullable=False)
    reinfection_window_days = Column(Integer, nullable=False, default=90)
    alert_threshold_daily = Column(Integer, nullable=False, default=5)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class SurveillanceJob(Base):
    """Durable event-driven clinical surveillance extraction & aggregation job queue."""

    __tablename__ = "surveillance_jobs"

    id = Column(Integer, primary_key=True, index=True)
    idempotency_key = Column(String(128), unique=True, nullable=False)
    source_type = Column(String(32), nullable=False)
    source_id = Column(Integer, nullable=False)
    source_revision = Column(Integer, nullable=False, default=1)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    appointment_id = Column(Integer, ForeignKey("appointments.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(32), nullable=False, default="queued")
    attempt_count = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=4)
    next_attempt_at = Column(DateTime, nullable=True)
    claim_until = Column(DateTime, nullable=True)
    last_error = Column(String(500), nullable=True)
    api_used_gemini = Column(Boolean, nullable=False, default=False)
    is_synthetic = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_surveillance_jobs_due", "status", "next_attempt_at"),
    )


class SurveillanceCase(Base):
    """Deduplicated internal disease episode with independent residential, treatment & exposure snapshots."""

    __tablename__ = "surveillance_cases"

    id = Column(Integer, primary_key=True, index=True)
    case_uid = Column(String(48), unique=True, nullable=False, index=True, default=lambda: f"VR-CASE-{uuid.uuid4().hex[:12].upper()}")
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    disease_id = Column(Integer, ForeignKey("surveillance_diseases.id", ondelete="CASCADE"), nullable=False, index=True)
    episode_number = Column(Integer, nullable=False, default=1)

    status = Column(String(32), nullable=False, default="suspected")
    clinical_verification_status = Column(String(32), nullable=False, default="pending_verification")
    clinical_outcome = Column(String(64), nullable=False, default="Under Treatment")
    severity = Column(String(32), nullable=True)

    onset_date = Column(Date, nullable=True)
    diagnosis_date = Column(Date, nullable=True)
    confirmation_date = Column(Date, nullable=True)
    reported_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)
    resolved_at = Column(DateTime, nullable=True)
    last_updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    # Dimension 1: Residential snapshot at episode start
    res_geo_id = Column(Integer, ForeignKey("geo_locations.id", ondelete="SET NULL"), nullable=True)
    res_country = Column(String(100), nullable=False, default="India")
    res_state = Column(String(100), nullable=True, index=True)
    res_district = Column(String(100), nullable=True, index=True)
    res_mandal = Column(String(100), nullable=True)
    res_locality = Column(String(120), nullable=True)
    res_municipality = Column(String(120), nullable=True)
    res_pin_code = Column(String(20), nullable=True)
    res_geo_status = Column(String(32), nullable=False, default="unknown")

    # Dimension 2: Treatment facility / clinic snapshot
    treat_org_id = Column(Integer, nullable=True)
    treat_branch_id = Column(Integer, nullable=True)
    treat_facility_name = Column(String(255), nullable=True)
    treat_is_independent_clinic = Column(Boolean, nullable=False, default=False)
    treat_is_teleconsultation = Column(Boolean, nullable=False, default=False)
    treat_country = Column(String(100), nullable=False, default="India")
    treat_state = Column(String(100), nullable=True, index=True)
    treat_district = Column(String(100), nullable=True, index=True)
    treat_mandal = Column(String(100), nullable=True)
    treat_locality = Column(String(120), nullable=True)
    treat_pin_code = Column(String(20), nullable=True)
    treat_latitude = Column(String(50), nullable=True)
    treat_longitude = Column(String(50), nullable=True)
    treat_geo_status = Column(String(32), nullable=False, default="unknown")

    # Dimension 3: Verified probable exposure location (strictly only when documented & verified)
    exp_country = Column(String(100), nullable=True)
    exp_state = Column(String(100), nullable=True)
    exp_district = Column(String(100), nullable=True)
    exp_mandal = Column(String(100), nullable=True)
    exp_locality = Column(String(120), nullable=True)
    exp_verified = Column(Boolean, nullable=False, default=False)

    # Internal extraction provenance (NEVER serialized in government responses)
    extraction_model = Column(String(64), nullable=False, default="deterministic-clinical-nlp-v1")
    confidence_score = Column(Float, nullable=False, default=0.0)
    confidence_methodology = Column(String(255), nullable=True)
    lab_evidence_summary = Column(String(500), nullable=True)
    primary_source_type = Column(String(32), nullable=False, default="consultation_report")
    primary_source_id = Column(Integer, nullable=True)
    primary_report_id = Column(Integer, ForeignKey("consultation_reports.id", ondelete="SET NULL"), nullable=True)
    is_synthetic = Column(Boolean, nullable=False, default=False, index=True)
    scenario_key = Column(String(48), nullable=False, default="live", index=True)

    __table_args__ = (
        UniqueConstraint("patient_id", "disease_id", "episode_number", name="uq_surv_patient_disease_episode"),
        Index("ix_surv_case_res_dim", "disease_id", "status", "res_state", "res_district"),
        Index("ix_surv_case_treat_dim", "disease_id", "status", "treat_state", "treat_district"),
    )


class SurveillanceCaseEvent(Base):
    """Encounter-level source attribution linking appointments, follow-ups, prescriptions & labs to one episode."""

    __tablename__ = "surveillance_case_events"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("surveillance_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    source_type = Column(String(32), nullable=False)
    source_id = Column(Integer, nullable=False)
    source_revision = Column(Integer, nullable=False, default=1)
    classification = Column(String(32), nullable=False)
    confidence_score = Column(Float, nullable=False, default=0.0)
    source_text_snippet = Column(Text, nullable=True)
    extracted_json = Column(Text, nullable=True)
    facility_name = Column(String(255), nullable=True)
    branch_id = Column(Integer, nullable=True)
    occurred_at = Column(DateTime, nullable=False, server_default=func.now())
    active = Column(Boolean, nullable=False, default=True)

    __table_args__ = (
        UniqueConstraint("case_id", "source_type", "source_id", "source_revision", name="uq_surv_case_event_rev"),
    )


class SurveillanceDailyAggregate(Base):
    """Incrementally maintained regional aggregate matrix (residential, treatment, exposure)."""

    __tablename__ = "surveillance_daily_aggregates"

    id = Column(Integer, primary_key=True, index=True)
    dimension = Column(String(16), nullable=False)
    metric_date = Column(Date, nullable=False)
    disease_id = Column(Integer, ForeignKey("surveillance_diseases.id", ondelete="CASCADE"), nullable=False)
    country = Column(String(100), nullable=False, default="India")
    state = Column(String(100), nullable=False, default="Unknown")
    district = Column(String(100), nullable=False, default="Unknown")
    mandal = Column(String(100), nullable=False, default="Unknown")
    is_synthetic = Column(Boolean, nullable=False, default=False)

    suspected_count = Column(Integer, nullable=False, default=0)
    probable_count = Column(Integer, nullable=False, default=0)
    confirmed_count = Column(Integer, nullable=False, default=0)
    ruled_out_count = Column(Integer, nullable=False, default=0)
    pending_verification_count = Column(Integer, nullable=False, default=0)
    unknown_geo_count = Column(Integer, nullable=False, default=0)
    recovered_count = Column(Integer, nullable=False, default=0)
    deceased_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint(
            "dimension", "metric_date", "disease_id", "country", "state", "district", "mandal", "is_synthetic",
            name="uq_surv_daily_agg_bucket",
        ),
        Index("ix_surv_agg_lookup", "dimension", "disease_id", "state", "district"),
    )


class SurveillanceAlert(Base):
    """Privacy-safe aggregate early-warning alert (auto-withdrawn if underlying cases are ruled out)."""

    __tablename__ = "surveillance_alerts"

    id = Column(Integer, primary_key=True, index=True)
    alert_uid = Column(String(48), unique=True, nullable=False, default=lambda: f"VR-ALT-{uuid.uuid4().hex[:10].upper()}")
    disease_id = Column(Integer, ForeignKey("surveillance_diseases.id", ondelete="CASCADE"), nullable=False)
    dimension = Column(String(16), nullable=False, default="residential")
    country = Column(String(100), nullable=False, default="India")
    state = Column(String(100), nullable=True)
    district = Column(String(100), nullable=True)
    mandal = Column(String(100), nullable=True)
    severity = Column(String(24), nullable=False, default="HIGH")
    alert_type = Column(String(48), nullable=False, default="THRESHOLD_EXCEEDED")
    title = Column(String(255), nullable=False)
    summary = Column(Text, nullable=False)
    case_count = Column(Integer, nullable=False, default=0)
    threshold_used = Column(Integer, nullable=False, default=5)
    status = Column(String(32), nullable=False, default="active")
    is_synthetic = Column(Boolean, nullable=False, default=False)
    scenario_key = Column(String(48), nullable=False, default="live", index=True)
    withdrawn_reason = Column(String(255), nullable=True)
    assigned_to_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    assigned_to_name = Column(String(120), nullable=True)
    acknowledged_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)
    human_verified_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    human_verified_at = Column(DateTime, nullable=True)
    outbreak_declared = Column(Boolean, nullable=False, default=False)
    outbreak_declaration_note = Column(Text, nullable=True)
    closed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    closed_at = Column(DateTime, nullable=True)
    closure_summary = Column(Text, nullable=True)
    triggered_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_surv_alert_scope", "disease_id", "dimension", "state", "district", "status"),
    )


class SurveillanceAlertAction(Base):
    """Audit-tracked outbreak investigation, response, verification & closure workflow log."""

    __tablename__ = "surveillance_alert_actions"

    id = Column(Integer, primary_key=True, index=True)
    alert_id = Column(Integer, ForeignKey("surveillance_alerts.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_name = Column(String(120), nullable=False)
    action_type = Column(String(48), nullable=False)
    notes = Column(Text, nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class SurveillanceAuditLog(Base):
    """Audit trail for government surveillance queries, verification decisions & backfill actions."""

    __tablename__ = "surveillance_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_role = Column(String(50), nullable=False)
    action = Column(String(64), nullable=False)
    jurisdiction_scope = Column(String(128), nullable=True)
    filter_fingerprint = Column(String(64), nullable=True, index=True)
    details_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)
