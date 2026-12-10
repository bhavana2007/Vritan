from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from database import Base


class Identity(Base):
    __tablename__ = "account_identities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100))
    suspended = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class IdentityRole(Base):
    __tablename__ = "account_roles"
    __table_args__ = (UniqueConstraint("identity_id", "role", name="uq_account_identity_role"),)

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True, autoincrement=False)
    identity_id = Column(Integer, ForeignKey("account_identities.id"), nullable=False)
    role = Column(String(50), nullable=False)


class IdentityCredential(Base):
    __tablename__ = "account_credentials"
    __table_args__ = (UniqueConstraint("project", "uid", "provider", name="uq_account_provider_uid"),)

    # One credential of each provider type per identity.
    identity_id = Column(Integer, ForeignKey("account_identities.id"), primary_key=True, autoincrement=False)
    provider = Column(String(10), primary_key=True)
    project = Column(String(128), nullable=False)
    uid = Column(String(128), nullable=False)
    # Google email and canonical phone claims are independently unique.
    address = Column(String(255), nullable=False, unique=True)


class FirebaseSubject(Base):
    __tablename__ = "account_firebase_subjects"

    project = Column(String(128), primary_key=True)
    uid = Column(String(128), primary_key=True)
    identity_id = Column(Integer, ForeignKey("account_identities.id"), nullable=False)


class IdentitySession(Base):
    __tablename__ = "account_sessions"

    id = Column(String(64), primary_key=True)
    identity_id = Column(Integer, ForeignKey("account_identities.id"), nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, nullable=False, default=False)


class RoleDraft(Base):
    __tablename__ = "account_role_drafts"

    identity_id = Column(Integer, ForeignKey("account_identities.id"), primary_key=True, autoincrement=False)
    role = Column(String(50), primary_key=True)
    fields = Column(Text, nullable=False)


class ProfessionalAddress(Base):
    __tablename__ = "account_professional_addresses"

    email = Column(String(255), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)


class RoleEvidence(Base):
    __tablename__ = "account_role_evidence"

    id = Column(Integer, primary_key=True, autoincrement=True)
    identity_id = Column(Integer, ForeignKey("account_identities.id"), nullable=False)
    role = Column(String(50), nullable=False)
    reference = Column(String(255), nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class AdminGoogleCredential(Base):
    __tablename__ = "admin_google_credentials"
    __table_args__ = (UniqueConstraint("project", "uid", name="uq_admin_google_uid"),)

    admin_id = Column(Integer, ForeignKey("admins.id"), primary_key=True, autoincrement=False)
    project = Column(String(128), nullable=False)
    uid = Column(String(128), nullable=False)
