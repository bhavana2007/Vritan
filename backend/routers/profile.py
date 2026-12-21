from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, status, UploadFile, File, Form
from sqlalchemy.orm import Session

from database import get_db
from models import Patient, Doctor, LabTechnician, User as UserModel
from security import decode_access_token, InvalidTokenError
from services.private_files import IMAGE_TYPES, private_file, resolve_upload, store_upload
from services.audit_service import log_privacy_event
from settings import hosted

router = APIRouter(prefix="/profile", tags=["profile"])
avatar_router = APIRouter(tags=["profile"])

ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg"}


@avatar_router.get("/uploads/profile_pictures/{filename}")
def profile_picture(filename: str, authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    if hosted():
        user = _get_current_user(authorization, db)
        reference = f"/uploads/profile_pictures/{filename}"
        permitted = db.query(Doctor.user_id).filter(Doctor.profile_image_url == reference, Doctor.is_verified.is_(True),
                                                      Doctor.profile_visibility == "public").first()
        if not permitted:
            for profile in (Patient, Doctor, LabTechnician):
                if db.query(profile.user_id).filter(profile.user_id == user.id, profile.profile_image_url == reference).first():
                    permitted = True
                    break
        if not permitted:
            raise HTTPException(status_code=404, detail="Profile picture not found")
    path = resolve_upload(filename, "profile_pictures")
    if path.suffix.lower() not in IMAGE_TYPES:
        raise HTTPException(status_code=404, detail="Profile picture not found")
    return private_file(path)


def _get_current_user(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> UserModel:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = decode_access_token(token)
        user_id = int(payload.get("sub", ""))
    except (InvalidTokenError, TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    
    user = db.query(UserModel).filter(UserModel.id == user_id).first()
    if not user or user.role != payload.get("role"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


@router.get("/doctor/signature")
def doctor_signature(user: UserModel = Depends(_get_current_user), db: Session = Depends(get_db)):
    if user.role != "doctor" or not user.doctor:
        raise HTTPException(status_code=403, detail="Doctor access required")
    response = private_file(resolve_upload(user.doctor.signature_image_url, "signatures"))
    log_privacy_event(db, actor_id=user.id, actor_role=user.role, resource="doctor_signature",
                      resource_id=user.id, action="signature_read")
    return response


@router.post("/upload-image")
def upload_profile_image(
    file: UploadFile = File(...),
    user: UserModel = Depends(_get_current_user),
    db: Session = Depends(get_db)
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Invalid file type. Only JPG and PNG allowed.")
    
    # Update the correct profile based on role
    if user.role == "patient":
        profile = db.query(Patient).filter(Patient.user_id == user.id).first()
    elif user.role == "doctor":
        profile = db.query(Doctor).filter(Doctor.user_id == user.id).first()
    elif user.role == "lab_tech":
        profile = db.query(LabTechnician).filter(LabTechnician.user_id == user.id).first()
    else:
        raise HTTPException(status_code=400, detail="Role does not support profile images")
        
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    file_url = store_upload(file.file, ext, "profile_pictures", limit=5 * 1024 * 1024)
    profile.profile_image_url = file_url
    db.commit()
        
    return {"profile_image_url": file_url}


@router.put("/patient")
def update_patient_profile(
    address: str | None = Form(default=None),
    country: str | None = Form(default=None),
    state: str | None = Form(default=None),
    district: str | None = Form(default=None),
    mandal: str | None = Form(default=None),
    city: str | None = Form(default=None),
    municipality: str | None = Form(default=None),
    ward: str | None = Form(default=None),
    pin_code: str | None = Form(default=None),
    urban_rural: str | None = Form(default=None),
    geo_location_id: int | None = Form(default=None),
    emergency_contact: str | None = Form(default=None),
    aadhaar_number: str | None = Form(default=None),
    insurance_provider: str | None = Form(default=None),
    insurance_policy_number: str | None = Form(default=None),
    user: UserModel = Depends(_get_current_user),
    db: Session = Depends(get_db)
):
    if user.role != "patient":
        raise HTTPException(status_code=403, detail="Not a patient")
        
    patient = db.query(Patient).filter(Patient.user_id == user.id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
        
    if any(v is not None for v in (address, country, state, district, mandal, city, municipality, ward, pin_code, urban_rural, geo_location_id)):
        from services.geo_registry import record_patient_address_change
        record_patient_address_change(
            db, patient,
            country=country, state=state, district=district, mandal=mandal,
            city=city, municipality=municipality, ward=ward, pin_code=pin_code,
            address_line=address, urban_rural=urban_rural,
            geo_location_id=geo_location_id, updated_by_user_id=user.id,
        )
    if emergency_contact is not None: patient.emergency_contact = emergency_contact
    if aadhaar_number is not None: patient.aadhaar_number = aadhaar_number
    if insurance_provider is not None: patient.insurance_provider = insurance_provider
    if insurance_policy_number is not None: patient.insurance_policy_number = insurance_policy_number
    
    db.commit()
    return {"message": "Profile updated"}


@router.put("/lab-tech")
def update_lab_tech_profile(
    phone: str | None = Form(default=None),
    user: UserModel = Depends(_get_current_user),
    db: Session = Depends(get_db)
):
    if user.role != "lab_tech":
        raise HTTPException(status_code=403, detail="Not a lab technician")
        
    lab_tech = db.query(LabTechnician).filter(LabTechnician.user_id == user.id).first()
    if not lab_tech:
        raise HTTPException(status_code=404, detail="Lab profile not found")
        
    if phone is not None: lab_tech.phone = phone
    
    db.commit()
    return {"message": "Profile updated"}
