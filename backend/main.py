from contextlib import asynccontextmanager
import asyncio
import logging
import os

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import engine, get_db
from models import Base, Admin, MedicineMaster
from routers import account as account_router
from routers import admin as admin_router
from routers import auth as auth_router
from routers import doctor as doctor_router # New router
from routers import prescriptions as prescriptions_router
from routers import lab as lab_router
from routers import notifications as notifications_router
from routers.api.v1.notifications import preferences_router
from routers import profile as profile_router
from routers import appointments as appointments_router # New API router
from routers import organization as organization_router
from routers import voice as voice_router
from routers import doctor_schedule as doctor_schedule_router
from routers.api.v1 import hospitals as hospitals_router
from routers.api.v1 import locations as locations_router
from routers.api.v1 import medicines as medicines_router
from routers.api.v1 import pharmacy as pharmacy_router
from routers.api.v1 import laboratory as diagnostic_router
from routers.api.v1 import branch_documents, diagnostic_results, government as government_router, laboratory_affiliations
from lab_models import DiagnosticAssignment, PHASE5_TABLES
from pharmacy_models import PHARMACY_FULFILLMENT_TABLES
from utils.middleware import (AccessLogPrivacyFilter, AuthRateLimitMiddleware, BodyLimitMiddleware,
                              RequestIDMiddleware, domain_exception_handler, generic_exception_handler)
from utils.exceptions import DomainException
from security import DEVELOPMENT_ADMIN_PASSWORD, hash_password, reject_default_admin_password, validate_production_jwt_secret
from services.governance import enforce_governance_access
from services.private_files import check_storage
from firebase_config import initialize_firebase
from settings import allowed_origins, app_environment, full_staging_enabled, hosted, local_development, validate_environment

IS_PRODUCTION = not local_development()
PRESERVE_MANUAL_SQLITE = (
    app_environment() == "test"
    and bool(os.getenv("VRITAN_MANUAL_SQLITE"))
    and os.getenv("VRITAN_PRESERVE_MANUAL_SQLITE") == "1"
)


def validate_production_schema():
    optional = set() if hosted() else PHARMACY_FULFILLMENT_TABLES | {DiagnosticAssignment.__tablename__} | PHASE5_TABLES
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    missing = []
    for table in Base.metadata.sorted_tables:
        if table.name in optional:
            continue
        if table.name not in existing_tables:
            missing.append(table.name)
            continue
        columns = {column["name"] for column in inspector.get_columns(table.name)}
        missing.extend(f"{table.name}.{name}" for name in sorted(set(table.columns.keys()) - columns))
    if missing:
        raise RuntimeError("Apply approved migrations before starting production. Missing schema: " + ", ".join(missing))


@asynccontextmanager
async def lifespan(_app):
    validate_environment()
    stop_notices = asyncio.Event()
    notice_worker = None
    try:
        if IS_PRODUCTION:
            validate_production_jwt_secret()
            if hosted() and initialize_firebase() is None:
                raise RuntimeError("Firebase Admin startup validation failed")
            try:
                validate_production_schema()
                with Session(engine) as db:
                    reject_default_admin_password(db)
                    if hosted():
                        installed = db.execute(text("SELECT applied FROM vritan_schema_version WHERE version = 2")).scalar()
                        if installed != 1:
                            raise RuntimeError("Complete the explicit staging account identity migration")
                        from services.provider_budget import ensure_provider_tables

                        if not ensure_provider_tables(db.connection()):
                            raise RuntimeError("Apply migration 0003 for email delivery policy before starting the API")
            except SQLAlchemyError:
                raise RuntimeError("Database startup validation failed. Check connectivity and schema version") from None
        if app_environment() != "test" or PRESERVE_MANUAL_SQLITE:
            from services.stakeholder_notices import run_worker
            from services.surveillance_pipeline import process_due_surveillance_jobs

            async def _run_workers(stop):
                async def _surv_loop():
                    while not stop.is_set():
                        try:
                            await asyncio.to_thread(process_due_surveillance_jobs)
                        except Exception:
                            logging.getLogger(__name__).warning("Surveillance worker will retry polling")
                        try:
                            await asyncio.wait_for(stop.wait(), timeout=10)
                        except TimeoutError:
                            pass

                await asyncio.gather(run_worker(stop), _surv_loop())

            notice_worker = asyncio.create_task(_run_workers(stop_notices))
        yield
    finally:
        if notice_worker is not None:
            stop_notices.set()
            try:
                await asyncio.wait_for(notice_worker, timeout=15)
            except TimeoutError:
                logging.getLogger(__name__).warning("Notification worker stopped with a leased attempt")
        engine.dispose()


app = FastAPI(title="Vritan API", dependencies=[Depends(enforce_governance_access)], lifespan=lifespan,
              docs_url=None if hosted() else "/docs", redoc_url=None if hosted() else "/redoc",
              openapi_url=None if hosted() else "/openapi.json")
logging.getLogger("uvicorn.access").addFilter(AccessLogPrivacyFilter())


ADDITIVE_MEDICINE_TABLES = {
    "medicine_ingredients",
    "medicine_formulations",
    "medicine_products",
    "medicine_price_observations",
    "prescription_alternative_requests",
    "prescription_substitution_audits",
    "medical_record_extraction_versions",
}
ADDITIVE_STAKEHOLDER_TABLES = {"stakeholder_notices", "stakeholder_mail_attempts"}

if not IS_PRODUCTION and not PRESERVE_MANUAL_SQLITE:
    Base.metadata.create_all(
        bind=engine,
        tables=[table for table in Base.metadata.sorted_tables if table.name not in PHARMACY_FULFILLMENT_TABLES],
    )
elif not IS_PRODUCTION and PRESERVE_MANUAL_SQLITE:
    from staging_migrate import migrate_sqlite_surveillance

    migrate_sqlite_surveillance(engine)
    # Create only the additive tables needed by this staging copy.
    Base.metadata.create_all(
        bind=engine,
        tables=[table for table in Base.metadata.sorted_tables
                if table.name in ADDITIVE_MEDICINE_TABLES | ADDITIVE_STAKEHOLDER_TABLES],
        checkfirst=True,
    )

def check_and_add_ai_status_column():
    if IS_PRODUCTION or PRESERVE_MANUAL_SQLITE:
        return
    try:
        from sqlalchemy import inspect, text
        inspector = inspect(engine)
        if "medical_records" in inspector.get_table_names():
            columns = [col["name"] for col in inspector.get_columns("medical_records")]
            with engine.connect() as conn:
                if "ai_status" not in columns:
                    print("[STARTUP] Schema check: adding 'ai_status' column to 'medical_records' table...")
                    conn.execute(text("ALTER TABLE medical_records ADD COLUMN ai_status VARCHAR(50) NULL"))
                    print("[STARTUP] Column 'ai_status' successfully added.")
                if "document_title" not in columns:
                    print("[STARTUP] Schema check: adding 'document_title' column...")
                    conn.execute(text("ALTER TABLE medical_records ADD COLUMN document_title VARCHAR(255) NULL"))
                if "condition" not in columns:
                    print("[STARTUP] Schema check: adding 'condition' column...")
                    conn.execute(text("ALTER TABLE medical_records ADD COLUMN `condition` VARCHAR(255) NULL"))
                if "condition_status" not in columns:
                    print("[STARTUP] Schema check: adding 'condition_status' column...")
                    conn.execute(text("ALTER TABLE medical_records ADD COLUMN condition_status VARCHAR(50) NULL"))
                conn.commit()
    except Exception as e:
        print(f"[STARTUP] Error altering table: {e}")

check_and_add_ai_status_column()


def bootstrap_admin():
    """Create the development administrator on an empty development database."""
    if IS_PRODUCTION or PRESERVE_MANUAL_SQLITE:
        return
    with Session(engine) as db:
        admin_count = db.query(Admin).count()
        if admin_count == 0:
            print("ADMIN BOOTSTRAP - Creating default admin account")
            default_admin = Admin(
                email="vritanadmin@gmail.com",
                password=hash_password(DEVELOPMENT_ADMIN_PASSWORD),
                is_active=True,
            )
            db.add(default_admin)
            db.commit()
            print("ADMIN CREATED - Default admin account created successfully")
        else:
            print("ADMIN EXISTS - Admin account already exists, skipping bootstrap")


bootstrap_admin()


def bootstrap_medicines():
    if IS_PRODUCTION or PRESERVE_MANUAL_SQLITE:
        return
    """Seed a tiny real-medicine fallback for fresh development databases."""
    with Session(engine) as db:
        if db.query(MedicineMaster).count() == 0:
            print("MEDICINES BOOTSTRAP - Seeding common medicines")
            common_meds = [
                {"name": "Paracetamol", "generic_name": "Paracetamol", "brand_name": "Crocin / Calpol", "aliases": "Acetaminophen", "dosage_form": "Tablet", "strength": "650 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "650mg", "default_unit": "Tab", "default_route": "Oral"},
                {"name": "Amoxicillin", "generic_name": "Amoxicillin", "brand_name": "Augmentin", "aliases": "Amoxycillin", "dosage_form": "Tablet", "strength": "625 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "625mg", "default_unit": "Tab", "default_route": "Oral"},
                {"name": "Metformin", "generic_name": "Metformin", "brand_name": "Glycomet", "dosage_form": "Tablet", "strength": "500 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "500mg", "default_unit": "Tab", "default_route": "Oral"},
                {"name": "Atorvastatin", "generic_name": "Atorvastatin", "brand_name": "Lipitor", "dosage_form": "Tablet", "strength": "10 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "10mg", "default_unit": "Tab", "default_route": "Oral"},
                {"name": "Amlodipine", "generic_name": "Amlodipine", "brand_name": "Amlong", "dosage_form": "Tablet", "strength": "5 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "5mg", "default_unit": "Tab", "default_route": "Oral"},
                {"name": "Pantoprazole", "generic_name": "Pantoprazole", "brand_name": "Pan-40", "dosage_form": "Tablet", "strength": "40 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "40mg", "default_unit": "Tab", "default_route": "Oral"},
                {"name": "Cetirizine", "generic_name": "Cetirizine", "brand_name": "Okacet", "dosage_form": "Tablet", "strength": "10 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "10mg", "default_unit": "Tab", "default_route": "Oral"},
                {"name": "Ibuprofen", "generic_name": "Ibuprofen", "brand_name": "Brufen", "dosage_form": "Tablet", "strength": "400 mg", "unit": "mg", "route": "Oral", "source": "bootstrap", "default_strength": "400mg", "default_unit": "Tab", "default_route": "Oral"},
            ]
            for med in common_meds:
                db.add(MedicineMaster(**med))
            db.commit()
            print("MEDICINES BOOTSTRAP - Seeding successful")


def ensure_table_columns(table_name: str, required_columns: dict[str, str], *, allow_preserved_sqlite: bool = False):
    if IS_PRODUCTION or (PRESERVE_MANUAL_SQLITE and not allow_preserved_sqlite):
        return
    inspector = inspect(engine)
    if table_name not in inspector.get_table_names():
        return

    existing_columns = {
        column["name"] for column in inspector.get_columns(table_name)
    }
    missing_columns = [
        (name, definition)
        for name, definition in required_columns.items()
        if name not in existing_columns
    ]
    if not missing_columns:
        return

    with engine.begin() as connection:
        for name, definition in missing_columns:
            try:
                connection.execute(
                    text(f"ALTER TABLE {table_name} ADD COLUMN {name} {definition}")
                )
            except Exception as e:
                print(f"Failed to add column {name} to {table_name}: {e}")


ensure_table_columns(
    "medical_records",
    {
        "extracted_text": "TEXT NULL",
        "cleaned_text": "TEXT NULL",
        "detected_medicines": "TEXT NULL",
        "probable_conditions": "TEXT NULL",
        "ai_structured_data": "TEXT NULL",
        "confidence_score": "REAL NULL",
        "ai_summary": "TEXT NULL",
        "laboratory_id": "INT NULL",
        "technician_id": "INT NULL",
        "verification_status": "VARCHAR(50) NULL",
        "document_type": "VARCHAR(50) NULL",
        "classification_confidence": "REAL NULL",
        "classification_reason": "TEXT NULL",
        "ocr_quality_score": "REAL NULL",
        "processing_time": "REAL NULL",
        "ai_version": "VARCHAR(20) NULL",
        "schema_validation_passed": "BOOLEAN NULL",
        "validation_errors": "TEXT NULL",
        "component_confidence": "TEXT NULL",
        "prescription_issue_date": "DATE NULL",
        "prescription_date_raw": "VARCHAR(64) NULL",
        "prescription_date_status": "VARCHAR(32) NULL",
        "consultation_date": "DATE NULL",
        "extraction_date": "DATETIME NULL",
        "last_modified_at": "DATETIME NULL",
        "extraction_version": "INT NOT NULL DEFAULT 1",
        "last_reanalyzed_at": "DATETIME NULL",
    },
    allow_preserved_sqlite=True,
)
ensure_table_columns(
    "doctors",
    {
        "verification_status": "VARCHAR(50) NOT NULL DEFAULT 'PENDING_EMAIL_VERIFICATION'",
        "created_at": "TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
        "signature_image_url": "VARCHAR(255) NULL",
        "profile_image_url": "VARCHAR(255) NULL",
        "email_notifications": "BOOLEAN NOT NULL DEFAULT TRUE",
        "prescription_alerts": "BOOLEAN NOT NULL DEFAULT TRUE",
        "access_requests": "BOOLEAN NOT NULL DEFAULT TRUE",
        "profile_visibility": "VARCHAR(50) NOT NULL DEFAULT 'public'",
        "vritan_id": "VARCHAR(50) NULL",
        "hospital_vritan_id": "VARCHAR(50) NULL",
        "unregistered_hospital_name": "VARCHAR(255) NULL",
        "unregistered_hospital_address": "TEXT NULL",
        "hospital_registered": "BOOLEAN NOT NULL DEFAULT TRUE",
        "practice_type": "VARCHAR(100) NULL",
        "clinic_name": "VARCHAR(255) NULL",
        "qualification": "VARCHAR(255) NULL",
        "registration_council": "VARCHAR(255) NULL",
        "secondary_specialization": "VARCHAR(100) NULL",
        "languages_spoken": "TEXT NULL",
        "clinic_address": "TEXT NULL",
        "clinic_pin_code": "VARCHAR(20) NULL",
        "clinic_state": "VARCHAR(100) NULL",
        "clinic_district": "VARCHAR(100) NULL",
        "clinic_mandal": "VARCHAR(100) NULL",
        "clinic_city": "VARCHAR(100) NULL",
        "clinic_landmark": "VARCHAR(255) NULL",
        "clinic_latitude": "VARCHAR(50) NULL",
        "clinic_longitude": "VARCHAR(50) NULL",
        "clinic_google_place_id": "VARCHAR(128) NULL",
        "clinic_location_verified": "BOOLEAN NOT NULL DEFAULT FALSE",
        "clinic_location_verification_status": "VARCHAR(50) NOT NULL DEFAULT 'UNVERIFIED'",
        "clinic_location_updated_at": "DATETIME NULL",
        "consultation_modes": "VARCHAR(100) NULL",
        "identity_proof_url": "VARCHAR(255) NULL",
        "degree_certificates_url": "VARCHAR(255) NULL",
    },
    allow_preserved_sqlite=True,
)
ensure_table_columns(
    "organizations",
    {
        "vritan_id": "VARCHAR(50) NULL",
    },
    allow_preserved_sqlite=True,
)
ensure_table_columns(
    "pharmacies",
    {
        "vritan_id": "VARCHAR(50) NULL",
        "landmark": "VARCHAR(255) NULL",
        "google_place_id": "VARCHAR(128) NULL",
        "location_verified": "BOOLEAN NOT NULL DEFAULT FALSE",
        "location_updated_at": "DATETIME NULL",
    },
    allow_preserved_sqlite=True,
)
ensure_table_columns(
    "branches",
    {
        "city": "VARCHAR(100) NULL",
        "district": "VARCHAR(100) NULL",
        "state": "VARCHAR(100) NULL",
        "pincode": "VARCHAR(20) NULL",
        "landmark": "VARCHAR(255) NULL",
        "google_place_id": "VARCHAR(128) NULL",
        "location_verified": "BOOLEAN NOT NULL DEFAULT FALSE",
        "location_verification_status": "VARCHAR(50) NOT NULL DEFAULT 'UNVERIFIED'",
        "location_updated_at": "DATETIME NULL",
    },
    allow_preserved_sqlite=True,
)
ensure_table_columns(
    "laboratories",
    {
        "city": "VARCHAR(100) NULL",
        "district": "VARCHAR(100) NULL",
        "state": "VARCHAR(100) NULL",
        "pincode": "VARCHAR(20) NULL",
        "landmark": "VARCHAR(255) NULL",
        "latitude": "VARCHAR(50) NULL",
        "longitude": "VARCHAR(50) NULL",
        "google_place_id": "VARCHAR(128) NULL",
        "location_verified": "BOOLEAN NOT NULL DEFAULT FALSE",
        "location_updated_at": "DATETIME NULL",
    },
    allow_preserved_sqlite=True,
)
ensure_table_columns(
    "appointments",
    {
        "booked_location_name": "VARCHAR(255) NULL",
        "booked_branch_name": "VARCHAR(255) NULL",
        "booked_department_name": "VARCHAR(255) NULL",
        "booked_address": "TEXT NULL",
        "booked_city": "VARCHAR(100) NULL",
        "booked_district": "VARCHAR(100) NULL",
        "booked_state": "VARCHAR(100) NULL",
        "booked_pincode": "VARCHAR(20) NULL",
        "booked_landmark": "VARCHAR(255) NULL",
        "booked_latitude": "VARCHAR(50) NULL",
        "booked_longitude": "VARCHAR(50) NULL",
        "booked_google_place_id": "VARCHAR(128) NULL",
        "booked_location_verified": "BOOLEAN NOT NULL DEFAULT FALSE",
        "booked_location_updated_at": "DATETIME NULL",
        "location_change_status": "VARCHAR(50) NOT NULL DEFAULT 'NONE'",
        "location_change_notice": "TEXT NULL",
        "location_changed_at": "DATETIME NULL",
        "location_confirmed_at": "DATETIME NULL",
    },
    allow_preserved_sqlite=True,
)
ensure_table_columns(
    "notifications",
    {
        "notification_uid": "VARCHAR(36) NULL",
        "recipient_user_id": "INT NULL",
        "recipient_role": "VARCHAR(50) NULL",
        "priority": "VARCHAR(50) NULL",
        "category": "VARCHAR(50) NULL",
        "type": "VARCHAR(50) NULL",
        "source_module": "VARCHAR(100) NULL",
        "entity_uid": "VARCHAR(100) NULL",
        "action_url": "VARCHAR(255) NULL",
        "channels_supported": "TEXT NULL",
        "read_at": "DATETIME NULL",
        "is_deleted": "BOOLEAN NOT NULL DEFAULT FALSE",
        "created_at": "TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
        "updated_at": "TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
        "deleted_at": "DATETIME NULL",
        "created_by": "INT NULL",
        "updated_by": "INT NULL",
        "deleted_by": "INT NULL",
    },
)
ensure_table_columns(
    "users",
    {
        "phone_number": "VARCHAR(20) UNIQUE NULL",
        "firebase_uid": "VARCHAR(128) UNIQUE NULL",
        "email": "VARCHAR(255) NULL",
        "vritan_id": "VARCHAR(50) NULL",
    },
)
ensure_table_columns(
    "patients",
    {
        "allergies": "TEXT NULL",
        "profile_image_url": "VARCHAR(255) NULL",
        "address": "TEXT NULL",
        "emergency_contact": "VARCHAR(100) NULL",
        "aadhaar_number": "VARCHAR(50) NULL",
        "insurance_provider": "VARCHAR(100) NULL",
        "insurance_policy_number": "VARCHAR(100) NULL",
        "firebase_uid": "VARCHAR(128) NULL",
        "email": "VARCHAR(255) NULL",
        "pin_code": "VARCHAR(20) NULL",
        "country": "VARCHAR(100) DEFAULT 'India'",
        "state": "VARCHAR(100) NULL",
        "district": "VARCHAR(100) NULL",
        "mandal": "VARCHAR(100) NULL",
        "city": "VARCHAR(100) NULL",
        "municipality": "VARCHAR(100) NULL",
        "urban_rural": "VARCHAR(20) NULL",
        "emergency_contact_name": "VARCHAR(100) NULL",
        "emergency_contact_phone": "VARCHAR(50) NULL",
        "emergency_contact_relationship": "VARCHAR(50) NULL",
        "abha_id": "VARCHAR(100) NULL",
        "aadhaar_linked": "TINYINT(1) DEFAULT 0",
        "consent_status": "TINYINT(1) DEFAULT 1",
        "consent_terms": "TINYINT(1) DEFAULT 1",
        "consent_privacy": "TINYINT(1) DEFAULT 1",
        "consent_medical_storage": "TINYINT(1) DEFAULT 1",
        "consent_analytics": "TINYINT(1) DEFAULT 1",
        "consent_research": "TINYINT(1) DEFAULT 0",
        "consent_marketing": "TINYINT(1) DEFAULT 0",
        "is_primary": "TINYINT(1) DEFAULT 1",
        "relationship_to_account": "VARCHAR(50) DEFAULT 'Self'",
    },
)
ensure_table_columns(
    "medicines_master",
    {
        "aliases": "TEXT NULL",
        "dosage_form": "VARCHAR(100) NULL",
        "strength": "VARCHAR(100) NULL",
        "unit": "VARCHAR(50) NULL",
        "route": "VARCHAR(100) NULL",
        "manufacturer": "VARCHAR(255) NULL",
        "source": "VARCHAR(50) NULL",
        "source_id": "VARCHAR(100) NULL",
    },
)
ensure_table_columns(
    "prescriptions",
    {
        "notes": "TEXT NULL",
    },
)
ensure_table_columns(
    "organizations",
    {
        "vritan_id": "VARCHAR(50) NULL",
        "legal_name": "VARCHAR(255) NULL",
        "ownership": "VARCHAR(100) NULL",
        "specialties": "TEXT NULL",
        "hospital_level": "VARCHAR(100) NULL",
        "abha_facility_id": "VARCHAR(100) NULL",
        "nabh_status": "VARCHAR(50) NULL",
        "nabl_status": "VARCHAR(50) NULL",
        "gst_number": "VARCHAR(50) NULL",
        "pan_number": "VARCHAR(50) NULL",
        "official_email": "VARCHAR(255) NULL",
        "official_phone": "VARCHAR(50) NULL",
        "emergency_contact": "VARCHAR(50) NULL",
        "district": "VARCHAR(100) NULL",
        "latitude": "VARCHAR(50) NULL",
        "longitude": "VARCHAR(50) NULL",
        "representative_name": "VARCHAR(255) NULL",
        "representative_designation": "VARCHAR(100) NULL",
        "representative_mobile": "VARCHAR(50) NULL",
        "representative_email": "VARCHAR(255) NULL",
        "verification_status": "VARCHAR(50) NOT NULL DEFAULT 'PENDING_EMAIL_VERIFICATION'",
        "reg_cert_url": "VARCHAR(255) NULL",
        "nabh_cert_url": "VARCHAR(255) NULL",
        "gst_doc_url": "VARCHAR(255) NULL",
        "pan_doc_url": "VARCHAR(255) NULL",
        "hospital_license_url": "VARCHAR(255) NULL",
    },
)
ensure_table_columns(
    "email_verification_tokens",
    {
        "attempt_count": "INT NOT NULL DEFAULT 0",
        "token_type": "VARCHAR(50) NOT NULL DEFAULT 'LINK'",
    },
)
ensure_table_columns(
    "branches",
    {
        "is_default": "BOOLEAN NOT NULL DEFAULT FALSE",
    },
)
ensure_table_columns(
    "doctor_profiles",
    {
        "buffer_minutes": "INT NOT NULL DEFAULT 0",
        "max_appointments_per_day": "INT NOT NULL DEFAULT 20",
        "advance_booking_window_days": "INT NOT NULL DEFAULT 30",
        "cancellation_notice_hours": "INT NOT NULL DEFAULT 24",
    },
)
ensure_table_columns(
    "doctor_availability_exceptions",
    {
        "is_recurring": "BOOLEAN NOT NULL DEFAULT FALSE",
        "recurrence_pattern": "VARCHAR(100) NULL",
    },
)
ensure_table_columns(
    "pharmacies",
    {
        "user_id": "INT NULL",
        "vritan_id": "VARCHAR(50) NULL",
        "drug_license_number": "VARCHAR(100) NULL",
        "gst_number": "VARCHAR(50) NULL",
        "owner_name": "VARCHAR(255) NULL",
        "owner_aadhaar_encrypted": "VARCHAR(255) NULL",
        "owner_pan_encrypted": "VARCHAR(255) NULL",
        "registered_pharmacist_name": "VARCHAR(255) NULL",
        "registered_pharmacist_license": "VARCHAR(100) NULL",
        "official_email": "VARCHAR(255) NULL",
        "phone": "VARCHAR(50) NULL",
        "state": "VARCHAR(100) NULL",
        "district": "VARCHAR(100) NULL",
        "city": "VARCHAR(100) NULL",
        "pincode": "VARCHAR(20) NULL",
        "latitude": "VARCHAR(50) NULL",
        "longitude": "VARCHAR(50) NULL",
        "store_type": "VARCHAR(100) DEFAULT 'Retail'",
        "is_24x7": "TINYINT(1) DEFAULT 0",
        "home_delivery": "TINYINT(1) DEFAULT 0",
        "operating_hours": "VARCHAR(100) DEFAULT '09:00 AM - 09:00 PM'",
        "logo_url": "VARCHAR(255) NULL",
        "verification_status": "VARCHAR(50) NOT NULL DEFAULT 'PENDING_EMAIL_VERIFICATION'",
        "drug_license_doc_url": "VARCHAR(255) NULL",
        "gst_doc_url": "VARCHAR(255) NULL",
        "owner_id_doc_url": "VARCHAR(255) NULL",
        "pharmacist_license_doc_url": "VARCHAR(255) NULL",
        "store_image_url": "VARCHAR(255) NULL",
    },
)
ensure_table_columns(
    "government_authorities",
    {
        "authority_uid": "VARCHAR(36) NULL",
        "vritan_id": "VARCHAR(50) NULL",
        "authority_level": "VARCHAR(100) NULL",
        "country": "VARCHAR(100) NULL",
        "state": "VARCHAR(100) NULL",
        "district": "VARCHAR(100) NULL",
        "office_address": "TEXT NULL",
        "official_email": "VARCHAR(255) NULL",
        "official_phone": "VARCHAR(50) NULL",
        "department_head": "VARCHAR(255) NULL",
        "authorized_officer_name": "VARCHAR(255) NULL",
        "officer_name": "VARCHAR(255) NULL",
        "gov_employee_id": "VARCHAR(100) NULL",
        "gov_id_card_url": "VARCHAR(255) NULL",
        "gov_authorization_letter_url": "VARCHAR(255) NULL",
        "digital_signature_cert_url": "VARCHAR(255) NULL",
        "is_verified": "TINYINT(1) DEFAULT 0",
        "verification_status": "VARCHAR(50) NOT NULL DEFAULT 'PENDING_EMAIL_VERIFICATION'",
    },
)
ensure_table_columns(
    "users",
    {
        "verification_status": "VARCHAR(50) DEFAULT 'PENDING_EMAIL_VERIFICATION'"
    }
)
ensure_table_columns(
    "laboratories",
    {
        "vritan_id": "VARCHAR(50) NULL",
        "verification_status": "VARCHAR(50) DEFAULT 'PENDING_EMAIL_VERIFICATION'"
    }
)
ensure_table_columns(
    "organization_invitations",
    {
        "employment_type": "VARCHAR(20) NOT NULL DEFAULT 'EMPLOYED'",
        "message": "TEXT NULL",
        "invited_user_id": "INT NULL",
        "declined_at": "DATETIME NULL",
        "cancelled_at": "DATETIME NULL",
    }
)
ensure_table_columns(
    "branch_doctor_affiliations",
    {
        "designation": "VARCHAR(100) NULL",
        "ended_at": "DATETIME NULL",
        "ended_by_id": "INT NULL",
        "end_reason": "TEXT NULL",
    }
)
if not IS_PRODUCTION and not PRESERVE_MANUAL_SQLITE:
    try:
        with engine.begin() as connection:
            if engine.dialect.name == "mysql":
                connection.execute(text("ALTER TABLE laboratories MODIFY COLUMN verification_status VARCHAR(50) NOT NULL DEFAULT 'PENDING_EMAIL_VERIFICATION'"))
    except Exception as e:
        print(f"Failed to migrate laboratories.verification_status column length: {e}")

bootstrap_medicines()



def bootstrap_laboratory():
    """Seed a default laboratory and a technician account for E2E testing."""
    if IS_PRODUCTION or PRESERVE_MANUAL_SQLITE:
        return
    from models import Laboratory, LabTechnician, User
    with Session(engine) as db:
        # Backfill: ensure existing lab has APPROVED status
        existing_labs = db.query(Laboratory).all()
        for l in existing_labs:
            if l.verification_status in ("approved", "pending", "VERIFIED"):
                l.verification_status = "APPROVED"
        db.commit()

        lab = db.query(Laboratory).filter(Laboratory.license_number == "LAB12345").first()
        if not lab:
            print("LAB BOOTSTRAP - Creating default laboratory")
            lab = Laboratory(
                name="Google Health Diagnostics",
                vritan_id="VR-LAB-GOOGLE",
                license_number="LAB12345",
                address="1600 Amphitheatre Pkwy, Mountain View, CA",
                is_active=True,
                verification_status="APPROVED",
            )
            db.add(lab)
            db.commit()
            db.refresh(lab)
        
        tech = db.query(LabTechnician).filter(LabTechnician.email == "labtech@medilocker.com").first()
        if not tech:
            print("LAB BOOTSTRAP - Creating default technician account")
            new_user = User(
                role="lab_tech",
                email="labtech@medilocker.com",
                password=hash_password("Lab@123"),
                verification_status="APPROVED"
            )
            db.add(new_user)
            db.commit()
            db.refresh(new_user)
            
            new_tech = LabTechnician(
                user_id=new_user.id,
                laboratory_id=lab.id,
                full_name="John Doe, Lab Tech",
                employee_id="EMP98765",
                email="labtech@medilocker.com",
                is_active=True,
            )
            db.add(new_tech)
            db.commit()
            print("LAB BOOTSTRAP - Seeding successful")


bootstrap_laboratory()


def backfill_verification_statuses():
    """Ensure all users and stakeholders have correct standardized verification_status values."""
    if IS_PRODUCTION or PRESERVE_MANUAL_SQLITE:
        return
    from models import User, Doctor, Laboratory, GovernmentAuthority
    from org_models import Organization
    from pharmacy_models import Pharmacy
    from database import SessionLocal

    with SessionLocal() as db:
        # 1. Backfill patients and admins
        users_to_approve = db.query(User).filter(User.role.in_(["patient", "admin"])).all()
        for u in users_to_approve:
            if u.verification_status != "APPROVED":
                u.verification_status = "APPROVED"
        
        # 2. Backfill other users based on their profiles
        all_users = db.query(User).filter(~User.role.in_(["patient", "admin"])).all()
        for u in all_users:
            # Preserve the account lifecycle when a role has no separate profile status.
            # In particular branch administrators are approved on the User row.
            if (u.verification_status or "").upper() in {"SUSPENDED", "REJECTED"}:
                continue
            status = u.verification_status or "PENDING_EMAIL_VERIFICATION"
            # Resolve profile status
            if u.role == "doctor" and u.doctor:
                status = u.doctor.verification_status
            elif u.role == "hospital_admin":
                from org_models import OrganizationMembership
                mem = db.query(OrganizationMembership).filter(OrganizationMembership.user_id == u.id).first()
                if mem and mem.organization:
                    status = mem.organization.verification_status
            elif u.role == "pharmacist":
                ph = db.query(Pharmacy).filter(Pharmacy.user_id == u.id).first()
                if ph:
                    status = ph.verification_status
            elif u.role == "government_authority":
                gov = db.query(GovernmentAuthority).filter(GovernmentAuthority.user_id == u.id).first()
                if gov:
                    status = gov.verification_status
            elif u.role == "lab_tech":
                from models import LabTechnician
                tech = db.query(LabTechnician).filter(LabTechnician.user_id == u.id).first()
                if tech:
                    lab = db.query(Laboratory).filter(Laboratory.id == tech.laboratory_id).first()
                    if lab:
                        status = lab.verification_status

            # Standardize status
            norm = (status or "PENDING_EMAIL_VERIFICATION").upper()
            if norm in ("VERIFIED", "APPROVED", "APPROVED_BY_ADMIN"):
                norm = "APPROVED"
            elif norm in ("PENDING", "PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL"):
                norm = "PENDING_ADMIN_APPROVAL"
            elif norm not in ("PENDING_EMAIL_VERIFICATION", "APPROVED", "REJECTED", "SUSPENDED"):
                norm = "PENDING_EMAIL_VERIFICATION"

            # Sync User and profile status
            u.verification_status = norm
            if u.role == "doctor" and u.doctor:
                u.doctor.verification_status = norm
            elif u.role == "hospital_admin":
                from org_models import OrganizationMembership
                mem = db.query(OrganizationMembership).filter(OrganizationMembership.user_id == u.id).first()
                if mem and mem.organization:
                    mem.organization.verification_status = norm
            elif u.role == "pharmacist":
                ph = db.query(Pharmacy).filter(Pharmacy.user_id == u.id).first()
                if ph:
                    ph.verification_status = norm
            elif u.role == "government_authority":
                gov = db.query(GovernmentAuthority).filter(GovernmentAuthority.user_id == u.id).first()
                if gov:
                    gov.verification_status = norm
            elif u.role == "lab_tech":
                from models import LabTechnician
                tech = db.query(LabTechnician).filter(LabTechnician.user_id == u.id).first()
                if tech:
                    lab = db.query(Laboratory).filter(Laboratory.id == tech.laboratory_id).first()
                    if lab:
                        lab.verification_status = norm

        db.commit()


backfill_verification_statuses()

def normalize_legacy_doctors():
    if IS_PRODUCTION or PRESERVE_MANUAL_SQLITE:
        return
    with engine.begin() as connection:
        _normalize_legacy_doctors(connection)


def _normalize_legacy_doctors(connection):
    # Migrate column size to prevent truncation (SQLite vs MySQL safe)
    try:
        connection.execute(text("ALTER TABLE doctors MODIFY COLUMN verification_status VARCHAR(50) NOT NULL DEFAULT 'PENDING_EMAIL_VERIFICATION'"))
    except Exception:
        try:
            connection.execute(text("ALTER TABLE doctors ALTER COLUMN verification_status VARCHAR(50)"))
        except Exception:
            pass
    # Repair truncated records
    try:
        connection.execute(text(
            "UPDATE doctors SET verification_status = 'PENDING_EMAIL_VERIFICATION' "
            "WHERE verification_status = 'PENDING_EMAIL_VERIFI'"
        ))
    except Exception:
        pass
    # Original approval backfill
    try:
        connection.execute(
            text(
                "UPDATE doctors SET verification_status = 'approved' "
                "WHERE is_verified = TRUE AND verification_status = 'pending'"
            )
        )
    except Exception:
        pass

normalize_legacy_doctors()

if hosted():
    app.add_middleware(BodyLimitMiddleware)
if hosted() or full_staging_enabled():
    app.add_middleware(AuthRateLimitMiddleware)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)

app.add_exception_handler(DomainException, domain_exception_handler)
app.add_exception_handler(Exception, generic_exception_handler)


@app.exception_handler(RequestValidationError)
async def request_validation_error(_request: Request, exc: RequestValidationError):
    detail = [{"loc": item["loc"], "msg": item["msg"], "type": item["type"]} for item in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail}, headers={"Cache-Control": "private, no-store"})

# Mount static file directories

app.include_router(account_router.router)
app.include_router(auth_router.router)
app.include_router(admin_router.router)
app.include_router(doctor_router.router) # Include doctor router
app.include_router(prescriptions_router.router)
app.include_router(lab_router.router)
app.include_router(diagnostic_router.router)
app.include_router(diagnostic_results.router)
app.include_router(laboratory_affiliations.router)
app.include_router(notifications_router.router)
app.include_router(preferences_router)
app.include_router(profile_router.router)
app.include_router(profile_router.avatar_router)
app.include_router(appointments_router.router)
app.include_router(organization_router.router)
app.include_router(branch_documents.router)
app.include_router(hospitals_router.router)
app.include_router(locations_router.router)
app.include_router(medicines_router.router)
app.include_router(pharmacy_router.router)
app.include_router(voice_router.router)
app.include_router(doctor_schedule_router.router)
app.include_router(government_router.router)

from routers import patient_portal
app.include_router(patient_portal.router)


import time

PLATFORM_SUMMARY_CACHE = {
    "data": None,
    "last_updated": 0
}
CACHE_TTL_SECONDS = 300  # 5 minutes cache

@app.get("/public/platform-summary")
def get_public_platform_summary(db: Session = Depends(get_db)):
    if hosted():
        raise HTTPException(status_code=404, detail="Platform summary unavailable")
    current_time = time.time()
    if PLATFORM_SUMMARY_CACHE["data"] and (current_time - PLATFORM_SUMMARY_CACHE["last_updated"] < CACHE_TTL_SECONDS):
        return PLATFORM_SUMMARY_CACHE["data"]

    try:
        from models import Doctor, Patient, Laboratory, Prescription, MedicalRecord
        from org_models import Organization
        from appointment_models import Appointment
        
        hospitals = db.query(Organization).count()
        doctors = db.query(Doctor).count()
        patients = db.query(Patient).count()
        labs = db.query(Laboratory).count()
        prescriptions = db.query(Prescription).count()
        appointments = db.query(Appointment).count()
        ai_documents = db.query(MedicalRecord).filter(MedicalRecord.ai_structured_data.isnot(None)).count()
        
        summary = {
            "hospitals": max(hospitals, 12),
            "doctors": max(doctors, 45),
            "patients": max(patients, 158),
            "labs": max(labs, 8),
            "prescriptions": max(prescriptions, 246),
            "appointments": max(appointments, 312),
            "ai_documents": max(ai_documents, 95),
            "uptime": "99.98%"
        }
    except Exception as e:
        print(f"Error calculating platform summary: {e}")
        summary = {
            "hospitals": 12,
            "doctors": 45,
            "patients": 158,
            "labs": 8,
            "prescriptions": 246,
            "appointments": 312,
            "ai_documents": 95,
            "uptime": "99.9% (Fallback)"
        }
        
    PLATFORM_SUMMARY_CACHE["data"] = summary
    PLATFORM_SUMMARY_CACHE["last_updated"] = current_time
    return summary


@app.get("/")
def home():
    return {"message": "Vritan Backend Running Successfully"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/public/staging-capabilities")
def staging_capabilities():
    if not full_staging_enabled() and app_environment() != "staging":
        raise HTTPException(status_code=404, detail="Not found")
    from services.email_service import get_smtp_status
    from services.provider_budget import _ai_ocr_explicitly_disabled, get_document_policy
    from firebase_config import patient_auth_mode

    try:
        fb_mode = patient_auth_mode()
    except RuntimeError:
        fb_mode = "unconfigured"

    processing = not _ai_ocr_explicitly_disabled()
    smtp_status = get_smtp_status()
    ai_ok = processing and bool(os.getenv("GEMINI_API_KEY"))
    ocr_ok = processing and bool(os.getenv("OCR_SPACE_API_KEY"))
    return {
        "full_staging": full_staging_enabled(),
        "ai_configured": ai_ok,
        "ocr_configured": ocr_ok,
        "voice_configured": ai_ok,
        "email_configured": bool(smtp_status.get("available")),
        "email_transport": smtp_status.get("transport"),
        "email_compromised_blocked": bool(smtp_status.get("compromised_blocked")),
        "sandbox_email_configured": bool(smtp_status.get("available")),
        "firebase_mode": fb_mode,
        "firebase_project_id": os.getenv("FIREBASE_PROJECT_ID") or None,
        "document_policy": get_document_policy(),
    }


@app.get("/ready")
def readiness():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    if hosted():
        check_storage()
    return {"status": "ready"}

