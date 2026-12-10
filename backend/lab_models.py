from sqlalchemy import JSON, Column, Integer, String, Text, DateTime, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import uuid

from database import Base
from appointment_models import AuditMixin

class LabOrder(Base, AuditMixin):
    __tablename__ = 'lab_orders'

    id = Column(Integer, primary_key=True, index=True)
    order_uid = Column(String(36), unique=True, index=True, default=lambda: str(uuid.uuid4()))
    
    appointment_id = Column(Integer, ForeignKey('appointments.id'), nullable=True)
    patient_id = Column(Integer, ForeignKey('patients.id'), nullable=True)
    doctor_id = Column(Integer, ForeignKey('doctors.user_id'), nullable=True)
    
    status = Column(String(50), nullable=False, default="Ordered") # Ordered, Collection, Processing, Verification, Completed, Cancelled
    priority = Column(String(50), nullable=False, default="Routine") # Routine, Urgent, STAT
    notes = Column(Text, nullable=True)
    
    items = relationship('LabOrderItem', back_populates='order', cascade='all, delete-orphan')
    collection = relationship('SampleCollection', back_populates='order', uselist=False, cascade='all, delete-orphan')
    verification = relationship('ResultVerification', back_populates='order', uselist=False, cascade='all, delete-orphan')

class LabOrderItem(Base, AuditMixin):
    __tablename__ = 'lab_order_items'
    
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey('lab_orders.id'), nullable=False)
    
    category = Column(String(100), nullable=False) # e.g., Biochemistry, Hematology
    test_name = Column(String(255), nullable=False)
    status = Column(String(50), nullable=False, default="Ordered")
    
    order = relationship('LabOrder', back_populates='items')
    results = relationship('LabResult', back_populates='item', cascade='all, delete-orphan')

class SampleCollection(Base, AuditMixin):
    __tablename__ = 'sample_collections'
    
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey('lab_orders.id'), unique=True, nullable=False)
    
    collection_time = Column(DateTime, nullable=True)
    technician_id = Column(Integer, nullable=True) # ForeignKey to Users
    sample_type = Column(String(100), nullable=False)
    barcode = Column(String(100), nullable=True)
    status = Column(String(50), nullable=False, default="Pending") # Pending, Collected, Received
    
    order = relationship('LabOrder', back_populates='collection')

class LabResult(Base, AuditMixin):
    __tablename__ = 'lab_results'
    
    id = Column(Integer, primary_key=True, index=True)
    item_id = Column(Integer, ForeignKey('lab_order_items.id'), nullable=False)
    
    parameter_name = Column(String(255), nullable=False)
    value = Column(String(255), nullable=False)
    unit = Column(String(50), nullable=True)
    reference_range = Column(String(100), nullable=True)
    flag = Column(String(50), nullable=True) # Normal, High, Low, Critical
    remarks = Column(Text, nullable=True)
    
    item = relationship('LabOrderItem', back_populates='results')

class ResultVerification(Base, AuditMixin):
    __tablename__ = 'result_verifications'
    
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey('lab_orders.id'), unique=True, nullable=False)
    
    verified_by_id = Column(Integer, nullable=False) # ForeignKey to Users
    verified_time = Column(DateTime, nullable=False, default=func.now())
    comments = Column(Text, nullable=True)
    status = Column(String(50), nullable=False, default="Verified") # Verified, Rejected
    
    order = relationship('LabOrder', back_populates='verification')


DIAGNOSTIC_REPORT_TYPE = "ordered_diagnostic_report"


class DiagnosticAssignment(Base):
    """Routes a diagnostic order without assigning or altering legacy lab orders."""

    __tablename__ = "diagnostic_order_assignments"
    __table_args__ = (
        UniqueConstraint("doctor_id", "request_id", name="uq_diagnostic_doctor_request"),
        UniqueConstraint("report_id", name="uq_diagnostic_report"),
        Index("ix_diagnostic_lab_order", "laboratory_id", "order_id"),
        Index("ix_diagnostic_org_branch", "organization_id", "branch_id"),
    )

    order_id = Column(Integer, ForeignKey("lab_orders.id"), primary_key=True, autoincrement=False)
    laboratory_id = Column(Integer, ForeignKey("laboratories.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("doctors.user_id"), nullable=False)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True)
    request_id = Column(String(36), nullable=False)
    request_fingerprint = Column(String(64), nullable=False)
    report_id = Column(Integer, ForeignKey("medical_records.id"), nullable=True)

    order = relationship("LabOrder")
    laboratory = relationship("Laboratory")


class DiagnosticResultVersion(Base):
    __tablename__ = "diagnostic_result_versions"
    __table_args__ = (
        UniqueConstraint("order_id", "version", name="uq_diagnostic_result_version"),
    )

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("diagnostic_order_assignments.order_id"), nullable=False)
    report_id = Column(Integer, ForeignKey("medical_records.id"), nullable=False)
    version = Column(Integer, nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    status = Column(String(12), nullable=False, default="Draft")
    panels = Column(JSON, nullable=False)
    change_reason = Column(String(500), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    reviewed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    finalized_at = Column(DateTime, nullable=True)


class BranchLaboratoryAffiliation(Base):
    __tablename__ = "branch_laboratory_affiliations"
    __table_args__ = (
        UniqueConstraint("branch_id", "laboratory_id", name="uq_branch_laboratory"),
        Index("ix_branch_laboratory_status", "laboratory_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    laboratory_id = Column(Integer, ForeignKey("laboratories.id"), nullable=False)
    status = Column(String(16), nullable=False)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)


PHASE5_TABLES = {DiagnosticResultVersion.__tablename__, BranchLaboratoryAffiliation.__tablename__}
