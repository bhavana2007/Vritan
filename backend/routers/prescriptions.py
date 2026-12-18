from settings import local_debug
from datetime import datetime, timedelta, timezone
from pathlib import Path
from html import escape
from typing import Optional

from pydantic import BaseModel, Field, model_validator
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status, UploadFile, File
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import get_db
from notification_models import Notification
from models import (
    Admin,
    User,
    Doctor,
    MedicalRecord,
    MedicineMaster,
    Patient,
    Prescription,
    PrescriptionActivity,
    PrescriptionAuditLog,
    PrescriptionMedicine,
    PrescriptionVerification,
)
from schemas import (
    PrescriptionActivityResponse,
    PrescriptionAuditLogResponse,
    PrescriptionCreate,
    PrescriptionDetailResponse,
    PrescriptionListResponse,
    MedicineSearchResult,
    MedicineValidationResponse,
    PrescriptionMedicineCreate,
    PrescriptionResponse,
    PrescriptionUpdate,
)
from security import decode_access_token
from dependencies.patient_profile import get_active_patient
from services.audit_service import log_privacy_event
from services.consent import active_consent
from services.private_files import IMAGE_TYPES, PRIVATE_HEADERS, signature_data_uri, store_upload
from appointment_models import Appointment
from services.prescription_verification import (
    display_status, is_dispensable, is_fully_dispensed, issue_verification, require_verified_pharmacy, verification_metadata,
)
from services.medication_validator import MedicationValidator

router = APIRouter(prefix="/prescriptions", tags=["prescriptions"])


def get_current_user_id(authorization: Optional[str] = Header(default=None)) -> int:
    """Extract user ID from JWT token."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    token = authorization.split(" ")[1]
    try:
        payload = decode_access_token(token)
        return int(payload["sub"])
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
        )


def get_current_user_role(authorization: Optional[str] = Header(default=None)) -> str:
    """Extract user role from JWT token."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    token = authorization.split(" ")[1]
    try:
        payload = decode_access_token(token)
        return payload["role"]
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
        )


def generate_prescription_id() -> str:
    """Generate a unique prescription ID in format RXYYYYMMDDXXXXXX."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    date_str = now.strftime("%Y%m%d")
    
    # Get the last prescription ID for today to generate a sequential number
    # This is a simplified version - in production you'd want a more robust solution
    import random
    sequence = str(random.randint(1, 999999)).zfill(6)
    
    return f"RX{date_str}{sequence}"


def _now_utc() -> datetime:
    """Return current UTC time as a naive datetime (no tzinfo), consistent with
    Column(DateTime) values read back from MySQL after SET time_zone='+00:00'.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def verify_doctor_consent(db: Session, doctor_id: int, patient_id: int) -> bool:
    doctor = db.get(Doctor, doctor_id)
    return bool(
        doctor and doctor.is_verified and (doctor.verification_status or "").upper() in ("APPROVED", "VERIFIED")
        and active_consent(db, doctor_id=doctor_id, patient_id=patient_id)
    )


def _validate_reader(db: Session, user_id: int, role: str):
    if role == "admin":
        admin = db.get(Admin, user_id)
        if admin and admin.is_active:
            return admin
    else:
        user = db.get(User, user_id)
        if user and user.role == role:
            if role == "patient" or (user.verification_status or "").upper() in ("APPROVED", "VERIFIED"):
                return user
    raise HTTPException(status_code=403, detail="Invalid or inactive account")


def _authorize_prescription_read(db: Session, prescription: Prescription, user_id: int, role: str):
    _validate_reader(db, user_id, role)
    consent = None
    allowed = role == "admin"
    if role == "patient":
        allowed = prescription.patient.user_id == user_id
    elif role == "doctor":
        clinician = db.get(Doctor, user_id)
        if clinician and clinician.is_verified and (clinician.verification_status or "").upper() in ("APPROVED", "VERIFIED"):
            consent = active_consent(db, doctor_id=user_id, patient_id=prescription.patient_id)
            allowed = prescription.doctor_id == user_id or consent is not None

    log_privacy_event(db, actor_id=user_id, actor_role=role, resource="prescription",
                      resource_id=prescription.id, action="prescription_read",
                      outcome="SUCCESS" if allowed else "DENIED", consent_id=consent.id if consent else None)
    if not allowed:
        raise HTTPException(status_code=403, detail="Access to this prescription is not authorized")


def _prescription_medicine_from_payload(
    prescription_id: int,
    med_data: PrescriptionMedicineCreate,
) -> PrescriptionMedicine:
    dosage = med_data.dosage.strip()
    return PrescriptionMedicine(
        prescription_id=prescription_id,
        medicine_name=med_data.medicine_name.strip(),
        strength=dosage,
        unit="",
        quantity=1,
        route="Oral",
        frequency=med_data.frequency.strip(),
        duration=med_data.duration.strip(),
        food_instruction=med_data.food_instruction.strip(),
        special_instruction=(
            med_data.special_instruction.strip()
            if med_data.special_instruction and med_data.special_instruction.strip()
            else None
        ),
    )


def log_prescription_activity(
    db: Session,
    prescription_id: int,
    activity_type: str,
    description: str,
    actor_id: int,
    actor_role: str,
    actor_name: str,
):
    """Log prescription activity for audit trail."""
    activity = PrescriptionActivity(
        prescription_id=prescription_id,
        activity_type=activity_type,
        description=description,
        actor_id=actor_id,
        actor_role=actor_role,
        actor_name=actor_name,
    )
    db.add(activity)
    db.commit()


def log_prescription_audit(
    db: Session,
    prescription_id: int,
    field_name: str,
    old_value: Optional[str],
    new_value: Optional[str],
    editor_id: int,
):
    """Log prescription field changes for audit trail."""
    audit_log = PrescriptionAuditLog(
        prescription_id=prescription_id,
        field_name=field_name,
        old_value=old_value,
        new_value=new_value,
        editor_id=editor_id,
    )
    db.add(audit_log)
    db.commit()


@router.get("/medicines/search", response_model=list[MedicineSearchResult])
def search_medicines(
    q: str = Query(..., min_length=2, max_length=100),
    limit: int = Query(default=12, ge=1, le=50),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Search medicines by brand, generic, alias, form, route, or manufacturer."""
    del user_id
    query = q.strip()
    pattern = f"%{query}%"
    return (
        db.query(MedicineMaster)
        .filter(
            or_(
                MedicineMaster.name.ilike(pattern),
                MedicineMaster.generic_name.ilike(pattern),
                MedicineMaster.brand_name.ilike(pattern),
                MedicineMaster.aliases.ilike(pattern),
                MedicineMaster.dosage_form.ilike(pattern),
                MedicineMaster.route.ilike(pattern),
                MedicineMaster.manufacturer.ilike(pattern),
            )
        )
        .order_by(MedicineMaster.name.asc())
        .limit(limit)
        .all()
    )


@router.get("/medicines/validate", response_model=MedicineValidationResponse)
def validate_medicine(
    q: str = Query(..., min_length=2, max_length=100),
    user_id: int = Depends(get_current_user_id),
):
    """Validate and fuzzy-correct a medicine name against medicines_master."""
    del user_id
    match = MedicationValidator.find_best_match(q)
    medicine = match.get("medicine")
    return MedicineValidationResponse(
        input=q,
        is_valid=bool(match.get("is_valid")),
        corrected_name=match.get("corrected_name"),
        confidence=float(match.get("confidence") or 0),
        match_type=str(match.get("match_type") or "none"),
        medicine=MedicineSearchResult.model_validate(medicine) if medicine else None,
    )


@router.post("", response_model=PrescriptionResponse, status_code=status.HTTP_201_CREATED)
def create_prescription(
    prescription: PrescriptionCreate,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    """Create a new prescription (Doctor only)."""
    
    # Only doctors can create prescriptions
    if user_role != "doctor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only doctors can create prescriptions",
        )
    
    # Verify doctor consent for patient
    if not verify_doctor_consent(db, user_id, prescription.patient_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to prescribe for this patient.",
        )

    # Prevent duplicate submissions (check last 2 minutes)
    from datetime import datetime as dt_datetime, timedelta as dt_timedelta, timezone as dt_timezone
    two_minutes_ago = dt_datetime.now(dt_timezone.utc).replace(tzinfo=None) - dt_timedelta(minutes=2)
    duplicate = (
        db.query(Prescription)
        .filter(
            Prescription.doctor_id == user_id,
            Prescription.patient_id == prescription.patient_id,
            Prescription.diagnosis == prescription.diagnosis,
            Prescription.created_at >= two_minutes_ago,
            Prescription.deleted_at.is_(None),
        )
        .first()
    )
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A duplicate prescription with the same diagnosis was submitted recently. Please wait a moment.",
        )
    
    # Get doctor and patient details
    doctor = db.query(Doctor).filter(Doctor.user_id == user_id).first()
    patient = db.query(Patient).filter(Patient.id == prescription.patient_id).first()
    
    if not doctor:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found",
        )
    
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found",
        )
    
    # Generate unique prescription ID
    prescription_id = generate_prescription_id()
    
    # Check for duplicate prescription ID
    existing = (
        db.query(Prescription)
        .filter(Prescription.prescription_id == prescription_id)
        .first()
    )
    if existing:
        # Regenerate if collision occurs
        prescription_id = generate_prescription_id()
    
    # Create prescription
    new_prescription = Prescription(
        prescription_id=prescription_id,
        doctor_id=user_id,
        patient_id=prescription.patient_id,
        diagnosis=prescription.diagnosis,
        symptoms=prescription.symptoms,
        notes=prescription.notes,
        follow_up_date=prescription.follow_up_date,
        status="ACTIVE",
        created_by=user_id,
    )
    
    db.add(new_prescription)
    db.commit()
    db.refresh(new_prescription)
    
    for med_data in prescription.medicines:
        db.add(_prescription_medicine_from_payload(new_prescription.id, med_data))
    
    db.commit()
    
    # Log activity
    log_prescription_activity(
        db,
        new_prescription.id,
        "CREATED",
        f"Prescription {prescription_id} created for patient {patient.patient_uid}",
        user_id,
        "doctor",
        doctor.full_name,
    )
    
    # Send notifications (simulated SMS log and SMTP trigger)
    local_debug("[PRESCRIPTION] Patient notification prepared")
    
    try:
        from services.email_service import send_prescription_notification_email
        dummy_email = f"{patient.patient_uid}@example.com"
        send_prescription_notification_email(
            patient_email=dummy_email,
            patient_name=patient.full_name,
            doctor_name=doctor.full_name,
            diagnosis=prescription.diagnosis,
            prescription_id=prescription_id,
        )
    except Exception as e:
        local_debug(f"Failed to send email notification: {e}")
        
    # Refresh to get medicines
    db.refresh(new_prescription)
    _sync_prescription_surveillance(db, new_prescription, revision=1)
    
    return new_prescription


@router.get("", response_model=list[PrescriptionListResponse])
def list_prescriptions(
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    x_patient_profile_id: str | None = Header(None, alias="X-Patient-Profile-ID"),
    search: Optional[str] = None,
    patient_id: Optional[int] = None,
    doctor_id: Optional[int] = None,
    prescription_status: Optional[str] = Query(default=None, alias="status"),
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
):
    """List prescriptions with filtering and search (Admin/Doctor/Patient)."""
    
    reader = _validate_reader(db, user_id, user_role)
    query = db.query(Prescription).filter(Prescription.deleted_at.is_(None))
    
    # Apply role-based filtering
    if user_role == "doctor":
        # Doctors can only see their own prescriptions
        query = query.filter(Prescription.doctor_id == user_id)
    elif user_role == "patient":
        patient = get_active_patient(x_patient_profile_id, reader, db)
        query = query.filter(Prescription.patient_id == patient.id)
    elif user_role == "admin":
        pass
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to list prescriptions.",
        )
    
    # Apply additional filters
    if patient_id:
        if user_role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only admins can filter by patient_id",
            )
        query = query.filter(Prescription.patient_id == patient_id)
    
    if doctor_id:
        if user_role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only admins can filter by doctor_id",
            )
        query = query.filter(Prescription.doctor_id == doctor_id)
    
    if prescription_status:
        query = query.filter(Prescription.status == prescription_status)
    
    # Apply search
    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            or_(
                Prescription.prescription_id.ilike(search_pattern),
                Prescription.diagnosis.ilike(search_pattern),
                Prescription.symptoms.ilike(search_pattern),
            )
        )
    
    # Apply pagination
    prescriptions = query.order_by(Prescription.created_at.desc()).offset(skip).limit(limit).all()
    
    log_privacy_event(db, actor_id=user_id, actor_role=user_role, resource="prescription_collection",
                      resource_id=user_id, action="prescription_read")
    return prescriptions


def _sync_prescription_surveillance(db: Session, prescription: Prescription, revision: int = 1):
    try:
        from services.surveillance_pipeline import enqueue_surveillance_job, process_surveillance_job
        job = enqueue_surveillance_job(
            db,
            source_type="prescription",
            source_id=prescription.id,
            source_revision=revision,
            patient_id=prescription.patient_id,
        )
        if job and job.status == "queued":
            process_surveillance_job(db, job, allow_gemini=False)
        db.commit()
    except Exception:
        db.rollback()


@router.put("/{prescription_id}", response_model=PrescriptionResponse)
def update_prescription(
    prescription_id: str,
    prescription_update: PrescriptionUpdate,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    """Update a prescription (Doctor only, within 1 hour of creation)."""
    
    # Only doctors can update prescriptions
    if user_role != "doctor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only doctors can update prescriptions",
        )
    
    prescription = (
        db.query(Prescription)
        .filter(Prescription.prescription_id == prescription_id, Prescription.deleted_at.is_(None))
        .with_for_update()
        .first()
    )
    
    if not prescription:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prescription not found",
        )
    
    # Check if prescription belongs to this doctor
    if prescription.doctor_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own prescriptions",
        )
    
    if is_dispensable(db, prescription):
        raise HTTPException(status_code=409, detail="Finalized dispensing quantities are signed. Issue a new prescription to make changes.")

    # Check 1-hour edit rule
    if prescription.created_at:
        created_at = prescription.created_at
        time_diff = _now_utc() - created_at
        if time_diff > timedelta(hours=1):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Prescription can only be modified within one hour of creation.",
            )
    
    # Track changes for audit log
    if prescription_update.diagnosis is not None and prescription_update.diagnosis != prescription.diagnosis:
        log_prescription_audit(
            db, prescription.id, "diagnosis", prescription.diagnosis, prescription_update.diagnosis, user_id
        )
        prescription.diagnosis = prescription_update.diagnosis
    
    if prescription_update.symptoms is not None and prescription_update.symptoms != prescription.symptoms:
        log_prescription_audit(
            db, prescription.id, "symptoms", prescription.symptoms, prescription_update.symptoms, user_id
        )
        prescription.symptoms = prescription_update.symptoms
    
    if prescription_update.notes is not None and prescription_update.notes != prescription.notes:
        log_prescription_audit(
            db, prescription.id, "notes", prescription.notes, prescription_update.notes, user_id
        )
        prescription.notes = prescription_update.notes
    
    if prescription_update.follow_up_date != prescription.follow_up_date:
        log_prescription_audit(
            db, prescription.id, "follow_up_date", str(prescription.follow_up_date), str(prescription_update.follow_up_date), user_id
        )
        prescription.follow_up_date = prescription_update.follow_up_date
    
    # Update medicines if provided
    if prescription_update.medicines is not None:
        # Delete existing medicines
        db.query(PrescriptionMedicine).filter(
            PrescriptionMedicine.prescription_id == prescription.id
        ).delete()
        
        # Add new medicines
        for med_data in prescription_update.medicines:
            db.add(_prescription_medicine_from_payload(prescription.id, med_data))
        
        log_prescription_audit(
            db, prescription.id, "medicines", "Medicines updated", "Medicines updated", user_id
        )
    
    prescription.updated_by = user_id
    db.commit()
    db.refresh(prescription)
    try:
        from surveillance_models import SurveillanceJob
        prior_count = db.query(SurveillanceJob).filter_by(source_type="prescription", source_id=prescription.id).count()
        _sync_prescription_surveillance(db, prescription, revision=prior_count + 1)
    except Exception:
        db.rollback()
    
    # Log activity
    doctor = db.query(Doctor).filter(Doctor.user_id == user_id).first()
    log_prescription_activity(
        db,
        prescription.id,
        "UPDATED",
        f"Prescription {prescription_id} updated",
        user_id,
        "doctor",
        doctor.full_name if doctor else "Unknown",
    )
    
    return prescription


@router.delete("/{prescription_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_prescription(
    prescription_id: str,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    """Delete a prescription (Doctor only, within 1 hour of creation)."""
    
    # Only doctors can delete prescriptions
    if user_role != "doctor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only doctors can delete prescriptions",
        )
    
    prescription = (
        db.query(Prescription)
        .filter(Prescription.prescription_id == prescription_id, Prescription.deleted_at.is_(None))
        .with_for_update()
        .first()
    )
    
    if not prescription:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prescription not found",
        )
    
    # Check if prescription belongs to this doctor
    if prescription.doctor_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only delete your own prescriptions",
        )
    
    # Check 1-hour delete rule
    if prescription.created_at:
        created_at = prescription.created_at
        time_diff = _now_utc() - created_at
        if time_diff > timedelta(hours=1):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Prescription can only be deleted within one hour of creation.",
            )
    
    # Soft delete
    prescription.deleted_at = _now_utc()
    prescription.deleted_by = user_id
    prescription.status = "CANCELLED"
    db.commit()
    
    # Log activity
    doctor = db.query(Doctor).filter(Doctor.user_id == user_id).first()
    log_prescription_activity(
        db,
        prescription.id,
        "DELETED",
        f"Prescription {prescription_id} deleted",
        user_id,
        "doctor",
        doctor.full_name if doctor else "Unknown",
    )


@router.get("/doctor/my-prescriptions", response_model=list[PrescriptionListResponse])
def get_doctor_prescriptions(
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    search: Optional[str] = None,
    prescription_status: Optional[str] = Query(default=None, alias="status"),
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
):
    """Get all prescriptions for the current doctor."""
    
    if user_role != "doctor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only doctors can access this endpoint",
        )
    
    _validate_reader(db, user_id, user_role)
    query = db.query(Prescription).filter(
        Prescription.doctor_id == user_id,
        Prescription.deleted_at.is_(None)
    )
    
    if prescription_status:
        query = query.filter(Prescription.status == prescription_status)
    
    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            or_(
                Prescription.prescription_id.ilike(search_pattern),
                Prescription.diagnosis.ilike(search_pattern),
                Prescription.symptoms.ilike(search_pattern),
            )
        )
    
    prescriptions = query.order_by(Prescription.created_at.desc()).offset(skip).limit(limit).all()
    
    log_privacy_event(db, actor_id=user_id, actor_role=user_role, resource="prescription_collection",
                      resource_id=user_id, action="prescription_read")
    return prescriptions


@router.get("/patient/my-prescriptions", response_model=list[PrescriptionDetailResponse])
def get_patient_prescriptions(
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    x_patient_profile_id: str | None = Header(None, alias="X-Patient-Profile-ID"),
    search: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
):
    """Get all prescriptions for the current patient."""
    
    if user_role != "patient":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only patients can access this endpoint",
        )
    
    reader = _validate_reader(db, user_id, user_role)
    patient = get_active_patient(x_patient_profile_id, reader, db)
    query = db.query(Prescription).filter(
        Prescription.patient_id == patient.id,
        Prescription.deleted_at.is_(None)
    )
    
    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            or_(
                Prescription.prescription_id.ilike(search_pattern),
                Prescription.diagnosis.ilike(search_pattern),
                Prescription.symptoms.ilike(search_pattern),
            )
        )
    
    prescriptions = query.order_by(Prescription.created_at.desc()).offset(skip).limit(limit).all()
    
    # Build detailed responses
    responses = []
    for prescription in prescriptions:
        doctor = db.query(Doctor).filter(Doctor.user_id == prescription.doctor_id).first()
        response_dict = {
            "id": prescription.id,
            "prescription_id": prescription.prescription_id,
            "doctor_id": prescription.doctor_id,
            "patient_id": prescription.patient_id,
            "diagnosis": prescription.diagnosis,
            "symptoms": prescription.symptoms,
            "notes": prescription.notes,
            "follow_up_date": prescription.follow_up_date,
            "status": prescription.status,
            "created_at": prescription.created_at,
            "updated_at": prescription.updated_at,
            "created_by": prescription.created_by,
            "updated_by": prescription.updated_by,
            "deleted_at": prescription.deleted_at,
            "deleted_by": prescription.deleted_by,
            "medicines": prescription.medicines,
            "doctor_name": doctor.full_name if doctor else "",
            "doctor_specialization": doctor.specialization if doctor else None,
            "doctor_hospital": doctor.hospital if doctor else "",
            "doctor_phone": doctor.phone if doctor else "",
            "doctor_signature_url": signature_data_uri(doctor.signature_image_url) if doctor else None,
            "patient_name": patient.full_name,
            "patient_uid": patient.patient_uid,
        }
        responses.append(PrescriptionDetailResponse(**response_dict))
    
    log_privacy_event(db, actor_id=user_id, actor_role=user_role, resource="prescription_collection",
                      resource_id=user_id, action="prescription_read")
    return responses


@router.get("/{prescription_id}", response_model=PrescriptionDetailResponse)
def get_prescription(
    prescription_id: str,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    """Get prescription details by ID."""
    
    prescription = (
        db.query(Prescription)
        .filter(Prescription.prescription_id == prescription_id, Prescription.deleted_at.is_(None))
        .first()
    )
    
    if not prescription:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prescription not found",
        )
    
    _authorize_prescription_read(db, prescription, user_id, user_role)

    doctor = db.query(Doctor).filter(Doctor.user_id == prescription.doctor_id).first()
    patient = db.query(Patient).filter(Patient.id == prescription.patient_id).first()
    
    response_dict = {
        "id": prescription.id,
        "prescription_id": prescription.prescription_id,
        "doctor_id": prescription.doctor_id,
        "patient_id": prescription.patient_id,
        "diagnosis": prescription.diagnosis,
        "symptoms": prescription.symptoms,
        "notes": prescription.notes,
        "follow_up_date": prescription.follow_up_date,
        "status": prescription.status,
        "created_at": prescription.created_at,
        "updated_at": prescription.updated_at,
        "created_by": prescription.created_by,
        "updated_by": prescription.updated_by,
        "deleted_at": prescription.deleted_at,
        "deleted_by": prescription.deleted_by,
        "medicines": prescription.medicines,
        "doctor_name": doctor.full_name if doctor else "",
        "doctor_specialization": doctor.specialization if doctor else None,
        "doctor_hospital": doctor.hospital if doctor else "",
        "doctor_phone": doctor.phone if doctor else "",
        "doctor_signature_url": signature_data_uri(doctor.signature_image_url) if doctor else None,
        "patient_name": patient.full_name if patient else "",
        "patient_uid": patient.patient_uid if patient else "",
    }
    
    return PrescriptionDetailResponse(**response_dict)


@router.get("/{prescription_id}/view")
def view_prescription_html(
    prescription_id: str,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    from fastapi.responses import HTMLResponse
    
    # Extract user credentials
    user_id = get_current_user_id(authorization)
    user_role = get_current_user_role(authorization)
    
    prescription = (
        db.query(Prescription)
        .filter(Prescription.prescription_id == prescription_id, Prescription.deleted_at.is_(None))
        .first()
    )
    if not prescription:
        raise HTTPException(status_code=404, detail="Prescription not found")
        
    _authorize_prescription_read(db, prescription, user_id, user_role)

    doctor = db.query(Doctor).filter(Doctor.user_id == prescription.doctor_id).first()
    patient = db.query(Patient).filter(Patient.id == prescription.patient_id).first()
    
    # Generate medicines table rows
    med_rows = ""
    for m in prescription.medicines:
        med_rows += f"""
        <tr>
            <td style="padding: 10px; border-bottom: 1px solid #eee;"><strong>{escape(str(m.medicine_name))}</strong></td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{escape(str(m.strength or m.dosage or ''))}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{escape(str(m.frequency))}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{escape(str(m.duration))}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{escape(str(m.food_instruction))}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{escape(str(m.special_instruction or '-'))}</td>
        </tr>
        """
        
    signature_img = ""
    signature_uri = signature_data_uri(doctor.signature_image_url) if doctor else None
    if signature_uri:
        signature_img = f'<img src="{signature_uri}" alt="Doctor Signature" style="max-height: 80px; display: block; margin-top: 10px;">'
    else:
        signature_img = '<p style="color: #999; font-style: italic; margin-top: 10px;">Digitally signed</p>'
        
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Prescription - {escape(str(prescription.prescription_id))}</title>
        <meta charset="utf-8">
        <style>
            body {{ font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; color: #333; line-height: 1.5; margin: 40px; }}
            .prescription-box {{ border: 1px solid #ccc; padding: 30px; border-radius: 10px; max-width: 800px; margin: 0 auto; box-shadow: 0 0 10px rgba(0,0,0,0.05); }}
            .header {{ display: flex; justify-content: space-between; border-bottom: 2px solid #0d9488; padding-bottom: 20px; margin-bottom: 20px; }}
            .hospital-details {{ text-align: left; }}
            .hospital-details h2 {{ color: #0d9488; margin: 0 0 5px 0; }}
            .hospital-details p {{ margin: 2px 0; font-size: 14px; color: #666; }}
            .prescription-meta {{ text-align: right; font-size: 14px; color: #666; }}
            .prescription-meta p {{ margin: 2px 0; }}
            .patient-details {{ background-color: #f9fafb; border: 1px solid #e5e7eb; border-radius: 8px; padding: 15px; display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 20px; font-size: 14px; }}
            .patient-details p {{ margin: 2px 0; }}
            .complaints {{ margin-bottom: 20px; }}
            .complaints h4 {{ color: #0d9488; margin: 0 0 5px 0; border-bottom: 1px dashed #0d9488; padding-bottom: 3px; }}
            .complaints p {{ margin: 0; font-size: 14px; }}
            .medicines-table {{ width: 100%; border-collapse: collapse; margin: 20px 0; font-size: 14px; }}
            .medicines-table th {{ background-color: #f3f4f6; color: #374151; font-weight: 600; padding: 10px; text-align: left; border-bottom: 2px solid #e5e7eb; }}
            .footer {{ margin-top: 40px; display: flex; justify-content: space-between; align-items: flex-end; border-top: 1px solid #e5e7eb; padding-top: 20px; }}
            .signature-section {{ text-align: left; }}
            .print-button {{ display: block; margin: 20px auto; padding: 10px 20px; background-color: #0d9488; color: white; border: none; border-radius: 5px; cursor: pointer; font-size: 16px; font-weight: bold; }}
            @media print {{
                .print-button {{ display: none; }}
                body {{ margin: 0; }}
                .prescription-box {{ border: none; box-shadow: none; padding: 0; }}
            }}
        </style>
    </head>
    <body>
        <button class="print-button" onclick="window.local_debug()">Print Prescription</button>
        <div class="prescription-box">
            <div class="header">
                <div class="hospital-details">
                    <h2>{escape(str(doctor.hospital if doctor else 'Vritan Clinic'))}</h2>
                    <p>Dr. {escape(str(doctor.full_name if doctor else 'Verified Physician'))}</p>
                    <p>{escape(str(doctor.specialization if doctor else 'General Medicine'))}</p>
                    <p>Phone: {escape(str(doctor.phone if doctor else 'N/A'))}</p>
                </div>
                <div class="prescription-meta">
                    <p><strong>Prescription ID:</strong> {escape(str(prescription.prescription_id))}</p>
                    <p><strong>Date:</strong> {prescription.created_at.strftime('%Y-%m-%d %H:%M')}</p>
                    <p><strong>Follow-up:</strong> {prescription.follow_up_date.strftime('%Y-%m-%d') if prescription.follow_up_date else 'N/A'}</p>
                </div>
            </div>
            
            <div class="patient-details">
                <div>
                    <p><strong>Patient Name:</strong> {escape(str(patient.full_name if patient else 'N/A'))}</p>
                    <p><strong>Patient ID:</strong> {escape(str(patient.patient_uid if patient else 'N/A'))}</p>
                </div>
                <div>
                    <p><strong>Gender / Blood Group:</strong> {escape(str(patient.gender or 'N/A'))} / {escape(str(patient.blood_group or 'N/A'))}</p>
                    <p><strong>Age:</strong> {((datetime.now(timezone.utc).date() - patient.date_of_birth).days // 365) if (patient and patient.date_of_birth) else 'N/A'} years</p>
                </div>
            </div>
            
            <div class="complaints">
                <h4>Symptoms</h4>
                <p>{escape(str(prescription.symptoms))}</p>
            </div>
            
            <div class="complaints">
                <h4>Diagnosis</h4>
                <p>{escape(str(prescription.diagnosis))}</p>
            </div>
            
            <div class="complaints">
                <h4>Rx (Medicines)</h4>
                <table class="medicines-table">
                    <thead>
                        <tr>
                            <th>Medicine</th>
                            <th>Dosage</th>
                            <th>Frequency</th>
                            <th>Duration</th>
                            <th>Food Instruction</th>
                            <th>Special Instructions</th>
                        </tr>
                    </thead>
                    <tbody>
                        {med_rows}
                    </tbody>
                </table>
            </div>
            
            {f'<div class="complaints"><h4>Additional Advice / Notes</h4><p>{escape(str(prescription.notes))}</p></div>' if prescription.notes else ''}
            
            <div class="footer">
                <div class="signature-section">
                    <p style="margin: 0; font-size: 12px; color: #666;">Prescribing Doctor Signature:</p>
                    {signature_img}
                    <p style="margin: 5px 0 0 0; font-size: 14px; font-weight: bold;">Dr. {escape(str(doctor.full_name if doctor else ''))}</p>
                </div>
                <div style="text-align: right; font-size: 12px; color: #999;">
                    <p>This is a digitally verified prescription.</p>
                    <p>Vritan Secured - EMR Network</p>
                </div>
            </div>
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content, headers={
        **PRIVATE_HEADERS,
        "Content-Security-Policy": "sandbox allow-modals; default-src 'none'; img-src data:; style-src 'unsafe-inline'",
    })


@router.get("/{prescription_id}/activities", response_model=list[PrescriptionActivityResponse])
def get_prescription_activities(
    prescription_id: str,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    """Get activity log for a prescription (Admin only)."""
    
    if user_role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can access activity logs",
        )
    
    prescription = (
        db.query(Prescription)
        .filter(Prescription.prescription_id == prescription_id)
        .first()
    )
    
    if not prescription:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prescription not found",
        )
    
    activities = (
        db.query(PrescriptionActivity)
        .filter(PrescriptionActivity.prescription_id == prescription.id)
        .order_by(PrescriptionActivity.timestamp.desc())
        .all()
    )
    
    return activities


@router.get("/{prescription_id}/audit-logs", response_model=list[PrescriptionAuditLogResponse])
def get_prescription_audit_logs(
    prescription_id: str,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    """Get audit logs for a prescription (Admin only)."""
    
    if user_role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can access audit logs",
        )
    
    prescription = (
        db.query(Prescription)
        .filter(Prescription.prescription_id == prescription_id)
        .first()
    )
    
    if not prescription:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prescription not found",
        )
    
    audit_logs = (
        db.query(PrescriptionAuditLog)
        .filter(PrescriptionAuditLog.prescription_id == prescription.id)
        .order_by(PrescriptionAuditLog.timestamp.desc())
        .all()
    )
    
    return audit_logs


@router.post("/doctor/upload-signature", status_code=status.HTTP_200_OK)
def upload_doctor_signature(
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    """Upload doctor signature image (Doctor only)."""
    
    if user_role != "doctor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only doctors can upload signatures",
        )
    
    # Validate file type
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only image files are allowed",
        )
    
    extension = Path(file.filename or "").suffix.lower()
    if extension not in IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Only PNG and JPEG signatures are supported")
    doctor = db.query(Doctor).filter(Doctor.user_id == user_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")
    doctor.signature_image_url = store_upload(file.file, extension, "signatures", limit=5 * 1024 * 1024)
    db.commit()

    return {"message": "Signature uploaded successfully", "signature_url": doctor.signature_image_url}


class FinalizedMedicine(BaseModel):
    name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    dosage: str = Field(min_length=1, max_length=50, pattern=r"\S")
    frequency: str = Field(min_length=1, max_length=100, pattern=r"\S")
    duration: str = Field(min_length=1, max_length=100, pattern=r"\S")
    instructions: str = Field(default="", max_length=1000)
    route: str = Field(default="", max_length=100)
    quantity: int = Field(gt=0, le=100000)


class FinalizePrescriptionRequest(BaseModel):
    appointment_id: str | None = None
    patient_id: int | None = None
    diagnosis: str = Field(min_length=1, pattern=r"\S")
    chief_complaint: str | None = None
    clinical_notes: str | None = None
    lab_orders: dict | None = None
    medicines: list[FinalizedMedicine] = Field(min_length=1, max_length=100)
    follow_up_notes: str | None = None
    auto_generate_qr: bool = True
    request_id: UUID | None = None


def _latest_verification(db: Session, target: Prescription | MedicalRecord):
    column = PrescriptionVerification.prescription_id if isinstance(target, Prescription) else PrescriptionVerification.medical_record_id
    return db.query(PrescriptionVerification).filter(column == target.id).order_by(
        PrescriptionVerification.id.desc(),
    ).first()


@router.post("/finalize")
def finalize_prescription(
    req: FinalizePrescriptionRequest,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    _validate_reader(db, user_id, user_role)
    clinician = db.query(Doctor).filter_by(user_id=user_id).with_for_update().first() if user_role == "doctor" else None
    if not clinician or not clinician.is_verified or (clinician.verification_status or "").upper() not in ("APPROVED", "VERIFIED"):
        raise HTTPException(status_code=403, detail="Only verified doctors can finalize prescriptions")

    patient_id = req.patient_id
    if req.appointment_id:
        reference = req.appointment_id
        match = Appointment.id == int(reference) if reference.isdecimal() else Appointment.appointment_uid == reference
        appointment = db.query(Appointment).filter(
            match, Appointment.doctor_id == user_id, Appointment.is_deleted.is_(False),
        ).with_for_update().first()
        if not appointment or appointment.status not in ("In Progress", "Consultation Started", "Completed"):
            raise HTTPException(status_code=403, detail="An assigned consultation is required")
        if patient_id is not None and patient_id != appointment.patient_id:
            raise HTTPException(status_code=409, detail="The prescription patient does not match the appointment")
        patient_id = appointment.patient_id
    elif not patient_id or not verify_doctor_consent(db, user_id, patient_id):
        raise HTTPException(status_code=403, detail="Active patient approval is required")

    target = db.get(Patient, patient_id)
    if not target:
        raise HTTPException(status_code=404, detail="Patient not found")

    uid = uuid5(NAMESPACE_URL, f"vritan:finalize:{user_id}:{req.request_id}") if req.request_id else uuid4()
    reference = f"VR-RX-{uid.hex.upper()}"
    rx = db.query(Prescription).filter_by(prescription_id=reference).with_for_update().first()
    if rx:
        if rx.patient_id != patient_id or rx.deleted_at:
            raise HTTPException(status_code=409, detail="The finalization request was already used")
        verification = _latest_verification(db, rx)
    else:
        rx = Prescription(
            prescription_id=reference, doctor_id=user_id, patient_id=patient_id, status="ACTIVE",
            diagnosis=req.diagnosis, symptoms=req.chief_complaint or "Consultation encounter",
            chief_complaint=req.chief_complaint, clinical_findings=req.clinical_notes,
            notes=req.follow_up_notes or req.clinical_notes, created_by=user_id,
        )
        db.add(rx)
        db.flush()
        for med in req.medicines:
            db.add(PrescriptionMedicine(
                prescription_id=rx.id, medicine_name=med.name.strip(), strength=med.dosage.strip(),
                unit="", route=med.route.strip(), quantity=med.quantity, frequency=med.frequency.strip(),
                duration=med.duration.strip(), food_instruction="", special_instruction=med.instructions.strip(),
            ))
        db.add(PrescriptionActivity(
            prescription_id=rx.id, activity_type="FINALIZED_FOR_DISPENSING",
            description="Doctor finalized explicit dispensing quantities",
            actor_id=user_id, actor_role="doctor", actor_name=clinician.full_name or "Doctor",
        ))
        verification = issue_verification(db, rx, user_id, user_role) if req.auto_generate_qr else None
        db.add(Notification(
            user_id=target.user_id, title="New Prescription Issued", message=f"Prescription {reference} is available.",
            category="Pharmacy", type="success", priority="High", action_url="/dashboard/prescriptions",
        ))
        db.commit()
        try:
            from services.surveillance_pipeline import upsert_consultation_report
            apt_obj = None
            if req.appointment_id:
                apt_match = Appointment.id == int(req.appointment_id) if req.appointment_id.isdecimal() else Appointment.appointment_uid == req.appointment_id
                apt_obj = db.query(Appointment).filter(apt_match, Appointment.is_deleted.is_(False)).first()
            if apt_obj:
                upsert_consultation_report(
                    db,
                    apt_obj,
                    user_id,
                    {
                        "prescription_id": rx.id,
                        "final_diagnosis": req.diagnosis,
                        "chief_complaints": req.chief_complaint,
                        "clinical_description": req.clinical_notes,
                        "follow_up_recommendations": req.follow_up_notes,
                    },
                    finalize=True,
                    change_reason="prescription_finalized",
                )
                db.commit()
            else:
                _sync_prescription_surveillance(db, rx, revision=1)
        except Exception:
            db.rollback()

    return {
        "status": "FINALIZED",
        "id": rx.id,
        "prescription_id": rx.prescription_id,
        "verification": verification_metadata(db, verification) if verification else None,
        "pdf_url": f"/prescriptions/{rx.prescription_id}/view",
    }


class QRGenerateRequest(BaseModel):
    medical_record_id: int | None = Field(default=None, gt=0)
    prescription_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_one_target(self):
        if (self.prescription_id is None) == (self.medical_record_id is None):
            raise ValueError("Specify exactly one prescription target")
        return self


class QRRevokeRequest(BaseModel):
    verification_id: str


# --- QR Code Eligibility & Status Helpers ---
def resolve_prescription_status(record_or_prescription, db: Session) -> str:
    from models import PrescriptionVerification
    # If it is a digital Prescription
    if hasattr(record_or_prescription, "prescription_id") and not hasattr(record_or_prescription, "file_url"):
        verification = db.query(PrescriptionVerification).filter(
            PrescriptionVerification.prescription_id == record_or_prescription.id
        ).order_by(PrescriptionVerification.id.desc()).first()
        if verification:
            if verification.status == "active":
                return "QR_ACTIVE"
            elif verification.status == "revoked":
                return "QR_REVOKED"
        return "SIGNED"
    else:
        # MedicalRecord
        verification = db.query(PrescriptionVerification).filter(
            PrescriptionVerification.medical_record_id == record_or_prescription.id
        ).order_by(PrescriptionVerification.id.desc()).first()
        if verification:
            if verification.status == "active":
                return "QR_ACTIVE"
            elif verification.status == "revoked":
                return "QR_REVOKED"
        
        return "AI_EXTRACTED"


def is_eligible_for_qr(record_or_prescription, db: Session) -> bool:
    if hasattr(record_or_prescription, "prescription_id") and not hasattr(record_or_prescription, "file_url"):
        return True
    else:
        # MedicalRecord
        if (record_or_prescription.record_type != "prescription"
                or record_or_prescription.ai_status == "MANUAL_REVIEW_REQUIRED"):
            return False
            
        # Check if any medicine requires manual review
        if record_or_prescription.detected_medicines:
            import json
            try:
                meds = json.loads(record_or_prescription.detected_medicines)
                if isinstance(meds, list):
                    for med in meds:
                        if isinstance(med, dict) and med.get("requires_manual_review"):
                            return False
            except Exception:
                pass
                
        if record_or_prescription.verification_status == "verified":
            return True
        status = resolve_prescription_status(record_or_prescription, db)
        if status in ("AI_EXTRACTED", "QR_ACTIVE", "QR_REVOKED"):
            return True
        return False


# --- QR Code API Endpoints ---
def _qr_target(db: Session, request: QRGenerateRequest, *, lock: bool = False) -> Prescription | MedicalRecord:
    if request.prescription_id is not None:
        query = db.query(Prescription).filter(Prescription.id == request.prescription_id, Prescription.deleted_at.is_(None))
    else:
        query = db.query(MedicalRecord).filter(MedicalRecord.id == request.medical_record_id)
    target = (query.with_for_update() if lock else query).first()
    if not target or isinstance(target, MedicalRecord) and target.record_type != "prescription":
        raise HTTPException(status_code=404, detail="Prescription not found")
    return target


def _require_qr_owner(db: Session, target: Prescription | MedicalRecord, user_id: int, role: str):
    actor = _validate_reader(db, user_id, role)
    if role != "patient" or target.patient.user_id != actor.id:
        raise HTTPException(status_code=403, detail="Patient ownership is required")


def _require_qr_display_access(db: Session, target: Prescription | MedicalRecord, user_id: int, role: str):
    if role == "patient":
        _require_qr_owner(db, target, user_id, role)
    elif role == "doctor" and isinstance(target, Prescription) and target.doctor_id == user_id:
        _authorize_prescription_read(db, target, user_id, role)
    else:
        raise HTTPException(status_code=403, detail="Only the patient or the issuing doctor can display the verification QR")


@router.post("/verify/generate")
def generate_verification_qr(
    req: QRGenerateRequest,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    target = _qr_target(db, req, lock=True)
    _require_qr_owner(db, target, user_id, user_role)
    if isinstance(target, Prescription) and is_fully_dispensed(db, target.id):
        raise HTTPException(status_code=409, detail="This prescription has already been dispensed")
    if not is_eligible_for_qr(target, db) or isinstance(target, Prescription) and target.status != "ACTIVE":
        raise HTTPException(status_code=400, detail="This prescription requires manual review before QR issuance")
    verification = issue_verification(db, target, user_id, user_role)
    db.commit()
    return verification_metadata(db, verification)


@router.get("/verify/status")
def get_verification_status(
    req: QRGenerateRequest = Query(),
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    target = _qr_target(db, req)
    _require_qr_display_access(db, target, user_id, user_role)
    latest = _latest_verification(db, target)
    return verification_metadata(db, latest) if latest else {"status": "not_issued"}


@router.get("/verify/image")
def render_verification_image(
    req: QRGenerateRequest = Query(),
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    import cv2
    from fastapi.responses import Response

    target = _qr_target(db, req)
    _require_qr_display_access(db, target, user_id, user_role)
    latest = _latest_verification(db, target)
    if not latest or display_status(db, latest) != "active":
        raise HTTPException(status_code=409, detail="An active verification token is required")
    matrix = cv2.QRCodeEncoder_create().encode(latest.verification_id)
    matrix = cv2.copyMakeBorder(matrix, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    image = cv2.resize(matrix, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    encoded, png = cv2.imencode(".png", image)
    if not encoded:
        raise HTTPException(status_code=500, detail="The verification image could not be rendered")
    return Response(png.tobytes(), media_type="image/png", headers=PRIVATE_HEADERS)


@router.post("/verify/revoke")
def revoke_verification_qr(
    req: QRRevokeRequest,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db),
):
    verification = db.query(PrescriptionVerification).filter_by(verification_id=req.verification_id).with_for_update().first()
    if not verification:
        raise HTTPException(status_code=404, detail="QR verification record not found")
    target = verification.prescription or verification.medical_record
    if not target:
        raise HTTPException(status_code=404, detail="Prescription not found")
    if user_role == "admin":
        _validate_reader(db, user_id, user_role)
    else:
        _require_qr_owner(db, target, user_id, user_role)
    if verification.status != "revoked":
        verification.status = "revoked"
        verification.revoked_at = _now_utc()
        log_privacy_event(db, actor_id=user_id, actor_role=user_role, resource="prescription_verification",
                          resource_id=verification.id, action="QR_REVOKED")
    return {"message": "Verification QR code revoked", "status": "revoked"}


@router.get("/verify/{verification_id}")
def verify_prescription_qr(
    verification_id: str,
    user_id: int = Depends(get_current_user_id),
    user_role: str = Depends(get_current_user_role),
    db: Session = Depends(get_db)
):
    from models import User, Patient, Doctor, PrescriptionVerification
    _validate_reader(db, user_id, user_role)
    
    verification = db.query(PrescriptionVerification).filter(
        PrescriptionVerification.verification_id == verification_id
    ).first()
    if not verification:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="QR verification record not found.")

    target = verification.prescription or verification.medical_record
    if not target or (verification.prescription_id is not None and verification.medical_record_id is not None):
        raise HTTPException(status_code=404, detail="Prescription not found")
    if isinstance(target, Prescription) and target.deleted_at:
        raise HTTPException(status_code=404, detail="Prescription not found")

    consent_id = None
    # Enforce RBAC / Ownership check
    if user_role == "patient":
        if target.patient.user_id != user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied. Ownership mismatch.")
    elif user_role == "doctor":
        doctor = db.query(Doctor).filter(Doctor.user_id == user_id).first()
        if not doctor or not doctor.is_verified or (doctor.verification_status or "").upper() not in ("APPROVED", "VERIFIED"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verified doctor access required.")
        
        is_authorized = False
        if verification.prescription and verification.prescription.doctor_id == user_id:
            is_authorized = True
        else:
            patient_id = verification.medical_record.patient_id if verification.medical_record else verification.prescription.patient_id
            if verify_doctor_consent(db, user_id, patient_id):
                consent = active_consent(db, patient_id=patient_id, doctor_id=user_id)
                if consent:
                    is_authorized = True
                    consent_id = consent.id
        
        if not is_authorized:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied. Active doctor consent required.")
    elif user_role == "pharmacist":
        require_verified_pharmacy(db, user_id)
    elif user_role != "admin":
        raise HTTPException(status_code=403, detail="Access denied. Unauthorized role.")

    effective_status = display_status(db, verification)
    if isinstance(target, Prescription) and target.status != "ACTIVE":
        effective_status = "inactive"
    if effective_status != "active":
        return {"valid": False, "status": effective_status}

    # Extract minimum required details
    ref = ""
    issued_by = ""
    org = ""
    issued_at = None
    medicines = []
    dispensable = is_dispensable(db, verification.prescription)
    qr_purpose = "pharmacy_dispensing" if dispensable else "document_sharing"
    verification_tier = "doctor_approved" if verification.prescription else "unverified_extraction"

    if verification.medical_record:
        rec = verification.medical_record
        ref = f"RX-REC-{rec.id}"
        issued_at = getattr(rec, "prescription_issue_date", None)
        dispensable = False
        qr_purpose = "document_sharing"
        
        import json
        structured = {}
        if rec.ai_structured_data:
            try:
                structured = json.loads(rec.ai_structured_data) if isinstance(rec.ai_structured_data, str) else rec.ai_structured_data
            except Exception:
                pass
        issued_by = structured.get("doctor_or_hospital") or "Uploaded Medical Prescription"
        org = structured.get("doctor_or_hospital") or "Unknown Hospital/Clinic"
        ev = structured.get("extraction_evidence") if isinstance(structured, dict) else None
        if isinstance(ev, dict) and ev.get("review_status") == "patient_confirmed":
            verification_tier = "patient_confirmed_not_doctor_approved"
        
        # Medicines
        parsed_meds = []
        if rec.detected_medicines:
            try:
                parsed_meds = json.loads(rec.detected_medicines) if isinstance(rec.detected_medicines, str) else rec.detected_medicines
            except Exception:
                pass
        if isinstance(parsed_meds, list):
            for m in parsed_meds:
                if isinstance(m, dict):
                    medicines.append({
                        "name": m.get("name", ""),
                        "strength": m.get("strength") or "",
                        "dosage": m.get("dosage", ""),
                        "route": m.get("route") or "",
                        "frequency": m.get("frequency", ""),
                        "duration": m.get("duration", ""),
                        "formulation": m.get("formulation") or "",
                        "relationship_type": m.get("relationship_type") or "required",
                        "instructions": m.get("instructions") or m.get("food_instructions") or ""
                    })
    elif verification.prescription:
        rx = verification.prescription
        ref = rx.prescription_id
        issued_at = rx.created_at
        
        doctor_obj = db.query(Doctor).filter(Doctor.user_id == rx.doctor_id).first()
        issued_by = doctor_obj.full_name if doctor_obj else f"Dr. user {rx.doctor_id}"
        org = doctor_obj.hospital if doctor_obj else "Clinic"
        
        for m in rx.medicines:
            medicines.append({
                "name": m.medicine_name,
                "dosage": m.dosage,
                "frequency": m.frequency,
                "duration": m.duration,
                "instructions": m.special_instruction or m.food_instruction or "",
                "quantity": m.quantity if dispensable else None,
            })

    # Track verification timestamp
    verification.last_verified_at = _now_utc()

    log_privacy_event(db, actor_id=user_id, actor_role=user_role, resource="prescription_verification",
                      resource_id=verification.id, action="QR_VERIFIED", consent_id=consent_id)

    return {
        "valid": True,
        "status": "active",
        "dispensable": dispensable,
        "qr_purpose": qr_purpose,
        "verification_tier": verification_tier,
        "prescription_reference": ref,
        "issued_by": issued_by,
        "organization": org,
        "issued_at": issued_at.isoformat() if issued_at else None,
        "medicines": medicines
    }
