"""Additive SQLAlchemy models for affordable medicine catalogue, deterministic equivalence, and substitution approvals."""

import uuid

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database import Base


class MedicineIngredient(Base):
    __tablename__ = "medicine_ingredients"

    id = Column(Integer, primary_key=True, index=True)
    canonical_name = Column(String(255), unique=True, nullable=False, index=True)
    inn_name = Column(String(255), nullable=True)
    synonyms = Column(JSON, nullable=True)
    is_nti = Column(Boolean, default=False, nullable=False)
    is_biologic = Column(Boolean, default=False, nullable=False)
    is_high_risk = Column(Boolean, default=False, nullable=False)
    substitution_restricted = Column(Boolean, default=False, nullable=False)
    restriction_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    formulations = relationship("MedicineFormulation", back_populates="ingredient", cascade="all, delete-orphan")


class MedicineFormulation(Base):
    __tablename__ = "medicine_formulations"

    id = Column(Integer, primary_key=True, index=True)
    ingredient_id = Column(Integer, ForeignKey("medicine_ingredients.id"), nullable=False, index=True)
    formulation_key = Column(String(255), unique=True, nullable=False, index=True)
    active_ingredients = Column(JSON, nullable=False)  # [{"name": str, "strength_value": float, "strength_unit": str}]
    is_combination = Column(Boolean, default=False, nullable=False)
    dosage_form = Column(String(100), nullable=False)  # Tablet, Capsule, Syrup, Injection, etc.
    route = Column(String(100), nullable=False, default="Oral")
    release_mechanism = Column(String(50), nullable=False, default="IR")  # IR, SR, XR, ER, CR, MR, EC, DR
    strength_display = Column(String(150), nullable=False)
    therapeutic_equivalence_code = Column(String(100), nullable=True)
    equivalence_evidence = Column(Text, nullable=True)
    substitution_allowed = Column(Boolean, default=True, nullable=False)
    restriction_note = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    ingredient = relationship("MedicineIngredient", back_populates="formulations")
    products = relationship("MedicineProduct", back_populates="formulation", cascade="all, delete-orphan")


class MedicineProduct(Base):
    __tablename__ = "medicine_products"
    __table_args__ = (
        Index("ix_medicine_products_formulation_active", "formulation_id", "is_active"),
        Index("ix_medicine_products_brand_generic", "brand_name", "generic_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    formulation_id = Column(Integer, ForeignKey("medicine_formulations.id"), nullable=False, index=True)
    product_uid = Column(String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    brand_name = Column(String(255), nullable=False, index=True)
    generic_name = Column(String(255), nullable=False, index=True)
    manufacturer = Column(String(255), nullable=False)
    pack_size = Column(Integer, nullable=False, default=10)
    pack_unit = Column(String(50), nullable=False, default="tablets")
    dosage_form = Column(String(100), nullable=False)
    strength_display = Column(String(150), nullable=False)
    release_mechanism = Column(String(50), nullable=False, default="IR")
    route = Column(String(100), nullable=False, default="Oral")
    is_pmbjp = Column(Boolean, default=False, nullable=False)
    pmbjp_drug_code = Column(String(64), nullable=True, index=True)
    cdsco_approved = Column(Boolean, default=True, nullable=False)
    source = Column(String(100), nullable=False, default="SYNTHETIC_STAGING")
    source_id = Column(String(100), nullable=True)
    is_synthetic_staging = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    formulation = relationship("MedicineFormulation", back_populates="products")
    price_observations = relationship("MedicinePriceObservation", back_populates="product", cascade="all, delete-orphan")


class MedicinePriceObservation(Base):
    __tablename__ = "medicine_price_observations"
    __table_args__ = (
        Index("ix_med_price_product_pharmacy", "product_id", "pharmacy_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("medicine_products.id"), nullable=False, index=True)
    pharmacy_id = Column(Integer, ForeignKey("pharmacies.id"), nullable=True, index=True)
    pack_price_inr = Column(Float, nullable=False)
    unit_price_inr = Column(Float, nullable=False)
    mrp_inr = Column(Float, nullable=True)
    nppa_ceiling_price_inr = Column(Float, nullable=True)
    source_name = Column(String(255), nullable=False)
    source_type = Column(String(50), nullable=False, default="pmbjp")  # pmbjp, nppa, pharmacy_inventory, verified_import, brand_reference
    is_verified = Column(Boolean, default=True, nullable=False)
    is_synthetic_staging = Column(Boolean, default=False, nullable=False)
    observed_at = Column(DateTime, nullable=False, server_default=func.now())
    created_at = Column(DateTime, server_default=func.now())

    product = relationship("MedicineProduct", back_populates="price_observations")
    pharmacy = relationship("Pharmacy")


class PrescriptionAlternativeRequest(Base):
    __tablename__ = "prescription_alternative_requests"
    __table_args__ = (
        Index("ix_rx_alt_req_patient_status", "patient_id", "status"),
        Index("ix_rx_alt_req_rx", "prescription_id", "medical_record_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_uid = Column(String(36), unique=True, nullable=False, index=True, default=lambda: str(uuid.uuid4()))
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    prescription_id = Column(Integer, ForeignKey("prescriptions.id"), nullable=True, index=True)
    medical_record_id = Column(Integer, ForeignKey("medical_records.id"), nullable=True, index=True)

    original_medicine_name = Column(String(255), nullable=False)
    original_strength = Column(String(150), nullable=True)
    original_dosage_form = Column(String(100), nullable=True)
    original_quantity = Column(Integer, nullable=True)
    original_unit_price_inr = Column(Float, nullable=True)

    requested_product_id = Column(Integer, ForeignKey("medicine_products.id"), nullable=False)
    proposed_product_name = Column(String(255), nullable=False)
    proposed_manufacturer = Column(String(255), nullable=False)
    proposed_pack_size = Column(Integer, nullable=True)
    proposed_unit_price_inr = Column(Float, nullable=True)
    estimated_savings_inr = Column(Float, nullable=True)
    estimated_savings_pct = Column(Float, nullable=True)

    status = Column(String(32), nullable=False, default="PENDING_REVIEW")  # PENDING_REVIEW, APPROVED, REJECTED, CANCELLED
    patient_consent_given = Column(Boolean, default=True, nullable=False)
    patient_notes = Column(Text, nullable=True)

    reviewer_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reviewer_role = Column(String(50), nullable=True)
    reviewer_name = Column(String(255), nullable=True)
    review_reason = Column(Text, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    patient = relationship("Patient")
    prescription = relationship("Prescription")
    medical_record = relationship("MedicalRecord")
    requested_product = relationship("MedicineProduct")
    reviewer = relationship("User", foreign_keys=[reviewer_user_id])
    audits = relationship("PrescriptionSubstitutionAudit", back_populates="request", cascade="all, delete-orphan")


class PrescriptionSubstitutionAudit(Base):
    __tablename__ = "prescription_substitution_audits"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(Integer, ForeignKey("prescription_alternative_requests.id"), nullable=True, index=True)
    prescription_id = Column(Integer, ForeignKey("prescriptions.id"), nullable=True, index=True)
    medical_record_id = Column(Integer, ForeignKey("medical_records.id"), nullable=True, index=True)
    action = Column(String(64), nullable=False)  # REQUESTED, APPROVED, REJECTED, CANCELLED, DISPENSE_BLOCKED_UNAPPROVED
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    actor_role = Column(String(50), nullable=False)
    actor_name = Column(String(255), nullable=False)
    previous_status = Column(String(32), nullable=True)
    new_status = Column(String(32), nullable=False)
    reason = Column(Text, nullable=True)
    snapshot_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    request = relationship("PrescriptionAlternativeRequest", back_populates="audits")
    actor = relationship("User", foreign_keys=[actor_user_id])
