from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Query
from sqlalchemy.orm import Session, joinedload, selectinload
from typing import List, Optional
from datetime import datetime
import uuid
from pydantic import BaseModel
from enum import Enum

from appointment_utils import can_cancel_appointment, get_current_ist_time, slot_time, sync_appointment_status
from database import get_db
from services.audit_service import log_privacy_event
from services.private_files import signature_data_uri
from models import User, Patient, Appointment, MedicalRecord, Prescription, Notification, Doctor, AppointmentSlot, DoctorProfile
from org_models import Organization, Branch, Department
from security import get_current_user
from dependencies.patient_profile import get_active_patient
from schemas import UserRegister, MedicalRecordPublic, PrescriptionDetailResponse

router = APIRouter(prefix="/patient", tags=["Patient Portal"])

def require_patient(current_user: User = Depends(get_current_user)):
    if current_user.role != "patient":
        raise HTTPException(status_code=403, detail="Not a patient")
    return current_user

# --- Profiles ---

@router.get("/profiles")
def get_profiles(current_user: User = Depends(require_patient), db: Session = Depends(get_db)):
    return [
        {
            "id": p.id,
            "full_name": p.full_name,
            "is_primary": p.is_primary,
            "relationship": p.relationship_to_account,
            "patient_uid": p.patient_uid,
            "date_of_birth": p.date_of_birth,
            "gender": p.gender,
            "blood_group": p.blood_group,
        }
        for p in current_user.patients
    ]

@router.post("/profiles")
def add_profile(
    name: str,
    date_of_birth: str,
    gender: str,
    relationship: str,
    blood_group: Optional[str] = None,
    pin_code: Optional[str] = None,
    state: Optional[str] = None,
    district: Optional[str] = None,
    mandal: Optional[str] = None,
    city: Optional[str] = None,
    municipality: Optional[str] = None,
    urban_rural: Optional[str] = None,
    current_user: User = Depends(require_patient),
    db: Session = Depends(get_db)
):
    from routers.auth import _make_patient_uid
    import datetime as dt
    dob = None
    if date_of_birth:
        dob = dt.datetime.strptime(date_of_birth, "%Y-%m-%d").date()

    new_profile = Patient(
        user_id=current_user.id,
        patient_uid=_make_patient_uid(current_user.id) + f"-{len(current_user.patients) + 1}",
        full_name=name.strip(),
        date_of_birth=dob,
        gender=gender,
        blood_group=blood_group,
        pin_code=pin_code,
        state=state,
        district=district,
        mandal=mandal,
        city=city,
        municipality=municipality,
        urban_rural=urban_rural,
        is_primary=False,
        relationship_to_account=relationship,
    )
    db.add(new_profile)
    db.commit()
    db.refresh(new_profile)
    return {"message": "Profile added successfully", "profile": {"id": new_profile.id, "full_name": new_profile.full_name}}

# --- Profile ---

@router.get("/me")
def get_me(patient: Patient = Depends(get_active_patient)):
    return patient

# --- Dashboard ---

@router.get("/dashboard-summary")
def get_dashboard_summary(db: Session = Depends(get_db), patient: Patient = Depends(get_active_patient)):
    now_ist = get_current_ist_time()
    today_ist = now_ist.date()
    current_time_str = now_ist.strftime("%H:%M")

    # Upcoming appointment
    from sqlalchemy import or_, and_
    upcoming_apt_slot = db.query(Appointment, AppointmentSlot).join(
        AppointmentSlot, Appointment.slot_id == AppointmentSlot.id
    ).filter(
        Appointment.patient_id == patient.id,
        Appointment.status == "Confirmed",
        Appointment.is_deleted.is_(False),
        AppointmentSlot.is_deleted.is_(False),
        or_(
            AppointmentSlot.date > today_ist,
            and_(
                AppointmentSlot.date == today_ist,
                AppointmentSlot.start_time >= current_time_str
            )
        )
    ).order_by(
        AppointmentSlot.date.asc(),
        AppointmentSlot.start_time.asc()
    ).first()
    
    upcoming_apt = None
    doctor = None
    slot = None
    
    if upcoming_apt_slot:
        upcoming_apt, slot = upcoming_apt_slot
        if sync_appointment_status(db, upcoming_apt, slot):
            db.commit()
            db.refresh(upcoming_apt)
        
        if upcoming_apt.status == "Confirmed":
            doctor = db.query(Doctor).filter(Doctor.user_id == upcoming_apt.doctor_id).first()
        else:
            upcoming_apt = None
            slot = None
            
    upcoming_apt_dict = None
    if upcoming_apt and slot:
        time_str = slot.start_time
        try:
            from datetime import datetime
            time_str = datetime.strptime(slot.start_time, "%H:%M").strftime("%I:%M %p")
        except:
            pass
            
        hospital_name = "Unknown Hospital"
        department_name = "Unknown Department"
        if upcoming_apt.branch_id:
            # Global imports are used
            branch = db.query(Branch).filter(Branch.id == upcoming_apt.branch_id).first()
            if branch:
                org = db.query(Organization).filter(Organization.id == branch.organization_id).first()
                if org:
                    hospital_name = org.name
        if upcoming_apt.department_id:
            dept = db.query(Department).filter(Department.id == upcoming_apt.department_id).first()
            if dept:
                department_name = dept.name
            
        from services.location_service import appointment_location_details
        loc_info = appointment_location_details(db, upcoming_apt)
        upcoming_apt_dict = {
            "appointment_uid": upcoming_apt.appointment_uid,
            "id": upcoming_apt.id,
            "patient_id": upcoming_apt.patient_id,
            "doctor_id": upcoming_apt.doctor_id,
            "doctor_name": doctor.full_name if doctor else "Unknown",
            "hospital_name": hospital_name if hospital_name != "Unknown Hospital" else (loc_info["location"].get("location_name") or hospital_name),
            "department_name": department_name,
            "branch_id": upcoming_apt.branch_id,
            "branch_name": loc_info["location"].get("branch_name"),
            "date": slot.date.strftime("%Y-%m-%d") if slot.date else None,
            "start_time": slot.start_time,
            "end_time": slot.end_time,
            "status": upcoming_apt.status,
            "token": upcoming_apt.token_number or f"TKN-{upcoming_apt.id}",
            **loc_info,
        }
    
    # Recent record
    recent_record = db.query(MedicalRecord).filter(
        MedicalRecord.patient_id == patient.id
    ).order_by(MedicalRecord.uploaded_at.desc()).first()
    
    # Latest prescription
    latest_rx = db.query(Prescription).filter(
        Prescription.patient_id == patient.id
    ).order_by(Prescription.created_at.desc()).first()
    
    return {
        "upcoming_appointment": upcoming_apt_dict,
        "recent_record": recent_record,
        "latest_prescription": latest_rx
    }

# --- Appointments ---

@router.get("/appointments")
def get_patient_appointments(db: Session = Depends(get_db), patient: Patient = Depends(get_active_patient)):
    try:
        appointments = db.query(Appointment).filter(
            Appointment.patient_id == patient.id,
            Appointment.is_deleted.is_(False),
        ).all()
        result = []
        now = get_current_ist_time()
        
        needs_commit = False
        for apt in appointments:
            slot = db.query(AppointmentSlot).filter(AppointmentSlot.id == apt.slot_id).first()
            
            if sync_appointment_status(db, apt, slot):
                needs_commit = True
            
            doctor = db.query(Doctor).filter(Doctor.user_id == apt.doctor_id).first()
            
            hospital_name = "Unknown Hospital"
            if apt.branch_id:
                branch = db.query(Branch).filter(Branch.id == apt.branch_id).first()
                if branch:
                    org = db.query(Organization).filter(Organization.id == branch.organization_id).first()
                    if org:
                        hospital_name = org.name

            # Map backend status to UI status
            status = apt.status
            if status == "Confirmed":
                status = "Upcoming"
                
            date_str = slot.date.strftime("%Y-%m-%d") if slot and slot.date else None
            
            department_name = "Unknown Department"
            if apt.department_id:
                dept = db.query(Department).filter(Department.id == apt.department_id).first()
                if dept:
                    department_name = dept.name
                    
            branch_name = "Unknown Branch"
            if apt.branch_id:
                b = db.query(Branch).filter(Branch.id == apt.branch_id).first()
                if b:
                    branch_name = b.name

            from services.location_service import appointment_location_details
            loc_info = appointment_location_details(db, apt)
            result.append({
                "appointment_uid": apt.appointment_uid,
                "id": apt.id,
                "patient_id": apt.patient_id,
                "doctor_id": apt.doctor_id,
                "doctor_name": doctor.full_name if doctor else "Unknown Doctor",
                "hospital_id": getattr(apt, "organization_id", None) or getattr(apt, "hospital_id", None),
                "hospital_name": hospital_name if hospital_name != "Unknown Hospital" else (loc_info["location"].get("location_name") or hospital_name),
                "branch_id": apt.branch_id,
                "branch_name": branch_name if branch_name != "Unknown Branch" else (loc_info["location"].get("branch_name") or branch_name),
                "department_id": apt.department_id,
                "department_name": department_name,
                "slot_id": apt.slot_id,
                "date": date_str,
                "start_time": slot.start_time if slot else None,
                "end_time": slot.end_time if slot else None,
                "token": apt.token_number or f"TKN-{apt.id}",
                "status": status,
                "can_cancel": can_cancel_appointment(apt, slot, now),
                "consultation_mode": getattr(apt, "consultation_mode", "Offline"),
                "appointment_type": apt.appointment_type,
                **loc_info,
            })
            
        if needs_commit:
            db.commit()
            
        # Sort by descending ID so newest is first
        result.reverse()
        return result
    except Exception as e:
        import traceback
        return {"success": False, "traceback": traceback.format_exc(), "error": str(e)}

@router.post("/appointments/{appointment_uid}/cancel")
def cancel_appointment(appointment_uid: str, db: Session = Depends(get_db), patient: Patient = Depends(get_active_patient)):
    apt = db.query(Appointment).filter(
        Appointment.appointment_uid == appointment_uid,
        Appointment.patient_id == patient.id,
        Appointment.is_deleted.is_(False),
    ).populate_existing().with_for_update().first()
    if not apt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if apt.status == "Cancelled":
        return {"message": "Appointment cancelled successfully"}

    slot = db.query(AppointmentSlot).filter(
        AppointmentSlot.id == apt.slot_id,
    ).populate_existing().with_for_update().first()
    if not can_cancel_appointment(apt, slot, get_current_ist_time()):
        raise HTTPException(status_code=400, detail="Cannot cancel this appointment")

    apt.status = "Cancelled"
    if slot and slot.status == "BOOKED":
        slot.status = "AVAILABLE"
            
    db.commit()

    try:
        from notification_models import Notification
        from services.email_service import send_appointment_cancellation_email

        doc_obj = db.query(Doctor).filter(Doctor.user_id == apt.doctor_id).first()
        doc_user = db.query(User).filter(User.id == apt.doctor_id).first()
        pat_user = db.query(User).filter(User.id == patient.user_id).first()
        branch_obj = db.query(Branch).filter(Branch.id == apt.branch_id).first() if apt.branch_id else None
        doc_name = doc_obj.full_name if doc_obj else "Doctor"
        branch_name = branch_obj.name if branch_obj else (doc_obj.hospital if doc_obj else None) or "Clinic / Telemedicine"
        slot_display = f"{slot.date} {slot.start_time}-{slot.end_time}" if slot else "Scheduled time"

        if pat_user:
            db.add(Notification(
                user_id=pat_user.id,
                recipient_user_id=pat_user.id,
                recipient_role="patient",
                title="Appointment Cancelled",
                message=f"Appointment {apt.appointment_uid} with Dr. {doc_name} ({slot_display}) was cancelled.",
                priority="Normal",
                category="Appointment",
                type="warning",
                source_module="appointments",
                entity_uid=str(apt.appointment_uid),
                channels_supported=["in-app", "email"],
            ))
        if doc_user:
            db.add(Notification(
                user_id=doc_user.id,
                recipient_user_id=doc_user.id,
                recipient_role="doctor",
                title="Appointment Cancelled by Patient",
                message=f"Appointment {apt.appointment_uid} for {patient.full_name} ({slot_display}) was cancelled.",
                priority="Normal",
                category="Appointment",
                type="warning",
                source_module="appointments",
                entity_uid=str(apt.appointment_uid),
                channels_supported=["in-app", "email"],
            ))
        db.commit()

        if pat_user and pat_user.email:
            send_appointment_cancellation_email(
                to_email=pat_user.email,
                recipient_name=patient.full_name,
                appointment_uid=apt.appointment_uid,
                doctor_name=doc_name,
                branch_name=branch_name,
                slot_display=slot_display,
            )
        if doc_user and doc_user.email:
            send_appointment_cancellation_email(
                to_email=doc_user.email,
                recipient_name=f"Dr. {doc_name}",
                appointment_uid=apt.appointment_uid,
                doctor_name=doc_name,
                branch_name=branch_name,
                slot_display=slot_display,
            )
    except Exception:
        pass

    return {"message": "Appointment cancelled successfully"}


class RescheduleAppointmentRequest(BaseModel):
    new_date: str
    new_time: str
    new_slot_id: Optional[int] = None


@router.post("/appointments/{appointment_uid}/reschedule")
def reschedule_appointment(
    appointment_uid: str,
    req: RescheduleAppointmentRequest,
    db: Session = Depends(get_db),
    patient: Patient = Depends(get_active_patient),
):
    from services.appointment_discovery import reschedule_patient_appointment

    return reschedule_patient_appointment(
        db=db,
        patient=patient,
        appointment_uid=appointment_uid,
        new_date=req.new_date,
        new_time=req.new_time,
        new_slot_id=req.new_slot_id,
    )


@router.get("/appointments/discover")
def discover_patient_appointments(
    specialty: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    date: Optional[str] = Query(default=None),
    preferred_time: Optional[str] = Query(default=None),
    doctor_name: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    patient: Patient = Depends(get_active_patient),
):
    from services.appointment_discovery import discover_appointments

    return discover_appointments(
        db=db,
        patient=patient,
        specialty=specialty,
        date=date,
        city=city,
        preferred_time=preferred_time,
        doctor_name=doctor_name,
    )

@router.get("/appointments/organizations")
def get_organizations(db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    from services.location_service import build_location_payload
    orgs = db.query(Organization).filter(Organization.verification_status.in_(["APPROVED", "VERIFIED"]), Organization.status == "ACTIVE", Organization.is_deleted.is_(False)).all()
    results = []
    for org in orgs:
        loc = build_location_payload(
            location_name=org.name,
            address=org.address,
            city=org.city,
            district=org.district,
            state=org.state,
            pincode=org.pincode,
            latitude=org.latitude,
            longitude=org.longitude,
            location_verified=bool(org.latitude and org.longitude),
        )
        results.append({
            "id": org.id,
            "organization_uid": org.organization_uid,
            "vritan_id": org.vritan_id,
            "name": org.name,
            "organization_type": org.organization_type,
            "address": org.address,
            "city": org.city,
            "district": org.district,
            "state": org.state,
            "pincode": org.pincode,
            "phone": org.phone,
            "latitude": org.latitude,
            "longitude": org.longitude,
            "location": loc,
        })
    return results

@router.get("/appointments/organizations/{org_id}/branches")
def get_branches(org_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    from services.location_service import branch_location_payload
    org = db.get(Organization, org_id)
    branches = db.query(Branch).filter(Branch.organization_id == org_id, Branch.status == "ACTIVE", Branch.is_deleted.is_(False)).all()
    results = []
    for b in branches:
        loc = branch_location_payload(b, org)
        results.append({
            "id": b.id,
            "branch_uid": b.branch_uid,
            "organization_id": b.organization_id,
            "name": b.name,
            "address": loc["address"],
            "city": loc["city"],
            "district": loc["district"],
            "state": loc["state"],
            "pincode": loc["pincode"],
            "landmark": loc["landmark"],
            "latitude": loc["latitude"],
            "longitude": loc["longitude"],
            "google_place_id": loc["google_place_id"],
            "location_verified": loc["location_verified"],
            "location_updated_at": loc["location_updated_at"],
            "is_default": b.is_default,
            "phone": b.phone,
            "email": b.email,
            "status": b.status,
            "location": loc,
        })
    return results

@router.get("/appointments/branches/{branch_id}/departments")
def get_departments(branch_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    return db.query(Department).filter(Department.branch_id == branch_id, Department.is_active == True).all()

@router.get("/appointments/departments/{dept_id}/doctors")
def get_doctors(dept_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    from org_models import BranchDoctorAffiliation, Branch, Department, Organization
    from appointment_models import DoctorProfile
    from services.location_service import branch_location_payload

    dept = db.get(Department, dept_id)
    affiliations = db.query(BranchDoctorAffiliation, Branch, Organization).join(
        Branch, Branch.id == BranchDoctorAffiliation.branch_id
    ).join(
        Organization, Organization.id == Branch.organization_id
    ).filter(
        BranchDoctorAffiliation.department_id == dept_id,
        BranchDoctorAffiliation.status == "ACTIVE",
        BranchDoctorAffiliation.is_deleted.is_(False),
        Branch.status == "ACTIVE",
    ).all()

    results = []
    for aff, branch, org in affiliations:
        doc = db.query(Doctor).filter(Doctor.user_id == aff.doctor_id, Doctor.verification_status.in_(["APPROVED", "VERIFIED"])).first()
        if not doc:
            continue
        profile = db.query(DoctorProfile).filter(DoctorProfile.doctor_id == doc.user_id).first()
        results.append({
            "id": doc.user_id,
            "user_id": doc.user_id,
            "full_name": doc.full_name,
            "specialization": doc.specialization,
            "qualification": doc.qualification,
            "years_of_experience": doc.years_of_experience,
            "languages_spoken": doc.languages_spoken,
            "consultation_fee": int(profile.consultation_fee) if (profile and profile.consultation_fee) else 500,
            "practice_type": doc.practice_type,
            "profile_image_url": doc.profile_image_url,
            "hospital": org.name,
            "branch_id": branch.id,
            "branch_name": branch.name,
            "department_id": dept_id,
            "department_name": dept.name if dept else doc.specialization,
            "location": branch_location_payload(branch, org, department_name=dept.name if dept else doc.specialization),
        })
    return results

class PracticeTypeEnum(str, Enum):
    HOSPITAL = "HOSPITAL"
    INDEPENDENT = "INDEPENDENT"
    TELEMEDICINE = "TELEMEDICINE"
    HYBRID = "HYBRID"

class PatientAppointmentDoctorPublic(BaseModel):
    id: Optional[int] = None
    user_id: int
    full_name: str
    specialization: Optional[str] = None
    qualification: Optional[str] = None
    years_of_experience: Optional[int] = None
    languages_spoken: Optional[str] = None
    consultation_fee: Optional[int] = 500
    practice_type: PracticeTypeEnum
    clinic_name: Optional[str] = None
    clinic_address: Optional[str] = None
    profile_image_url: Optional[str] = None
    hospital: Optional[str] = None
    branch_id: Optional[int] = None
    branch_name: Optional[str] = None
    department_id: Optional[int] = None
    department_name: Optional[str] = None
    organization_id: Optional[int] = None
    hospital_name: Optional[str] = None
    location: Optional[dict] = None
    affiliations: list[dict] = []

    class Config:
        from_attributes = True

@router.get("/appointments/doctors/by-user/{user_id}", response_model=PatientAppointmentDoctorPublic)
def get_doctor_by_user_id(user_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    from org_models import BranchDoctorAffiliation, Branch, Department, Organization
    from appointment_models import DoctorProfile

    # Perform a single database query using explicit outer joins
    res = db.query(Doctor, DoctorProfile, BranchDoctorAffiliation, Branch, Department, Organization)\
        .outerjoin(DoctorProfile, DoctorProfile.doctor_id == Doctor.user_id)\
        .outerjoin(BranchDoctorAffiliation, BranchDoctorAffiliation.doctor_id == Doctor.user_id)\
        .outerjoin(Branch, Branch.id == BranchDoctorAffiliation.branch_id)\
        .outerjoin(Department, Department.id == BranchDoctorAffiliation.department_id)\
        .outerjoin(Organization, Organization.id == Branch.organization_id)\
        .filter(Doctor.user_id == user_id)\
        .first()

    if not res:
        raise HTTPException(status_code=404, detail="Doctor not found")

    doctor, profile, affiliation, branch, department, organization = res

    # Validate that the doctor is active and verified
    if not doctor.is_verified or doctor.verification_status != "APPROVED":
        raise HTTPException(status_code=400, detail="Doctor is not verified or active")

    # Validate affiliation and branch are active if present
    if affiliation:
        if affiliation.status != "ACTIVE":
            raise HTTPException(status_code=400, detail="Doctor branch affiliation is not active")
        if branch and branch.status != "ACTIVE":
            raise HTTPException(status_code=400, detail="Doctor branch is not active")

    # Treat practice_type as a canonical enum
    def map_practice_type_to_enum(pt_str: str) -> PracticeTypeEnum:
        if not pt_str:
            return PracticeTypeEnum.HYBRID
        pt_lower = pt_str.lower()
        if "telemedicine" in pt_lower:
            return PracticeTypeEnum.TELEMEDICINE
        if "independent" in pt_lower or "clinic" in pt_lower:
            return PracticeTypeEnum.INDEPENDENT
        if "hospital" in pt_lower or "healthcare" in pt_lower:
            return PracticeTypeEnum.HOSPITAL
        return PracticeTypeEnum.HYBRID

    practice_type_enum = map_practice_type_to_enum(doctor.practice_type)

    from services.location_service import branch_location_payload, doctor_clinic_location_payload

    all_affs = db.query(BranchDoctorAffiliation, Branch, Organization, Department)\
        .join(Branch, Branch.id == BranchDoctorAffiliation.branch_id)\
        .join(Organization, Organization.id == Branch.organization_id)\
        .outerjoin(Department, Department.id == BranchDoctorAffiliation.department_id)\
        .filter(
            BranchDoctorAffiliation.doctor_id == doctor.user_id,
            BranchDoctorAffiliation.status == "ACTIVE",
            BranchDoctorAffiliation.is_deleted.is_(False),
            Branch.status == "ACTIVE",
            Branch.is_deleted.is_(False),
        ).all()

    affiliations_list = [
        {
            "organization_id": o.id,
            "hospital_name": o.name,
            "branch_id": b.id,
            "branch_name": b.name,
            "department_id": d.id if d else None,
            "department_name": d.name if d else doctor.specialization,
            "employment_type": a.employment_type,
            "location": branch_location_payload(b, o, department_name=d.name if d else doctor.specialization),
        }
        for a, b, o, d in all_affs
    ]

    # Resolve related fields
    branch_id = affiliation.branch_id if affiliation else None
    branch_name = branch.name if branch else None
    department_id = affiliation.department_id if affiliation else (profile.department_id if profile else None)
    department_name = department.name if department else (profile.department.name if (profile and profile.department) else None)
    organization_id = branch.organization_id if branch else None
    hospital_name = organization.name if organization else doctor.hospital
    primary_location = (
        branch_location_payload(branch, organization, department_name=department_name)
        if branch
        else doctor_clinic_location_payload(doctor)
    )

    return PatientAppointmentDoctorPublic(
        id=profile.id if profile else None,
        user_id=doctor.user_id,
        full_name=doctor.full_name or "Dr. Doctor",
        specialization=doctor.specialization,
        qualification=doctor.qualification,
        years_of_experience=doctor.years_of_experience,
        languages_spoken=doctor.languages_spoken,
        consultation_fee=int(profile.consultation_fee) if (profile and profile.consultation_fee) else 500,
        practice_type=practice_type_enum,
        clinic_name=doctor.clinic_name,
        clinic_address=doctor.clinic_address,
        profile_image_url=doctor.profile_image_url,
        hospital=doctor.hospital,
        branch_id=branch_id,
        branch_name=branch_name,
        department_id=department_id,
        department_name=department_name,
        organization_id=organization_id,
        hospital_name=hospital_name,
        location=primary_location,
        affiliations=affiliations_list,
    )

@router.get("/appointments/independent-doctors")
def get_independent_doctors(db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    from services.location_service import doctor_clinic_location_payload
    docs = db.query(Doctor).filter(
        Doctor.practice_type.in_(["Independent Clinic", "Independent Clinic / Private Practice", "Hybrid"]),
        Doctor.is_verified == True
    ).all()
    results = []
    for doc in docs:
        profile = db.query(DoctorProfile).filter(DoctorProfile.doctor_id == doc.user_id).first()
        results.append({
            "user_id": doc.user_id,
            "id": doc.user_id,
            "full_name": doc.full_name,
            "specialization": doc.specialization,
            "qualification": doc.qualification,
            "years_of_experience": doc.years_of_experience,
            "languages_spoken": doc.languages_spoken,
            "practice_type": doc.practice_type,
            "consultation_fee": int(profile.consultation_fee) if (profile and profile.consultation_fee) else 500,
            "profile_image_url": doc.profile_image_url,
            "clinic_name": doc.clinic_name,
            "clinic_address": doc.clinic_address,
            "clinic_city": doc.clinic_city,
            "clinic_landmark": doc.clinic_landmark,
            "clinic_latitude": doc.clinic_latitude,
            "clinic_longitude": doc.clinic_longitude,
            "location": doctor_clinic_location_payload(doc),
        })
    return results

@router.get("/appointments/telemedicine-doctors")
def get_telemedicine_doctors(db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    return db.query(Doctor).filter(
        Doctor.practice_type.in_(["Telemedicine Only", "Telemedicine", "Hybrid"]),
        Doctor.is_verified == True
    ).all()

@router.get("/appointments/doctors/{doctor_id}/slots")
def get_slots(doctor_id: int, date: str, db: Session = Depends(get_db), current_user: User = Depends(require_patient),
              branch_id: int | None = None):
    try:
        target_date = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="Enter an appointment date in YYYY-MM-DD format") from None
    if target_date < get_current_ist_time().date():
        return []
    if not db.query(Doctor.user_id).filter(Doctor.user_id == doctor_id,
                                           Doctor.is_verified.is_(True)).with_for_update().first():
        return []
    
    # Check if slots exist for this doctor on this date
    slot_query = db.query(AppointmentSlot).filter(
        AppointmentSlot.doctor_id == doctor_id,
        AppointmentSlot.date == target_date,
        AppointmentSlot.is_deleted.is_(False),
    )
    existing_slots = slot_query.with_for_update().all()
    slots = [slot for slot in existing_slots if branch_id is None or slot.branch_id == branch_id]
    
    # If no slots exist, we generate availability-driven slots
    if not slots:
        from appointment_models import DoctorAvailability, DoctorAvailabilityException
        from org_models import BranchDoctorAffiliation
        from datetime import timedelta

        # 1. Check one-off exceptions (leaves/holidays)
        one_off_exc = db.query(DoctorAvailabilityException).filter(
            DoctorAvailabilityException.doctor_id == doctor_id,
            DoctorAvailabilityException.exception_date == target_date,
            DoctorAvailabilityException.is_deleted.is_(False),
            DoctorAvailabilityException.is_recurring == False
        ).first()
        if one_off_exc:
            return []  # Doctor is on leave/holiday on this date

        # 2. Check recurring exceptions (e.g. Saturday OFF)
        recurring_exceptions = db.query(DoctorAvailabilityException).filter(
            DoctorAvailabilityException.doctor_id == doctor_id,
            DoctorAvailabilityException.is_deleted.is_(False),
            DoctorAvailabilityException.is_recurring == True
        ).all()
        
        is_blocked = False
        for exc in recurring_exceptions:
            pattern = exc.recurrence_pattern
            if pattern == "EVERY_SATURDAY" and target_date.weekday() == 5:
                is_blocked = True
                break
            elif pattern == "EVERY_SUNDAY" and target_date.weekday() == 6:
                is_blocked = True
                break
            elif pattern == "EVERY_SECOND_FRIDAY" and target_date.weekday() == 4:
                if 8 <= target_date.day <= 14:
                    is_blocked = True
                    break
        
        if is_blocked:
            return []

        # 3. Get weekday availability
        day_of_week = target_date.weekday()
        schedules = db.query(DoctorAvailability).filter(
            DoctorAvailability.doctor_id == doctor_id,
            DoctorAvailability.day_of_week == day_of_week,
            DoctorAvailability.is_deleted.is_(False),
        )
        if branch_id is not None:
            schedules = schedules.filter(DoctorAvailability.branch_id == branch_id)
        availabilities = schedules.all()

        # Resolve branch ID and check branch status
        affiliations = db.query(BranchDoctorAffiliation).filter(
            BranchDoctorAffiliation.doctor_id == doctor_id,
            BranchDoctorAffiliation.status == "ACTIVE",
            BranchDoctorAffiliation.is_deleted.is_(False),
        )
        if branch_id is not None:
            affiliations = affiliations.filter(BranchDoctorAffiliation.branch_id == branch_id)
        affiliation = affiliations.first()
        if branch_id is not None and affiliation is None:
            return []
        branch_id = affiliation.branch_id if affiliation else None
        
        if branch_id:
            from org_models import Branch
            branch = db.query(Branch).filter(Branch.id == branch_id).first()
            if not branch or branch.status != "ACTIVE":
                return [] # Block slots if branch is not active

        if availabilities:
            reserved_times = [(slot_time(target_date, slot.start_time), slot_time(target_date, slot.end_time))
                              for slot in existing_slots]
            for avail in availabilities:
                start_dt = datetime.strptime(avail.start_time, "%H:%M")
                end_dt = datetime.strptime(avail.end_time, "%H:%M")
                duration = avail.slot_duration_minutes or 30
                if duration < 1:
                    continue
                
                curr_dt = start_dt
                while curr_dt + timedelta(minutes=duration) <= end_dt:
                    slot_start = curr_dt.strftime("%H:%M")
                    slot_end = (curr_dt + timedelta(minutes=duration)).strftime("%H:%M")
                    start = slot_time(target_date, slot_start)
                    end = slot_time(target_date, slot_end)
                    if not any(first and last and first < end and start < last for first, last in reserved_times):
                        reserved_times.append((start, end))
                        db.add(AppointmentSlot(doctor_id=doctor_id, branch_id=branch_id, date=target_date,
                                               start_time=slot_start,
                                               end_time=slot_end,
                                               status="AVAILABLE"))
                    curr_dt += timedelta(minutes=duration)
            db.commit()
        # Re-fetch generated slots
        slots = slot_query.filter(AppointmentSlot.branch_id == branch_id).all()
        
    result = []
    for s in slots:
        result.append({
            "id": s.id,
            "time": start.strftime("%I:%M %p") if (start := slot_time(s.date, s.start_time)) else s.start_time,
            "available": s.status == "AVAILABLE"
        })
    return result

from pydantic import BaseModel

class BookAppointmentRequest(BaseModel):
    doctor_id: int
    department_id: Optional[int] = None
    branch_id: Optional[int] = None
    organization_id: Optional[int] = None
    date: str
    time: str
    slot_id: int
    appointment_type: str # Hospital, Independent Clinic, Telemedicine

@router.post("/appointments/book")
def book_appointment(req: BookAppointmentRequest, db: Session = Depends(get_db), patient: Patient = Depends(get_active_patient)):
    # Validate based on appointment type
    if req.appointment_type == "Hospital":
        if not req.organization_id or not req.branch_id or not req.department_id:
            raise HTTPException(status_code=400, detail="Hospital appointments require Hospital, Branch, and Department.")
    elif req.appointment_type in ("Independent Clinic", "Telemedicine"):
        req.organization_id = None
        req.branch_id = None
        req.department_id = None
    else:
        raise HTTPException(status_code=400, detail="Invalid appointment_type")

    slot = db.query(AppointmentSlot).filter(
        AppointmentSlot.id == req.slot_id,
        AppointmentSlot.doctor_id == req.doctor_id,
        AppointmentSlot.is_deleted.is_(False),
    ).populate_existing().with_for_update().first()
    if not slot or slot.status != "AVAILABLE":
        raise HTTPException(status_code=400, detail="Slot is no longer available")
    now_ist = get_current_ist_time().replace(second=0, microsecond=0)
    start = slot_time(slot.date, slot.start_time)
    end = slot_time(slot.date, slot.end_time)
    if not start or not end or start >= end or start < now_ist:
        raise HTTPException(status_code=400, detail="Invalid appointment slot time.")
    if slot.date.isoformat() != req.date or slot_time(slot.date, req.time) != start or slot.branch_id != req.branch_id:
        raise HTTPException(status_code=409, detail="The slot no longer matches the requested date, time, or branch.")

    from services.appointment_discovery import check_duplicate_patient_booking

    duplicate = check_duplicate_patient_booking(db, patient.id, req.doctor_id, slot)
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail="You already have an active appointment with this doctor on this date or at this time.",
        )
    
    # Mark slot as booked
    slot.status = "BOOKED"
    
    # Create appointment
    new_apt = Appointment(
        patient_id=patient.id,
        doctor_id=req.doctor_id,
        branch_id=req.branch_id,
        department_id=req.department_id,
        slot_id=req.slot_id,
        appointment_type=req.appointment_type,
        status="Confirmed"
    )
    from services.location_service import apply_appointment_location_snapshot, appointment_location_details
    apply_appointment_location_snapshot(db, new_apt)

    db.add(new_apt)
    db.commit()
    db.refresh(new_apt)

    try:
        from notification_models import Notification
        from services.email_service import send_appointment_confirmation_email

        doc_obj = db.query(Doctor).filter(Doctor.user_id == req.doctor_id).first()
        doc_user = db.query(User).filter(User.id == req.doctor_id).first()
        pat_user = db.query(User).filter(User.id == patient.user_id).first()
        branch_obj = db.query(Branch).filter(Branch.id == req.branch_id).first() if req.branch_id else None
        doc_name = doc_obj.full_name if doc_obj else "Doctor"
        branch_name = branch_obj.name if branch_obj else (doc_obj.hospital if doc_obj else None) or "Clinic / Telemedicine"
        slot_display = f"{slot.date} {slot.start_time}-{slot.end_time}"

        if pat_user:
            db.add(Notification(
                user_id=pat_user.id,
                recipient_user_id=pat_user.id,
                recipient_role="patient",
                title="Appointment Confirmed",
                message=f"Your appointment {new_apt.appointment_uid} with Dr. {doc_name} at {branch_name} is confirmed for {slot_display}.",
                priority="Normal",
                category="Appointment",
                type="success",
                source_module="appointments",
                entity_uid=str(new_apt.appointment_uid),
                channels_supported=["in-app", "email"],
            ))
        if doc_user:
            db.add(Notification(
                user_id=doc_user.id,
                recipient_user_id=doc_user.id,
                recipient_role="doctor",
                title="New Appointment Scheduled",
                message=f"Appointment {new_apt.appointment_uid} booked for {patient.full_name} ({slot_display}).",
                priority="Normal",
                category="Appointment",
                type="info",
                source_module="appointments",
                entity_uid=str(new_apt.appointment_uid),
                channels_supported=["in-app", "email"],
            ))
        db.commit()

        if pat_user and pat_user.email:
            send_appointment_confirmation_email(
                to_email=pat_user.email,
                recipient_name=patient.full_name,
                appointment_uid=new_apt.appointment_uid,
                doctor_name=doc_name,
                branch_name=branch_name,
                slot_display=slot_display,
                patient_name=patient.full_name,
            )
        if doc_user and doc_user.email:
            send_appointment_confirmation_email(
                to_email=doc_user.email,
                recipient_name=f"Dr. {doc_name}",
                appointment_uid=new_apt.appointment_uid,
                doctor_name=doc_name,
                branch_name=branch_name,
                slot_display=slot_display,
                patient_name=patient.full_name,
            )
    except Exception:
        pass
    
    loc_details = appointment_location_details(db, new_apt)
    return {
        "id": new_apt.appointment_uid,
        "appointment_uid": new_apt.appointment_uid,
        "token": new_apt.token_number or f"TKN-{new_apt.id}",
        "status": new_apt.status,
        "date": slot.date.isoformat() if slot and slot.date else req.date,
        "start_time": slot.start_time if slot else req.time,
        "hospital_name": loc_details["location"].get("location_name"),
        "branch_name": loc_details["location"].get("branch_name"),
        "department_name": loc_details["location"].get("department_name"),
        **loc_details,
        "message": "Appointment successfully booked."
    }


class LocationChangeDecision(BaseModel):
    decision: str = "confirm"  # confirm | cancel


@router.post("/appointments/{appointment_uid}/confirm-location-change")
def confirm_appointment_location_change(
    appointment_uid: str,
    payload: LocationChangeDecision,
    db: Session = Depends(get_db),
    patient: Patient = Depends(get_active_patient),
):
    from services.location_service import apply_appointment_location_snapshot, appointment_location_details

    apt = db.query(Appointment).filter(
        Appointment.appointment_uid == appointment_uid,
        Appointment.patient_id == patient.id,
        Appointment.is_deleted.is_(False),
    ).with_for_update().first()
    if not apt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if apt.location_change_status != "PENDING_CONFIRMATION":
        raise HTTPException(status_code=409, detail="This appointment does not have a pending location change")

    decision = (payload.decision or "").strip().lower()
    if decision == "cancel":
        slot = db.query(AppointmentSlot).filter(AppointmentSlot.id == apt.slot_id).with_for_update().first()
        apt.status = "Cancelled"
        apt.location_change_status = "CANCELLED_BY_PATIENT"
        if slot and slot.status == "BOOKED":
            slot.status = "AVAILABLE"
        db.commit()
        return {"status": "Cancelled", "message": "Appointment cancelled due to consultation location change."}

    if decision != "confirm":
        raise HTTPException(status_code=422, detail="Decision must be 'confirm' or 'cancel'")

    apply_appointment_location_snapshot(db, apt)
    apt.location_change_status = "CONFIRMED"
    apt.location_confirmed_at = datetime.utcnow()
    apt.location_change_notice = None
    db.commit()
    db.refresh(apt)
    return {
        "status": apt.status,
        "location_change_status": apt.location_change_status,
        **appointment_location_details(db, apt),
        "message": "Updated consultation location confirmed.",
    }

# --- Records ---

@router.get("/records", response_model=List[MedicalRecordPublic])
def get_records(
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    patient: Patient = Depends(get_active_patient)
):
    from routers.auth import _medical_record_public
    
    query = db.query(MedicalRecord).filter(MedicalRecord.patient_id == patient.id)
    
    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query = query.join(Patient, MedicalRecord.patient_id == Patient.id).filter(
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
        
    records = query.order_by(MedicalRecord.uploaded_at.desc()).all()
    
    log_privacy_event(db, actor_id=patient.user_id, actor_role="patient", resource="patient",
                      resource_id=patient.id, action="medical_record_read")
    return [_medical_record_public(r, include_qr=True) for r in records]

# --- Prescriptions ---

@router.get("/prescriptions", response_model=list[PrescriptionDetailResponse])
def get_prescriptions(db: Session = Depends(get_db), patient: Patient = Depends(get_active_patient)):
    prescriptions = db.query(Prescription).options(
        joinedload(Prescription.doctor), selectinload(Prescription.medicines),
    ).filter(
        Prescription.patient_id == patient.id, Prescription.deleted_at.is_(None),
    ).order_by(Prescription.created_at.desc()).all()
    response = []
    for prescription in prescriptions:
        doctor = prescription.doctor
        details = PrescriptionDetailResponse.model_validate(prescription)
        details.patient_name = patient.full_name or ""
        details.patient_uid = patient.patient_uid or ""
        if doctor:
            details.doctor_name = doctor.full_name or ""
            details.doctor_specialization = doctor.specialization
            details.doctor_hospital = doctor.hospital or ""
            details.doctor_phone = doctor.phone or ""
            details.doctor_signature_url = signature_data_uri(doctor.signature_image_url)
        response.append(details)
    log_privacy_event(db, actor_id=patient.user_id, actor_role="patient", resource="patient",
                      resource_id=patient.id, action="prescription_read")
    return response


# --- Notifications ---

@router.get("/notifications")
def get_notifications(db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    return db.query(Notification).filter(Notification.user_id == current_user.id).order_by(Notification.created_at.desc()).all()

@router.get("/notifications/unread-count")
def get_unread_count(db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    count = db.query(Notification).filter(Notification.user_id == current_user.id, Notification.is_read == False).count()
    return {"count": count}

@router.put("/notifications/{id}/read")
def mark_read(id: int, db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    notification = db.query(Notification).filter(Notification.id == id, Notification.user_id == current_user.id).first()
    if notification:
        notification.is_read = True
        db.commit()
    return {"success": True}

@router.put("/notifications/read-all")
def mark_all_read(db: Session = Depends(get_db), current_user: User = Depends(require_patient)):
    db.query(Notification).filter(Notification.user_id == current_user.id, Notification.is_read == False).update({"is_read": True})
    db.commit()
    return {"success": True}
