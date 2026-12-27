"""Registration and login endpoints."""
from settings import local_debug
import json
from hashlib import sha256
from ipaddress import ip_address
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
import time
import traceback
from pathlib import Path
import threading
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile, status
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as FormUpload
from pydantic import BaseModel, EmailStr, Field, SecretStr
from sqlalchemy import LargeBinary, cast, false, func, or_, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, object_session

from typing import Optional
from appointment_utils import has_eligible_appointment
from database import get_db
from dependencies.patient_profile import get_active_patient
from services.audit_service import log_privacy_event
from services.consent import active_consent, consent_status, require_record_consent
from lab_models import DIAGNOSTIC_REPORT_TYPE
from services.private_files import discard_upload, persist_processed, private_file, resolve_upload, store_upload, validate_document_signature, validate_medical_upload
from services.prescription_verification import display_status, is_dispensable, verification_status
from models import AccessRequest, Admin, Doctor, GovernmentAuthority, Laboratory, LabTechnician, MedicalRecord, MedicalRecordExtractionVersion, Patient, Prescription, PrescriptionMedicine, User as UserModel
from schemas import AccessRequestPublic
from schemas import DoctorAccessRequestResponse, DoctorProfile
from schemas import DoctorResetOtpRequest, DoctorResetPasswordRequest
from schemas import DoctorVerifyResetOtpRequest, GoogleLoginRequest, LoginResponse, MedicalRecordPublic
from schemas import PatientFirebaseLoginRequest, PatientProfile, PatientSearchResult
from schemas import UserLogin, UserPublic, AdminDoctorPublic
from schemas import UserRegister
from schemas import DoctorDashboardStats
from security import InvalidTokenError, PASSWORD_PREFIX, create_access_token, decode_access_token, hash_password, verify_password
from identity_models import IdentityCredential, IdentityRole, RoleEvidence
from services.identity import (attach_role, create_session, enrollment_identity, find_credential, identity_for_user,
                               membership_scope, require_identity)
from services.gemini_service import structure_medical_text
from services.provider_budget import allow_staging_document
from services.stakeholder_notices import enqueue, enqueue_for_user
from services.ocr_service import extract_text_from_file, OCRError, compress_image
from services.email_service import (
    send_doctor_verification_request_to_admin,
    send_doctor_approval_email,
    send_doctor_rejection_email,
    send_otp_email,
)
from firebase_config import (
    initialize_firebase,
    issue_offline_phone_token,
    patient_auth_mode,
    validate_test_phone,
    verify_firebase_google_token,
    verify_firebase_token,
)
from org_models import AuditLog
from settings import app_environment, configured_values, full_staging_enabled, hosted, local_development, upload_workspace

router = APIRouter(tags=["auth"])


def _development_only():
    if not local_development():
        raise HTTPException(status_code=404, detail="Not found")

UPLOAD_DIR = upload_workspace()
ALLOWED_RECORD_TYPES = {"prescription", "report", "scan", "other"}
ALLOWED_FILE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ACCESS_DURATION_MINUTES = 10
NON_MEDICAL_UPLOAD_MESSAGE = (
    "This file does not appear to be a medical prescription, report, or scan."
)


def _is_bcrypt_hash(value: str | None) -> bool:
    if not value:
        return False
    return (
        value.startswith("$2a$")
        or value.startswith("$2b$")
        or value.startswith("$2y$")
        or value.startswith(PASSWORD_PREFIX)
    )


def _password_matches(plain: str, stored_hash: str | None) -> bool:
    if not stored_hash:
        return False
    if _is_bcrypt_hash(stored_hash):
        return verify_password(plain, stored_hash)
    return not hosted() and secrets.compare_digest(plain, stored_hash)


def _make_patient_uid(user_id: int) -> str:
    return f"PAT-{user_id:06d}"


def _now_utc() -> datetime:
    """Return current UTC time as a naive datetime (no tzinfo), consistent with
    Column(DateTime) values read back from MySQL after SET time_zone='+00:00'.
    Uses datetime.now(timezone.utc) internally to avoid the Python 3.12+
    deprecation of datetime.utcnow().
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _check_duplicate_account(db: Session, phone: str | None, firebase_uid: str | None = None) -> tuple[bool, str]:
    """
    Checks for duplicate account against users.phone_number, users.firebase_uid,
    and legacy patients.mobile.
    Returns (is_duplicate, reason).
    """
    normalized_phone = None
    if phone:
        try:
            normalized_phone = _normalized_patient_phone(phone)
        except ValueError:
            pass
            
    is_dup = False
    reason = ""
    
    # 1. Check users.phone_number (source of truth)
    if normalized_phone:
        existing_user_phone = db.query(UserModel).filter(UserModel.phone_number.in_(_patient_phone_variants(normalized_phone))).first()
        if existing_user_phone:
            is_dup = True
            reason = "Phone number already registered in users table"
            
    # 2. Check users.firebase_uid
    if not is_dup and firebase_uid:
        existing_user_uid = db.query(UserModel).filter(UserModel.firebase_uid == firebase_uid).first()
        if existing_user_uid:
            is_dup = True
            reason = "Firebase UID already registered in users table"
            
    # 3. Check legacy patients.mobile
    if not is_dup and normalized_phone:
        existing_patient_mobile = db.query(Patient).filter(Patient.mobile.in_(_patient_phone_variants(normalized_phone))).first()
        if existing_patient_mobile:
            is_dup = True
            reason = "Phone number already registered in patients table (legacy)"
            
    if local_development():
        local_debug(f"[PATIENT_AUTH_AUDIT] duplicate_check={is_dup}")
              
    return is_dup, reason


def _patient_mobile_exists(db: Session, mobile: str) -> bool:
    is_dup, _ = _check_duplicate_account(db, mobile)
    return is_dup



def normalize_phone_number(phone: str | None) -> str:
    """
    Extracts exactly 10 digits from an Indian phone number.
    Removes +91 or 91 prefix if present.
    If the result is not exactly 10 digits, raises ValueError.
    """
    if not phone:
        raise ValueError("Phone number is required")
        
    import re
    # Remove all non-digits
    digits = re.sub(r"\D", "", str(phone))
    
    # Handle optional country codes if it's longer than 10 digits
    if len(digits) > 10:
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        elif digits.startswith("0") and len(digits) == 11:
            digits = digits[1:]
            
    if len(digits) != 10:
        raise ValueError(f"Invalid phone number length: {len(digits)} digits")
        
    return digits


def _normalized_patient_phone(phone: str | None) -> str:
    # NANP reserves this block for fictional examples and isolated testing.
    digits = re.sub(r"\D", "", phone or "")
    if app_environment() in {"staging", "test"} and re.fullmatch(r"120255501[0-9]{2}", digits):
        return digits
    return normalize_phone_number(phone)


def assert_available_google_email(db, email, identity):
    owner = db.query(IdentityCredential).filter_by(address=email).first()
    if owner and (identity is None or owner.identity_id != identity.id):
        raise HTTPException(409, "This email is linked to a Vritan identity. Sign in to continue.")


def assert_available_verified_phone(db, phone, identity=None):
    if not phone:
        return
    owner = db.query(IdentityCredential).filter_by(address=phone, provider="phone").first()
    if owner and (identity is None or owner.identity_id != identity.id):
        raise HTTPException(409, "This phone is linked to a Vritan identity. Sign in to add your role.")


def _raise_duplicate_registration_email(existing_user: UserModel | None, expected_role: str) -> None:
    """Reject duplicate email registration while only resuming OTP flow for the same role."""
    if (
        existing_user
        and existing_user.role == expected_role
        and existing_user.verification_status == "PENDING_EMAIL_VERIFICATION"
    ):
        raise HTTPException(
            status_code=409,
            detail="An account already exists for this email and is pending email verification. Please verify your email OTP or use Resend OTP.",
        )
    if existing_user and existing_user.role != expected_role:
        role_label = (existing_user.role or "another").replace("_", " ")
        expected_label = expected_role.replace("_", " ")
        raise HTTPException(
            status_code=409,
            detail=(
                f"An account already exists for this email under the {role_label} role. "
                f"Sign in to your Vritan account (/account) to verify ownership and add the {expected_label} role with this email."
            ),
        )
    raise HTTPException(status_code=409, detail="An account already exists for this email.")


def _email_matching_users(db: Session, email_lower: str) -> list[UserModel]:
    from models import Doctor, GovernmentAuthority
    from org_models import Organization, OrganizationMembership
    from pharmacy_models import Pharmacy

    found: list[UserModel] = []
    seen: set[int] = set()

    def add(user: UserModel | None):
        if user is not None and user.id not in seen:
            seen.add(user.id)
            found.append(user)

    for u in db.query(UserModel).filter(func.lower(UserModel.email) == email_lower).order_by(UserModel.id).all():
        add(u)
    doc = db.query(Doctor).filter(func.lower(Doctor.email) == email_lower).first()
    if doc:
        add(db.get(UserModel, doc.user_id))
    org = db.query(Organization).filter(
        (func.lower(Organization.email) == email_lower) | (func.lower(Organization.official_email) == email_lower)
    ).first()
    if org:
        admin_mem = db.query(OrganizationMembership).filter(
            OrganizationMembership.organization_id == org.id,
            OrganizationMembership.role == "admin",
        ).first()
        if admin_mem:
            add(db.get(UserModel, admin_mem.user_id))
    pharmacy = db.query(Pharmacy).filter(func.lower(Pharmacy.official_email) == email_lower).first()
    if pharmacy and pharmacy.user_id:
        add(db.get(UserModel, pharmacy.user_id))
    gov_auth = db.query(GovernmentAuthority).filter(func.lower(GovernmentAuthority.official_email) == email_lower).first()
    if gov_auth:
        add(db.get(UserModel, gov_auth.user_id))
    tech = db.query(LabTechnician).filter(func.lower(LabTechnician.email) == email_lower).first()
    if tech and tech.user_id:
        add(db.get(UserModel, tech.user_id))
    return found


def _validate_role_email_ownership(db: Session, identity, email_lower: str, expected_role: str | None) -> None:
    owners = _email_matching_users(db, email_lower)
    if identity is not None:
        if expected_role and db.query(IdentityRole).filter_by(identity_id=identity.id, role=expected_role).first():
            raise HTTPException(409, "You already have an application or workspace for this role")
        for owner in owners:
            role_link = db.get(IdentityRole, owner.id)
            if not role_link or role_link.identity_id != identity.id:
                raise HTTPException(409, "This email is already linked to another Vritan account. Sign in to that account first.")
            if expected_role and owner.role == expected_role:
                raise HTTPException(409, "You already have an application or workspace for this role")
        return
    if owners:
        same_role = next((owner for owner in owners if expected_role and owner.role == expected_role), None)
        _raise_duplicate_registration_email(same_role or owners[0], expected_role or owners[0].role)


def _account_professional_contact(db, identity, name, email, phone, *, expected_role: str | None = None):
    from routers.account import password_owner

    name = str(name or identity.name or "").strip()
    email = str(email or "").strip().lower()
    if not name or len(name) > 100 or len(email) > 100 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(422, "Provide a representative name and valid professional email")
    assert_available_google_email(db, email, identity)
    _validate_role_email_ownership(db, identity, email, expected_role)
    credential = db.get(IdentityCredential, (identity.id, "phone"))
    try:
        normalized = _normalized_patient_phone(phone) if phone else credential.address if credential else None
    except ValueError:
        raise HTTPException(422, "Provide a valid phone number") from None
    if credential:
        if credential.address != normalized:
            raise HTTPException(422, "Verify the representative's phone in Account first")
    elif not password_owner(db, identity.id) or not normalized:
        raise HTTPException(422, "Verify the representative's phone in Account first")
    else:
        assert_available_verified_phone(db, normalized, identity)
    return name, email, normalized


def _require_application_evidence(db, identity, role):
    if not db.query(RoleEvidence.id).filter_by(identity_id=identity.id, role=role).first():
        raise HTTPException(422, "Upload supporting evidence in your application")


def _patient_phone_variants(phone: str) -> tuple[str, ...]:
    if len(phone) == 10:
        return phone, f"+91{phone}", f"91{phone}", f"0{phone}"
    return phone, f"+{phone}"


def _current_user_from_token(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> UserModel | Admin:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )

    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = decode_access_token(token)
        user_id = int(payload.get("sub", ""))
    except (InvalidTokenError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from None

    token_role = payload.get("role")
    
    # Handle admin tokens separately since admins use the Admin table
    if token_role == "admin":
        from services.governance import require_current_admin

        return require_current_admin(authorization, db)
    
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found",
        )
    if user.role != token_role:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject",
        )
    
    # Enforce verification status check from database for stakeholders
    if user.role not in ("patient", "admin"):
        status_str = (user.verification_status or "PENDING_EMAIL_VERIFICATION").upper()
        from models import VerificationState
        if status_str == VerificationState.PENDING_EMAIL_VERIFICATION.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Complete email verification first.",
            )
        elif status_str == VerificationState.PENDING_ADMIN_APPROVAL.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your registration is under review. Please wait for approval.",
            )
        elif status_str == VerificationState.REJECTED.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your application has been rejected. Contact support.",
            )
        elif status_str == VerificationState.SUSPENDED.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your organization account has been suspended by system administration.",
            )
        elif status_str != VerificationState.APPROVED.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your account is not approved.",
            )

    # For doctor role, validate that the doctor record exists
    if token_role == "doctor":
        doctor = db.query(Doctor).filter(Doctor.user_id == user_id).first()
        if not doctor:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Doctor profile not found",
            )
    return user


def _resolve_password_login_users(db: Session, identifier_raw: str, *, exact_email: bool = False) -> tuple[list[UserModel], bool]:
    import re
    match = re.search(r'\[(.*?)\]\(.*?\)', str(identifier_raw or ""))
    if match:
        identifier_raw = match.group(1).replace("mailto:", "")

    term = str(identifier_raw or "").strip().lower()
    term_upper = str(identifier_raw or "").strip().upper()
    if not term:
        return [], False

    from org_models import Organization, OrganizationMembership
    from pharmacy_models import Pharmacy
    from models import GovernmentAuthority, Doctor

    if not exact_email:
        base_user = db.query(UserModel).filter(UserModel.vritan_id == term_upper).first()
        if base_user:
            return [base_user], True

    def email_matches(column):
        address = func.lower(column)
        if exact_email:
            # Password recovery must match the actual mailbox even on accent-insensitive databases.
            return cast(address, LargeBinary) == term.encode("utf-8")
        return address == term

    def id_matches(column):
        return false() if exact_email else column == term_upper

    found: list[UserModel] = []
    seen: set[int] = set()

    def add(user: UserModel | None):
        if user is not None and user.id not in seen:
            seen.add(user.id)
            found.append(user)

    for user in db.query(UserModel).filter(email_matches(UserModel.email)).order_by(UserModel.id).all():
        add(user)
    for doc in db.query(Doctor).filter(email_matches(Doctor.email)).order_by(Doctor.user_id).all():
        add(db.get(UserModel, doc.user_id))
    org = db.query(Organization).filter(
        email_matches(Organization.email)
        | email_matches(Organization.official_email)
        | id_matches(Organization.vritan_id)
    ).first()
    if org:
        admin_mem = (
            db.query(OrganizationMembership)
            .filter(
                OrganizationMembership.organization_id == org.id,
                OrganizationMembership.role == "admin",
            )
            .first()
        )
        if admin_mem:
            add(db.get(UserModel, admin_mem.user_id))
    pharmacy = db.query(Pharmacy).filter(
        email_matches(Pharmacy.official_email) | id_matches(Pharmacy.vritan_id)
    ).first()
    if pharmacy and pharmacy.user_id:
        add(db.get(UserModel, pharmacy.user_id))
    gov_auth = db.query(GovernmentAuthority).filter(
        email_matches(GovernmentAuthority.official_email) | id_matches(GovernmentAuthority.vritan_id)
    ).first()
    if gov_auth:
        add(db.get(UserModel, gov_auth.user_id))
    tech = db.query(LabTechnician).filter(
        email_matches(LabTechnician.email) | id_matches(func.upper(LabTechnician.employee_id))
    ).first()
    if tech and tech.user_id:
        add(db.get(UserModel, tech.user_id))
    vritan_id_scoped = term_upper.startswith("VR-")
    return found, vritan_id_scoped


def _resolve_password_login_user(db: Session, identifier_raw: str) -> UserModel | None:
    users, _ = _resolve_password_login_users(db, identifier_raw)
    return users[0] if users else None


def _user_password_holder(db: Session, user: UserModel) -> UserModel | None:
    if user.password:
        return user
    role_link = db.get(IdentityRole, user.id)
    if not role_link:
        return None
    from routers.account import password_owner
    return password_owner(db, role_link.identity_id)


def _authenticate_identity_or_user(db: Session, identifier_raw: str, password: str):
    from services.identity import ROLES

    candidates, _ = _resolve_password_login_users(db, identifier_raw)
    for user in candidates:
        if user.role not in ROLES:
            continue
        holder = _user_password_holder(db, user)
        if holder and holder.password and _password_matches(password, holder.password):
            return user, identity_for_user(db, user)
    raise HTTPException(401, "Invalid email, Vritan ID, or password")


def _resolve_doctor_by_email(db: Session, email_raw: str) -> Doctor | None:
    email = str(email_raw or "").strip().lower()
    if not email:
        return None
    return db.query(Doctor).filter(Doctor.email == email).first()


def _require_current_doctor(current_user: UserModel) -> Doctor:
    if getattr(current_user, "role", None) != "doctor" or not current_user.doctor:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Doctor access required",
        )
    return current_user.doctor


def _require_verified_doctor(current_user: UserModel) -> Doctor:
    doctor = _require_current_doctor(current_user)
    if doctor.verification_status and doctor.verification_status.upper() == "REJECTED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your verification request was rejected. Please contact support.",
        )
    if not doctor.is_verified or not doctor.verification_status or doctor.verification_status.upper() not in ("APPROVED", "VERIFIED"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Doctor account must be verified before searching patients",
        )
    return doctor


def _safe_original_filename(filename: str | None) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(filename or "record").name)
    return cleaned.strip(" .") or "record"


def _safe_upload_extension(filename: str | None) -> str:
    extension = Path(filename or "").suffix.lower()
    if extension not in ALLOWED_FILE_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file format '{extension or 'unknown'}'. Please upload a JPG, JPEG, PNG, WebP, or PDF file.",
        )
    return extension


def _slugify_filename_part(value: str) -> str:
    lowered = str(value or "").lower()
    lowered = re.sub(r"possible related condition\s*:\s*", "", lowered, flags=re.I)
    lowered = re.sub(r"[^a-z0-9]+", "_", lowered)
    lowered = re.sub(r"_+", "_", lowered).strip("_")
    return lowered[:70]


def _smart_record_filename(
    *,
    patient_id: int,
    record_type: str,
    extension: str,
    ai_data: dict,
    upload_time: datetime,
) -> str:
    conditions = ai_data.get("possible_conditions") or []
    condition = ""
    if isinstance(conditions, list) and conditions:
        condition = _slugify_filename_part(str(conditions[0]))

    date_part = upload_time.strftime("%Y_%m_%d")
    record_part = _slugify_filename_part(record_type) or "medical_record"
    if condition:
        base_name = f"{condition}_{record_part}_{date_part}"
    else:
        base_name = f"medical_record_{date_part}"

    unique = secrets.token_urlsafe(5).lower().replace("-", "_")
    return f"{patient_id}_{base_name}_{unique}{extension}"


def _record_display_title(record: MedicalRecord) -> str:
    ai_data = _json_loads(record.ai_structured_data, {})
    
    # Use AI-generated document_title if available
    if ai_data and isinstance(ai_data, dict):
        document_title = ai_data.get("document_title")
        if document_title:
            return document_title
    
    # Fallback to document_type from AI pipeline
    document_type = record.document_type
    if document_type and document_type != "unknown":
        conditions = ai_data.get("possible_conditions") if isinstance(ai_data, dict) else []
        if isinstance(conditions, list) and conditions:
            condition = re.sub(
                r"possible related condition\s*:\s*",
                "",
                str(conditions[0]),
                flags=re.I,
            ).strip()
            if condition:
                return f"{condition} {document_type}".title()
        return f"{document_type}".title()
    
    # Legacy fallback using record_type
    conditions = ai_data.get("possible_conditions") if isinstance(ai_data, dict) else []
    if isinstance(conditions, list) and conditions:
        condition = re.sub(
            r"possible related condition\s*:\s*",
            "",
            str(conditions[0]),
            flags=re.I,
        ).strip()
        if condition:
            return f"{condition} {record.record_type}".title()
    return f"{record.record_type} record".title()


def _json_dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _json_loads(value, fallback):
    if not value:
        return fallback
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback
    return parsed


def _resolve_record_title_and_condition(record: MedicalRecord) -> tuple[str, str, str]:
    is_prescription = (record.record_type == "prescription" or record.document_type == "prescription")
    doc_title = record.document_title
    cond = record.condition
    cond_status = record.condition_status

    if is_prescription:
        if not doc_title:
            def safe_json_loads(val, default):
                if not val:
                    return default
                try:
                    import json
                    return json.loads(val)
                except Exception:
                    return default
            probable_conditions = safe_json_loads(record.probable_conditions, [])
            clean_cond = ""
            if probable_conditions and isinstance(probable_conditions, list):
                raw_cond = probable_conditions[0] if probable_conditions else ""
                clean_cond = raw_cond.replace("Possible related condition:", "").replace("Possible condition:", "").strip()
            
            if not clean_cond:
                ai_structured_data = safe_json_loads(record.ai_structured_data, {})
                if ai_structured_data:
                    raw_cond = ai_structured_data.get("diagnosis", "") or ai_structured_data.get("condition", "")
                    if raw_cond:
                        clean_cond = raw_cond.replace("Possible related condition:", "").replace("Possible condition:", "").strip()
            
            if clean_cond and clean_cond.lower() != "unknown" and clean_cond.lower() != "not detected":
                doc_title = f"Prescription — {clean_cond}"
                cond = clean_cond
                cond_status = "probable"
            else:
                ai_structured_data = safe_json_loads(record.ai_structured_data, {})
                doc_name = None
                if ai_structured_data:
                    doc_name = ai_structured_data.get("doctor_name") or ai_structured_data.get("doctor_or_hospital")
                
                if doc_name:
                    doc_only = doc_name.split(" - ")[0].strip()
                    doc_title = f"Prescription — {doc_only}"
                else:
                    doc_title = "Prescription"
    else:
        if not doc_title:
            if record.laboratory_id:
                doc_title = f"Lab Report ({record.document_type or 'General'})"
            else:
                doc_title = record.original_filename

    return doc_title or record.original_filename or "Medical Record", cond or "", cond_status or ""


def _medical_record_public(record: MedicalRecord, *, include_qr: bool = False) -> MedicalRecordPublic:
    ai_structured_data = _json_loads(record.ai_structured_data, None)
    detected_medicines = _json_loads(record.detected_medicines, [])
    probable_conditions = _json_loads(record.probable_conditions, [])

    recent = max(record.verifications, key=lambda verification: verification.id, default=None) if include_qr else None
    qr_status = verification_status(recent) if recent else "none"
    qr_verification_id = recent.verification_id if qr_status == "active" else None

    doc_title, cond, cond_status = _resolve_record_title_and_condition(record)
    evidence = ai_structured_data.get("extraction_evidence") if isinstance(ai_structured_data, dict) else None
    review_status = evidence.get("review_status") if isinstance(evidence, dict) else None
    patient_confirmed = review_status == "patient_confirmed"
    clinical_status = (
        "clinician_verified"
        if (record.verification_status or "").lower() in ("clinician_verified", "doctor_approved")
        else ("patient_confirmed_not_doctor_approved" if patient_confirmed else "unverified")
    )
    treatment_groups = ai_structured_data.get("treatment_groups", []) if isinstance(ai_structured_data, dict) else []

    serialized_versions: list[dict[str, Any]] = []
    pending_reanalysis: dict[str, Any] | None = None
    sess = object_session(record)
    if sess is not None:
        try:
            from services.reanalysis_service import serialize_extraction_version, versions_table_available
            if versions_table_available(sess):
                rows = (
                    sess.query(MedicalRecordExtractionVersion)
                    .filter(MedicalRecordExtractionVersion.medical_record_id == record.id)
                    .order_by(MedicalRecordExtractionVersion.version_number.asc())
                    .all()
                )
                serialized_versions = [serialize_extraction_version(v) for v in rows]
                for sv in reversed(serialized_versions):
                    if sv["status"] == "pending_review":
                        pending_reanalysis = sv
                        break
        except SQLAlchemyError:
            serialized_versions = []
            pending_reanalysis = None

    return MedicalRecordPublic(
        id=record.id,
        record_type=record.record_type,
        file_url=f"/records/{record.id}/file",
        original_filename=record.original_filename,
        display_title=doc_title,
        uploaded_at=record.uploaded_at,
        prescription_issue_date=getattr(record, "prescription_issue_date", None),
        prescription_date_raw=getattr(record, "prescription_date_raw", None),
        prescription_date_status=getattr(record, "prescription_date_status", None) or ("extracted" if getattr(record, "prescription_issue_date", None) else "missing"),
        consultation_date=getattr(record, "consultation_date", None),
        extraction_date=getattr(record, "extraction_date", None),
        last_modified_at=getattr(record, "last_modified_at", None),
        notes=record.notes,
        extracted_text=record.extracted_text,
        cleaned_text=record.cleaned_text,
        detected_medicines=detected_medicines if isinstance(detected_medicines, list) else [],
        treatment_groups=treatment_groups if isinstance(treatment_groups, list) else [],
        probable_conditions=probable_conditions if isinstance(probable_conditions, list) else [],
        ai_structured_data=ai_structured_data if isinstance(ai_structured_data, dict) else None,
        confidence_score=record.confidence_score,
        ai_summary=record.ai_summary,
        # AI pipeline fields
        document_type=record.document_type,
        classification_confidence=record.classification_confidence,
        classification_reason=record.classification_reason,
        ocr_quality_score=record.ocr_quality_score,
        processing_time=record.processing_time,
        ai_version=record.ai_version,
        schema_validation_passed=record.schema_validation_passed,
        validation_errors=record.validation_errors,
        document_title=doc_title,
        condition=cond,
        condition_status=cond_status,
        component_confidence=ai_structured_data.get("component_confidence") if ai_structured_data else None,
        ai_status=record.ai_status,
        clinical_verification_status=clinical_status,
        patient_confirmed=patient_confirmed,
        dispensable=False,
        laboratory_id=record.laboratory_id,
        technician_id=record.technician_id,
        verification_status=record.verification_status,
        laboratory_name=record.laboratory.name if record.laboratory else None,
        qr_status=qr_status,
        qr_verification_id=qr_verification_id,
        extraction_version=int(getattr(record, "extraction_version", None) or 1),
        last_reanalyzed_at=getattr(record, "last_reanalyzed_at", None),
        pending_reanalysis=pending_reanalysis,
        extraction_versions=serialized_versions,
    )


def _prescription_to_medical_record_public(prescription: Prescription, db: Session, *, include_qr: bool = False) -> MedicalRecordPublic:
    doctor = db.query(Doctor).filter(Doctor.user_id == prescription.doctor_id).first()
    
    # Medicines list
    detected_meds = []
    for m in prescription.medicines:
        detected_meds.append({
            "name": m.medicine_name,
            "strength": m.strength,
            "dosage": m.strength or m.dosage or '',
            "route": m.route,
            "frequency": m.frequency,
            "duration": m.duration,
            "instructions": f"{m.frequency} - {m.food_instruction}",
            "relationship_type": "required",
        })
        
    ai_structured_data = {
        "possible_conditions": [prescription.diagnosis],
        "confidence": 100.0,
        "summary": f"Digital prescription by Dr. {doctor.full_name if doctor else ''} for {prescription.diagnosis}.",
        "doctor_or_hospital": doctor.hospital if doctor else "Clinic",
        "document_type": "prescription"
    }
    
    recent = max(prescription.verifications, key=lambda verification: verification.id, default=None) if include_qr else None
    qr_status = display_status(db, recent) if recent else "none"
    qr_verification_id = recent.verification_id if qr_status == "active" else None

    presc_title = f"Prescription — {prescription.diagnosis}" if prescription.diagnosis else "Prescription"
    dispensable_flag = is_dispensable(db, prescription)

    return MedicalRecordPublic(
        id=prescription.id,
        record_type="prescription",
        file_url=f"/prescriptions/{prescription.prescription_id}/view",
        original_filename=f"Prescription-{prescription.prescription_id}.pdf",
        display_title=presc_title,
        uploaded_at=prescription.created_at,
        prescription_issue_date=prescription.created_at.date() if prescription.created_at else None,
        prescription_date_status="clinician_verified",
        consultation_date=prescription.created_at.date() if prescription.created_at else None,
        extraction_date=prescription.created_at,
        last_modified_at=prescription.updated_at or prescription.created_at,
        notes=prescription.notes,
        extracted_text=f"Symptoms: {prescription.symptoms}. Diagnosis: {prescription.diagnosis}. Notes: {prescription.notes}.",
        cleaned_text=f"Symptoms: {prescription.symptoms}. Diagnosis: {prescription.diagnosis}. Notes: {prescription.notes}.",
        detected_medicines=detected_meds,
        treatment_groups=[],
        probable_conditions=[prescription.diagnosis],
        ai_structured_data=ai_structured_data,
        confidence_score=100.0,
        ai_summary=f"Digital prescription by Dr. {doctor.full_name if doctor else ''} for {prescription.diagnosis}.",
        document_type="prescription",
        classification_confidence=100.0,
        classification_reason="Digitally created prescription by doctor.",
        ocr_quality_score=100.0,
        processing_time=0.0,
        ai_version="digital",
        schema_validation_passed=True,
        validation_errors=None,
        document_title=presc_title,
        condition=prescription.diagnosis,
        condition_status="confirmed",
        component_confidence={"diagnosis": 1.0, "medicines": 1.0},
        ai_status="DETERMINISTIC_COMPLETED",
        clinical_verification_status="doctor_approved",
        patient_confirmed=True,
        dispensable=dispensable_flag,
        qr_status=qr_status,
        qr_verification_id=qr_verification_id,
    )


def _matches_search(record: MedicalRecordPublic, search: str, filter_by: str) -> bool:
    if not search:
        return True
    term = search.lower()
    
    # check record type
    if filter_by == "type" and term in record.record_type.lower():
        return True
        
    # check medicine
    if filter_by == "medicine":
        for m in record.detected_medicines:
            if term in m.get("name", "").lower():
                return True
        return False
        
    # check condition
    if filter_by == "condition":
        for c in record.probable_conditions:
            if term in c.lower():
                return True
        if record.ai_summary and term in record.ai_summary.lower():
            return True
        return False
        
    # check ocr
    if filter_by == "ocr":
        if record.extracted_text and term in record.extracted_text.lower():
            return True
        if record.cleaned_text and term in record.cleaned_text.lower():
            return True
        return False
        
    # check all (default)
    if filter_by == "all":
        if term in record.original_filename.lower():
            return True
        if term in record.record_type.lower():
            return True
        if record.notes and term in record.notes.lower():
            return True
        if record.extracted_text and term in record.extracted_text.lower():
            return True
        if record.cleaned_text and term in record.cleaned_text.lower():
            return True
        if record.ai_summary and term in record.ai_summary.lower():
            return True
        for c in record.probable_conditions:
            if term in c.lower():
                return True
        for m in record.detected_medicines:
            if term in m.get("name", "").lower() or term in m.get("dosage", "").lower() or term in m.get("instructions", "").lower():
                return True
        # check doctor/hospital from structured data
        if record.ai_structured_data:
            doc_hosp = record.ai_structured_data.get("doctor_or_hospital", "")
            if doc_hosp and term in doc_hosp.lower():
                return True
                
    return False


def _apply_record_search(query, search: str | None, filter_by: str = "all"):
    search_term = (search or "").strip()
    if not search_term:
        return query
    like_term = f"%{search_term}%"
    searchable_fields = {
        "all": [
            MedicalRecord.original_filename,
            MedicalRecord.record_type,
            MedicalRecord.notes,
            MedicalRecord.extracted_text,
            MedicalRecord.cleaned_text,
            MedicalRecord.detected_medicines,
            MedicalRecord.probable_conditions,
            MedicalRecord.ai_structured_data,
            MedicalRecord.ai_summary, # Add for search
        ],
        "medicine": [MedicalRecord.detected_medicines, MedicalRecord.ai_structured_data],
        "condition": [MedicalRecord.probable_conditions, MedicalRecord.ai_structured_data, MedicalRecord.ai_summary],
        "ocr": [MedicalRecord.extracted_text, MedicalRecord.cleaned_text],
        "type": [MedicalRecord.record_type],
        "month": [],
    }
    filters = [
        field.like(like_term)
        for field in searchable_fields.get(filter_by, searchable_fields["all"])
    ]

    month_lookup = {
        "january": 1,
        "february": 2,
        "march": 3,
        "april": 4,
        "may": 5,
        "june": 6,
        "july": 7,
        "august": 8,
        "september": 9,
        "october": 10,
        "november": 11,
        "december": 12,
    }
    lowered = search_term.lower()
    for month_name, month_number in month_lookup.items():
        if month_name.startswith(lowered) or month_name in lowered:
            if filter_by in ("all", "month"):
                filters.append(func.month(MedicalRecord.uploaded_at) == month_number)
            break

    year_match = re.search(r"\b(20\d{2}|19\d{2})\b", search_term)
    if year_match and filter_by in ("all", "month"):
        filters.append(func.year(MedicalRecord.uploaded_at) == int(year_match.group(1)))

    if not filters:
        return query
    return query.filter(or_(*filters))


def _access_request_public(request: AccessRequest) -> AccessRequestPublic:
    doctor = request.doctor
    return AccessRequestPublic(
        id=request.id,
        status=consent_status(request),
        doctor_name=(doctor.full_name if doctor else "") or "",
        hospital=(doctor.hospital if doctor else "") or "",
        created_at=request.created_at,
        expires_at=request.expires_at,
    )


def _public_user(user: UserModel, db: Session = None) -> UserPublic:
    if user.role == "patient" and user.patient:
        patient = user.patient
        profiles_list = [
            {
                "id": p.id,
                "full_name": p.full_name,
                "is_primary": p.is_primary,
                "relationship": p.relationship_to_account,
                "patient_uid": p.patient_uid,
            }
            for p in user.patients
        ]
        return UserPublic(
            id=user.id,
            role=user.role,
            name=patient.full_name or "",
            patient_uid=patient.patient_uid or "",
            mobile=user.phone_number or patient.mobile or "",
            is_verified=True,
            profiles=profiles_list,
        )

    if user.role == "doctor" and user.doctor:
        doctor = user.doctor
        return UserPublic(
            id=user.id,
            role=user.role,
            name=doctor.full_name or "",
            email=doctor.email or "",
            hospital=doctor.hospital or "",
            organization_vritan_id=doctor.hospital_vritan_id or "",
            is_verified=bool(doctor.is_verified),
            verification_status=doctor.verification_status or "pending",
        )

    if user.role in {"hospital_admin", "branch_admin"}:
        from org_models import OrganizationMembership
        org_name = "Hospital Network"
        v_status = user.verification_status or "PENDING_EMAIL_VERIFICATION"
        org_vritan_id = ""
        organization_id = None
        if db:
            member_role = "admin" if user.role == "hospital_admin" else "branch_admin"
            mem = db.query(OrganizationMembership).filter(
                OrganizationMembership.user_id == user.id, OrganizationMembership.status == "ACTIVE",
                OrganizationMembership.is_deleted.is_(False), func.lower(OrganizationMembership.role) == member_role,
            ).order_by(OrganizationMembership.id).first()
            if mem and mem.organization:
                org_name = mem.organization.name
                if user.role == "hospital_admin":
                    v_status = mem.organization.verification_status
                organization_id = mem.organization_id
                org_vritan_id = mem.organization.vritan_id or ""
        return UserPublic(
            id=user.id,
            role=user.role,
            name=org_name,
            hospital=org_name,
            organization_id=organization_id,
            organization_vritan_id=org_vritan_id,
            is_verified=v_status in {"APPROVED", "VERIFIED"},
            verification_status=v_status,
        )

    if user.role == "pharmacist":
        from pharmacy_models import Pharmacy
        p_name = "Pharmacy"
        v_status = "VERIFIED"
        if db:
            p = db.query(Pharmacy).filter(Pharmacy.user_id == user.id).first()
            if p:
                p_name = p.name
                v_status = p.verification_status
        return UserPublic(
            id=user.id,
            role=user.role,
            name=p_name,
            is_verified=v_status == "VERIFIED",
            verification_status=v_status,
        )

    if user.role == "government_authority":
        from models import GovernmentAuthority
        g_name = "Government Health Authority"
        v_status = "VERIFIED"
        vritan_id = user.vritan_id
        if db:
            g = db.query(GovernmentAuthority).filter(GovernmentAuthority.user_id == user.id).first()
            if g:
                g_name = g.agency_name
                v_status = g.verification_status
                vritan_id = g.vritan_id or vritan_id
        return UserPublic(
            id=user.id,
            role=user.role,
            name=g_name,
            vritan_id=vritan_id,
            is_verified=v_status == "VERIFIED",
            verification_status=v_status,
        )

    if user.role == "lab_tech" and db:
        technician = db.query(LabTechnician).filter_by(user_id=user.id).first()
        if technician:
            return UserPublic(id=user.id, role=user.role, name=technician.full_name, email=technician.email,
                              vritan_id=technician.laboratory.vritan_id or user.vritan_id,
                              is_verified=technician.is_active, verification_status=technician.laboratory.verification_status)

    return UserPublic(
        id=user.id,
        role=user.role,
        name=user.role.title(),
        is_verified=True,
    )


def _login_response_for_user(user: UserModel, db: Session = None, identity=None, *, sign_in_method=None) -> LoginResponse:
    from services.governance import require_enabled_user
    from routers.account import workspace_response

    if user.role == "admin":
        raise HTTPException(status_code=403, detail="Use the dedicated administrator sign-in")
    require_enabled_user(db, user.id)
    membership = membership_scope(db, user)
    account = create_session(db, identity or identity_for_user(db, user))
    return LoginResponse(**workspace_response(db, account, user, membership, sign_in_method=sign_in_method))


@router.post("/register")
@router.post("/register/doctor")
def register(payload: UserRegister, response: Response, db: Session = Depends(get_db),
             x_account_authorization: str | None = Header(None)):
    try:
        if payload.role == "patient":
            from routers.account import bind_account_phone

            identity = enrollment_identity(db, x_account_authorization, "patient")
            firebase_uid, normalized_mobile, project = verified_phone_claims(payload.firebase_id_token, payload.mobile)
            exchange_id = _unspent_phone_exchange(db, payload.firebase_id_token)

            # 3. Check Duplicate Registration
            is_dup, _ = _check_duplicate_account(db, normalized_mobile, firebase_uid)

            if is_dup and not identity:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This mobile number is already registered",
                )
            
            if identity:
                bind_account_phone(db, identity, firebase_uid, normalized_mobile, project)
            elif find_credential(db, "phone", project, firebase_uid) or db.query(IdentityCredential).filter_by(address=normalized_mobile).first():
                raise HTTPException(409, "This phone is linked. Sign in to add a patient workspace")
            google = db.get(IdentityCredential, (identity.id, "google")) if identity else None
            required_consents = {"consent_terms", "consent_privacy", "consent_medical_storage"}
            if (identity or hosted()) and (not payload.date_of_birth or not payload.gender or not payload.pin_code
                    or not required_consents <= payload.model_fields_set or not (
                        payload.consent_terms and payload.consent_privacy and payload.consent_medical_storage)):
                raise HTTPException(422, "Complete the patient profile and required consents")
            db_user = UserModel(
                role=payload.role,
                password=None,
                phone_number=normalized_mobile if identity is None else None,
                firebase_uid=firebase_uid if identity is None else None,
                verification_status="APPROVED",
            )
            db.add(db_user)
            db.flush()
            if identity is None:
                identity = identity_for_user(db, db_user)
                bind_account_phone(db, identity, firebase_uid, normalized_mobile, project)
            else:
                attach_role(db, identity, db_user)
            db.add(
                Patient(
                    user_id=db_user.id,
                    patient_uid=_make_patient_uid(db_user.id),
                    firebase_uid=firebase_uid,
                    full_name=(identity.name if google else None) or payload.name.strip(),
                    email=google.address if google else None,
                    mobile=normalized_mobile,
                    date_of_birth=payload.date_of_birth,
                    gender=payload.gender,
                    blood_group=payload.blood_group,
                    pin_code=payload.pin_code,
                    country=payload.country or "India",
                    state=payload.state,
                    district=payload.district,
                    mandal=payload.mandal,
                    city=payload.city,
                    municipality=payload.municipality,
                    urban_rural=payload.urban_rural,
                    abha_id=payload.abha_id,
                    aadhaar_linked=payload.aadhaar_linked or False,
                    consent_status=payload.consent_status if payload.consent_status is not None else True,
                    consent_terms=payload.consent_terms if payload.consent_terms is not None else True,
                    consent_privacy=payload.consent_privacy if payload.consent_privacy is not None else True,
                    consent_medical_storage=payload.consent_medical_storage if payload.consent_medical_storage is not None else True,
                    consent_analytics=payload.consent_analytics if payload.consent_analytics is not None else True,
                    consent_research=payload.consent_research or False,
                    consent_marketing=payload.consent_marketing or False,
                    is_primary=True,
                    relationship_to_account="Self",
                )
            )
        else:
            if x_account_authorization or hosted() or full_staging_enabled():
                raise HTTPException(422, "Use the documented doctor registration form with supporting documents")
            # Uniqueness checks for doctors
            email_exists = (
                db.query(Doctor)
                .filter(Doctor.email == str(payload.email).lower())
                .first()
            )
            if email_exists:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Email already registered",
                )
            
            phone_exists = (
                db.query(Doctor)
                .filter(Doctor.phone == payload.phone)
                .first()
            )
            if phone_exists:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Phone number already registered",
                )
            
            license_exists = (
                db.query(Doctor)
                .filter(Doctor.medical_license_number == payload.medical_license_number)
                .first()
            )
            if license_exists:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Medical license number already registered",
                )
            
            hashed = hash_password(payload.password)
            vritan_doc_id = f"VR-DOC-{uuid.uuid4().hex[:6].upper()}"
            db_user = UserModel(
                role=payload.role,
                password=hashed,
            )
            db.add(db_user)
            db.flush()
            db.add(
                Doctor(
                    user_id=db_user.id,
                    vritan_id=vritan_doc_id,
                    full_name=payload.name.strip(),
                    email=str(payload.email).lower(),
                    phone=payload.phone,
                    hospital=payload.hospital.strip() if payload.hospital else None,
                    specialization=payload.specialization.strip() if payload.specialization else None,
                    secondary_specialization=payload.secondary_specialization.strip() if payload.secondary_specialization else None,
                    medical_license_number=payload.medical_license_number.strip(),
                    years_of_experience=payload.years_of_experience,
                    qualification=payload.qualification,
                    registration_council=payload.registration_council,
                    languages_spoken=payload.languages_spoken,
                    clinic_address=payload.clinic_address,
                    clinic_pin_code=payload.clinic_pin_code,
                    clinic_state=payload.clinic_state,
                    clinic_district=payload.clinic_district,
                    clinic_mandal=payload.clinic_mandal,
                    clinic_city=payload.clinic_city,
                    consultation_modes=payload.consultation_modes,
                    identity_proof_url=payload.identity_proof_url,
                    degree_certificates_url=payload.degree_certificates_url,
                    practice_type=payload.practice_type,
                    clinic_name=payload.clinic_name,
                    is_verified=False,
                    verification_status="PENDING_ADMIN_VERIFICATION" if (local_development() and os.getenv("DEV_MODE", "").lower() == "true") else "PENDING_EMAIL_VERIFICATION",
                )
            )

        log_privacy_event(db, actor_id=db_user.id, actor_role=db_user.role, resource="stakeholder_account",
                          resource_id=db_user.id, action="account_created", commit=False)
        if payload.role == "patient":
            from services.identity import record_registration_submission

            record_registration_submission(db, db_user, method="phone")
            enqueue_for_user(db, db_user, "submitted")
            response.headers["Cache-Control"] = "no-store"
            _commit_phone_exchange(db, db_user.id, exchange_id)
            return {"message": "patient registered successfully",
                    **_login_response_for_user(db_user, db, identity, sign_in_method="phone").model_dump()}
        enqueue_for_user(db, db_user, "submitted")
        db.commit()
        db.refresh(db_user)

        doctor_email_sent = False
        if payload.role == "doctor":
            try:
                import secrets
                from datetime import timezone
                from models import EmailVerificationToken
                token_str = secrets.token_urlsafe(32)
                token_obj = EmailVerificationToken(
                    token=token_str,
                    user_id=db_user.id,
                    email=str(payload.email).lower(),
                    expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=24),
                    is_used=False
                )
                db.add(token_obj)
                db.commit()
                
                verify_link = f"{os.getenv('FRONTEND_URL', 'http://localhost:5173')}/verify-email?token={token_str}"
                
                from services.email_service import _send_email
                doctor_html = f"""
                <html>
                <body>
                    <h2>Welcome to Vritan, Dr. {payload.name.strip()}!</h2>
                    <p>Thank you for registering. Please verify your official email address by clicking the link below:</p>
                    <p><a href="{verify_link}">{verify_link}</a></p>
                    <p>This verification link will expire in 24 hours.</p>
                    <hr>
                    <p style="color: gray; font-size: 12px;">This is an automated email from Vritan.</p>
                </body>
                </html>
                """
                doctor_email_sent = bool(_send_email(str(payload.email).lower(), "Verify Your Vritan Doctor Account",
                                                    doctor_html, require_delivery=True, registration=True))
            except Exception as e:
                local_debug(f"[DOCTOR EMAIL GENERATION ERROR]: {type(e).__name__}")

            # Send email notification to admin about new doctor registration
            try:
                send_doctor_verification_request_to_admin(
                    doctor_name=payload.name.strip(),
                    doctor_email=str(payload.email).lower(),
                    doctor_phone=payload.phone,
                    medical_license_number=payload.medical_license_number.strip(),
                    hospital=payload.hospital.strip(),
                    specialization=payload.specialization.strip() if payload.specialization else None,
                    years_of_experience=payload.years_of_experience,
                )
            except Exception as e:
                local_debug(f"Doctor registration notification failed ({type(e).__name__})")

        if payload.role == "doctor":
            return {
                "message": "Registration saved. Check your email for the verification link." if doctor_email_sent
                else "Registration saved. Email submission failed. Request a new verification code to continue.",
                "email_sent": doctor_email_sent,
            }
        return {"message": f"{payload.role} registered successfully"}
    
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Registration conflicts with an existing account") from None
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Registration could not be completed. Please try again.") from None



@router.post("/register-doctor")
def register_doctor(
    name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    hospital: str = Form(None),
    hospital_vritan_id: Optional[str] = Form(None),
    medical_license_number: str = Form(...),
    years_of_experience: int = Form(...),
    password: str | None = Form(None),
    specialization: str = Form(None),
    secondary_specialization: str = Form(None),
    qualification: str = Form(None),
    registration_council: str = Form(None),
    languages_spoken: str = Form(None),
    clinic_address: str = Form(None),
    clinic_pin_code: str = Form(None),
    clinic_state: str = Form(None),
    clinic_district: str = Form(None),
    clinic_mandal: str = Form(None),
    clinic_city: str = Form(None),
    consultation_modes: str = Form(None),
    practice_type: str = Form(None),
    clinic_name: str = Form(None),
    file: UploadFile = File(...),
    identity_proof: Optional[UploadFile] = File(None),
    invite_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    x_account_authorization: str | None = Header(None),
):
    identity = enrollment_identity(db, x_account_authorization, "doctor")
    if not identity and not password:
        raise HTTPException(422, "Enter a password for the new account")
    if identity:
        name, email, phone = _account_professional_contact(db, identity, name, email, phone, expected_role="doctor")
        if not all((medical_license_number.strip(), qualification, registration_council, specialization, identity_proof)):
            raise HTTPException(422, "Provide qualifications, registration council, specialization, licence and identity proof")
        if invite_token:
            raise HTTPException(422, "Apply independently, then accept the hospital invitation from your doctor workspace")
    invite = None
    if invite_token:
        import hashlib
        from org_models import Branch, Department, OrganizationInvitation, InvitationStatus, StaffRole
        
        token_hash = hashlib.sha256(invite_token.strip().encode()).hexdigest()
        invite = db.query(OrganizationInvitation).filter(
            OrganizationInvitation.invite_token_hash == token_hash
        ).with_for_update().first()
        
        if not invite:
            raise HTTPException(status_code=400, detail="Invalid invitation token")
        if invite.role != StaffRole.DOCTOR or not db.query(Branch.id).filter_by(
            id=invite.branch_id, organization_id=invite.organization_id, is_deleted=False,
        ).first():
            raise HTTPException(status_code=400, detail="Invitation is not valid for this doctor and branch")
        if invite.department_id is not None and not db.query(Department.id).filter_by(
            id=invite.department_id, branch_id=invite.branch_id, is_deleted=False,
        ).first():
            raise HTTPException(status_code=400, detail="Invitation department is outside the branch")
            
        # Idempotency check
        if invite.status == InvitationStatus.ACCEPTED:
            existing_user = db.query(UserModel).filter(UserModel.email == invite.email.lower()).first()
            if existing_user and existing_user.id == invite.accepted_by_id and existing_user.role == "doctor":
                doc_prof = db.query(Doctor).filter(Doctor.user_id == existing_user.id).first()
                return {
                    "message": "This invitation has already been accepted.",
                    "email": existing_user.email,
                    "vritan_id": doc_prof.vritan_id if doc_prof else None,
                    "status": doc_prof.verification_status if doc_prof else existing_user.verification_status,
                }
                
        if invite.status != InvitationStatus.PENDING:
            raise HTTPException(status_code=400, detail=f"This invitation link is not active. Status: {invite.status.value}")
            
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if invite.expires_at < now:
            invite.status = InvitationStatus.EXPIRED
            db.commit()
            raise HTTPException(status_code=400, detail="This invitation link has expired (7-day limit).")
            
        # Override the email parameter with the invited address
        email = invite.email

    email_clean = str(email).strip().lower()
    assert_available_google_email(db, email_clean, identity)

    # Uniqueness checks: allow same authenticated identity to add a doctor role with the same email,
    # while blocking duplicate doctor applications and unauthenticated cross-role collisions.
    db_user = None
    if invite:
        db_user = db.query(UserModel).filter(func.lower(UserModel.email) == email_clean, UserModel.role == "doctor").first()
    if db_user is None:
        _validate_role_email_ownership(db, identity, email_clean, "doctor")
    else:
        existing_doc = db.query(Doctor).filter(Doctor.user_id == db_user.id).first()
        if existing_doc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Doctor profile already registered for this email.",
            )
    
    try:
        phone_digits = _normalized_patient_phone(phone) if identity else normalize_phone_number(phone)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
        
    # Check phone in Doctor table
    if identity is None:
        assert_available_verified_phone(db, phone_digits)
    phone_exists = (
        db.query(Doctor)
        .filter(Doctor.phone == phone_digits)
        .first()
    )
    if phone_exists:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Phone number already registered",
        )
    
    license_exists = (
        db.query(Doctor)
        .filter(Doctor.medical_license_number == medical_license_number.strip())
        .first()
    )
    if license_exists:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Medical license number already registered",
        )
    
    extension = _safe_upload_extension(file.filename)
    identity_extension = _safe_upload_extension(identity_proof.filename) if identity_proof else None
    verification_document_url = store_upload(file.file, extension, "verification_documents")
    identity_proof_url = None
    try:
        if identity_proof:
            identity_proof_url = store_upload(identity_proof.file, identity_extension, "verification_documents")
    except Exception:
        discard_upload(verification_document_url, "verification_documents")
        raise

    commit_started = False
    initial_status = "PENDING_EMAIL_VERIFICATION"
    # Create the user, clinician profile and any invitation links in one transaction.
    try:
        if not db_user:
            hashed = None if identity else hash_password(password)
            db_user = UserModel(
                role="doctor",
                password=hashed,
                email=str(email).lower(),
                phone_number=phone_digits if identity is None else None,
                verification_status=initial_status,
            )
            db.add(db_user)
            db.flush()
            attach_role(db, identity, db_user)
            log_privacy_event(db, actor_id=db_user.id, actor_role="doctor", resource="stakeholder_account",
                              resource_id=db_user.id, action="account_created", commit=False)
        else:
            db_user.verification_status = initial_status
            db.flush()
        
        vritan_doc_id = f"VR-DOC-{uuid.uuid4().hex[:6].upper()}"

        doctor_obj = Doctor(
            user_id=db_user.id,
            vritan_id=vritan_doc_id,
            full_name=name.strip(),
            email=str(email).lower(),
            phone=phone_digits,
            hospital=hospital.strip() if hospital else None,
            hospital_registered=False,
            specialization=specialization.strip() if specialization else None,
            secondary_specialization=secondary_specialization.strip() if secondary_specialization else None,
            medical_license_number=medical_license_number.strip(),
            years_of_experience=years_of_experience,
            verification_document_url=verification_document_url,
            identity_proof_url=identity_proof_url,
            qualification=qualification,
            registration_council=registration_council,
            languages_spoken=languages_spoken,
            clinic_address=clinic_address,
            clinic_pin_code=clinic_pin_code,
            clinic_state=clinic_state,
            clinic_district=clinic_district,
            clinic_mandal=clinic_mandal,
            clinic_city=clinic_city,
            consultation_modes=consultation_modes,
            practice_type=practice_type,
            clinic_name=clinic_name,
            is_verified=False,
            verification_status=initial_status,
        )
        db.add(doctor_obj)
        db.flush()

        # Create DoctorProfile
        from appointment_models import DoctorProfile
        doctor_profile = DoctorProfile(
            doctor_id=db_user.id,
            consultation_fee=500.0,
            languages=languages_spoken,
            qualification=qualification,
            rating=4.5,
            buffer_minutes=0,
            max_appointments_per_day=20,
            advance_booking_window_days=30,
            cancellation_notice_hours=24
        )
        db.add(doctor_profile)
        db.flush()

        from org_models import Organization, Branch, OrganizationMembership, OrganizationEmployeeAssignment, StaffRole, EmploymentType, InvitationStatus

        # Normalize practice type to match comparisons
        pt_val = str(practice_type).strip() if practice_type else "Hospital / Healthcare Organization"

        if invite:
            # Link membership (establishing org connection)
            membership = db.query(OrganizationMembership).filter(
                OrganizationMembership.organization_id == invite.organization_id,
                OrganizationMembership.user_id == db_user.id
            ).first()
            if not membership:
                membership = OrganizationMembership(
                    organization_id=invite.organization_id,
                    user_id=db_user.id,
                    role="doctor",
                    status="ACTIVE"
                )
                db.add(membership)
            else:
                membership.status = "ACTIVE"
            
            assignment = OrganizationEmployeeAssignment(
                organization_id=invite.organization_id,
                branch_id=invite.branch_id,
                department_id=invite.department_id,
                user_id=db_user.id,
                role=StaffRole.DOCTOR,
                designation=invite.designation,
                employment_type=EmploymentType.EMPLOYED,
                status="ACTIVE"
            )
            db.add(assignment)

            from org_models import BranchDoctorAffiliation
            affiliation = db.query(BranchDoctorAffiliation).filter(
                BranchDoctorAffiliation.branch_id == invite.branch_id,
                BranchDoctorAffiliation.doctor_id == db_user.id,
            ).first()
            if not affiliation:
                db.add(BranchDoctorAffiliation(
                    branch_id=invite.branch_id,
                    doctor_id=db_user.id,
                    department_id=invite.department_id,
                    employment_type="EMPLOYED",
                    status="ACTIVE",
                ))
            else:
                affiliation.status = "ACTIVE"
                if invite.department_id is not None:
                    affiliation.department_id = invite.department_id
            
            # Link hospital profile fields (for compatibility)
            org = db.query(Organization).filter(Organization.id == invite.organization_id).first()
            if org:
                doctor_obj.hospital_vritan_id = org.vritan_id
                doctor_obj.hospital_registered = True
                doctor_obj.hospital = org.name

            # Update invitation status to ACCEPTED
            invite.status = InvitationStatus.ACCEPTED
            invite.accepted_at = datetime.now(timezone.utc).replace(tzinfo=None)
            invite.accepted_by_id = db_user.id
            log_privacy_event(db, actor_id=db_user.id, actor_role="doctor", resource="organization_invitation",
                              resource_id=invite.id, organization_id=invite.organization_id,
                              action="account_invitation_accepted", commit=False)
        else:
            # 1. Independent Clinic / Hybrid Clinic Creation
            if pt_val in ("Independent Clinic", "Hybrid"):
                clinic_org = Organization(
                    name=clinic_name.strip() if clinic_name else f"{name.strip()}'s Clinic",
                    organization_type="SOLO_CLINIC",
                    official_email=str(email).lower(),
                    official_phone=phone_digits,
                    email=str(email).lower(),
                    phone=phone_digits,
                    address=clinic_address,
                    city=clinic_city,
                    state=clinic_state,
                    pincode=clinic_pin_code,
                    district=clinic_district,
                    verification_status="PENDING_EMAIL_VERIFICATION",
                    status="ACTIVE"
                )
                db.add(clinic_org)
                db.flush()

                clinic_branch = Branch(
                    organization_id=clinic_org.id,
                    name=(clinic_name.strip() if clinic_name else f"{name.strip()}'s Clinic") + " Main Branch",
                    address=clinic_address,
                    email=str(email).lower(),
                    phone=phone_digits,
                    status="ACTIVE",
                    is_active=True,
                    is_default=True
                )
                db.add(clinic_branch)
                db.flush()

                membership = OrganizationMembership(
                    organization_id=clinic_org.id,
                    user_id=db_user.id,
                    role="owner",
                    status="ACTIVE"
                )
                db.add(membership)

                assignment = OrganizationEmployeeAssignment(
                    organization_id=clinic_org.id,
                    branch_id=clinic_branch.id,
                    department_id=None,
                    user_id=db_user.id,
                    role=StaffRole.DOCTOR,
                    designation="Clinic Owner",
                    employment_type=EmploymentType.EMPLOYED,
                    status="ACTIVE"
                )
                db.add(assignment)

        enqueue(db, event="submitted", kind="doctor", target=doctor_obj, user=db_user)
        commit_started = True
        db.commit()
    except Exception:
        db.rollback()
        if not commit_started:
            discard_upload(verification_document_url, "verification_documents")
            if identity_proof_url:
                discard_upload(identity_proof_url, "verification_documents")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration could not be saved"
        )

    # 3. Generate and send verification OTP and admin notification after DB commit
    otp_status = {"email_sent": False, "reason": None}
    try:
        from services.otp_service import generate_verification_otp_with_status, log_security_event
        log_security_event(db, db_user.id, str(email).lower(), "REGISTRATION_STARTED", "SUCCESS", "Doctor registration created, sending OTP")
        otp_status = generate_verification_otp_with_status(db, db_user.id, str(email).lower())

        # Notify administrator
        from services.email_service import send_doctor_verification_request_to_admin
        send_doctor_verification_request_to_admin(
            doctor_name=name.strip(),
            doctor_email=str(email).lower(),
            doctor_phone=phone_digits,
            medical_license_number=medical_license_number.strip(),
            hospital=hospital.strip() if hospital else (clinic_name.strip() if clinic_name else "Independent Practice"),
            specialization=specialization.strip() if specialization else None,
            years_of_experience=years_of_experience,
        )
    except Exception as e:
        local_debug(f"Doctor registration email failed ({type(e).__name__})")

    msg = (
        "Registration successful. Please verify email OTP."
        if otp_status.get("email_sent")
        else "Registration saved, but verification email could not be delivered. Please use Resend OTP after email delivery is available."
    )
    return {
        "message": msg,
        "email": str(email).lower(),
        "vritan_id": vritan_doc_id,
        "status": initial_status,
        "email_sent": bool(otp_status.get("email_sent")),
        "email_status": otp_status.get("email_status"),
        "email_error": otp_status.get("reason"),
        "email_error_code": otp_status.get("email_error_code"),
        "retry_after": otp_status.get("retry_after"),
    }


@router.post("/register-hospital")
async def register_hospital(request: Request, db: Session = Depends(get_db)):
    authorization = request.headers.get("x-account-authorization")
    try:
        if request.headers.get("content-type", "").startswith("multipart/form-data"):
            async with request.form(max_files=5, max_fields=1) as form:
                payload = json.loads(form.get("payload", ""))
                if not isinstance(payload, dict):
                    raise ValueError
                documents = {name: value for name, value in form.items() if isinstance(value, FormUpload)}
                return await run_in_threadpool(_register_hospital, payload, db, documents, authorization)
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError
        return await run_in_threadpool(_register_hospital, payload, db, {}, authorization)
    except ValueError:
        raise HTTPException(status_code=422, detail="A registration payload is required") from None


def _register_hospital(payload: dict, db: Session, documents: dict, authorization=None):
    """Register a new hospital organization and auto-generate verification token."""
    import traceback
    from datetime import datetime, timedelta, timezone
    from models import EmailVerificationToken, User as UserModel
    from org_models import Organization, OrganizationMembership, HospitalDocument
    staged_references = []
    commit_started = False
    from sqlalchemy.exc import SQLAlchemyError, IntegrityError


    identity = enrollment_identity(db, authorization, "hospital_admin")
    try:
        # 1. Validate request payload
        local_debug("[INSTRUMENT] Step 1: Validate request payload - START")
        name = payload.get("name") or payload.get("hospital_name")
        legal_name = payload.get("legal_name")
        org_type = payload.get("organization_type") or payload.get("hospital_type", "HOSPITAL")
        reg_number = payload.get("registration_number")
        gst_number = payload.get("gst_number")
        nabh_status = payload.get("nabh_status")
        nabl_status = payload.get("nabl_status")
        year_established = payload.get("year_established")
        website = payload.get("website")

        country = payload.get("country", "India")
        state = payload.get("state")
        district = payload.get("district")
        city = payload.get("city")
        mandal = payload.get("mandal")
        pincode = payload.get("pincode") or payload.get("pin_code")
        address = payload.get("address")
        latitude = payload.get("latitude")
        longitude = payload.get("longitude")

        admin_name = payload.get("admin_name") or payload.get("representative_name")
        admin_designation = payload.get("admin_designation") or payload.get("representative_designation")
        admin_email = payload.get("admin_email") or payload.get("email") or payload.get("representative_email")
        admin_phone = payload.get("admin_phone") or payload.get("phone") or payload.get("representative_mobile")
        password = payload.get("password")

        if identity:
            admin_name, admin_email, admin_phone = _account_professional_contact(
                db, identity, admin_name, admin_email, admin_phone, expected_role="hospital_admin",
            )
            if not all((legal_name, reg_number, state, district, address, admin_designation,
                        documents.get("reg_cert"), documents.get("hospital_license"))):
                raise HTTPException(422, "Provide hospital registration, location, representative designation and supporting documents")

        if not name or not admin_email or (not identity and not password):
            local_debug(f"[INSTRUMENT] Step 1: Validation failed. name={name}, admin_email={admin_email}")
            raise HTTPException(status_code=400, detail="Missing required hospital or admin fields")
        admin_email_normalized = admin_email.strip().lower()
        local_debug(f"[INSTRUMENT] Step 1: Validate request payload - SUCCESS. name={name}, admin_email={admin_email_normalized}")

        # 2. Normalize phone number
        local_debug("[INSTRUMENT] Step 2: Normalize phone number - START")
        normalized_phone = None
        if admin_phone:
            try:
                normalized_phone = _normalized_patient_phone(admin_phone) if identity else normalize_phone_number(admin_phone)
                local_debug(f"[INSTRUMENT] Step 2: Phone normalized: {admin_phone} -> {normalized_phone}")
            except ValueError as e:
                local_debug(f"[INSTRUMENT] Step 2: Phone normalization failed: {e}")
                raise HTTPException(status_code=400, detail=str(e))
        else:
            local_debug("[INSTRUMENT] Step 2: No phone number provided, skipping normalization")
        local_debug("[INSTRUMENT] Step 2: Normalize phone number - SUCCESS")

        _validate_role_email_ownership(db, identity, admin_email_normalized, "hospital_admin")
        assert_available_google_email(db, admin_email_normalized, identity)

        # 3. Check duplicate organization name
        local_debug("[INSTRUMENT] Step 3: Check duplicate organization name - START")
        existing_org = db.query(Organization).filter(Organization.name == name.strip()).first()
        if existing_org:
            local_debug(f"[INSTRUMENT] Step 3: Duplicate organization name found: {name} (org.id={existing_org.id})")
            raise HTTPException(status_code=400, detail="An organization with this name is already registered")
        local_debug("[INSTRUMENT] Step 3: Check duplicate organization name - SUCCESS (no duplicate)")

        # 4. Check duplicate phone
        local_debug("[INSTRUMENT] Step 4: Check duplicate phone - START")
        if normalized_phone and not identity:
            assert_available_verified_phone(db, normalized_phone)
            phone_variants = [normalized_phone, f"+91{normalized_phone}", f"91{normalized_phone}"]
            existing_phone_user = db.query(UserModel).filter(
                UserModel.phone_number.in_(phone_variants)
            ).first()
            if existing_phone_user:
                phone_membership = db.query(OrganizationMembership).filter(
                    OrganizationMembership.user_id == existing_phone_user.id
                ).first()
                if phone_membership or hosted() or (existing_phone_user.verification_status or "").upper().startswith("PENDING"):
                    local_debug(f"[INSTRUMENT] Step 4: Duplicate phone found for active user "
                          f"id={existing_phone_user.id}")
                    raise HTTPException(status_code=400, detail="Phone number already registered")
                else:
                    local_debug(f"[INSTRUMENT] Step 4: ORPHANED phone-matched user detected "
                          f"(user.id={existing_phone_user.id}). Cleaning up orphan.")
                    db.delete(existing_phone_user)
                    db.flush()
                    local_debug(f"[INSTRUMENT] Step 4: Orphaned phone-matched user id={existing_phone_user.id} deleted.")
        local_debug("[INSTRUMENT] Step 4: Check duplicate phone - SUCCESS")

        # 5. Create User (hospital_admin)
        local_debug("[INSTRUMENT] Step 5: Create User - START")
        hashed = None if identity else hash_password(password)
        user = UserModel(
            role="hospital_admin",
            password=hashed,
            email=admin_email_normalized,
            phone_number=normalized_phone if identity is None else None,
            verification_status="PENDING_EMAIL_VERIFICATION"
        )
        db.add(user)
        db.flush()
        attach_role(db, identity, user)
        local_debug(f"[INSTRUMENT] Step 5: Create User - SUCCESS. user.id={user.id}, email={user.email}")

        # 6. Create Organization
        local_debug("[INSTRUMENT] Step 6: Create Organization - START")
        org = Organization(
            name=name.strip(),
            vritan_id=None,
            registration_number=reg_number,
            gst_number=gst_number,
            nabh_status=nabh_status,
            nabl_status=nabl_status,
            legal_name=legal_name,
            ownership=payload.get("ownership"),
            hospital_level=payload.get("hospital_level"),
            official_email=admin_email_normalized,
            official_phone=admin_phone,
            email=admin_email_normalized,
            phone=admin_phone,
            address=address,
            city=city,
            state=state,
            country=country,
            pincode=pincode,
            district=district,
            website=website,
            latitude=latitude,
            longitude=longitude,
            representative_name=admin_name,
            representative_designation=admin_designation,
            representative_mobile=admin_phone,
            representative_email=admin_email_normalized,
            organization_type=org_type,
            verification_status="PENDING_EMAIL_VERIFICATION",
            status="PENDING_VERIFICATION",
        )
        db.add(org)
        db.flush()
        local_debug(f"[INSTRUMENT] Step 6: Create Organization - SUCCESS. org.id={org.id}, org.name={org.name}")

        # 7. Create OrganizationMembership
        local_debug("[INSTRUMENT] Step 7: Create OrganizationMembership - START")
        membership = OrganizationMembership(
            organization_id=org.id,
            user_id=user.id,
            role="admin",
            status="ACTIVE"
        )
        db.add(membership)
        db.flush()
        local_debug(f"[INSTRUMENT] Step 7: Create OrganizationMembership - SUCCESS. membership.id={membership.id}")

        # 8. Create default Branch
        local_debug("[INSTRUMENT] Step 8: Create default Branch - START")
        from org_models import Branch
        branch = Branch(
            organization_id=org.id,
            name=org.name + " Main Branch",
            address=org.address,
            email=org.official_email,
            phone=org.official_phone,
            status="PENDING_VERIFICATION",
            is_active=False,
            is_default=True
        )
        db.add(branch)
        db.flush()
        local_debug(f"[INSTRUMENT] Step 8: Create default Branch - SUCCESS. branch.id={branch.id}")

        # 9. Create document verification records
        local_debug("[INSTRUMENT] Step 9: Create document verification records - START")
        document_types = {
            "reg_cert": "REGISTRATION_CERTIFICATE", "hospital_license": "GOVT_LICENSE",
            "nabh_cert": "NABH_CERTIFICATE", "gst_doc": "GST_CERTIFICATE", "logo": "LOGO",
        }
        doc_count = 0
        for name, doc_type in document_types.items():
            document = documents.get(name)
            if document:
                extension = _safe_upload_extension(document.filename)
                url = store_upload(document.file, extension, "hospital_documents")
                staged_references.append(url)
            else:
                url = payload.get(name + "_url") if not hosted() else None
            if url:
                setattr(org, name + "_url", url)
                doc_record = HospitalDocument(
                    organization_id=org.id,
                    document_type=doc_type,
                    document_url=url,
                    status="PENDING"
                )
                db.add(doc_record)
                doc_count += 1
                local_debug(f"[INSTRUMENT] Step 9: Added document {doc_type} (url={url})")
        local_debug(f"[INSTRUMENT] Step 9: Create document verification records - SUCCESS. {doc_count} document(s) added.")

        # 10. Pre-commit verification — confirm all entities are pending commit
        local_debug(f"[INSTRUMENT] Step 10: Pre-commit check - org.id={org.id}, org.name={org.name}, "
              f"user.id={user.id}, membership.id={membership.id}, branch.id={branch.id}")

        # 11. Commit entire transaction atomically
        local_debug("[INSTRUMENT] Step 11: Commit transaction - START")
        enqueue(db, event="submitted", kind="hospital", target=org, user=user)
        commit_started = True
        db.commit()
        local_debug(f"[INSTRUMENT] Step 11: Commit transaction - SUCCESS. "
              f"user.id={user.id}, org.id={org.id}, membership.id={membership.id}, branch.id={branch.id}")

        # 12. Send verification OTP after commit (non-critical — failure does NOT roll back registration)
        otp_status = {"email_sent": False, "reason": None}
        try:
            from services.otp_service import generate_verification_otp_with_status, log_security_event
            log_security_event(
                db, user.id, admin_email_normalized,
                "REGISTRATION_STARTED", "SUCCESS",
                f"Hospital registration created for org_id={org.id}, sending OTP"
            )
            otp_status = generate_verification_otp_with_status(db, user.id, admin_email_normalized)
        except Exception as e:
            local_debug(f"Hospital registration email failed ({type(e).__name__})")

        app_id = f"VR-APP-{org.organization_uid.replace('-', '')[:12].upper()}"
        local_debug(f"[INSTRUMENT] Application ID generated: {app_id}")
        msg = (
            "Registration successful. Please verify email OTP."
            if otp_status.get("email_sent")
            else "Registration saved, but verification email could not be delivered. Please use Resend OTP."
        )
        return {
            "message": msg,
            "organization_id": org.id,
            "application_id": app_id,
            "email": admin_email_normalized,
            "status": "PENDING_EMAIL_VERIFICATION",
            "email_sent": bool(otp_status.get("email_sent")),
            "email_status": otp_status.get("email_status"),
            "email_error": otp_status.get("reason"),
            "email_error_code": otp_status.get("email_error_code"),
            "retry_after": otp_status.get("retry_after"),
        }

    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as int_err:
        db.rollback()
        local_debug("[INSTRUMENT] !!! INTEGRITY ERROR — possible duplicate key !!!")
        local_debug(f"IntegrityError: {type(int_err).__name__}")
        if hasattr(int_err, 'orig'):
            local_debug(f"Underlying driver error: {int_err.orig}")
        raise HTTPException(
            status_code=400,
            detail="A record with these details already exists. Please check your email, phone, or hospital name."
        )
    except SQLAlchemyError as sql_err:
        db.rollback()
        local_debug("[INSTRUMENT] !!! DATABASE ERROR CAUGHT !!!")
        local_debug(f"Exception Type: {type(sql_err)}")
        local_debug(f"SQLAlchemy exception info: {type(sql_err).__name__}")
        if hasattr(sql_err, 'orig'):
            local_debug(f"Underlying database driver error: {sql_err.orig}")
        local_debug("Full Python Traceback:")
        raise HTTPException(status_code=500, detail="Database transaction failed during hospital registration")
    except Exception as general_err:
        db.rollback()
        local_debug("[INSTRUMENT] !!! GENERAL EXCEPTION CAUGHT !!!")
        local_debug(f"Exception Type: {type(general_err)}")
        local_debug(f"Error message: {type(general_err).__name__}")
        local_debug("Full Python Traceback:")
        raise HTTPException(status_code=500, detail="Hospital registration could not be completed") from None
    finally:
        if not commit_started:
            for reference in staged_references:
                discard_upload(reference, "hospital_documents")



@router.post("/register-pharmacy")
def register_pharmacy(payload: dict, db: Session = Depends(get_db), x_account_authorization: str | None = Header(None)):
    """Register a new pharmacy organization and generate Pharmacy Vritan ID."""
    name = str(payload.get("pharmacy_name") or payload.get("name") or "").strip()
    license_number = str(payload.get("license_number") or "").strip()
    address = payload.get("address")
    email = str(payload.get("email") or "").strip().lower()
    password = payload.get("password")
    representative = str(payload.get("representative_name") or "").strip()[:100] or None
    phone = str(payload.get("phone") or "").strip()[:32] or None
    identity = enrollment_identity(db, x_account_authorization, "pharmacist")
    if identity:
        representative, email, phone = _account_professional_contact(
            db, identity, representative, email, phone, expected_role="pharmacist",
        )
        _require_application_evidence(db, identity, "pharmacist")
        if not address:
            raise HTTPException(422, "Provide the pharmacy address")

    if not name or not license_number or not email or (not identity and not password):
        raise HTTPException(status_code=400, detail="Missing required pharmacy fields")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(status_code=422, detail="Provide a valid email address")
    if not identity and len(str(password)) < 8:
        raise HTTPException(status_code=422, detail="Password must be at least 8 characters")
    assert_available_google_email(db, email, identity)

    from pharmacy_models import Pharmacy
    _validate_role_email_ownership(db, identity, email, "pharmacist")

    license_clean = license_number.upper()
    if db.query(Pharmacy).filter(Pharmacy.drug_license_number == license_clean).first():
        raise HTTPException(status_code=409, detail="A pharmacy with this drug license number is already registered.")

    vritan_phar_id = f"VR-PHAR-{uuid.uuid4().hex[:6].upper()}"

    try:
        hashed = None if identity else hash_password(password)
        user = UserModel(
            role="pharmacist",
            password=hashed,
            email=email,
            verification_status="PENDING_EMAIL_VERIFICATION"
        )
        db.add(user)
        db.flush()
        attach_role(db, identity, user, applicant=representative)

        pharmacy = Pharmacy(
            user_id=user.id,
            name=name,
            vritan_id=vritan_phar_id,
            drug_license_number=license_clean,
            license_number=license_clean,
            official_email=email,
            phone=phone,
            address=address,
            verification_status="PENDING_EMAIL_VERIFICATION",
            is_active=False
        )
        db.add(pharmacy)
        enqueue(db, event="submitted", kind="pharmacy", target=pharmacy, user=user, applicant_name=representative)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A pharmacy or account with these details already exists.") from None
    except Exception as exc:
        db.rollback()
        local_debug(f"Failed to save pharmacy registration: {type(exc).__name__}")
        raise HTTPException(status_code=500, detail="Registration could not be saved") from None

    otp_status = {"email_sent": False, "reason": None}
    try:
        from services.otp_service import generate_verification_otp_with_status, log_security_event
        log_security_event(db, user.id, email, "REGISTRATION_STARTED", "SUCCESS", "Pharmacy registration created, sending OTP")
        otp_status = generate_verification_otp_with_status(db, user.id, email)
    except Exception as otp_err:
        local_debug(f"Registration email failed ({type(otp_err).__name__})")

    msg = (
        "Registration successful. Please verify email OTP."
        if otp_status.get("email_sent")
        else "Registration saved, but verification email could not be delivered. Please use Resend OTP."
    )
    return {
        "message": msg,
        "vritan_id": vritan_phar_id,
        "pharmacy_id": pharmacy.id,
        "email": email,
        "status": "PENDING_EMAIL_VERIFICATION",
        "email_sent": bool(otp_status.get("email_sent")),
        "email_status": otp_status.get("email_status"),
        "email_error": otp_status.get("reason"),
        "email_error_code": otp_status.get("email_error_code"),
        "retry_after": otp_status.get("retry_after"),
    }


@router.post("/register-gov-authority")
def register_gov_authority(payload: dict, db: Session = Depends(get_db), x_account_authorization: str | None = Header(None)):
    """Register Government Health Authority for anonymized public health analytics."""
    agency_name = str(payload.get("agency_name") or "").strip()
    authority_level = str(payload.get("jurisdiction_level") or "").strip().title()
    if authority_level not in {"National", "State", "District"}:
        raise HTTPException(422, "Select a valid jurisdiction level")
    country = str(payload.get("country") or "India").strip() or "India"
    state = str(payload.get("state") or "").strip() or None
    district = str(payload.get("district") or "").strip() or None
    jurisdiction_region = str(payload.get("jurisdiction_region") or state or "India").strip() or "India"
    if country.casefold() != "india":
        raise HTTPException(422, "An assigned India jurisdiction is required")
    country = "India"
    state = None if authority_level == "National" else state
    district = district if authority_level == "District" else None
    if authority_level == "State" and not state:
        raise HTTPException(status_code=422, detail="State jurisdiction requires selecting or entering the assigned state")
    if authority_level == "District" and (not state or not district):
        raise HTTPException(status_code=422, detail="District health office registration requires both state and district")

    official_email = str(payload.get("official_email") or "").strip().lower()
    official_phone = payload.get("official_phone")
    authorized_officer_name = str(payload.get("authorized_officer_name") or "").strip()
    designation = str(payload.get("designation") or "").strip()
    gov_employee_id = str(payload.get("gov_employee_id") or "").strip() or None
    password = payload.get("password")
    identity = enrollment_identity(db, x_account_authorization, "government_authority")
    if identity:
        authorized_officer_name, official_email, official_phone = _account_professional_contact(
            db, identity, authorized_officer_name, official_email, official_phone, expected_role="government_authority",
        )
        _require_application_evidence(db, identity, "government_authority")
        if not designation or not jurisdiction_region:
            raise HTTPException(422, "Provide the officer designation and jurisdiction")

    if not all((agency_name, official_email, authorized_officer_name, designation, gov_employee_id)) or (not identity and not password):
        raise HTTPException(status_code=422, detail="Provide agency, official contact, officer name, designation and government employee ID")
    if any(len(value) > 255 for value in (agency_name, official_email, authorized_officer_name, designation)) or any(
        len(value or "") > 100 for value in (gov_employee_id, state, district, jurisdiction_region)
    ):
        raise HTTPException(status_code=422, detail="Government registration fields exceed the supported length")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", official_email):
        raise HTTPException(status_code=422, detail="Provide a valid official email address")
    if not identity and len(str(password)) < 8:
        raise HTTPException(status_code=422, detail="Password must be at least 8 characters")
    assert_available_google_email(db, official_email, identity)

    _validate_role_email_ownership(db, identity, official_email, "government_authority")

    vritan_gov_id = f"VR-GOV-{uuid.uuid4().hex[:6].upper()}"

    try:
        hashed = None if identity else hash_password(password)
        user = UserModel(
            role="government_authority",
            password=hashed,
            email=official_email,
            verification_status="PENDING_EMAIL_VERIFICATION"
        )
        db.add(user)
        db.flush()
        attach_role(db, identity, user)

        gov_auth = GovernmentAuthority(
            user_id=user.id,
            vritan_id=vritan_gov_id,
            agency_name=agency_name,
            authority_level=authority_level,
            country=country,
            jurisdiction_level=authority_level,
            jurisdiction_region=jurisdiction_region,
            state=state,
            district=district,
            official_email=official_email,
            official_phone=official_phone,
            authorized_officer_name=authorized_officer_name,
            designation=designation,
            gov_employee_id=gov_employee_id,
            verification_status="PENDING_EMAIL_VERIFICATION",
            is_active=False
        )
        db.add(gov_auth)
        enqueue(db, event="submitted", kind="government", target=gov_auth, user=user)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A government authority or account with this email already exists.") from None
    except Exception as exc:
        db.rollback()
        local_debug(f"Failed to save gov authority registration: {type(exc).__name__}")
        raise HTTPException(status_code=500, detail="Registration could not be saved") from None

    otp_status = {"email_sent": False, "reason": None}
    try:
        from services.otp_service import generate_verification_otp_with_status, log_security_event
        log_security_event(db, user.id, official_email, "REGISTRATION_STARTED", "SUCCESS", "Gov Authority registration created, sending OTP")
        otp_status = generate_verification_otp_with_status(db, user.id, official_email)
    except Exception as otp_err:
        local_debug(f"Registration email failed ({type(otp_err).__name__})")

    msg = (
        "Registration successful. Please verify email OTP."
        if otp_status.get("email_sent")
        else "Registration saved, but verification email could not be delivered. Please use Resend OTP."
    )
    return {
        "message": msg,
        "vritan_id": vritan_gov_id,
        "jurisdiction": f"{authority_level} - {jurisdiction_region}",
        "evidence_upload_token": create_access_token(
            user_id=user.id, role="gov_evidence", email=None, mobile=None, is_verified=False,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=20),
        ),
        "email": official_email,
        "status": "PENDING_EMAIL_VERIFICATION",
        "email_sent": bool(otp_status.get("email_sent")),
        "email_status": otp_status.get("email_status"),
        "email_error": otp_status.get("reason"),
        "email_error_code": otp_status.get("email_error_code"),
        "retry_after": otp_status.get("retry_after"),
    }


@router.post("/register-gov-authority/evidence")
def upload_gov_authority_evidence(
    evidence_upload_token: str = Form(...),
    gov_id_card: UploadFile = File(...),
    authorization_letter: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Attach official government ID card and authorization letter to a pending authority application."""
    try:
        claims = decode_access_token(evidence_upload_token)
        if claims["role"] != "gov_evidence":
            raise ValueError
        user_id = int(claims["sub"])
    except (InvalidTokenError, KeyError, ValueError):
        raise HTTPException(status_code=403, detail="Invalid or expired government evidence submission token") from None
    gov = db.query(GovernmentAuthority).filter_by(user_id=user_id).with_for_update().first()
    if not gov or gov.verification_status not in {"PENDING_EMAIL_VERIFICATION", "PENDING_ADMIN_APPROVAL"}:
        raise HTTPException(status_code=404, detail="Pending government authority application not found")
    if gov.gov_id_card_url and gov.gov_authorization_letter_url:
        return {"message": "Government identification and authorization evidence attached.", "vritan_id": gov.vritan_id}
    references = []
    try:
        for document in (gov_id_card, authorization_letter):
            references.append(store_upload(document.file, _safe_upload_extension(document.filename), "verification_documents"))
        gov.gov_id_card_url, gov.gov_authorization_letter_url = references
        db.commit()
    except Exception:
        db.rollback()
        for reference in references:
            discard_upload(reference, "verification_documents")
        raise
    return {"message": "Government identification and authorization evidence attached.", "vritan_id": gov.vritan_id}


@router.post("/test-email")
def test_email():
    """Test email configuration by sending a test email to admin."""
    _development_only()
    local_debug("TEST EMAIL STARTED")
    
    email_sent = send_doctor_verification_request_to_admin(
        doctor_name="Test Doctor",
        doctor_email="test@example.com",
        doctor_phone="1234567890",
        medical_license_number="TEST12345",
        hospital="Test Hospital",
        specialization="Test Specialization",
        years_of_experience=10,
    )
    
    local_debug(f"TEST EMAIL RESULT - Email sent: {bool(email_sent)}")
    
    return {
        "success": bool(email_sent),
        "message": "Test email sent successfully" if email_sent else "Test email failed - check server logs"
    }


def _stakeholder_status(db: Session, user: UserModel) -> tuple[str, bool]:
    if user.role == "patient":
        return ("APPROVED", bool(user.patient))
    effective_status = user.verification_status
    is_entity_active = False

    if user.role == "doctor" and user.doctor:
        effective_status = user.doctor.verification_status
        is_entity_active = bool(user.doctor.is_verified)
    elif user.role == "hospital_admin":
        from org_models import OrganizationMembership
        memberships = db.query(OrganizationMembership).filter_by(user_id=user.id, role="admin", is_deleted=False)
        mem = next((item for item in memberships if item.organization and item.organization.is_active
                    and item.status == "ACTIVE" and not item.organization.is_deleted), memberships.first())
        if mem and mem.organization:
            effective_status = mem.organization.verification_status
            is_entity_active = mem.organization.is_active
    elif user.role == "branch_admin":
        from org_models import OrganizationMembership, Branch
        from services.identity import eligible_memberships

        is_entity_active = bool(eligible_memberships(db, user))
    elif user.role == "pharmacist":
        from pharmacy_models import Pharmacy
        ph = db.query(Pharmacy).filter(Pharmacy.user_id == user.id).first()
        if ph:
            effective_status = ph.verification_status
            is_entity_active = ph.is_active
    elif user.role == "government_authority":
        from models import GovernmentAuthority
        gov = db.query(GovernmentAuthority).filter(GovernmentAuthority.user_id == user.id).first()
        if gov:
            effective_status = gov.verification_status
            is_entity_active = gov.is_active
    elif user.role == "lab_tech":
        from models import LabTechnician, Laboratory
        tech = db.query(LabTechnician).filter(LabTechnician.user_id == user.id).first()
        if tech:
            lab = db.query(Laboratory).filter(Laboratory.id == tech.laboratory_id).first()
            if lab:
                effective_status = lab.verification_status
                is_entity_active = bool(tech.is_active and lab.is_active)

    status_str = (effective_status or "PENDING_EMAIL_VERIFICATION").upper()
    account_status = (user.verification_status or "").upper()
    if account_status in {"SUSPENDED", "REJECTED", "RESUBMISSION_REQUIRED", "REVOKED"}:
        status_str = account_status
    if status_str == "VERIFIED":
        status_str = "APPROVED"
    return status_str, is_entity_active


def _enforce_stakeholder_account_status(db: Session, user: UserModel, audit_identifier: str, *, audit=True) -> None:
    """Enforce email, professional approval, and entity status for a single workspace."""
    from models import VerificationState
    from services.otp_service import log_security_event

    status_str, is_entity_active = _stakeholder_status(db, user)

    def record(event, detail):
        if audit:
            log_security_event(db, user.id, audit_identifier, event, "FAILED", detail)

    if status_str == VerificationState.PENDING_EMAIL_VERIFICATION.value:
        record("LOGIN_BLOCKED_PENDING_VERIFICATION", "Email not verified")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Complete email verification first.",
        )
    if status_str in {"PENDING_ADMIN_APPROVAL", "PENDING_ADMIN_VERIFICATION", "PENDING_APPROVAL", "UNDER_REVIEW", "PENDING"}:
        record("LOGIN_BLOCKED_PENDING_APPROVAL", "Awaiting admin approval")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your registration has been verified and is awaiting Super Admin approval.",
        )
    if status_str == VerificationState.REJECTED.value:
        record("LOGIN_BLOCKED_REJECTED", "Account rejected")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your application has been rejected. Contact support.",
        )
    if status_str == VerificationState.SUSPENDED.value or not is_entity_active:
        record("LOGIN_BLOCKED_SUSPENDED", "Account suspended or inactive")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your organization account has been suspended by system administration.",
        )
    if status_str != VerificationState.APPROVED.value:
        record("LOGIN_BLOCKED_UNAUTHORIZED", f"Unauthorized status: {status_str}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is not approved.",
        )


def _perform_user_login(credentials: UserLogin, db: Session, *, expected_roles: set[str] | None = None) -> LoginResponse:
    from services.governance import require_enabled_user

    identifier = credentials.identifier
    candidates, vritan_id_scoped = _resolve_password_login_users(db, identifier)

    if not candidates:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/Vritan ID or password",
        )

    # Expand email matches across sibling roles belonging to the same Identity so an approved workspace
    # can still sign in even if another role application under the same email is pending.
    if not vritan_id_scoped:
        seen_ids = {u.id for u in candidates}
        for u in list(candidates):
            role_link = db.get(IdentityRole, u.id)
            if role_link:
                siblings = db.query(UserModel).join(IdentityRole, IdentityRole.user_id == UserModel.id).filter(
                    IdentityRole.identity_id == role_link.identity_id
                ).order_by(UserModel.id).all()
                for sib in siblings:
                    if sib.id not in seen_ids:
                        seen_ids.add(sib.id)
                        candidates.append(sib)

    verified: list[tuple[UserModel, UserModel]] = []
    for candidate in candidates:
        holder = _user_password_holder(db, candidate)
        if holder and holder.password and _password_matches(credentials.password, holder.password):
            verified.append((candidate, holder))

    if not verified:
        local_debug(
            f"[LOGIN_TRACE] FAIL: password mismatch for identifier={identifier}"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/Vritan ID or password",
        )

    if expected_roles is not None:
        role_matched = [(u, h) for u, h in verified if u.role in expected_roles]
        if not role_matched:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No workspace for this portal is registered on your account.",
            )
        verified = role_matched

    def _is_login_eligible(candidate: UserModel) -> bool:
        try:
            require_enabled_user(db, candidate.id)
            _enforce_stakeholder_account_status(db, candidate, candidate.email or identifier, audit=False)
            if candidate.role in {"hospital_admin", "branch_admin"}:
                membership_scope(db, candidate)
            return True
        except HTTPException:
            return False

    chosen, pw_holder = next(((u, h) for u, h in verified if _is_login_eligible(u)), verified[0])
    _enforce_stakeholder_account_status(db, chosen, chosen.email or credentials.identifier)

    if not _is_bcrypt_hash(pw_holder.password):
        pw_holder.password = hash_password(credentials.password)
        db.commit()
        db.refresh(chosen)

    return _login_response_for_user(chosen, db, sign_in_method="conventional")


_STAKEHOLDER_GOOGLE_ROLE_MAP: dict[str, set[str]] = {
    "doctor": {"doctor"},
    "hospital": {"hospital_admin", "branch_admin"},
    "hospital_admin": {"hospital_admin"},
    "branch_admin": {"branch_admin"},
    "branch-admin": {"branch_admin"},
    "pharmacy": {"pharmacist"},
    "pharmacist": {"pharmacist"},
    "lab_tech": {"lab_tech"},
    "lab": {"lab_tech"},
    "government": {"government_authority"},
    "government_authority": {"government_authority"},
}


@router.get("/auth/google/availability")
def stakeholder_google_availability(response: Response):
    """Report whether Firebase Google Sign-In is active for non-patient stakeholders."""
    response.headers["Cache-Control"] = "no-store"
    try:
        mode = patient_auth_mode()
    except RuntimeError:
        mode = "unavailable"
    if mode != "firebase":
        return {"enabled": False, "project_id": None}
    app = initialize_firebase()
    return {"enabled": app is not None, "project_id": app.project_id if app else None}


@router.post("/login/google", response_model=LoginResponse)
def google_stakeholder_login(
    payload: GoogleLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    """Open an existing linked Google account and select an eligible workspace."""
    from routers.account import GoogleEntry, account_google

    response.headers["Cache-Control"] = "no-store"
    result = account_google(GoogleEntry(**payload.model_dump()), db)
    return LoginResponse(**result)


@router.post("/login", response_model=LoginResponse)
def login(credentials: UserLogin, db: Session = Depends(get_db)):
    return _perform_user_login(credentials, db)


@router.post("/login/doctor", response_model=LoginResponse)
def login_doctor(credentials: UserLogin, db: Session = Depends(get_db)):
    return _perform_user_login(credentials, db, expected_roles={"doctor"})


@router.post("/login/hospital", response_model=LoginResponse)
def login_hospital(credentials: UserLogin, db: Session = Depends(get_db)):
    return _perform_user_login(credentials, db, expected_roles={"hospital_admin", "branch_admin"})


@router.post("/login/pharmacy", response_model=LoginResponse)
def login_pharmacy(credentials: UserLogin, db: Session = Depends(get_db)):
    return _perform_user_login(credentials, db, expected_roles={"pharmacist"})


@router.post("/login/government", response_model=LoginResponse)
def login_government(credentials: UserLogin, db: Session = Depends(get_db)):
    return _perform_user_login(credentials, db, expected_roles={"government_authority"})


@router.get("/verify-email")
def verify_email(token: str = Query(...), db: Session = Depends(get_db)):
    """Verify official email ownership using 24h signed token."""
    from models import EmailVerificationToken, Doctor, GovernmentAuthority
    from org_models import Organization
    from pharmacy_models import Pharmacy

    verif_token = db.query(EmailVerificationToken).filter(
        EmailVerificationToken.token == token,
        EmailVerificationToken.token_type == "LINK",
        EmailVerificationToken.is_used == False
    ).first()

    if not verif_token:
        raise HTTPException(status_code=400, detail="Invalid or previously used verification token.")

    if verif_token.expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(status_code=400, detail="Verification link has expired (24-hour limit). Please request a new verification email.")

    verif_token.is_used = True

    user = db.query(UserModel).filter(UserModel.id == verif_token.user_id).first()
    if user:
        if user.role != "patient":
            user.verification_status = "PENDING_ADMIN_APPROVAL"
        if user.role == "doctor" and user.doctor:
            user.doctor.verification_status = "PENDING_ADMIN_VERIFICATION"
        elif user.role == "hospital_admin":
            org = db.query(Organization).filter(Organization.email == verif_token.email).first()
            if org:
                org.verification_status = "PENDING_ADMIN_VERIFICATION"
        elif user.role == "pharmacist":
            pharmacy = db.query(Pharmacy).filter(Pharmacy.official_email == verif_token.email).first()
            if pharmacy:
                pharmacy.verification_status = "PENDING_ADMIN_VERIFICATION"
        elif user.role == "government_authority":
            gov = db.query(GovernmentAuthority).filter(GovernmentAuthority.official_email == verif_token.email).first()
            if gov:
                gov.verification_status = "PENDING_ADMIN_VERIFICATION"
        enqueue_for_user(db, user, "email_verified")

    db.commit()

    return {
        "message": "Official email address verified successfully! Your account is now pending admin verification.",
        "status": "PENDING_ADMIN_VERIFICATION"
    }


@router.post("/verify-email-otp")
def verify_email_otp(
    payload: dict,
    db: Session = Depends(get_db),
    x_account_authorization: str | None = Header(None),
):
    email = str(payload.get("email") or "").strip().lower()
    otp = str(payload.get("otp") or "").strip()
    role = payload.get("role")
    if not email or not otp:
        raise HTTPException(status_code=400, detail="Email and OTP are required")
        
    from services.otp_service import verify_verification_otp
    return verify_verification_otp(db, email, otp, role=role, account_authorization=x_account_authorization)


@router.post("/resend-email-otp")
def resend_email_otp(
    payload: dict,
    db: Session = Depends(get_db),
    x_account_authorization: str | None = Header(None),
):
    email = str(payload.get("email") or "").strip().lower()
    role = payload.get("role")
    if not email:
        raise HTTPException(status_code=400, detail="Email is required")

    from services.otp_service import resend_verification_otp
    return resend_verification_otp(db, email, role=role, account_authorization=x_account_authorization)


class VerificationEmailCorrection(BaseModel):
    email: EmailStr
    new_email: EmailStr
    password: SecretStr | None = None
    role: str | None = None


@router.post("/correct-verification-email")
def correct_email_for_verification(
    payload: VerificationEmailCorrection,
    db: Session = Depends(get_db),
    x_account_authorization: str | None = Header(None),
):
    from services.otp_service import correct_verification_email

    password = payload.password.get_secret_value() if payload.password else None
    return correct_verification_email(
        db, str(payload.email).lower(), str(payload.new_email).lower(), password, x_account_authorization, role=payload.role,
    )


@router.post("/resend-verification-email")
def resend_verification_email(payload: dict, db: Session = Depends(get_db)):
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Verification links are deprecated. Please use the registration wizard OTP workflow."
    )


@router.post("/doctor/send-reset-otp")
def doctor_send_reset_otp(payload: DoctorResetOtpRequest, db: Session = Depends(get_db)):
    return _password_reset(db, payload, doctor_only=True)


@router.post("/doctor/verify-reset-otp")
def doctor_verify_reset_otp(payload: DoctorVerifyResetOtpRequest, db: Session = Depends(get_db)):
    return _password_reset(db, payload, doctor_only=True)


@router.post("/doctor/reset-password")
def doctor_reset_password(payload: DoctorResetPasswordRequest, db: Session = Depends(get_db)):
    return _password_reset(db, payload, doctor_only=True)


class GenericResetOtpRequest(BaseModel):
    email: EmailStr


class GenericVerifyResetOtpRequest(BaseModel):
    email: EmailStr
    otp: str = Field(..., min_length=4, max_length=12)


class GenericResetPasswordRequest(BaseModel):
    email: EmailStr
    otp: str = Field(..., min_length=4, max_length=12)
    new_password: str = Field(..., min_length=8, max_length=128)


class PendingVerificationLookupRequest(BaseModel):
    email: EmailStr
    role: str | None = None


@router.post("/auth/verification-status")
def check_pending_verification_status(
    payload: PendingVerificationLookupRequest,
    db: Session = Depends(get_db),
):
    """Allow an applicant to resume pending email OTP verification without creating duplicates."""
    from services.otp_service import normalize_application_role

    email_clean = str(payload.email).strip().lower()
    role_filter = normalize_application_role(payload.role)
    query = db.query(UserModel).filter(
        func.lower(UserModel.email) == email_clean,
        UserModel.role != "patient",
        UserModel.verification_status == "PENDING_EMAIL_VERIFICATION",
    )
    if role_filter:
        query = query.filter(UserModel.role == role_filter)
    pending_users = query.order_by(UserModel.id.desc()).all()
    if not pending_users:
        return {"pending_email_verification": False, "pending_roles": []}
    return {
        "pending_email_verification": True,
        "role": pending_users[0].role,
        "verification_status": pending_users[0].verification_status,
        "pending_roles": [{"role": u.role, "verification_status": u.verification_status} for u in pending_users],
    }


def _password_reset(db, payload, *, doctor_only=False):
    from services.email_service import send_password_reset_otp_email
    from services.identity import revoke_user_sessions
    from services.otp_service import delivery_error, issue_email_code, lock_user, verify_email_code

    email = str(payload.email).strip().lower()
    candidates, _ = _resolve_password_login_users(db, email, exact_email=True)
    if doctor_only:
        candidates = [u for u in candidates if u.role == "doctor"]
    user = None
    for candidate in candidates:
        holder = _user_password_holder(db, candidate)
        if candidate.role != "patient" and holder and holder.password:
            user = lock_user(db, user_id=holder.id)
            break
    if not user:
        raise HTTPException(404, "No password-based account found for this email.")
    if not hasattr(payload, "otp"):
        delivery = issue_email_code(db, user, email, "PWD_RESET", send_password_reset_otp_email)
        if not delivery:
            raise delivery_error(delivery, "We could not send a reset code. Try again later.")
        return {"message": "Reset code sent.", "email_sent": True}

    new_password = getattr(payload, "new_password", None)
    if new_password is not None and not 8 <= len(new_password) <= 128:
        raise HTTPException(422, "Choose a password between 8 and 128 characters.")
    verify_email_code(db, user, email, "PWD_RESET", payload.otp.strip(), consume=new_password is not None)
    if new_password is None:
        db.commit()
        return {"message": "OTP verified successfully"}

    user.password = hash_password(new_password)
    from models import EmailVerificationToken
    db.query(EmailVerificationToken).filter_by(user_id=user.id, token_type="PASSWORD_SETUP", is_used=False).update(
        {"is_used": True}, synchronize_session=False,
    )
    revoke_user_sessions(db, user.id)
    db.commit()
    return {"message": "Password updated successfully"}


@router.post("/auth/password-reset/send-otp")
def stakeholder_send_reset_otp(payload: GenericResetOtpRequest, db: Session = Depends(get_db)):
    return _password_reset(db, payload)


@router.post("/auth/password-reset/verify-otp")
def stakeholder_verify_reset_otp(payload: GenericVerifyResetOtpRequest, db: Session = Depends(get_db)):
    return _password_reset(db, payload)


@router.post("/auth/password-reset/confirm")
def stakeholder_confirm_reset_password(payload: GenericResetPasswordRequest, db: Session = Depends(get_db)):
    return _password_reset(db, payload)


class PatientPhoneRequest(BaseModel):
    phone: str = Field(max_length=16, pattern=r"^\+[1-9][0-9]{9,14}$")


class OfflinePhoneRequest(PatientPhoneRequest):
    code: SecretStr


def _require_local_offline_request(request: Request):
    try:
        local = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        local = False
    if not local:
        raise HTTPException(status_code=404, detail="Not found")


def _check_staging_phone(phone: str):
    if app_environment() == "staging" and phone not in configured_values("STAGING_TEST_PHONES"):
        raise ValueError("This phone identity is unavailable for staging")


@router.post("/auth/patient/availability")
def patient_phone_availability(payload: PatientPhoneRequest, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        mode = patient_auth_mode()
        _normalized_patient_phone(payload.phone)
        if mode == "offline":
            _require_local_offline_request(request)
            if not re.fullmatch(r"\+120255501[0-9]{2}", payload.phone):
                raise ValueError("Use a fictional phone number for offline testing")
            return {"mode": mode}
        _check_staging_phone(payload.phone)
        app = initialize_firebase()
        if app is None:
            raise RuntimeError
        validate_test_phone(payload.phone, app)
        synthetic_firebase = app_environment() == "test" and os.getenv("VRITAN_FIREBASE_TEST_ONLY") == "1"
        return {"mode": "firebase-test" if synthetic_firebase else mode, "project_id": app.project_id}
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except RuntimeError:
        raise HTTPException(status_code=503, detail="Phone sign-in is unavailable. No code was requested.") from None


@router.post("/auth/patient/offline")
def patient_offline_confirmation(payload: OfflinePhoneRequest, request: Request, response: Response):
    _require_local_offline_request(request)
    try:
        mode = patient_auth_mode()
    except RuntimeError:
        mode = "unavailable"
    if mode != "offline":
        raise HTTPException(status_code=404, detail="Not found")
    response.headers["Cache-Control"] = "no-store"
    try:
        token = issue_offline_phone_token(payload.phone, payload.code.get_secret_value())
    except ValueError as error:
        raise HTTPException(status_code=401, detail=str(error)) from None
    return {"verification_token": token}


def verified_phone_claims(id_token: str | None, supplied_phone: str | None) -> tuple[str, str, str]:
    try:
        decoded = verify_firebase_token(id_token)
        uid, phone = decoded.get("uid"), decoded.get("phone_number")
        if not isinstance(uid, str) or not uid.strip() or not isinstance(phone, str) or not phone.startswith("+"):
            raise ValueError("A verified phone identity is required")
        if hosted() and (decoded.get("firebase") or {}).get("sign_in_provider") != "phone":
            raise ValueError("A verified phone sign-in is required")
        _check_staging_phone(phone)
        normalized = _normalized_patient_phone(phone)
        if _normalized_patient_phone(supplied_phone) != normalized:
            raise ValueError("The verification does not match the requested phone number")
        # Firebase verifies the audience. The local offline flow instead verifies its own issuer.
        project = decoded.get("aud") or decoded.get("iss") or "vritan-test"
        if not isinstance(project, str) or len(project) > 128 or len(uid) > 128:
            raise ValueError("Invalid phone identity claims")
        return uid, normalized, project
    except RuntimeError:
        raise HTTPException(status_code=503, detail="Phone verification is currently unavailable. Please try again.") from None
    except ValueError as error:
        raise HTTPException(status_code=401, detail=str(error)) from None


def _require_unspent_exchange(db: Session, fingerprint: str):
    if db.query(AuditLog.id).filter_by(event_id=fingerprint).first():
        raise HTTPException(status_code=409, detail="This verification was already used. Request a new code.")


def _unspent_phone_exchange(db: Session, token: str) -> str:
    # The verified signing input is stable across equivalent signature encodings.
    signing_input = token.strip().rsplit(".", 1)[0]
    fingerprint = sha256(b"patient-phone-exchange:" + signing_input.encode()).hexdigest()
    _require_unspent_exchange(db, fingerprint)
    return fingerprint


def _commit_phone_exchange(db: Session, user_id: int | None, fingerprint: str):
    # The unique event ID serializes concurrent exchanges across workers.
    db.add(AuditLog(event_id=fingerprint, user_id=user_id, event_type="auth_patient_phone_exchange",
                    entity_type="stakeholder_account", entity_id=str(user_id), action="phone sign-in", status="SUCCESS"))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        _require_unspent_exchange(db, fingerprint)
        raise HTTPException(status_code=409, detail="The verified identity conflicts with an existing account") from None


@router.post("/login/patient-firebase", response_model=LoginResponse)
def patient_firebase_login(payload: PatientFirebaseLoginRequest, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    firebase_uid, normalized_mobile, project = verified_phone_claims(payload.firebase_id_token, payload.mobile)
    exchange_id = _unspent_phone_exchange(db, payload.firebase_id_token)
    linked = find_credential(db, "phone", project, firebase_uid)
    if linked:
        if linked.address != normalized_mobile:
            raise HTTPException(401, "The verified phone no longer matches this account")
        identity = require_identity(db, linked.identity_id)
        role = db.query(IdentityRole).filter_by(identity_id=identity.id, role="patient").one_or_none()
        if role:
            user = db.get(UserModel, role.user_id)
            from services.governance import require_enabled_user

            require_enabled_user(db, user.id)
            _commit_phone_exchange(db, user.id, exchange_id)
            return _login_response_for_user(user, db, identity, sign_in_method="phone")
        from routers.account import account_response

        _commit_phone_exchange(db, None, exchange_id)
        return LoginResponse(**account_response(create_session(db, identity), identity, sign_in_method="phone"))
    if db.query(IdentityCredential).filter_by(address=normalized_mobile).first():
        raise HTTPException(401, "The verified identity does not match this patient account.")
    phone_variants = _patient_phone_variants(normalized_mobile)
    users = db.query(UserModel).filter(
        UserModel.phone_number.in_(phone_variants) | (UserModel.firebase_uid == firebase_uid)
    ).all()

    # Legacy accounts may store the phone only on their primary profile.
    if not users:
        users = db.query(UserModel).join(Patient).filter(
            Patient.is_primary.is_(True),
            Patient.mobile.in_(phone_variants) | (Patient.firebase_uid == firebase_uid)
        ).all()

    if not users:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="NO_ACCOUNT",
        )

    user = users[0]
    primary = user.patient
    def matches_phone(stored):
        try:
            return not stored or _normalized_patient_phone(stored) == normalized_mobile
        except ValueError:
            return False

    if (len(users) != 1 or user.role != "patient" or not primary
            or any(uid and uid != firebase_uid for uid in (user.firebase_uid, primary.firebase_uid))
            or not all(matches_phone(phone) for phone in (user.phone_number, primary.mobile))):
        raise HTTPException(status_code=401, detail="The verified identity does not match this patient account.")

    if not user.firebase_uid:
        user.firebase_uid = firebase_uid
    if not user.phone_number:
        user.phone_number = normalized_mobile
    if not primary.firebase_uid:
        primary.firebase_uid = firebase_uid
    if not primary.mobile:
        primary.mobile = normalized_mobile

    from routers.account import bind_account_phone
    from services.governance import require_enabled_user

    require_enabled_user(db, user.id)
    identity = identity_for_user(db, user)
    bind_account_phone(db, identity, firebase_uid, normalized_mobile, project)
    _commit_phone_exchange(db, user.id, exchange_id)
    return _login_response_for_user(user, db, identity, sign_in_method="phone")


@router.get("/doctor/me", response_model=DoctorProfile)
def doctor_me(current_user: UserModel = Depends(_current_user_from_token)):
    return _require_verified_doctor(current_user)


@router.get("/doctor/dashboard-stats")
def doctor_dashboard_stats(
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    """Get live EHR dashboard statistics for the current doctor."""
    doctor = _require_verified_doctor(current_user)
    
    # Total patients (unique patients)
    total_patients = (
        db.query(AccessRequest.patient_id)
        .filter(AccessRequest.doctor_id == doctor.user_id)
        .distinct()
        .count()
    )
    
    today = _now_utc().date()

    # Today's appointments count from Appointment table
    from appointment_models import Appointment
    today_appointments = (
        db.query(Appointment)
        .filter(
            Appointment.doctor_id == doctor.user_id,
            func.date(Appointment.created_at) == today
        )
        .count()
    )

    # Waiting Queue count
    waiting_queue = (
        db.query(Appointment)
        .filter(
            Appointment.doctor_id == doctor.user_id,
            Appointment.status.in_(["Waiting", "Requested", "Checked-In"])
        )
        .count()
    )

    # Active consultations count
    active_consultations = (
        db.query(Appointment)
        .filter(
            Appointment.doctor_id == doctor.user_id,
            Appointment.status == "Consultation Started"
        )
        .count()
    )

    # Pending access requests
    pending_access_requests = (
        db.query(AccessRequest)
        .filter(
            AccessRequest.doctor_id == doctor.user_id,
            AccessRequest.status == "pending"
        )
        .count()
    )

    # Prescriptions today
    prescriptions_today = (
        db.query(Prescription)
        .filter(
            Prescription.doctor_id == doctor.user_id,
            func.date(Prescription.created_at) == today
        )
        .count()
    )
    
    return {
        "today_appointments": today_appointments,
        "waiting_queue": waiting_queue,
        "pending_access_requests": pending_access_requests,
        "active_consultations": active_consultations,
        "total_patients": total_patients,
        "prescriptions_today": prescriptions_today,
    }
    
    # Active approved patients (with non-expired approved access)
    active_approved_patients = (
        db.query(AccessRequest.patient_id)
        .filter(
            AccessRequest.doctor_id == doctor.user_id,
            AccessRequest.status == "approved",
            AccessRequest.expires_at > _now_utc()
        )
        .distinct()
        .count()
    )
    
    return DoctorDashboardStats(
        total_patients=total_patients,
        prescriptions_today=prescriptions_today,
        pending_access_requests=pending_access_requests,
        active_approved_patients=active_approved_patients,
    )


def _require_admin(current_user: UserModel | Admin) -> Admin:
    if isinstance(current_user, Admin) and current_user.is_active:
        return current_user
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")


@router.get("/admin/doctors", response_model=list[AdminDoctorPublic])
def admin_list_doctors(
    status: str = Query(default="pending"),
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    _require_admin(current_user)
    q = db.query(Doctor)
    
    if status == "pending":
        q = q.filter(Doctor.verification_status.in_(["PENDING_EMAIL_VERIFICATION", "PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"]))
    elif status != "all":
        q = q.filter(Doctor.verification_status == status)
        
    return q.order_by(Doctor.created_at.desc()).all()


# Keep backward-compat alias
@router.get("/admin/doctors/pending", response_model=list[AdminDoctorPublic])
def admin_list_pending_doctors(
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    _require_admin(current_user)
    pending_doctors = (
        db.query(Doctor)
        .filter(Doctor.verification_status.in_(["PENDING_EMAIL_VERIFICATION", "PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"]))
        .order_by(Doctor.created_at.desc())
        .all()
    )
    return pending_doctors


@router.post("/admin/doctors/{doctor_user_id}/approve")
def admin_approve_doctor(
    doctor_user_id: int, payload: dict, current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    from routers.admin import admin_organization_action

    return admin_organization_action("doctor", doctor_user_id, {"action": "APPROVE", "reason": payload.get("reason")}, _require_admin(current_user), db)


@router.post("/admin/doctors/{doctor_user_id}/reject")
def admin_reject_doctor(
    doctor_user_id: int, payload: dict, current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    from routers.admin import admin_organization_action

    return admin_organization_action("doctor", doctor_user_id, {"action": "REJECT", "reason": payload.get("reason")}, _require_admin(current_user), db)


@router.get("/admin/verification-document/{doc_type}/{entity_id}")
def admin_view_verification_document(
    doc_type: str,
    entity_id: int,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    """Serve a verification document securely for admin review."""
    from routers.admin import admin_get_verification_document

    return admin_get_verification_document(doc_type, entity_id, _require_admin(current_user), db)


# ---------------------------------------------------------------------------
# Laboratory Registration
# ---------------------------------------------------------------------------
@router.post("/register-lab")
def register_laboratory(
    lab_name: str = Form(...),
    lab_license_number: str = Form(...),
    lab_address: str = Form(default=""),
    tech_name: str = Form(...),
    tech_employee_id: str = Form(...),
    tech_email: str = Form(...),
    tech_phone: str = Form(default=""),
    password: str | None = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    x_account_authorization: str | None = Header(None),
):
    """Register a new laboratory and its primary technician. Status starts as pending."""
    identity = enrollment_identity(db, x_account_authorization, "lab_tech")
    if not identity and not password:
        raise HTTPException(422, "Enter a password for the new account")
    if identity:
        tech_name, tech_email, tech_phone = _account_professional_contact(
            db, identity, tech_name, tech_email, tech_phone, expected_role="lab_tech",
        )
        if not lab_address.strip() or not tech_employee_id.strip():
            raise HTTPException(422, "Provide the laboratory address and employee ID")
    # Uniqueness checks
    email_lower = tech_email.strip().lower()
    assert_available_google_email(db, email_lower, identity)
    _validate_role_email_ownership(db, identity, email_lower, "lab_tech")

    license_clean = lab_license_number.strip().upper()
    if db.query(Laboratory).filter(Laboratory.license_number == license_clean).first():
        raise HTTPException(status_code=409, detail="Laboratory license number already registered")

    extension = _safe_upload_extension(file.filename)
    verification_document_url = store_upload(file.file, extension, "verification_documents")
    commit_started = False

    # Create laboratory, user, and technician inside a transaction block
    try:
        lab = Laboratory(
            name=lab_name.strip(),
            license_number=license_clean,
            address=lab_address.strip() or None,
            is_active=False,
            verification_status="PENDING_EMAIL_VERIFICATION",
            verification_document_url=verification_document_url,
        )
        db.add(lab)
        db.flush()

        # Create user
        hashed = None if identity else hash_password(password)
        db_user = UserModel(
            role="lab_tech",
            password=hashed,
            email=email_lower,
            verification_status="PENDING_EMAIL_VERIFICATION"
        )
        db.add(db_user)
        db.flush()
        attach_role(db, identity, db_user)

        # Create technician
        employee_id_clean = tech_employee_id.strip() or f"EMP{db_user.id}"
        technician = LabTechnician(
            user_id=db_user.id,
            laboratory_id=lab.id,
            full_name=tech_name.strip(),
            employee_id=employee_id_clean,
            email=email_lower,
            is_active=False,
        )
        db.add(technician)
        enqueue(db, event="submitted", kind="lab", target=lab, user=db_user, applicant_name=technician.full_name)
        commit_started = True
        db.commit()
    except HTTPException:
        db.rollback()
        if not commit_started:
            try:
                discard_upload(verification_document_url, "verification_documents")
            except Exception:
                pass
        raise
    except IntegrityError:
        db.rollback()
        if not commit_started:
            try:
                discard_upload(verification_document_url, "verification_documents")
            except Exception:
                pass
        raise HTTPException(status_code=409, detail="A laboratory or account with these details already exists.") from None
    except Exception as e:
        db.rollback()
        try:
            if not commit_started:
                discard_upload(verification_document_url, "verification_documents")
        except:
            pass
        local_debug(f"Failed to save lab registration: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration could not be saved"
        ) from None

    otp_status = {"email_sent": False, "reason": None}
    try:
        from services.otp_service import generate_verification_otp_with_status, log_security_event
        log_security_event(db, db_user.id, email_lower, "REGISTRATION_STARTED", "SUCCESS", "Laboratory registration created, sending OTP")
        otp_status = generate_verification_otp_with_status(db, db_user.id, email_lower)
    except Exception as otp_err:
        local_debug(f"Registration email failed ({type(otp_err).__name__})")

    msg = (
        "Registration successful. Please verify email OTP."
        if otp_status.get("email_sent")
        else "Registration saved, but verification email could not be delivered. Please use Resend OTP."
    )
    return {
        "message": msg,
        "email": email_lower,
        "status": "PENDING_EMAIL_VERIFICATION",
        "email_sent": bool(otp_status.get("email_sent")),
        "email_status": otp_status.get("email_status"),
        "email_error": otp_status.get("reason"),
        "email_error_code": otp_status.get("email_error_code"),
        "retry_after": otp_status.get("retry_after"),
    }


# ---------------------------------------------------------------------------
# Admin: List / Approve / Reject Laboratories
# ---------------------------------------------------------------------------
@router.get("/admin/laboratories")
def admin_list_laboratories(
    status: str = Query(default="pending"),
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    _require_admin(current_user)
    q = db.query(Laboratory)
    if status == "pending":
        q = q.filter(Laboratory.verification_status.in_(["PENDING_EMAIL_VERIFICATION", "PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending"]))
    elif status != "all":
        q = q.filter(Laboratory.verification_status == status)
    labs = q.order_by(Laboratory.created_at.desc()).all()

    results = []
    for lab in labs:
        # Get primary technician
        tech = db.query(LabTechnician).filter(LabTechnician.laboratory_id == lab.id).first()
        results.append({
            "id": lab.id,
            "name": lab.name,
            "license_number": lab.license_number,
            "address": lab.address,
            "verification_status": lab.verification_status,
            "verification_document_url": lab.verification_document_url,
            "created_at": lab.created_at.isoformat() if lab.created_at else None,
            "technician_name": tech.full_name if tech else None,
            "technician_email": tech.email if tech else None,
            "technician_employee_id": tech.employee_id if tech else None,
        })
    return results


@router.post("/admin/laboratories/{lab_id}/approve")
def admin_approve_laboratory(
    lab_id: int, payload: dict, current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    from routers.admin import admin_organization_action

    return admin_organization_action("lab", lab_id, {"action": "APPROVE", "reason": payload.get("reason")}, _require_admin(current_user), db)


@router.post("/admin/laboratories/{lab_id}/reject")
def admin_reject_laboratory(
    lab_id: int, payload: dict, current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    from routers.admin import admin_organization_action

    return admin_organization_action("lab", lab_id, {"action": "REJECT", "reason": payload.get("reason")}, _require_admin(current_user), db)


@router.post("/doctor/upload-verification-document")
def upload_verification_document(
    file: UploadFile = File(...),
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    doctor = _require_current_doctor(current_user)
    
    extension = _safe_upload_extension(file.filename)
    doctor.verification_document_url = store_upload(file.file, extension, "verification_documents")
    db.commit()
    db.refresh(doctor)
    
    return {"message": "Verification document uploaded successfully", "document_url": doctor.verification_document_url}


@router.get("/doctor/patient/{patient_uid}", response_model=PatientSearchResult)
def doctor_patient_search(
    patient_uid: str,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    _require_verified_doctor(current_user)
    patient = (
        db.query(Patient)
        .filter(Patient.patient_uid == patient_uid.strip())
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No patient found for this Patient ID",
        )
    return patient


@router.get("/doctor/patient-by-id/{patient_id}", response_model=PatientProfile)
def doctor_patient_by_id(
    patient_id: int,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    doctor = _require_verified_doctor(current_user)
    patient = (
        db.query(Patient)
        .filter(Patient.id == patient_id)
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No patient found for this ID",
        )
    consent_id = require_record_consent(db, patient_id=patient.id, doctor_id=doctor.user_id, action="medical_record_read")
    log_privacy_event(db, actor_id=doctor.user_id, actor_role="doctor", resource="patient",
                      resource_id=patient.id, action="medical_record_read", consent_id=consent_id)
    return patient


@router.post(
    "/doctor/request-access/{patient_uid}",
    response_model=DoctorAccessRequestResponse,
)
def doctor_request_access(
    patient_uid: str,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    doctor = _require_verified_doctor(current_user)
    patient = (
        db.query(Patient)
        .filter(Patient.patient_uid == patient_uid.strip())
        .with_for_update()
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No patient found for this Patient ID",
        )

    existing_request = (
        db.query(AccessRequest)
        .filter(
            AccessRequest.patient_id == patient.id,
            AccessRequest.doctor_id == doctor.user_id,
            or_(
                AccessRequest.status == "pending",
                (AccessRequest.status == "approved") & (AccessRequest.expires_at > _now_utc()),
            ),
        )
        .order_by(AccessRequest.status.asc(), AccessRequest.id.desc())
        .with_for_update()
        .first()
    )
    if existing_request and existing_request.status == "approved":
        return DoctorAccessRequestResponse(
            id=existing_request.id,
            status=existing_request.status,
            message="Access already approved. Temporary record access is active.",
            expires_at=existing_request.expires_at,
        )

    if not has_eligible_appointment(db, patient_id=patient.id, doctor_id=doctor.user_id):
        log_privacy_event(db, actor_id=doctor.user_id, actor_role="doctor", resource="patient",
                          resource_id=patient.id, action="consent_requested", outcome="DENIED")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A confirmed upcoming appointment or an active consultation is required to request access.",
        )
    if existing_request:
        return DoctorAccessRequestResponse(
            id=existing_request.id,
            status=existing_request.status,
            message="Waiting for patient approval.",
            expires_at=existing_request.expires_at,
        )

    access_request = AccessRequest(
        patient_id=patient.id,
        doctor_id=doctor.user_id,
        status="pending",
    )
    db.add(access_request)
    db.flush()
    log_privacy_event(db, actor_id=doctor.user_id, actor_role="doctor", resource="consent",
                      resource_id=access_request.id, action="consent_requested", consent_id=access_request.id, commit=False)
    db.commit()
    db.refresh(access_request)

    return DoctorAccessRequestResponse(
        id=access_request.id,
        status=access_request.status,
        message="Waiting for patient approval.",
        expires_at=access_request.expires_at,
    )


@router.get(
    "/doctor/patient/{patient_uid}/access-status",
    response_model=DoctorAccessRequestResponse,
)
def doctor_patient_access_status(
    patient_uid: str,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    doctor = _require_verified_doctor(current_user)
    patient = (
        db.query(Patient)
        .filter(Patient.patient_uid == patient_uid.strip())
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No patient found for this Patient ID",
        )

    access_request = active_consent(db, patient_id=patient.id, doctor_id=doctor.user_id) or (
        db.query(AccessRequest)
        .filter(
            AccessRequest.patient_id == patient.id,
            AccessRequest.doctor_id == doctor.user_id,
        )
        .order_by(AccessRequest.id.desc())
        .first()
    )
    if not access_request:
        return DoctorAccessRequestResponse(
            id=0,
            status="none",
            message="No access request has been sent.",
            expires_at=None,
        )

    effective_status = consent_status(access_request)
    messages = {
        "pending": "Waiting for patient approval.",
        "approved": "Temporary record access is active.",
        "denied": "Patient denied this access request.",
        "expired": "Temporary access has expired.",
        "revoked": "Patient revoked access.",
    }
    return DoctorAccessRequestResponse(
        id=access_request.id,
        status=effective_status,
        message=messages.get(effective_status, "Access status updated."),
        expires_at=access_request.expires_at,
    )


@router.get(
    "/doctor/patient/{patient_uid}/records",
    response_model=list[MedicalRecordPublic],
)
def doctor_patient_records(
    patient_uid: str,
    q: str | None = Query(default=None, max_length=100),
    filter_by: str = Query(default="all", alias="filter"),
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    doctor = _require_verified_doctor(current_user)
    patient = (
        db.query(Patient)
        .filter(Patient.patient_uid == patient_uid.strip())
        .first()
    )
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No patient found for this Patient ID",
        )

    consent_id = require_record_consent(db, patient_id=patient.id, doctor_id=doctor.user_id, action="medical_record_read")

    # 1. Fetch physical medical records
    db_records = (
        db.query(MedicalRecord)
        .filter(MedicalRecord.patient_id == patient.id)
        .filter(MedicalRecord.uploaded_by != doctor.user_id)
        .filter(or_(MedicalRecord.document_type.is_(None), MedicalRecord.document_type != DIAGNOSTIC_REPORT_TYPE))
        .all()
    )
    public_records = [_medical_record_public(r) for r in db_records]

    # 2. Fetch digital prescriptions
    db_prescriptions = (
        db.query(Prescription)
        .filter(Prescription.patient_id == patient.id, Prescription.deleted_at.is_(None))
        .all()
    )
    prescription_records = [_prescription_to_medical_record_public(p, db) for p in db_prescriptions]

    # 3. Merge, filter, and sort
    merged = public_records + prescription_records
    if q and q.strip():
        merged = [r for r in merged if _matches_search(r, q.strip(), filter_by)]

    merged.sort(key=lambda r: r.uploaded_at or datetime.min, reverse=True)
    log_privacy_event(db, actor_id=doctor.user_id, actor_role="doctor", resource="patient",
                      resource_id=patient.id, action="medical_record_read", consent_id=consent_id,
                      commit=not db_prescriptions)
    if db_prescriptions:
        log_privacy_event(db, actor_id=doctor.user_id, actor_role="doctor", resource="patient",
                          resource_id=patient.id, action="prescription_read", consent_id=consent_id)
    return merged


@router.get("/patient/me", response_model=PatientProfile)
def patient_me(current_user: UserModel = Depends(_current_user_from_token)):
    if current_user.role != "patient" or not current_user.patient:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Patient profile is available only for patient accounts",
        )

    return current_user.patient


@router.get("/patient/access-requests", response_model=list[AccessRequestPublic])
def patient_access_requests(
    patient: Patient = Depends(get_active_patient),
    db: Session = Depends(get_db),
):
    requests = db.query(AccessRequest).filter(
        AccessRequest.patient_id == patient.id,
    ).order_by(AccessRequest.id.desc()).all()
    return [_access_request_public(request) for request in requests]


def _lock_patient_consent(db: Session, user: UserModel, request_id: int, action: str) -> AccessRequest:
    if getattr(user, "role", None) != "patient":
        raise HTTPException(status_code=403, detail="Patient access required")
    patient = db.query(Patient.id).join(AccessRequest, AccessRequest.patient_id == Patient.id).filter(
        AccessRequest.id == request_id, Patient.user_id == user.id,
    ).first()
    if not patient:
        log_privacy_event(db, actor_id=user.id, actor_role="patient", resource="consent",
                          resource_id=request_id, action=action, outcome="DENIED")
        raise HTTPException(status_code=404, detail="Access request not found")

    # Serialize consent changes and new requests for the same patient.
    db.query(Patient.id).filter(Patient.id == patient.id).with_for_update().one()
    return db.query(AccessRequest).filter(
        AccessRequest.id == request_id, AccessRequest.patient_id == patient.id,
    ).populate_existing().with_for_update().one()


@router.post("/patient/access-requests/{request_id}/approve", response_model=AccessRequestPublic)
def patient_approve_access_request(
    request_id: int,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    consent = _lock_patient_consent(db, current_user, request_id, "consent_approved")
    if consent.status != "pending":
        raise HTTPException(status_code=400, detail="Only pending access requests can be approved")
    if not has_eligible_appointment(db, patient_id=consent.patient_id, doctor_id=consent.doctor_id):
        raise HTTPException(status_code=409, detail="This request no longer has an eligible appointment.")

    consent.status = "approved"
    consent.expires_at = _now_utc() + timedelta(minutes=ACCESS_DURATION_MINUTES)
    log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="consent",
                      resource_id=consent.id, action="consent_approved", consent_id=consent.id)
    return _access_request_public(consent)


@router.post("/patient/access-requests/{request_id}/deny", response_model=AccessRequestPublic)
def patient_deny_access_request(
    request_id: int,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    consent = _lock_patient_consent(db, current_user, request_id, "consent_denied")
    if consent.status != "pending":
        raise HTTPException(status_code=400, detail="Only pending access requests can be denied")

    consent.status = "denied"
    consent.expires_at = None
    log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="consent",
                      resource_id=consent.id, action="consent_denied", consent_id=consent.id)
    return _access_request_public(consent)


@router.post("/patient/access-requests/{request_id}/revoke", response_model=AccessRequestPublic)
def patient_revoke_access_request(
    request_id: int,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    consent = _lock_patient_consent(db, current_user, request_id, "consent_revoked")
    if consent.status == "revoked":
        return _access_request_public(consent)
    if consent_status(consent) != "approved":
        raise HTTPException(status_code=409, detail="Only active access can be revoked")

    # Invalidate overlapping approvals and older pending requests for this doctor.
    grants = db.query(AccessRequest).filter(
        AccessRequest.patient_id == consent.patient_id,
        AccessRequest.doctor_id == consent.doctor_id,
        or_(
            AccessRequest.status == "pending",
            (AccessRequest.status == "approved") & (AccessRequest.expires_at > _now_utc()),
            AccessRequest.id == consent.id,
        ),
    ).populate_existing().with_for_update().all()
    for grant in grants:
        grant.status = "revoked"
        log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="consent",
                          resource_id=grant.id, action="consent_revoked", consent_id=grant.id, commit=False)
    db.commit()
    return _access_request_public(consent)


def _run_document_extraction_pipeline(
    *,
    source_path: Path,
    normalized_type: str,
    original_filename: str,
    extension: str,
    patient_id: int,
    save_without_extraction: bool = False,
    deidentified_attestation: bool = False,
    actor: str | None = None,
) -> dict[str, Any]:
    """Run OCR + AI structuring + confidence gating on a working/staged file path."""
    import time as _time
    from services.extraction_evidence import build_evidence, clinical_fields
    from services.ocr_service import measure_document_image

    local_debug("[UPLOAD] UPLOAD STARTED")
    extracted_text = ""
    processing_reason = "manual_save" if save_without_extraction else ""
    compressed_path: Path | None = None

    try:
        if not save_without_extraction:
            compressed_path = compress_image(source_path)
            try:
                with allow_staging_document(
                    source_path,
                    attested=deidentified_attestation,
                    actor=actor,
                    label=original_filename,
                ):
                    extracted_text = extract_text_from_file(compressed_path)
            except OCRError as e:
                processing_reason = e.error_type
                local_debug(f"[UPLOAD] OCR FAILED ({e.error_type})")
    finally:
        if compressed_path is not None and compressed_path != source_path:
            compressed_path.unlink(missing_ok=True)

    local_debug(f"[UPLOAD] OCR RESULT RECEIVED (length: {len(extracted_text)})")
    local_debug("[GEMINI] GEMINI STRUCTURING STARTED")

    gemini_result: dict[str, Any] = {
        "cleaned_text": extracted_text,
        "medicines": [],
        "possible_conditions": [],
        "confidence_score": 0,
        "ai_summary": "",
        "doctor_or_hospital": "",
        "document_type": "unknown",
        "classification_confidence": 0,
        "classification_reason": "",
        "ocr_quality_score": 0,
        "processing_time": 0,
        "schema_validation_passed": False,
        "validation_errors": "",
        "rejected": False,
        "rejection_reason": "",
    }

    file_suffix = source_path.suffix.lower()
    is_pdf_with_selectable_text = False
    if extracted_text and file_suffix == ".pdf":
        try:
            from services.ocr_service import extract_native_text_from_pdf
            pdf_t = extract_native_text_from_pdf(source_path)
            if len(pdf_t.strip()) > 30:
                is_pdf_with_selectable_text = True
        except Exception:
            pass

    used_multimodal_fallback = False
    try:
        if extracted_text:
            with allow_staging_document(
                source_path,
                attested=deidentified_attestation,
                actor=actor,
                label=original_filename,
            ):
                gemini_result = structure_medical_text(
                    ocr_text=extracted_text,
                    file_path=source_path,
                    is_digital=is_pdf_with_selectable_text,
                )
        elif not save_without_extraction and processing_reason == "processing_error":
            # OCR ran cleanly on an approved document but returned unreadable/empty ink (e.g. handwriting):
            # fall back to Gemini multimodal vision without fabricating unreadable details.
            used_multimodal_fallback = True
            with allow_staging_document(
                source_path,
                attested=deidentified_attestation,
                actor=actor,
                label=original_filename,
            ):
                gemini_result = structure_medical_text(
                    ocr_text="",
                    file_path=source_path,
                    is_digital=False,
                    allow_multimodal_without_ocr=True,
                )
            if gemini_result.get("rejected", False):
                local_debug("[UPLOAD] DOCUMENT REJECTED")
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=NON_MEDICAL_UPLOAD_MESSAGE,
                )
            vision_text = str(gemini_result.get("cleaned_text") or "").strip()
            vision_meds = gemini_result.get("medicines") or []
            vision_conds = gemini_result.get("possible_conditions") or []
            vision_doc = str(gemini_result.get("doctor_or_hospital") or "").strip()
            vision_conf = gemini_result.get("confidence_score", 0)
            vision_qual = gemini_result.get("ocr_quality_score", 0)
            ai_fail = str(gemini_result.get("ai_failure_reason") or "").strip()
            if ai_fail:
                processing_reason = ai_fail
            elif (
                gemini_result.get("ai_status") == "AI_COMPLETED"
                and isinstance(vision_conf, (int, float))
                and float(vision_conf) >= 45
                and isinstance(vision_qual, (int, float))
                and 35 <= float(vision_qual) <= 100
                and (vision_meds or vision_conds or vision_doc or len(vision_text) > 50)
            ):
                extracted_text = vision_text or vision_doc or "Extracted via multimodal handwriting vision"
                processing_reason = ""
            else:
                processing_reason = "ocr_unreadable"

        if gemini_result.get("rejected", False):
            local_debug("[UPLOAD] DOCUMENT REJECTED")
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=NON_MEDICAL_UPLOAD_MESSAGE,
            )

        evidence = gemini_result.get("extraction_evidence")
        if evidence:
            detected_medicines, final_conditions = clinical_fields(
                evidence,
                reconciled_medicines=gemini_result.get("medicines"),
            )
        else:
            detected_medicines = gemini_result.get("medicines", [])
            final_conditions = gemini_result.get("possible_conditions", [])
        treatment_groups = gemini_result.get("treatment_groups") or []
        prescription_issue_date_str = gemini_result.get("prescription_issue_date")
        prescription_date_raw = gemini_result.get("prescription_date_raw")
        prescription_date_status = gemini_result.get("prescription_date_status") or ("extracted" if prescription_issue_date_str else "missing")
        consultation_date_str = gemini_result.get("consultation_date")
        confidence_score = gemini_result.get("confidence_score", 0)
        ai_summary = "" if evidence else gemini_result.get("ai_summary", "")
        doctor_or_hospital = gemini_result.get("doctor_or_hospital", "")

        document_type = gemini_result.get("document_type", "unknown")
        classification_confidence = gemini_result.get("classification_confidence", 0)
        classification_reason = gemini_result.get("classification_reason", "")
        ocr_quality_score = gemini_result.get("ocr_quality_score", 0)
        processing_time = gemini_result.get("processing_time", 0)
        schema_validation_passed = gemini_result.get("schema_validation_passed", False)
        validation_errors = gemini_result.get("validation_errors", "")

        local_debug(f"[GEMINI] CONFIDENCE SCORE: {confidence_score}")
        local_debug(f"[GEMINI] DOCUMENT TYPE: {document_type}")
        local_debug(f"[GEMINI] CLASSIFICATION CONFIDENCE: {classification_confidence}")
        local_debug(f"[GEMINI] OCR QUALITY: {ocr_quality_score}")
        local_debug(f"[GEMINI] PROCESSING TIME: {processing_time}")
    except HTTPException:
        raise
    except Exception:
        local_debug("[GEMINI] GEMINI STRUCTURING FAILED")
        detected_medicines = []
        final_conditions = []
        treatment_groups = []
        prescription_issue_date_str = None
        prescription_date_raw = None
        prescription_date_status = "missing"
        consultation_date_str = None
        confidence_score = 0
        ai_summary = ""
        doctor_or_hospital = ""
        document_type = "unknown"
        classification_confidence = 0
        classification_reason = ""
        ocr_quality_score = 0
        processing_time = 0
        schema_validation_passed = False
        validation_errors = "classification_unavailable"
        processing_reason = "classification_unavailable"

    evidence = gemini_result.get("extraction_evidence") or build_evidence(
        "", "unknown", image_quality=measure_document_image(source_path) if not save_without_extraction else None,
        provider_status={"text": processing_reason or "unavailable", "gemini": gemini_result.get("ai_failure_reason") or "not_run"},
    )
    if processing_reason:
        evidence["providers"]["text"] = processing_reason
    upload_time = _now_utc()
    smart_filename = _smart_record_filename(
        patient_id=patient_id,
        record_type=normalized_type,
        extension=extension,
        ai_data={
            "possible_conditions": final_conditions,
            "confidence": confidence_score,
            "summary": ai_summary,
        },
        upload_time=upload_time,
    )

    has_medicines = bool(detected_medicines)
    has_conditions = bool(final_conditions)
    has_doctor = bool(doctor_or_hospital.strip())
    has_text = bool(extracted_text and len(extracted_text.strip()) > 50)

    low_quality = "ocr_quality_score" in gemini_result and (
        not isinstance(ocr_quality_score, (int, float)) or not 35 <= ocr_quality_score <= 100
    )
    low_confidence = (
        (not save_without_extraction)
        and ("confidence_score" in gemini_result)
        and (not isinstance(confidence_score, (int, float)) or float(confidence_score) < 45)
    )
    needs_review = bool(
        processing_reason
        or low_quality
        or low_confidence
        or not (has_medicines or has_conditions or has_doctor or has_text)
    )
    if needs_review:
        evidence["review_status"] = "requires_review"
        detected_medicines, final_conditions = [], []
        treatment_groups = []
        prescription_issue_date_str = None
        prescription_date_status = "requires_review" if not save_without_extraction else "missing"
        consultation_date_str = None
        confidence_score = classification_confidence = 0
        ocr_quality_score = 0
        ai_summary = doctor_or_hospital = classification_reason = ""
        document_type = "unknown"
        schema_validation_passed = False
        if processing_reason:
            validation_errors = processing_reason
        elif low_quality or low_confidence:
            validation_errors = "low_extraction_confidence"
        else:
            validation_errors = "insufficient_extraction_confidence"
        extracted_text = ""
        gemini_result = {"ai_status": "MANUAL_REVIEW_REQUIRED"}
        smart_filename = original_filename
    elif used_multimodal_fallback and not processing_time:
        processing_time = max(0.01, _time.time() - upload_time.timestamp()) if hasattr(upload_time, "timestamp") else 0.0

    is_prescription = normalized_type == "prescription" or document_type == "prescription"
    new_doc_title = None
    new_cond = None
    new_cond_status = None

    if is_prescription:
        clean_cond = ""
        if final_conditions and isinstance(final_conditions, list):
            raw_cond = final_conditions[0] if final_conditions else ""
            clean_cond = raw_cond.replace("Possible related condition:", "").replace("Possible condition:", "").strip()

        if clean_cond.startswith(("Diagnosis: ", "Findings: ", "Impression: ")):
            clean_cond = clean_cond.partition(": ")[2]
        if not clean_cond and not gemini_result.get("extraction_evidence"):
            raw_cond = gemini_result.get("diagnosis", "")
            if raw_cond:
                clean_cond = raw_cond.replace("Possible related condition:", "").replace("Possible condition:", "").strip()

        if clean_cond and clean_cond.lower() != "unknown" and clean_cond.lower() != "not detected":
            new_doc_title = f"Prescription — {clean_cond}"
            new_cond = clean_cond
            new_cond_status = "probable"
        else:
            new_doc_title = "Prescription"
    else:
        new_doc_title = smart_filename

    from datetime import date as _dt_date

    def _parse_iso_date(val: str | None):
        if not val:
            return None
        try:
            return _dt_date.fromisoformat(str(val)[:10])
        except ValueError:
            return None

    parsed_issue_date = _parse_iso_date(prescription_issue_date_str)
    parsed_consult_date = _parse_iso_date(consultation_date_str)
    extraction_ts = None if save_without_extraction else _now_utc()

    ai_structured_data = {
        "possible_conditions": final_conditions,
        "confidence": evidence["score"],
        "summary": ai_summary,
        "doctor_or_hospital": doctor_or_hospital,
        "doctor_name": gemini_result.get("doctor_name") or (doctor_or_hospital.split(" - ")[0].strip() if " - " in doctor_or_hospital else doctor_or_hospital),
        "hospital": gemini_result.get("hospital") or (doctor_or_hospital.split(" - ")[1].strip() if " - " in doctor_or_hospital else ""),
        "document_title": new_doc_title,
        "component_confidence": gemini_result.get("component_confidence", {}),
        "extraction_evidence": evidence,
        "treatment_groups": treatment_groups,
        "prescription_issue_date": parsed_issue_date.isoformat() if parsed_issue_date else None,
        "prescription_date_raw": prescription_date_raw,
        "prescription_date_status": prescription_date_status,
        "consultation_date": parsed_consult_date.isoformat() if parsed_consult_date else None,
        "extraction_date": extraction_ts.isoformat() + "Z" if extraction_ts else None,
        "ai_status": gemini_result.get("ai_status", "AI_PROCESSING_PENDING"),
        **({"ai_failure_reason": gemini_result["ai_failure_reason"]} if gemini_result.get("ai_failure_reason") else {}),
    }

    return {
        "smart_filename": smart_filename,
        "extracted_text": extracted_text or None,
        "cleaned_text": gemini_result.get("cleaned_text", extracted_text) or None,
        "detected_medicines": detected_medicines,
        "final_conditions": final_conditions,
        "ai_structured_data": ai_structured_data,
        "confidence_score": evidence["score"],
        "ai_summary": ai_summary,
        "document_type": document_type,
        "classification_confidence": classification_confidence,
        "classification_reason": classification_reason or None,
        "ocr_quality_score": ocr_quality_score,
        "processing_time": processing_time,
        "schema_validation_passed": schema_validation_passed,
        "validation_errors": json.dumps(validation_errors) if validation_errors else None,
        "component_confidence": json.dumps(gemini_result.get("component_confidence", {})) if gemini_result.get("component_confidence") else None,
        "ai_status": gemini_result.get("ai_status", "AI_PROCESSING_PENDING"),
        "document_title": new_doc_title,
        "condition": new_cond,
        "condition_status": new_cond_status,
        "prescription_issue_date": parsed_issue_date,
        "prescription_date_raw": prescription_date_raw,
        "prescription_date_status": prescription_date_status,
        "consultation_date": parsed_consult_date,
        "extraction_date": extraction_ts,
        "last_modified_at": upload_time,
    }


@router.post("/records/upload", response_model=MedicalRecordPublic)
def upload_medical_record(
    record_type: str = Form(...),
    notes: str = Form(default=""),
    save_without_extraction: bool = Form(default=False),
    deidentified_attestation: bool = Form(default=False),
    file: UploadFile = File(...),
    idempotency_key: uuid.UUID | None = Header(default=None),
    current_user: UserModel = Depends(_current_user_from_token),
    patient: Patient = Depends(get_active_patient),
    db: Session = Depends(get_db),
):
    import time
    upload_start_time = time.time()
    
    normalized_type = record_type.strip().lower()
    if normalized_type not in ALLOWED_RECORD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Record type must be prescription, report, scan, or other",
        )

    original_filename = _safe_original_filename(file.filename)
    extension = _safe_upload_extension(original_filename)
    validate_document_signature(file.file, extension, original_filename)
    patient_id = patient.id
    stored_filename = f"{secrets.token_urlsafe(24)}{extension}"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    destination = UPLOAD_DIR / stored_filename

    bytes_written = 0
    fingerprint = sha256(json.dumps([patient_id, str(idempotency_key), normalized_type, notes.strip(),
                                     save_without_extraction, extension]).encode())
    try:
        with destination.open("xb") as buffer:
            while chunk := file.file.read(1024 * 1024):
                bytes_written += len(chunk)
                if bytes_written > MAX_UPLOAD_BYTES:
                    buffer.close()
                    destination.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail="File size exceeded: maximum allowed size is 10 MB.",
                    )
                buffer.write(chunk)
                if idempotency_key:
                    fingerprint.update(chunk)
    except HTTPException:
        raise
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail="Please retry the upload.") from e
    except Exception as e:
        destination.unlink(missing_ok=True)
        local_debug(f"FILE SAVE FAILED: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save uploaded file.",
        ) from e

    commit_started = False
    reference = None
    try:
        validate_medical_upload(destination, file.content_type)
        replay_filename = f"{fingerprint.hexdigest()}{extension}" if idempotency_key else None
        prior_upload = db.query(MedicalRecord).filter_by(patient_id=patient_id, file_url=f"/uploads/{replay_filename}")
        if replay_filename and (existing := prior_upload.first()) is not None:
            return _medical_record_public(existing, include_qr=True)

        extracted = _run_document_extraction_pipeline(
            source_path=destination,
            normalized_type=normalized_type,
            original_filename=original_filename,
            extension=extension,
            patient_id=patient_id,
            save_without_extraction=save_without_extraction,
            deidentified_attestation=deidentified_attestation,
            actor=f"user:{current_user.id}",
        )

        if replay_filename:
            # The per-patient lock serializes an upload retry across worker processes.
            if db.get_bind().dialect.name == "sqlite":
                db.execute(update(Patient).where(Patient.id == patient_id).values(id=Patient.id))
            else:
                db.query(Patient.id).filter(Patient.id == patient_id).with_for_update().one()
            if (existing := prior_upload.with_for_update().first()) is not None:
                return _medical_record_public(existing, include_qr=True)
        reference = persist_processed(destination, filename=replay_filename)
        record = MedicalRecord(
            patient_id=patient_id,
            record_type=normalized_type,
            file_url=reference,
            original_filename=extracted["smart_filename"],
            uploaded_by=current_user.id,
            notes=notes.strip() or None,
            extracted_text=extracted["extracted_text"],
            cleaned_text=extracted["cleaned_text"],
            detected_medicines=_json_dumps(extracted["detected_medicines"]),
            probable_conditions=_json_dumps(extracted["final_conditions"]),
            ai_structured_data=_json_dumps(extracted["ai_structured_data"]),
            confidence_score=extracted["confidence_score"],
            ai_summary=_json_dumps(extracted["ai_summary"]),
            document_type=extracted["document_type"],
            classification_confidence=extracted["classification_confidence"],
            classification_reason=extracted["classification_reason"],
            ocr_quality_score=extracted["ocr_quality_score"],
            processing_time=extracted["processing_time"],
            ai_version="evidence-v1",
            schema_validation_passed=extracted["schema_validation_passed"],
            validation_errors=extracted["validation_errors"],
            component_confidence=extracted["component_confidence"],
            ai_status=extracted["ai_status"],
            document_title=extracted["document_title"],
            condition=extracted["condition"],
            condition_status=extracted["condition_status"],
            prescription_issue_date=extracted["prescription_issue_date"],
            prescription_date_raw=extracted["prescription_date_raw"],
            prescription_date_status=extracted["prescription_date_status"],
            consultation_date=extracted["consultation_date"],
            extraction_date=extracted["extraction_date"],
            last_modified_at=extracted["last_modified_at"],
        )
        local_debug("[DB] Medical record save started")

        try:
            db.add(record)
            db.flush()
            log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="medical_record",
                              resource_id=record.id, action="document_upload", commit=False)
            commit_started = True
            db.commit()
            db.refresh(record)

        except Exception as e:
            local_debug("\n" + "=" * 80)
            local_debug("[DB] DATABASE SAVE FAILED")
            local_debug("=" * 80 + "\n")

            db.rollback()

            raise

        elapsed_time = time.time() - upload_start_time
        local_debug(
            f"[UPLOAD] UPLOAD COMPLETE for record {record.id} "
            f"(took {elapsed_time:.2f}s)"
        )

        return _medical_record_public(record, include_qr=True)

    finally:
        if reference and not commit_started:
            discard_upload(reference)
        if hosted() or not commit_started:
            destination.unlink(missing_ok=True)


@router.get("/records/my-records", response_model=list[MedicalRecordPublic])
def my_medical_records(
    q: str | None = Query(default=None, max_length=100),
    filter_by: str = Query(default="all", alias="filter"),
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    if current_user.role != "patient" or not current_user.patient:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only patient accounts can view their own medical records",
        )

    # 1. Fetch physical medical records
    record_query = db.query(MedicalRecord).filter(MedicalRecord.patient_id == current_user.patient.id)
    if q and q.strip():
        term = f"%{q.strip().lower()}%"
        record_query = record_query.join(Patient, MedicalRecord.patient_id == Patient.id).filter(
            (MedicalRecord.document_title.ilike(term)) |
            (MedicalRecord.probable_conditions.ilike(term)) |
            (MedicalRecord.detected_medicines.ilike(term)) |
            (MedicalRecord.original_filename.ilike(term)) |
            (MedicalRecord.extracted_text.ilike(term)) |
            (MedicalRecord.cleaned_text.ilike(term)) |
            (MedicalRecord.notes.ilike(term)) |
            (MedicalRecord.ai_summary.ilike(term)) |
            (MedicalRecord.ai_structured_data.ilike(term)) |
            (MedicalRecord.record_type.ilike(term)) |
            (MedicalRecord.document_type.ilike(term)) |
            (Patient.full_name.ilike(term))
        )
    db_records = record_query.all()
    public_records = [_medical_record_public(r, include_qr=True) for r in db_records]

    # 2. Fetch digital prescriptions
    prescription_query = db.query(Prescription).filter(
        Prescription.patient_id == current_user.patient.id,
        Prescription.deleted_at.is_(None)
    )
    if q and q.strip():
        term = f"%{q.strip().lower()}%"
        prescription_query = prescription_query.join(Patient, Prescription.patient_id == Patient.id).join(Doctor, Prescription.doctor_id == Doctor.user_id).outerjoin(PrescriptionMedicine, Prescription.id == PrescriptionMedicine.prescription_id).filter(
            (Prescription.diagnosis.ilike(term)) |
            (Prescription.symptoms.ilike(term)) |
            (Prescription.notes.ilike(term)) |
            (Prescription.chief_complaint.ilike(term)) |
            (Prescription.clinical_findings.ilike(term)) |
            (Prescription.doctor_advice.ilike(term)) |
            (Prescription.lifestyle_recommendations.ilike(term)) |
            (Doctor.full_name.ilike(term)) |
            (Doctor.hospital.ilike(term)) |
            (PrescriptionMedicine.medicine_name.ilike(term)) |
            (Patient.full_name.ilike(term))
        )
    db_prescriptions = prescription_query.all()
    prescription_records = [_prescription_to_medical_record_public(p, db, include_qr=True) for p in db_prescriptions]

    # 3. Merge, filter, and sort
    merged = public_records + prescription_records
    merged.sort(key=lambda r: r.uploaded_at or datetime.min, reverse=True)
    log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="patient",
                      resource_id=current_user.patient.id, action="medical_record_read", commit=not db_prescriptions)
    if db_prescriptions:
        log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="patient",
                          resource_id=current_user.patient.id, action="prescription_read")
    return merged


@router.delete("/records/{record_id}")
def delete_medical_record(
    record_id: int,
    current_user: UserModel = Depends(_current_user_from_token),
    patient: Patient = Depends(get_active_patient),
    db: Session = Depends(get_db),
):
    record = (
        db.query(MedicalRecord)
        .filter(
            MedicalRecord.id == record_id,
            MedicalRecord.patient_id == patient.id,
            MedicalRecord.patient.has(user_id=current_user.id),
        )
        .first()
    )
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Medical record not found",
        )

    if record.document_type == DIAGNOSTIC_REPORT_TYPE:
        raise HTTPException(status_code=409, detail="Diagnostic reports belong to their completed order")
    reference = record.file_url
    db.delete(record)
    db.commit()
    discard_upload(reference)
    return {"message": "Medical record deleted successfully"}


@router.get("/records/{record_id}/file")
def view_medical_record_file(
    record_id: int,
    current_user: UserModel = Depends(_current_user_from_token),
    db: Session = Depends(get_db),
):
    record = db.get(MedicalRecord, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Medical record not found")

    consent = None
    role = "admin" if isinstance(current_user, Admin) else current_user.role
    if role == "patient":
        allowed = record.patient.user_id == current_user.id
    elif role == "doctor":
        doctor = _require_verified_doctor(current_user)
        consent = active_consent(db, patient_id=record.patient_id, doctor_id=doctor.user_id)
        allowed = consent is not None and record.document_type != DIAGNOSTIC_REPORT_TYPE
    else:
        allowed = False

    if not allowed:
        log_privacy_event(db, actor_id=current_user.id, actor_role=role, resource="medical_record",
                          resource_id=record_id, action="document_download", outcome="DENIED")
        raise HTTPException(status_code=403, detail="Access to this medical document is not authorized")

    response = private_file(resolve_upload(record.file_url), record.original_filename)
    log_privacy_event(db, actor_id=current_user.id, actor_role=role, resource="medical_record",
                      resource_id=record_id, action="document_download", consent_id=consent.id if consent else None)
    return response


_RETRY_IN_FLIGHT_LOCK = threading.Lock()
_RETRY_IN_FLIGHT: set[int] = set()


class ExtractionReviewField(BaseModel):
    key: str = Field(min_length=1, max_length=160)
    value: str | None = Field(default=None, max_length=500)


class ExtractionReviewMedicine(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    active_ingredient: str | None = Field(default=None, max_length=255)
    strength: str | None = Field(default=None, max_length=120)
    dosage: str | None = Field(default=None, max_length=120)
    route: str | None = Field(default=None, max_length=80)
    frequency: str | None = Field(default=None, max_length=120)
    duration: str | None = Field(default=None, max_length=120)
    dosage_form: str | None = Field(default=None, max_length=80)
    formulation: str | None = Field(default=None, max_length=120)
    instructions: str | None = Field(default=None, max_length=500)
    relationship_type: str = Field(default="required", pattern="^(required|alternative_option|conditional|optional|uncertain)$")
    treatment_group_id: str | None = Field(default=None, max_length=80)


class ExtractionReviewRequest(BaseModel):
    revision: int = Field(ge=0)
    fields: list[ExtractionReviewField] = Field(default_factory=list, max_length=96)
    medicines: list[ExtractionReviewMedicine] | None = Field(default=None, max_length=60)
    prescription_issue_date: str | None = Field(default=None, max_length=32)
    consultation_date: str | None = Field(default=None, max_length=32)
    review_note: str | None = Field(default=None, max_length=500)


@router.put("/records/{record_id}/extraction-review", response_model=MedicalRecordPublic)
def save_extraction_review(
    record_id: int,
    request: ExtractionReviewRequest,
    current_user: UserModel = Depends(_current_user_from_token),
    patient: Patient = Depends(get_active_patient),
    db: Session = Depends(get_db),
):
    from datetime import date as _dt_date
    from services.prescription_reconciler import reconcile_medicines_with_evidence

    record = db.get(MedicalRecord, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Medical record not found")
    if record.patient_id != patient.id or record.patient.user_id != current_user.id:
        log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="medical_record",
                          resource_id=record_id, action="document_extraction_review", outcome="DENIED")
        raise HTTPException(status_code=403, detail="Access to this medical document is not authorized")

    if not request.fields and request.medicines is None and request.prescription_issue_date is None and request.consultation_date is None:
        raise HTTPException(status_code=422, detail="Submit at least one field, medicine, or date review")

    original = record.ai_structured_data
    data = _json_loads(original, {})
    if not isinstance(data, dict):
        data = {}
    evidence = data.get("extraction_evidence")
    if request.fields and (not isinstance(evidence, dict) or not evidence.get("fields")):
        raise HTTPException(status_code=409, detail="Retry extraction to generate fields for review")
    if not isinstance(evidence, dict):
        evidence = {"version": "evidence-v1", "fields": [], "revision": 0, "review_status": "requires_review"}
        data["extraction_evidence"] = evidence

    with _RETRY_IN_FLIGHT_LOCK:
        if record_id in _RETRY_IN_FLIGHT:
            raise HTTPException(status_code=409, detail="Extraction is running. Wait before confirming fields.")

    revision = evidence.get("revision", 0)
    if revision != request.revision:
        raise HTTPException(status_code=409, detail="The extraction changed. Reload the document and try again.")
    history = data.setdefault("extraction_review_history", [])
    if len(history) >= 100:
        raise HTTPException(status_code=409, detail="This document has reached its review revision limit")

    changes = []
    if request.fields:
        fields = {field["key"]: field for field in evidence.get("fields", [])}
        submitted = {item.key: item.value.strip() or None if item.value else None for item in request.fields}
        if len(submitted) != len(request.fields) or not submitted.keys() <= fields.keys():
            raise HTTPException(status_code=422, detail="Each reviewed field must belong to this extraction and appear once")
        for key, value in submitted.items():
            field = fields[key]
            changes.append({"key": key, "extracted_value": field["value"], "prior_review": field.get("reviewed_value"),
                            "reviewed_value": value})
            field.update(reviewed_value=value, reviewed=True)
        evidence["review_status"] = "patient_confirmed" if all(
            field.get("reviewed") or not field.get("requires_review") for field in fields.values()
        ) else "partial_review"

    now_ts = _now_utc()
    new_detected_meds_json = record.detected_medicines
    new_issue_date = record.prescription_issue_date
    new_date_status = record.prescription_date_status
    new_consult_date = record.consultation_date

    # Preserve original extraction snapshots before patient edits
    if "original_detected_medicines" not in data:
        data["original_detected_medicines"] = _json_loads(record.detected_medicines, [])
    if "original_prescription_date" not in data:
        data["original_prescription_date"] = {
            "prescription_issue_date": record.prescription_issue_date.isoformat() if record.prescription_issue_date else None,
            "prescription_date_raw": record.prescription_date_raw,
            "prescription_date_status": record.prescription_date_status,
            "consultation_date": record.consultation_date.isoformat() if record.consultation_date else None,
        }

    if request.medicines is not None:
        raw_med_dicts = [m.model_dump() for m in request.medicines]
        reconciled_meds, groups = reconcile_medicines_with_evidence(
            gemini_medicines=raw_med_dicts,
            ocr_medicines=[],
        )
        for m in reconciled_meds:
            m["requires_manual_review"] = False
            m["unverified"] = False
            m["verification_status"] = "patient_confirmed"
            m["patient_confirmed"] = True
            m["doctor_approved"] = False
        changes.append({
            "key": "medicines",
            "prior_value": _json_loads(record.detected_medicines, []),
            "reviewed_value": reconciled_meds,
        })
        new_detected_meds_json = _json_dumps(reconciled_meds)
        data["treatment_groups"] = groups
        evidence["review_status"] = "patient_confirmed"

    if request.prescription_issue_date is not None:
        raw_d = request.prescription_issue_date.strip()
        if raw_d:
            try:
                parsed_d = _dt_date.fromisoformat(raw_d[:10])
            except ValueError:
                raise HTTPException(status_code=422, detail="Enter prescription_issue_date in YYYY-MM-DD format") from None
            changes.append({
                "key": "prescription_issue_date",
                "prior_value": new_issue_date.isoformat() if new_issue_date else None,
                "reviewed_value": parsed_d.isoformat(),
            })
            new_issue_date = parsed_d
            new_date_status = "patient_confirmed"
            data["prescription_issue_date"] = parsed_d.isoformat()
            data["prescription_date_status"] = "patient_confirmed"
            evidence["review_status"] = "patient_confirmed"
        else:
            new_issue_date = None
            new_date_status = "requires_review"

    if request.consultation_date is not None:
        raw_cd = request.consultation_date.strip()
        if raw_cd:
            try:
                parsed_cd = _dt_date.fromisoformat(raw_cd[:10])
            except ValueError:
                raise HTTPException(status_code=422, detail="Enter consultation_date in YYYY-MM-DD format") from None
            changes.append({
                "key": "consultation_date",
                "prior_value": new_consult_date.isoformat() if new_consult_date else None,
                "reviewed_value": parsed_cd.isoformat(),
            })
            new_consult_date = parsed_cd
            data["consultation_date"] = parsed_cd.isoformat()
        else:
            new_consult_date = None

    # Patient confirmation NEVER marks a record as doctor-approved!
    data["clinical_verification_status"] = (
        "patient_confirmed_not_doctor_approved"
        if evidence.get("review_status") == "patient_confirmed"
        else "unverified"
    )
    evidence["revision"] = revision + 1
    history.append({
        "at": now_ts.isoformat() + "Z",
        "revision": revision + 1,
        "actor_user_id": current_user.id,
        "actor_role": "patient",
        "note": (request.review_note or "").strip() or None,
        "changes": changes,
    })

    new_ai_status = (
        "AI_COMPLETED"
        if (record.ai_status == "MANUAL_REVIEW_REQUIRED" and evidence.get("review_status") == "patient_confirmed")
        else record.ai_status
    )
    changed = db.execute(update(MedicalRecord).where(
        MedicalRecord.id == record_id, MedicalRecord.ai_structured_data == original,
    ).values(
        ai_structured_data=_json_dumps(data),
        detected_medicines=new_detected_meds_json,
        prescription_issue_date=new_issue_date,
        prescription_date_status=new_date_status,
        consultation_date=new_consult_date,
        ai_status=new_ai_status,
        last_modified_at=now_ts,
    )).rowcount
    if changed != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="The extraction changed. Reload the document and try again.")
    log_privacy_event(db, actor_id=current_user.id, actor_role="patient", resource="medical_record",
                      resource_id=record_id, action="document_extraction_review", commit=False)
    db.commit()
    db.refresh(record)
    return _medical_record_public(record, include_qr=True)


@router.post("/records/{record_id}/retry-extraction", response_model=MedicalRecordPublic)
def retry_medical_record_extraction(
    record_id: int,
    deidentified_attestation: bool = Query(default=False),
    current_user: UserModel = Depends(_current_user_from_token),
    patient: Patient = Depends(get_active_patient),
    db: Session = Depends(get_db),
):
    import shutil
    from tempfile import TemporaryDirectory

    record = db.get(MedicalRecord, record_id)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Medical record not found",
        )
    if record.patient_id != patient.id or not record.patient or record.patient.user_id != current_user.id:
        log_privacy_event(
            db,
            actor_id=current_user.id,
            actor_role="patient",
            resource="medical_record",
            resource_id=record_id,
            action="document_retry_extraction",
            outcome="DENIED",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access to this medical document is not authorized",
        )
    if record.document_type == DIAGNOSTIC_REPORT_TYPE or not (record.file_url or "").startswith("/uploads/"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only uploaded patient documents support extraction retry",
        )

    stored_path = resolve_upload(record.file_url)
    if isinstance(stored_path, Path) and not stored_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Original uploaded document file could not be located",
        )

    with _RETRY_IN_FLIGHT_LOCK:
        if record_id in _RETRY_IN_FLIGHT:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Extraction retry is already in progress for this record.",
            )
        _RETRY_IN_FLIGHT.add(record_id)

    try:
        extension = _safe_upload_extension(stored_path.name or record.original_filename or "record.jpg")
        with TemporaryDirectory(prefix="vritan-retry-") as scratch_dir:
            working_copy = Path(scratch_dir) / f"original{extension}"
            if isinstance(stored_path, Path):
                shutil.copyfile(stored_path, working_copy)
            else:
                with working_copy.open("xb") as output:
                    for chunk in stored_path.chunks():
                        output.write(chunk)
            extracted = _run_document_extraction_pipeline(
                source_path=working_copy,
                normalized_type=(record.record_type or "other").strip().lower(),
                original_filename=record.original_filename,
                extension=extension,
                patient_id=record.patient_id,
                save_without_extraction=False,
                deidentified_attestation=deidentified_attestation,
                actor=f"user:{current_user.id}",
            )

        if db.get_bind().dialect.name != "sqlite":
            record = db.query(MedicalRecord).filter(MedicalRecord.id == record_id).with_for_update().one()

        db.refresh(record)
        previous = _json_loads(record.ai_structured_data, {})
        next_data = extracted["ai_structured_data"]
        if isinstance(previous, dict) and isinstance(previous.get("extraction_evidence"), dict):
            before = previous["extraction_evidence"]
            next_data["extraction_evidence"]["revision"] = before.get("revision", 0) + 1
            next_data["original_extraction_evidence"] = previous.get("original_extraction_evidence", before)
            if previous.get("extraction_review_history"):
                next_data["extraction_review_history"] = previous["extraction_review_history"]

        record.extracted_text = extracted["extracted_text"]
        record.cleaned_text = extracted["cleaned_text"]
        record.detected_medicines = _json_dumps(extracted["detected_medicines"])
        record.probable_conditions = _json_dumps(extracted["final_conditions"])
        record.ai_structured_data = _json_dumps(extracted["ai_structured_data"])
        record.confidence_score = extracted["confidence_score"]
        record.ai_summary = _json_dumps(extracted["ai_summary"])
        record.document_type = extracted["document_type"]
        record.classification_confidence = extracted["classification_confidence"]
        record.classification_reason = extracted["classification_reason"]
        record.ocr_quality_score = extracted["ocr_quality_score"]
        record.processing_time = extracted["processing_time"]
        record.ai_version = "evidence-v1"
        record.schema_validation_passed = extracted["schema_validation_passed"]
        record.validation_errors = extracted["validation_errors"]
        record.component_confidence = extracted["component_confidence"]
        record.ai_status = extracted["ai_status"]
        record.document_title = extracted["document_title"]
        record.condition = extracted["condition"]
        record.condition_status = extracted["condition_status"]
        record.prescription_issue_date = extracted["prescription_issue_date"]
        record.prescription_date_raw = extracted["prescription_date_raw"]
        record.prescription_date_status = extracted["prescription_date_status"]
        record.consultation_date = extracted["consultation_date"]
        record.extraction_date = extracted["extraction_date"]
        record.last_modified_at = _now_utc()

        log_privacy_event(
            db,
            actor_id=current_user.id,
            actor_role="patient",
            resource="medical_record",
            resource_id=record.id,
            action="document_retry_extraction",
            commit=False,
        )
        db.commit()
        db.refresh(record)
        return _medical_record_public(record, include_qr=True)
    finally:
        with _RETRY_IN_FLIGHT_LOCK:
            _RETRY_IN_FLIGHT.discard(record_id)


@router.get("/validate/email")
def validate_email_availability(
    email: str = Query(...),
    db: Session = Depends(get_db)
):
    """
    Check if an email is available for hospital/stakeholder registration.
    Orphan-aware: only blocks if the email is linked to a live organization.
    """
    email_norm = str(email or "").strip().lower()
    if not email_norm or "@" not in email_norm:
        return {"available": False, "message": "Invalid email address"}

    from org_models import OrganizationMembership
    existing_user = db.query(UserModel).filter(UserModel.email == email_norm).first()
    if not existing_user:
        return {"available": True, "message": "Email is available"}

    # Check for live organization membership
    membership = db.query(OrganizationMembership).filter(
        OrganizationMembership.user_id == existing_user.id
    ).first()
    if not membership:
        return {"available": True, "message": "Email is available (prior incomplete registration will be cleaned up)"}

    return {
        "available": False,
        "message": "This email is already registered with an existing organization. Please use a different email address or sign in.",
    }


@router.get("/validate/phone")
def validate_phone_availability(
    phone: str = Query(...),
    db: Session = Depends(get_db)
):
    """
    Check if a phone number is available for hospital/stakeholder registration.
    Orphan-aware: only blocks if the phone is linked to a live organization.
    """
    try:
        normalized = normalize_phone_number(phone)
    except ValueError as e:
        return {"available": False, "message": str(e)}

    from org_models import OrganizationMembership
    phone_variants = [normalized, f"+91{normalized}", f"91{normalized}"]
    existing_user = db.query(UserModel).filter(
        UserModel.phone_number.in_(phone_variants)
    ).first()
    if not existing_user:
        return {"available": True, "message": "Phone number is available"}

    membership = db.query(OrganizationMembership).filter(
        OrganizationMembership.user_id == existing_user.id
    ).first()
    if not membership:
        return {"available": True, "message": "Phone number is available (prior incomplete registration will be cleaned up)"}

    return {"available": False, "message": "This phone number is already registered with an organization."}


@router.get("/validate/org-name")
def validate_org_name_availability(
    name: str = Query(...),
    db: Session = Depends(get_db)
):
    """Check if an organization name is available."""
    name_stripped = str(name or "").strip()
    if not name_stripped:
        return {"available": False, "message": "Organization name is required"}

    from org_models import Organization
    existing = db.query(Organization).filter(Organization.name == name_stripped).first()
    if existing:
        return {"available": False, "message": f'An organization named "{name_stripped}" is already registered.'}
    return {"available": True, "message": "Organization name is available"}


@router.get("/validate/reg-number")
def validate_reg_number_availability(
    reg_number: str = Query(...),
    db: Session = Depends(get_db)
):
    """Check if a registration number is already in use."""
    reg = str(reg_number or "").strip()
    if not reg:
        return {"available": False, "message": "Registration number is required"}

    from org_models import Organization
    existing = db.query(Organization).filter(Organization.registration_number == reg).first()
    if existing:
        return {"available": False, "message": f'Registration number "{reg}" is already associated with an existing organization.'}
    return {"available": True, "message": "Registration number is available"}


# ─────────────────────────────────────────────────────────────
# APPLICATION STATUS (public, non-enumerable with ownership proof)
# ─────────────────────────────────────────────────────────────

class ApplicationStatusLookup(BaseModel):
    app_id: str = Field(min_length=6, max_length=64)
    email: str | None = Field(default=None, max_length=255)
    otp: str | None = Field(default=None, max_length=12)


class ApplicationStatusOtpRequest(BaseModel):
    app_id: str = Field(min_length=6, max_length=64)
    email: str = Field(min_length=3, max_length=255)


_APP_STATUS_LIMIT_LOCK = threading.Lock()
_APP_STATUS_OTP_REQUESTS: dict[str, list[float]] = {}
_APP_STATUS_IP_REQUESTS: dict[str, list[float]] = {}
_APP_STATUS_VERIFY_FAILURES: dict[str, list[float]] = {}


def clear_application_status_rate_limits() -> None:
    """Clear in-memory application-status throttling state (used by tests)."""
    with _APP_STATUS_LIMIT_LOCK:
        _APP_STATUS_OTP_REQUESTS.clear()
        _APP_STATUS_IP_REQUESTS.clear()
        _APP_STATUS_VERIFY_FAILURES.clear()


def _client_ip_key(request: Request | None) -> str:
    if request and request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def _enforce_app_status_request_rate_limit(client_ip: str, app_id: str) -> None:
    import math
    now = time.monotonic()
    hour_ago = now - 3600.0
    fifteen_min_ago = now - 900.0
    key = f"{client_ip}|{app_id}"
    with _APP_STATUS_LIMIT_LOCK:
        ip_hist = [ts for ts in _APP_STATUS_IP_REQUESTS.get(client_ip, []) if ts >= fifteen_min_ago]
        if len(ip_hist) >= 20:
            delay = max(1, math.ceil(ip_hist[0] + 900.0 - now))
            _APP_STATUS_IP_REQUESTS[client_ip] = ip_hist
            raise HTTPException(
                status_code=429,
                detail="Too many verification code requests from this network. Try again later.",
                headers={"Retry-After": str(delay)},
            )
        hist = [ts for ts in _APP_STATUS_OTP_REQUESTS.get(key, []) if ts >= hour_ago]
        if hist:
            wait_seconds = 60.0 - (now - hist[-1])
            if wait_seconds > 0:
                delay = math.ceil(wait_seconds)
                _APP_STATUS_OTP_REQUESTS[key] = hist
                raise HTTPException(
                    status_code=429,
                    detail=f"Wait {delay} seconds before requesting another code.",
                    headers={"Retry-After": str(delay)},
                )
            if len(hist) >= 4:
                delay = max(1, math.ceil(hist[0] + 3600.0 - now))
                _APP_STATUS_OTP_REQUESTS[key] = hist
                raise HTTPException(
                    status_code=429,
                    detail="Code request limit reached. Try again later.",
                    headers={"Retry-After": str(delay)},
                )
        hist.append(now)
        ip_hist.append(now)
        _APP_STATUS_OTP_REQUESTS[key] = hist
        _APP_STATUS_IP_REQUESTS[client_ip] = ip_hist


def _enforce_app_status_verify_rate_limit(client_ip: str, app_id: str) -> None:
    import math
    now = time.monotonic()
    window_start = now - 900.0
    key = f"{client_ip}|{app_id}"
    with _APP_STATUS_LIMIT_LOCK:
        hist = [ts for ts in _APP_STATUS_VERIFY_FAILURES.get(key, []) if ts >= window_start]
        _APP_STATUS_VERIFY_FAILURES[key] = hist
        if len(hist) >= 10:
            delay = max(1, math.ceil(hist[0] + 900.0 - now))
            raise HTTPException(
                status_code=429,
                detail=f"Too many failed verification attempts. Try again in {delay} seconds.",
                headers={"Retry-After": str(delay)},
            )


def _record_app_status_verify_failure(client_ip: str, app_id: str) -> None:
    now = time.monotonic()
    window_start = now - 900.0
    key = f"{client_ip}|{app_id}"
    with _APP_STATUS_LIMIT_LOCK:
        hist = [ts for ts in _APP_STATUS_VERIFY_FAILURES.get(key, []) if ts >= window_start]
        hist.append(now)
        _APP_STATUS_VERIFY_FAILURES[key] = hist


def _clear_app_status_verify_failures(client_ip: str, app_id: str) -> None:
    key = f"{client_ip}|{app_id}"
    with _APP_STATUS_LIMIT_LOCK:
        _APP_STATUS_VERIFY_FAILURES.pop(key, None)


def _find_organization_for_status(app_id: str, db: Session):
    from org_models import Organization

    opaque_match = re.fullmatch(r"VR-APP-([A-F0-9]{12,32})", app_id)
    legacy_match = re.fullmatch(r"VR-APP-\d{4}-(\d{1,9})", app_id)
    if not opaque_match and not legacy_match:
        raise HTTPException(
            status_code=400,
            detail="Invalid Application ID format. Expected: VR-APP-XXXXXXXXXXXX",
        )

    org = None
    if opaque_match:
        hex_prefix = opaque_match.group(1)
        normalized_uid = func.upper(func.replace(Organization.organization_uid, "-", ""))
        matches = db.query(Organization).filter(
            normalized_uid.like(f"{hex_prefix}%"),
            Organization.is_deleted.is_(False),
        ).limit(2).all()
        if len(matches) == 1:
            org = matches[0]
    elif legacy_match:
        org_id = int(legacy_match.group(1))
        org = db.query(Organization).filter(
            Organization.id == org_id,
            Organization.is_deleted.is_(False),
        ).first()
    return org, opaque_match, legacy_match


def _resolve_org_otp_owner(org, matched_email: str, db: Session):
    from org_models import OrganizationMembership

    memberships = db.query(OrganizationMembership).filter(
        OrganizationMembership.organization_id == org.id,
        OrganizationMembership.is_deleted.is_(False),
    ).order_by(OrganizationMembership.id.asc()).all()
    admin_first = sorted(memberships, key=lambda m: 0 if (m.role or "").lower() == "admin" else 1)
    candidates = [db.get(UserModel, m.user_id) for m in admin_first]
    candidates = [u for u in candidates if u is not None]
    for candidate in candidates:
        if candidate.email and secrets.compare_digest(candidate.email.strip().lower(), matched_email):
            return candidate
    if candidates:
        return candidates[0]
    return db.query(UserModel).filter(func.lower(UserModel.email) == matched_email).order_by(UserModel.id.desc()).first()


def _session_owns_org(
    authorization: str | None,
    x_account_authorization: str | None,
    org,
    db: Session,
) -> bool:
    from org_models import OrganizationMembership
    from services.governance import require_current_admin, require_enabled_user
    from services.identity import require_session

    def current_owners():
        return db.query(OrganizationMembership.user_id).join(UserModel, UserModel.id == OrganizationMembership.user_id).filter(
            OrganizationMembership.organization_id == org.id,
            OrganizationMembership.role == "admin",
            OrganizationMembership.status == "ACTIVE",
            OrganizationMembership.is_deleted.is_(False),
            UserModel.role == "hospital_admin",
            ~func.coalesce(func.upper(UserModel.verification_status), "").in_(
                ("SUSPENDED", "REVOKED", "REJECTED")
            ),
        )

    for raw_header in (authorization, x_account_authorization):
        if not raw_header or not raw_header.lower().startswith("bearer "):
            continue
        token = raw_header.split(" ", 1)[1].strip()
        if not token:
            continue
        try:
            claims = decode_access_token(token)
            role = claims.get("role")
            sub_id = int(claims.get("sub", ""))
            if role == "admin":
                require_current_admin(raw_header, db)
                return True
            elif org and role == "hospital_admin":
                if current_owners().filter(OrganizationMembership.user_id == sub_id).first() is not None:
                    require_enabled_user(db, sub_id, claims)
                    return True
            elif org and role == "account" and claims.get("sid"):
                sess = require_session(db, claims)
                member = current_owners().join(
                    IdentityRole, IdentityRole.user_id == OrganizationMembership.user_id,
                ).filter(IdentityRole.identity_id == sess.identity_id).first()
                if member is not None:
                    require_enabled_user(db, member.user_id)
                    return True
        except (InvalidTokenError, HTTPException, TypeError, ValueError):
            continue
    return False


def _application_status_lookup(
    app_id_raw: str,
    email_raw: str | None,
    otp_raw: str | None,
    authorization: str | None,
    x_account_authorization: str | None,
    request: Request | None,
    db: Session,
) -> dict:
    from org_models import HospitalVerificationHistory

    app_id = str(app_id_raw or "").strip().upper()
    org, _, legacy_match = _find_organization_for_status(app_id, db)

    supplied_email = str(email_raw or "").strip().lower()
    supplied_otp = str(otp_raw or "").strip()
    client_ip = _client_ip_key(request)

    has_session_proof = _session_owns_org(authorization, x_account_authorization, org, db)
    has_proof = has_session_proof
    proof_method = "session" if has_session_proof else None

    # Matching an email address alone must never unlock applicant details.
    if not has_proof and ((supplied_email and not supplied_otp) or (supplied_otp and not supplied_email)):
        raise HTTPException(
            status_code=403,
            detail="Verify ownership with your registered official email and 6-digit verification code, or sign in with your applicant account.",
        )

    if not has_proof and supplied_email and supplied_otp:
        if not re.fullmatch(r"[0-9]{6}", supplied_otp):
            raise HTTPException(status_code=400, detail="Enter a 6-digit verification code.")
        _enforce_app_status_verify_rate_limit(client_ip, app_id)

        email_matched = False
        owner_user = None
        if org:
            known_emails = {
                str(value).strip().lower()
                for value in (org.official_email, org.representative_email, org.email)
                if value
            }
            email_matched = any(secrets.compare_digest(supplied_email, candidate) for candidate in known_emails)
            if email_matched:
                owner_user = _resolve_org_otp_owner(org, supplied_email, db)

        verified_otp = False
        if org and email_matched and owner_user:
            from services import otp_service
            try:
                otp_service.verify_application_status_otp(db, org, owner_user, supplied_email, supplied_otp)
                verified_otp = True
            except HTTPException:
                verified_otp = False

        if not verified_otp:
            _record_app_status_verify_failure(client_ip, app_id)
            raise HTTPException(
                status_code=401,
                detail="Application verification failed. Check your Application ID, registered email, and verification code.",
            )

        _clear_app_status_verify_failures(client_ip, app_id)
        has_proof = True
        proof_method = "email_otp"

    # Never allow unauthenticated enumeration of predictable legacy sequential IDs.
    if not org or (legacy_match and not has_proof):
        raise HTTPException(
            status_code=404,
            detail="Application not found or verification details do not match.",
        )

    status_display_map = {
        "PENDING_EMAIL_VERIFICATION": "Email Verification Pending",
        "PENDING_ADMIN_VERIFICATION": "Under Review",
        "PENDING_ADMIN_APPROVAL": "Under Review",
        "UNDER_REVIEW": "Under Review",
        "APPROVED": "Approved",
        "VERIFIED": "Approved",
        "REJECTED": "Rejected",
        "SUSPENDED": "Suspended",
        "RESUBMISSION_REQUIRED": "Additional Documents Required",
        "REQUEST_DOCS": "Additional Documents Required",
    }

    current_status = org.verification_status or "PENDING_EMAIL_VERIFICATION"
    normalized_status = current_status.upper()
    display_status = status_display_map.get(normalized_status, current_status)
    message = (
        "Your application is under review. This typically takes 2–5 business days."
        if normalized_status in ("PENDING_ADMIN_VERIFICATION", "PENDING_ADMIN_APPROVAL", "UNDER_REVIEW", "PENDING_EMAIL_VERIFICATION")
        else "Your organization has been approved! Check your email for login instructions."
        if normalized_status in ("APPROVED", "VERIFIED")
        else "Your application requires attention. Please check your registered email."
    )

    if not has_proof:
        return {
            "application_id": app_id,
            "status": display_status,
            "status_code": current_status,
            "message": message,
            "proof_required": True,
            "otp_required": True,
        }

    history = db.query(HospitalVerificationHistory).filter(
        HospitalVerificationHistory.organization_id == org.id
    ).order_by(HospitalVerificationHistory.id.asc()).all()

    status_timeline = []
    submitted_at = None
    if hasattr(org, "created_at") and org.created_at:
        submitted_at = org.created_at.isoformat()
        status_timeline.append({"status": "Submitted", "timestamp": submitted_at, "note": "Application received"})

    for h in history:
        status_timeline.append({
            "status": status_display_map.get((h.to_status or "").upper(), h.to_status),
            "timestamp": h.created_at.isoformat() if hasattr(h, "created_at") and h.created_at else None,
            "note": "",
        })

    return {
        "application_id": app_id,
        "organization_name": org.name,
        "organization_type": org.organization_type,
        "status": display_status,
        "status_code": current_status,
        "submitted_at": submitted_at,
        "vritan_id": org.vritan_id if normalized_status in ("APPROVED", "VERIFIED") else None,
        "timeline": status_timeline,
        "message": message,
        "proof_required": False,
        "proof_method": proof_method,
    }


@router.post("/application-status/request-otp")
def request_application_status_otp(
    payload: ApplicationStatusOtpRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Send a bounded email OTP for application status ownership verification without disclosing ID/email existence."""
    app_id = str(payload.app_id or "").strip().upper()
    supplied_email = str(payload.email or "").strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", supplied_email):
        raise HTTPException(status_code=422, detail="Provide a valid email address.")

    org, _, _ = _find_organization_for_status(app_id, db)
    _enforce_app_status_request_rate_limit(_client_ip_key(request), app_id)

    if org:
        known_emails = {
            str(value).strip().lower()
            for value in (org.official_email, org.representative_email, org.email)
            if value
        }
        email_matched = any(secrets.compare_digest(supplied_email, candidate) for candidate in known_emails)
        if email_matched:
            owner_user = _resolve_org_otp_owner(org, supplied_email, db)
            if owner_user:
                from services import otp_service
                otp_service.request_application_status_otp(db, org, owner_user, supplied_email)

    return {
        "message": "If an application matching those details exists, a 6-digit verification code has been sent to the registered email.",
        "otp_sent": True,
        "expires_in_seconds": 600,
    }


@router.get("/application-status")
def get_application_status(
    request: Request,
    app_id: str = Query(..., description="Application ID"),
    email: str | None = Query(default=None, description="Registered official email"),
    authorization: str | None = Header(default=None),
    x_account_authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Public status lookup: exposes limited summary for opaque IDs or full details for authenticated applicant sessions."""
    return _application_status_lookup(app_id, email, None, authorization, x_account_authorization, request, db)


@router.post("/application-status")
def post_application_status(
    payload: ApplicationStatusLookup,
    request: Request,
    authorization: str | None = Header(default=None),
    x_account_authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Status lookup requiring an authenticated applicant session or verified email OTP for full disclosure."""
    return _application_status_lookup(
        payload.app_id, payload.email, payload.otp, authorization, x_account_authorization, request, db,
    )


# ─────────────────────────────────────────────────────────────
# PASSWORD SETUP TOKEN (used after admin approval)
# ─────────────────────────────────────────────────────────────

@router.get("/validate-setup-token")
def validate_setup_token(
    token: str = Query(...),
    db: Session = Depends(get_db)
):
    """Validate a password setup token (issued on admin approval). No auth required."""
    from models import EmailVerificationToken
    from datetime import datetime, timezone

    rec = db.query(EmailVerificationToken).filter(
        EmailVerificationToken.token == token,
        EmailVerificationToken.token_type == "PASSWORD_SETUP",
        EmailVerificationToken.is_used == False
    ).first()

    if not rec:
        return {"valid": False, "message": "This setup link is invalid or has already been used."}

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if rec.expires_at < now:
        return {"valid": False, "message": "This setup link has expired (24-hour limit). Please contact support for a new link."}

    return {"valid": True, "email": rec.email, "message": "Token is valid. Please set your password."}


@router.post("/complete-setup-password")
def complete_setup_password(payload: dict, db: Session = Depends(get_db)):
    """
    Complete password setup after admin approval.
    Accepts: { token, new_password }
    Marks token as used, sets the new hashed password on the user account.
    """
    from models import EmailVerificationToken
    from datetime import datetime, timezone

    token = str(payload.get("token") or "").strip()
    new_password = str(payload.get("new_password") or "")

    if not token or not new_password:
        raise HTTPException(status_code=400, detail="Token and new_password are required.")

    if not 8 <= len(new_password) <= 128:
        raise HTTPException(422, "Choose a password between 8 and 128 characters.")

    rec = db.query(EmailVerificationToken).filter(
        EmailVerificationToken.token == token,
        EmailVerificationToken.token_type == "PASSWORD_SETUP",
        EmailVerificationToken.is_used == False
    ).first()

    if not rec:
        raise HTTPException(status_code=400, detail="Invalid or already-used setup link.")

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if rec.expires_at < now:
        raise HTTPException(status_code=400, detail="Setup link expired. Please contact support for a new link.")

    user = db.query(UserModel).filter(UserModel.id == rec.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User account not found.")

    # Set the new password and mark token as used
    user.password = hash_password(new_password)
    rec.is_used = True
    db.commit()

    local_debug(f"[SETUP_PASSWORD] user_id={user.id} successfully set password via setup token.")
    return {"message": "Password set successfully. You can now log in with your Vritan credentials."}


from pydantic import BaseModel

class TokenValidationPayload(BaseModel):
    token: str

@router.post("/organizations/invitations/validate")
def validate_invite_token(
    payload: TokenValidationPayload,
    db: Session = Depends(get_db)
):
    """
    Validate an invitation token.
    Returns invitation details to prefill registration.
    """
    import hashlib
    from org_models import OrganizationInvitation, Organization, Branch, Department, InvitationStatus
    from datetime import datetime, timezone
    
    token = payload.token.strip()
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    
    inv = db.query(OrganizationInvitation).filter(
        OrganizationInvitation.invite_token_hash == token_hash,
        OrganizationInvitation.status == InvitationStatus.PENDING
    ).first()
    
    if not inv:
        # Check if already accepted or cancelled
        existing = db.query(OrganizationInvitation).filter(
            OrganizationInvitation.invite_token_hash == token_hash
        ).first()
        if existing:
            status_str = existing.status.value if hasattr(existing.status, 'value') else str(existing.status)
            raise HTTPException(
                status_code=400,
                detail=f"This invitation link is no longer active. Status: {status_str}."
            )
        raise HTTPException(
            status_code=400,
            detail="This invitation link is invalid or has already been accepted/cancelled."
        )
        
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if inv.expires_at < now:
        inv.status = InvitationStatus.EXPIRED
        db.commit()
        raise HTTPException(
            status_code=400,
            detail="This invitation link has expired (7-day limit)."
        )
        
    org = db.query(Organization).filter(Organization.id == inv.organization_id).first()
    branch = db.query(Branch).filter(Branch.id == inv.branch_id).first()
    dept = db.query(Department).filter(Department.id == inv.department_id).first() if inv.department_id else None
    
    return {
        "valid": True,
        "email": inv.email,
        "role": inv.role.value if hasattr(inv.role, 'value') else str(inv.role),
        "organization_name": org.name if org else "Vritan Hospital",
        "branch_name": branch.name if branch else "Main Branch",
        "department_name": dept.name if dept else None,
        "designation": inv.designation,
        "message": f"Welcome! {org.name if org else 'Vritan Hospital'} invited you to join as a {inv.role.value}."
    }







