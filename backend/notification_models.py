from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Boolean, JSON, Index, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import uuid

from database import Base
from appointment_models import AuditMixin


class StakeholderNotice(Base):
    """One logical notification, committed with the application or decision that caused it."""

    __tablename__ = "stakeholder_notices"
    __table_args__ = (
        Index("ix_stakeholder_notices_due", "email_status", "next_attempt_at"),
        Index("ix_stakeholder_notices_application", "kind", "application_id", "id"),
        Index("ix_stakeholder_notices_user", "user_id", "id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_key = Column(String(100), nullable=False, unique=True)
    event = Column(String(32), nullable=False)
    kind = Column(String(16), nullable=False)
    application_id = Column(Integer, nullable=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    stakeholder_role = Column(String(50), nullable=False)
    recipient = Column(String(255), nullable=True)
    applicant_name = Column(String(255), nullable=True)
    public_id = Column(String(100), nullable=True)
    decision_at = Column(DateTime, nullable=False)
    reason_code = Column(String(40), nullable=True)
    setup_token_id = Column(Integer, ForeignKey("email_verification_tokens.id", ondelete="SET NULL"), nullable=True)
    email_status = Column(String(32), nullable=False)
    next_attempt_at = Column(DateTime, nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    cycle_attempts = Column(Integer, nullable=False, default=0)
    last_attempt_at = Column(DateTime, nullable=True)
    claim_until = Column(DateTime, nullable=True)
    is_test = Column(Boolean, nullable=False, default=False)


class StakeholderMailAttempt(Base):
    __tablename__ = "stakeholder_mail_attempts"
    __table_args__ = (UniqueConstraint("notice_id", "number", name="uq_stakeholder_notice_attempt"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    notice_id = Column(Integer, ForeignKey("stakeholder_notices.id", ondelete="CASCADE"), nullable=False)
    number = Column(Integer, nullable=False)
    attempted_at = Column(DateTime, nullable=False)
    recipient_policy = Column(String(24), nullable=False)
    smtp_status = Column(String(24), nullable=False)
    failure_reason = Column(String(64), nullable=True)
    inbox_confirmed_at = Column(DateTime, nullable=True)

class Notification(Base, AuditMixin):
    __tablename__ = 'notifications'

    id = Column(Integer, primary_key=True, index=True)
    notification_uid = Column(String(36), unique=True, index=True, default=lambda: str(uuid.uuid4()))
    
    recipient_user_id = Column(Integer, ForeignKey('users.id'), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recipient_role = Column(String(50), nullable=True) # e.g. 'patient', 'doctor', 'pharmacist'
    
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    priority = Column(String(50), nullable=False, default="Normal") # Critical, High, Normal, Low
    category = Column(String(50), nullable=False) # Appointment, Pharmacy, Laboratory, AI, Admin, System
    type = Column(String(50), nullable=False, default="info") # info, success, warning, danger
    is_read = Column(Boolean, default=False, nullable=False)
    
    source_module = Column(String(100), nullable=True)
    entity_uid = Column(String(100), nullable=True) # ID of the related object
    action_url = Column(String(255), nullable=True) # Deep link to action
    
    channels_supported = Column(JSON, nullable=False, default=list) # e.g. ["in-app", "email", "sms"]
    read_at = Column(DateTime, nullable=True)
    
    user = relationship("User", foreign_keys=[user_id])

class NotificationPreference(Base, AuditMixin):
    __tablename__ = 'notification_preferences'
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), unique=True, nullable=False)
    
    # Categories
    alerts_appointment = Column(Boolean, default=True)
    alerts_pharmacy = Column(Boolean, default=True)
    alerts_laboratory = Column(Boolean, default=True)
    alerts_ai = Column(Boolean, default=True)
    alerts_admin = Column(Boolean, default=True)
    
    # Channels
    channel_in_app = Column(Boolean, default=True)
    channel_email = Column(Boolean, default=False)
    channel_sms = Column(Boolean, default=False)
    
    quiet_hours_start = Column(String(5), nullable=True) # HH:MM
    quiet_hours_end = Column(String(5), nullable=True) # HH:MM
