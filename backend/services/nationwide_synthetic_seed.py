"""
Idempotent nationwide synthetic healthcare ecosystem seeder for Vritan staging.

Seeds interconnected synthetic facilities, clinicians, patients, appointments,
prescriptions, diagnostic lab orders, pharmacy inventories/dispenses, and
government health authorities across major Indian cities without touching real
accounts, pending registrations, or Firebase identities.
"""

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
import secrets
from typing import Optional

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from database import Base

from appointment_models import (
    Appointment,
    AppointmentSlot,
    DoctorAvailability,
    DoctorProfile,
)
from lab_models import (
    BranchLaboratoryAffiliation,
    DiagnosticAssignment,
    DiagnosticResultVersion,
    LabOrder,
    LabOrderItem,
)
from models import (
    AccessRequest,
    Doctor,
    GovernmentAuthority,
    LabTechnician,
    Laboratory,
    MedicalRecord,
    Patient,
    Prescription,
    PrescriptionMedicine,
    User,
    VerificationState,
)
from notification_models import Notification
from org_models import (
    Branch,
    BranchDoctorAffiliation,
    Department,
    EmploymentType,
    Organization,
    OrganizationEmployeeAssignment,
    OrganizationMembership,
    StaffRole,
)
from pharmacy_models import (
    Pharmacy,
    PharmacyDispenseReceipt,
    PharmacyInventoryBatch,
    PharmacyOrder,
    PharmacyOrderItem,
    PharmacyPrescriptionOrder,
)
from security import hash_password
from services.email_service import add_allowed_recipient
from services.provider_budget import ensure_provider_tables


NATIONWIDE_HUBS = [
    {
        "city": "Bhimavaram",
        "state": "Andhra Pradesh",
        "district": "West Godavari",
        "pincode": "534201",
        "lat": "16.5449",
        "lng": "81.5212",
        "org_uid": "VR-SYN-HOSP-BHV",
        "org_name": "Godavari Delta Multispeciality Hospital",
        "org_email": "hosp.bhimavaram@demo.vritan.internal",
        "branch_admin_email": "branch.bhimavaram@demo.vritan.internal",
        "doc_email": "dr.srinivas.bhv@demo.vritan.internal",
        "doc_name": "Srinivas Raju Kalidindi",
        "doc_uid": "VR-SYN-DOC-BHV",
        "doc_license": "APMC-SYN-21001",
        "specialization": "Cardiology",
        "department": "Cardiology",
        "pharmacy_uid": "VR-SYN-PHAR-BHV",
        "pharmacy_name": "Godavari MedPlus Synthetic Pharmacy",
        "pharmacy_license": "AP-DL-SYN-2101",
        "pharmacy_email": "pharmacy.bhimavaram@demo.vritan.internal",
        "lab_uid": "VR-SYN-LAB-BHV",
        "lab_name": "Delta Diagnostics Bhimavaram",
        "lab_license": "AP-LAB-SYN-2101",
        "lab_email": "lab.bhimavaram@demo.vritan.internal",
        "patient_uid": "VR-SYN-PAT-BHV",
        "patient_name": "Ananya Devi Namburi",
        "patient_phone": "+919000100101",
        "diagnosis": "Essential Hypertension",
        "symptoms": "Mild headache and elevated blood pressure readings",
        "medicines": [("Amlodipine", "5 mg", "5mg", "Once daily", "After breakfast", 30)],
        "lab_test": ("Biochemistry", "Lipid Profile"),
    },
    {
        "city": "Vijayawada",
        "state": "Andhra Pradesh",
        "district": "NTR",
        "pincode": "520010",
        "lat": "16.5062",
        "lng": "80.6480",
        "org_uid": "VR-SYN-HOSP-VJA",
        "org_name": "Krishna River Medical Institute",
        "org_email": "hosp.vijayawada@demo.vritan.internal",
        "branch_admin_email": "branch.vijayawada@demo.vritan.internal",
        "doc_email": "dr.kavitha.vja@demo.vritan.internal",
        "doc_name": "Kavitha Chowdary",
        "doc_uid": "VR-SYN-DOC-VJA",
        "doc_license": "APMC-SYN-21002",
        "specialization": "Endocrinology",
        "department": "Endocrinology",
        "pharmacy_uid": "VR-SYN-PHAR-VJA",
        "pharmacy_name": "Benz Circle Apollo Synthetic Pharmacy",
        "pharmacy_license": "AP-DL-SYN-2102",
        "pharmacy_email": "pharmacy.vijayawada@demo.vritan.internal",
        "lab_uid": "VR-SYN-LAB-VJA",
        "lab_name": "Krishna Clinical Reference Lab",
        "lab_license": "AP-LAB-SYN-2102",
        "lab_email": "lab.vijayawada@demo.vritan.internal",
        "patient_uid": "VR-SYN-PAT-VJA",
        "patient_name": "Venkata Sai Prasad",
        "patient_phone": "+919000100102",
        "diagnosis": "Type 2 Diabetes Mellitus",
        "symptoms": "Fatigue and elevated fasting blood glucose",
        "medicines": [("Metformin", "500 mg", "500mg", "Twice daily", "After meals", 30)],
        "lab_test": ("Biochemistry", "HbA1c (Glycated Hemoglobin)"),
    },
    {
        "city": "Hyderabad",
        "state": "Telangana",
        "district": "Hyderabad",
        "pincode": "500034",
        "lat": "17.4126",
        "lng": "78.4398",
        "org_uid": "VR-SYN-HOSP-HYD",
        "org_name": "Deccan Jubilee Tertiary Care",
        "org_email": "hosp.hyderabad@demo.vritan.internal",
        "branch_admin_email": "branch.hyderabad@demo.vritan.internal",
        "doc_email": "dr.arjun.hyd@demo.vritan.internal",
        "doc_name": "Arjun Reddy Deshmukh",
        "doc_uid": "VR-SYN-DOC-HYD",
        "doc_license": "TSMC-SYN-31001",
        "specialization": "General Medicine",
        "department": "General Medicine",
        "pharmacy_uid": "VR-SYN-PHAR-HYD",
        "pharmacy_name": "Banjara Hills Wellness Pharmacy",
        "pharmacy_license": "TS-DL-SYN-3101",
        "pharmacy_email": "pharmacy.hyderabad@demo.vritan.internal",
        "lab_uid": "VR-SYN-LAB-HYD",
        "lab_name": "Deccan NABL Central Diagnostics",
        "lab_license": "TS-LAB-SYN-3101",
        "lab_email": "lab.hyderabad@demo.vritan.internal",
        "patient_uid": "VR-SYN-PAT-HYD",
        "patient_name": "Meghana Rao",
        "patient_phone": "+919000100103",
        "diagnosis": "Seasonal Viral Upper Respiratory Infection",
        "symptoms": "Fever, sore throat, and mild cough for 3 days",
        "medicines": [("Paracetamol", "650 mg", "650mg", "TID SOS", "After food", 5)],
        "lab_test": ("Hematology", "Complete Blood Count (CBC)"),
    },
    {
        "city": "Bengaluru",
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "pincode": "560038",
        "lat": "12.9784",
        "lng": "77.6408",
        "org_uid": "VR-SYN-HOSP-BLR",
        "org_name": "Indiranagar Heritage Health City",
        "org_email": "hosp.bengaluru@demo.vritan.internal",
        "branch_admin_email": "branch.bengaluru@demo.vritan.internal",
        "doc_email": "dr.deepa.blr@demo.vritan.internal",
        "doc_name": "Deepa Kulkarni",
        "doc_uid": "VR-SYN-DOC-BLR",
        "doc_license": "KMC-SYN-41001",
        "specialization": "Pulmonology",
        "department": "Pulmonology",
        "pharmacy_uid": "VR-SYN-PHAR-BLR",
        "pharmacy_name": "Indiranagar Care Rx Pharmacy",
        "pharmacy_license": "KA-DL-SYN-4101",
        "pharmacy_email": "pharmacy.bengaluru@demo.vritan.internal",
        "lab_uid": "VR-SYN-LAB-BLR",
        "lab_name": "Bengaluru Precision Diagnostics",
        "lab_license": "KA-LAB-SYN-4101",
        "lab_email": "lab.bengaluru@demo.vritan.internal",
        "patient_uid": "VR-SYN-PAT-BLR",
        "patient_name": "Karthik Hegde",
        "patient_phone": "+919000100104",
        "diagnosis": "Allergic Rhinitis and Mild Bronchitis",
        "symptoms": "Morning nasal congestion and wheezing",
        "medicines": [("Montelukast + Levocetirizine", "10 mg", "10mg", "Once nightly", "Before sleep", 14)],
        "lab_test": ("Immunology", "Total IgE & Eosinophil Count"),
    },
    {
        "city": "Mumbai",
        "state": "Maharashtra",
        "district": "Mumbai Suburban",
        "pincode": "400050",
        "lat": "19.0596",
        "lng": "72.8295",
        "org_uid": "VR-SYN-HOSP-BOM",
        "org_name": "Bandra West Coastal Medical Centre",
        "org_email": "hosp.mumbai@demo.vritan.internal",
        "branch_admin_email": "branch.mumbai@demo.vritan.internal",
        "doc_email": "dr.rohan.bom@demo.vritan.internal",
        "doc_name": "Rohan Deshmukh",
        "doc_uid": "VR-SYN-DOC-BOM",
        "doc_license": "MMC-SYN-51001",
        "specialization": "Orthopedics",
        "department": "Orthopedics",
        "pharmacy_uid": "VR-SYN-PHAR-BOM",
        "pharmacy_name": "Bandra Marine Chemists",
        "pharmacy_license": "MH-DL-SYN-5101",
        "pharmacy_email": "pharmacy.mumbai@demo.vritan.internal",
        "lab_uid": "VR-SYN-LAB-BOM",
        "lab_name": "Konkan Metropolis Synthetic Lab",
        "lab_license": "MH-LAB-SYN-5101",
        "lab_email": "lab.mumbai@demo.vritan.internal",
        "patient_uid": "VR-SYN-PAT-BOM",
        "patient_name": "Sneha Patil",
        "patient_phone": "+919000100105",
        "diagnosis": "Vitamin D Deficiency and Lumbar Strain",
        "symptoms": "Lower back stiffness and fatigue",
        "medicines": [("Cholecalciferol", "60000 IU", "60000IU", "Once weekly", "After lunch", 8)],
        "lab_test": ("Biochemistry", "25-Hydroxy Vitamin D"),
    },
    {
        "city": "New Delhi",
        "state": "Delhi",
        "district": "South Delhi",
        "pincode": "110029",
        "lat": "28.5672",
        "lng": "77.2100",
        "org_uid": "VR-SYN-HOSP-DEL",
        "org_name": "Indraprastha Apex Research Hospital",
        "org_email": "hosp.delhi@demo.vritan.internal",
        "branch_admin_email": "branch.delhi@demo.vritan.internal",
        "doc_email": "dr.neha.del@demo.vritan.internal",
        "doc_name": "Neha Kapoor",
        "doc_uid": "VR-SYN-DOC-DEL",
        "doc_license": "DMC-SYN-61001",
        "specialization": "Pediatrics",
        "department": "Pediatrics",
        "pharmacy_uid": "VR-SYN-PHAR-DEL",
        "pharmacy_name": "Safdarjung Ethical Pharmacy",
        "pharmacy_license": "DL-DL-SYN-6101",
        "pharmacy_email": "pharmacy.delhi@demo.vritan.internal",
        "lab_uid": "VR-SYN-LAB-DEL",
        "lab_name": "Capital Public Reference Diagnostics",
        "lab_license": "DL-LAB-SYN-6101",
        "lab_email": "lab.delhi@demo.vritan.internal",
        "patient_uid": "VR-SYN-PAT-DEL",
        "patient_name": "Aarav Sharma",
        "patient_phone": "+919000100106",
        "diagnosis": "Acute Gastroenteritis (Recovering)",
        "symptoms": "Mild dehydration, resolved nausea",
        "medicines": [("ORS Electrolyte Sachets", "21 g", "21g", "As needed", "Diluted in water", 5)],
        "lab_test": ("Electrolytes", "Serum Electrolytes Panel"),
    },
    {
        "city": "Chennai",
        "state": "Tamil Nadu",
        "district": "Chennai",
        "pincode": "600006",
        "lat": "13.0604",
        "lng": "80.2496",
        "org_uid": "VR-SYN-HOSP-MAA",
        "org_name": "Coromandel Heart & Multispeciality Centre",
        "org_email": "hosp.chennai@demo.vritan.internal",
        "branch_admin_email": "branch.chennai@demo.vritan.internal",
        "doc_email": "dr.subramanian.maa@demo.vritan.internal",
        "doc_name": "Subramanian Natarajan",
        "doc_uid": "VR-SYN-DOC-MAA",
        "doc_license": "TNMC-SYN-71001",
        "specialization": "Dermatology",
        "department": "Dermatology",
        "pharmacy_uid": "VR-SYN-PHAR-MAA",
        "pharmacy_name": "Greams Road Clinical Pharmacy",
        "pharmacy_license": "TN-DL-SYN-7101",
        "pharmacy_email": "pharmacy.chennai@demo.vritan.internal",
        "lab_uid": "VR-SYN-LAB-MAA",
        "lab_name": "Coromandel Pathology Diagnostics",
        "lab_license": "TN-LAB-SYN-7101",
        "lab_email": "lab.chennai@demo.vritan.internal",
        "patient_uid": "VR-SYN-PAT-MAA",
        "patient_name": "Priya Sundaram",
        "patient_phone": "+919000100107",
        "diagnosis": "Mild Eczematous Dermatitis",
        "symptoms": "Dry itchy patches on forearms",
        "medicines": [("Hydrocortisone Cream 1%", "15 g", "15g", "Twice daily", "Topical thin layer", 10)],
        "lab_test": ("Immunology", "ESR & CRP Inflammatory Screen"),
    },
]


def _get_or_create_user(
    db: Session,
    *,
    email: str,
    role: str,
    password_hash: str,
    phone_number: Optional[str] = None,
    vritan_id: Optional[str] = None,
    verification_status: str = VerificationState.APPROVED.value,
) -> tuple[User, bool]:
    existing = db.query(User).filter(User.email == email).first()
    if existing:
        return existing, False
    u = User(
        email=email,
        role=role,
        password=password_hash,
        phone_number=phone_number,
        vritan_id=vritan_id,
        verification_status=verification_status,
    )
    db.add(u)
    db.flush()
    return u, True


def seed_nationwide_ecosystem(db: Session, *, demo_password: Optional[str] = None) -> dict:
    """
    Idempotently populate nationwide synthetic hospitals, doctors, pharmacies, labs,
    patients, appointments, prescriptions, medical records, consent requests,
    and government analytics data. Never removes or modifies existing accounts.
    """
    ensure_provider_tables(db.connection())

    # Provision optional Phase 5 & pharmacy fulfillment tables safely in isolated local SQLite staging
    # so pharmacy dispensing and diagnostic workflows run cleanly without modifying existing tables.
    if db.get_bind().dialect.name == "sqlite" and os.getenv("VRITAN_MANUAL_SQLITE"):
        optional_models = [
            PharmacyPrescriptionOrder.__table__,
            PharmacyInventoryBatch.__table__,
            PharmacyDispenseReceipt.__table__,
            DiagnosticAssignment.__table__,
            DiagnosticResultVersion.__table__,
            BranchLaboratoryAffiliation.__table__,
        ]
        Base.metadata.create_all(bind=db.get_bind(), tables=optional_models, checkfirst=True)

    inspector = inspect(db.connection())
    has_pharmacy_batches = inspector.has_table(PharmacyInventoryBatch.__tablename__)
    has_branch_labs = inspector.has_table(BranchLaboratoryAffiliation.__tablename__)
    has_diag_assign = inspector.has_table(DiagnosticAssignment.__tablename__)
    has_diag_versions = inspector.has_table(DiagnosticResultVersion.__tablename__)

    # Preserve owner's existing pending registration email in the staging authorized test recipient allowlist
    try:
        owner_pending = db.query(User).filter(
            User.verification_status == VerificationState.PENDING_EMAIL_VERIFICATION.value,
            User.email.isnot(None),
        ).all()
        for pu in owner_pending:
            em = (pu.email or "").strip().lower()
            if em and not em.endswith(".invalid") and "@demo.vritan.internal" not in em:
                add_allowed_recipient(em, label=f"Existing pending {pu.role}", added_by="staging_seed")
    except Exception:
        pass

    raw_pw = demo_password or os.getenv("VRITAN_SYNTHETIC_DEMO_PASSWORD") or f"VritanDemo!{secrets.token_hex(4)}"
    pw_hash = hash_password(raw_pw)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    today = date.today()

    created_counts = {
        "hospitals": 0,
        "branches": 0,
        "doctors": 0,
        "pharmacies": 0,
        "labs": 0,
        "patients": 0,
        "appointments": 0,
        "prescriptions": 0,
        "medical_records": 0,
        "lab_orders": 0,
        "government_authorities": 0,
    }

    for idx, hub in enumerate(NATIONWIDE_HUBS):
        # 1. Hospital Organization & Admin
        hosp_user, _ = _get_or_create_user(
            db,
            email=hub["org_email"],
            role="hospital_admin",
            password_hash=pw_hash,
            vritan_id=hub["org_uid"],
        )
        org = db.query(Organization).filter(Organization.vritan_id == hub["org_uid"]).first()
        if not org:
            org = Organization(
                vritan_id=hub["org_uid"],
                name=hub["org_name"],
                registration_number=f"REG-SYN-{202600 + idx}",
                organization_type="HOSPITAL",
                official_email=hub["org_email"],
                email=hub["org_email"],
                address=f"Medical Corridor, {hub['city']}",
                city=hub["city"],
                district=hub["district"],
                state=hub["state"],
                country="India",
                pincode=hub["pincode"],
                representative_name=f"{hub['city']} Hospital Administrator",
                verification_status=VerificationState.APPROVED.value,
                status="ACTIVE",
                is_active=True,
            )
            db.add(org)
            db.flush()
            created_counts["hospitals"] += 1

        if not db.query(OrganizationMembership).filter_by(organization_id=org.id, user_id=hosp_user.id).first():
            db.add(OrganizationMembership(organization_id=org.id, user_id=hosp_user.id, role="admin", status="ACTIVE"))

        # 2. Branch + Branch Admin + Department
        branch = db.query(Branch).filter(Branch.organization_id == org.id, Branch.is_default.is_(True)).first()
        if not branch:
            branch = Branch(
                organization_id=org.id,
                name=f"{hub['org_name']} - {hub['city']} Main",
                address=f"Central Avenue, {hub['city']}, {hub['state']} {hub['pincode']}",
                city=hub["city"],
                district=hub["district"],
                state=hub["state"],
                pincode=hub["pincode"],
                landmark=f"Near {hub['city']} Central Medical Junction",
                latitude=hub["lat"],
                longitude=hub["lng"],
                location_verified=True,
                location_verification_status="VERIFIED",
                location_updated_at=now,
                email=hub["branch_admin_email"],
                admin_name=f"{hub['city']} Branch Coordinator",
                admin_email=hub["branch_admin_email"],
                verification_status=VerificationState.APPROVED.value,
                email_verified=True,
                super_admin_approved=True,
                status="ACTIVE",
                is_active=True,
                is_default=True,
            )
            db.add(branch)
            db.flush()
            created_counts["branches"] += 1

        b_admin_user, _ = _get_or_create_user(
            db,
            email=hub["branch_admin_email"],
            role="branch_admin",
            password_hash=pw_hash,
            vritan_id=f"VR-SYN-BA-{idx+1:03d}",
        )
        if not db.query(OrganizationMembership).filter_by(organization_id=org.id, user_id=b_admin_user.id).first():
            db.add(OrganizationMembership(organization_id=org.id, branch_id=branch.id, user_id=b_admin_user.id, role="branch_admin", status="ACTIVE"))

        dept = db.query(Department).filter(Department.branch_id == branch.id, Department.name == hub["department"]).first()
        if not dept:
            dept = Department(branch_id=branch.id, name=hub["department"], description=f"{hub['department']} Department", is_active=True)
            db.add(dept)
            db.flush()

        # 3. Doctor + Affiliation + Schedule Slots
        doc_user, _ = _get_or_create_user(
            db,
            email=hub["doc_email"],
            role="doctor",
            password_hash=pw_hash,
            phone_number=f"98000010{idx:02d}",
            vritan_id=hub["doc_uid"],
        )
        doc = db.query(Doctor).filter(Doctor.user_id == doc_user.id).first()
        if not doc:
            doc = Doctor(
                user_id=doc_user.id,
                vritan_id=hub["doc_uid"],
                full_name=hub["doc_name"],
                email=hub["doc_email"],
                phone=f"98000010{idx:02d}",
                hospital=org.name,
                hospital_vritan_id=org.vritan_id,
                hospital_registered=True,
                medical_license_number=hub["doc_license"],
                specialization=hub["specialization"],
                years_of_experience=8 + idx,
                qualification="MBBS, MD",
                clinic_name=org.name,
                clinic_address=branch.address,
                clinic_city=hub["city"],
                clinic_state=hub["state"],
                clinic_district=hub["district"],
                clinic_pin_code=hub["pincode"],
                consultation_modes="In-person, Telemedicine",
                practice_type="Hospital / Healthcare Organization",
                is_verified=True,
                verification_status=VerificationState.APPROVED.value,
            )
            db.add(doc)
            db.flush()
            created_counts["doctors"] += 1

        if not db.query(OrganizationMembership).filter_by(organization_id=org.id, user_id=doc_user.id).first():
            db.add(OrganizationMembership(organization_id=org.id, user_id=doc_user.id, role="doctor", status="ACTIVE"))
        if not db.query(OrganizationEmployeeAssignment).filter_by(organization_id=org.id, branch_id=branch.id, user_id=doc_user.id).first():
            db.add(OrganizationEmployeeAssignment(
                organization_id=org.id, branch_id=branch.id, department_id=dept.id,
                user_id=doc_user.id, role=StaffRole.DOCTOR, designation="Senior Consultant",
                employment_type=EmploymentType.EMPLOYED, status="ACTIVE",
            ))
        if not db.query(BranchDoctorAffiliation).filter_by(branch_id=branch.id, doctor_id=doc_user.id).first():
            db.add(BranchDoctorAffiliation(branch_id=branch.id, doctor_id=doc_user.id, department_id=dept.id, status="ACTIVE"))
        if not db.query(DoctorProfile).filter_by(doctor_id=doc_user.id).first():
            db.add(DoctorProfile(doctor_id=doc_user.id, department_id=dept.id, consultation_fee=float(500 + idx * 50), qualification="MBBS, MD", rating=4.7))
        if not db.query(DoctorAvailability).filter_by(doctor_id=doc_user.id, branch_id=branch.id).first():
            for wd in range(0, 6):
                db.add(DoctorAvailability(doctor_id=doc_user.id, branch_id=branch.id, day_of_week=wd, start_time="09:00", end_time="17:00", slot_duration_minutes=30))

        # Seed upcoming bookable AppointmentSlots across the next 3 days
        first_slot = None
        for day_offset in range(0, 3):
            s_date = today + timedelta(days=day_offset)
            for s_start, s_end in (("10:00", "10:30"), ("11:00", "11:30"), ("15:00", "15:30")):
                slot = db.query(AppointmentSlot).filter_by(
                    doctor_id=doc_user.id, branch_id=branch.id, date=s_date, start_time=s_start
                ).first()
                if not slot:
                    slot = AppointmentSlot(
                        doctor_id=doc_user.id,
                        branch_id=branch.id,
                        date=s_date,
                        start_time=s_start,
                        end_time=s_end,
                        status="AVAILABLE",
                    )
                    db.add(slot)
                    db.flush()
                if first_slot is None and day_offset == 1 and s_start == "10:00":
                    first_slot = slot

        # 4. Pharmacy + Inventory Batch
        phar_user, _ = _get_or_create_user(
            db,
            email=hub["pharmacy_email"],
            role="pharmacist",
            password_hash=pw_hash,
            vritan_id=hub["pharmacy_uid"],
        )
        pharmacy = db.query(Pharmacy).filter(Pharmacy.vritan_id == hub["pharmacy_uid"]).first()
        if not pharmacy:
            pharmacy = Pharmacy(
                user_id=phar_user.id,
                vritan_id=hub["pharmacy_uid"],
                name=hub["pharmacy_name"],
                drug_license_number=hub["pharmacy_license"],
                license_number=hub["pharmacy_license"],
                official_email=hub["pharmacy_email"],
                address=f"Hospital Gate, {hub['city']}",
                city=hub["city"],
                state=hub["state"],
                district=hub["district"],
                pincode=hub["pincode"],
                landmark=f"Opposite {hub['org_name']}",
                latitude=hub["lat"],
                longitude=hub["lng"],
                location_verified=True,
                location_updated_at=now,
                verification_status=VerificationState.APPROVED.value,
                is_active=True,
                home_delivery=True,
            )
            db.add(pharmacy)
            db.flush()
            created_counts["pharmacies"] += 1

        if has_pharmacy_batches:
            for med_name, strength, pkey, _, _, qty in hub["medicines"]:
                batch_no = f"SYN-B-{idx+1:02d}"
                prod_key = hashlib.sha256(f"{med_name.lower()}:{pkey.lower()}".encode()).hexdigest()
                if not db.query(PharmacyInventoryBatch).filter_by(pharmacy_id=pharmacy.id, product_key=prod_key, batch_number=batch_no).first():
                    db.add(PharmacyInventoryBatch(
                        pharmacy_id=pharmacy.id,
                        product_key=prod_key,
                        medicine_name=med_name,
                        strength=strength,
                        batch_number=batch_no,
                        expires_on=today + timedelta(days=365),
                        received_quantity=200,
                        quantity_on_hand=max(120, 200 - qty),
                    ))

        # 5. Laboratory + Lab Technician + Affiliations
        lab = db.query(Laboratory).filter(Laboratory.vritan_id == hub["lab_uid"]).first()
        if not lab:
            lab = Laboratory(
                vritan_id=hub["lab_uid"],
                name=hub["lab_name"],
                license_number=hub["lab_license"],
                address=f"{hub['city']}, {hub['state']}",
                city=hub["city"],
                district=hub["district"],
                state=hub["state"],
                pincode=hub["pincode"],
                landmark=f"Adjacent to {hub['org_name']}",
                latitude=hub["lat"],
                longitude=hub["lng"],
                location_verified=True,
                location_updated_at=now,
                verification_status=VerificationState.APPROVED.value,
                is_active=True,
            )
            db.add(lab)
            db.flush()
            created_counts["labs"] += 1

        lab_user, _ = _get_or_create_user(
            db,
            email=hub["lab_email"],
            role="lab_tech",
            password_hash=pw_hash,
            vritan_id=f"VR-SYN-LT-{idx+1:03d}",
        )
        if not db.query(LabTechnician).filter_by(user_id=lab_user.id).first():
            db.add(LabTechnician(
                user_id=lab_user.id,
                laboratory_id=lab.id,
                full_name=f"{hub['city']} Lead Lab Technician",
                employee_id=f"SYN-LAB-{idx+101}",
                email=hub["lab_email"],
                is_active=True,
            ))
        if has_branch_labs and not db.query(BranchLaboratoryAffiliation).filter_by(branch_id=branch.id, laboratory_id=lab.id).first():
            db.add(BranchLaboratoryAffiliation(branch_id=branch.id, laboratory_id=lab.id, status="APPROVED", updated_by=lab_user.id))

        # 6. Synthetic Patient (strictly firebase_uid=None so real Firebase identities stay isolated)
        pat_user, _ = _get_or_create_user(
            db,
            email=f"patient.{hub['city'].lower().replace(' ', '')}@demo.vritan.internal",
            role="patient",
            password_hash=pw_hash,
            phone_number=hub["patient_phone"],
            vritan_id=hub["patient_uid"],
        )
        patient = db.query(Patient).filter(Patient.patient_uid == hub["patient_uid"]).first()
        if not patient:
            patient = Patient(
                user_id=pat_user.id,
                full_name=hub["patient_name"],
                patient_uid=hub["patient_uid"],
                mobile=hub["patient_phone"],
                date_of_birth=date(1995 - idx * 3, 5, 15),
                gender="Female" if idx % 2 == 0 else "Male",
                blood_group=["O+", "A+", "B+", "AB+", "O+", "B-", "A+"][idx % 7],
                city=hub["city"],
                state=hub["state"],
                pin_code=hub["pincode"],
                is_primary=True,
            )
            db.add(patient)
            db.flush()
            created_counts["patients"] += 1

        # Grant doctor-patient consent (AccessRequest approved)
        if not db.query(AccessRequest).filter_by(patient_id=patient.id, doctor_id=doc_user.id).first():
            db.add(AccessRequest(
                patient_id=patient.id,
                doctor_id=doc_user.id,
                status="approved",
                expires_at=now + timedelta(days=30),
            ))

        # 7. Seed Synthetic Appointment (booked), Prescription, MedicalRecord, PharmacyOrder, LabOrder
        existing_apt = db.query(Appointment).filter(Appointment.patient_id == patient.id, Appointment.doctor_id == doc_user.id).first()
        if not existing_apt and first_slot:
            first_slot.status = "BOOKED"
            apt = Appointment(
                appointment_uid=f"SYN-APT-{hub['city'][:3].upper()}-{idx+1:03d}",
                patient_id=patient.id,
                doctor_id=doc_user.id,
                branch_id=branch.id,
                department_id=dept.id,
                slot_id=first_slot.id,
                appointment_type="Hospital",
                consultation_mode="In-person",
                status="Confirmed",
                token_number=f"SYN-{idx+1:03d}",
            )
            from services.location_service import apply_appointment_location_snapshot
            apply_appointment_location_snapshot(db, apt, doctor=doc, branch=branch, department=dept)
            db.add(apt)
            db.flush()
            created_counts["appointments"] += 1
        else:
            apt = existing_apt

        rx_id = f"VR-SYN-RX-{idx+1:04d}"
        rx = db.query(Prescription).filter(Prescription.prescription_id == rx_id).first()
        if not rx:
            rx = Prescription(
                prescription_id=rx_id,
                doctor_id=doc_user.id,
                patient_id=patient.id,
                chief_complaint=hub["symptoms"],
                diagnosis=hub["diagnosis"],
                symptoms=hub["symptoms"],
                doctor_advice=f"Follow up in 14 days at {org.name}",
                status="ACTIVE",
                created_by=doc_user.id,
            )
            db.add(rx)
            db.flush()
            for med_name, strength, _, freq, food, days in hub["medicines"]:
                db.add(PrescriptionMedicine(
                    prescription_id=rx.id,
                    medicine_name=med_name,
                    strength=strength,
                    unit="Tablet",
                    quantity=days,
                    route="Oral",
                    frequency=freq,
                    duration=f"{days} days",
                    food_instruction=food,
                ))
            created_counts["prescriptions"] += 1

            # PharmacyOrder linked to synthetic patient
            p_order = PharmacyOrder(
                appointment_id=apt.id if apt else None,
                patient_id=patient.id,
                doctor_id=doc_user.id,
                source="Digital",
                status="Ready",
            )
            db.add(p_order)
            db.flush()
            for med_name, strength, _, freq, _, days in hub["medicines"]:
                db.add(PharmacyOrderItem(
                    order_id=p_order.id,
                    medicine_name=med_name,
                    strength=strength,
                    frequency=freq,
                    duration_days=days,
                    quantity_prescribed=days,
                    quantity_dispensed=0,
                    availability_status="Available",
                ))

        # Synthetic extracted medical record summary (no external API calls during seeding)
        rec_name = f"synthetic_{hub['city'].lower().replace(' ', '_')}_summary.txt"
        rec = db.query(MedicalRecord).filter_by(patient_id=patient.id, original_filename=rec_name).first()
        if not rec:
            rec = MedicalRecord(
                patient_id=patient.id,
                record_type="report",
                file_url=f"/uploads/synthetic_seed_{idx+1}.txt",
                original_filename=rec_name,
                uploaded_by=pat_user.id,
                notes=f"Synthetic nationwide dataset baseline summary ({hub['city']})",
                extracted_text=f"Clinical assessment: {hub['diagnosis']}. Symptoms: {hub['symptoms']}.",
                cleaned_text=f"Assessment: {hub['diagnosis']}.",
                detected_medicines=json.dumps([{"name": m[0], "dosage": m[1], "frequency": m[3]} for m in hub["medicines"]]),
                probable_conditions=json.dumps([hub["diagnosis"]]),
                ai_structured_data=json.dumps({"diagnosis": hub["diagnosis"], "hospital": org.name}),
                confidence_score=94.0,
                ai_summary=f"Synthetic summary: {hub['diagnosis']} managed at {org.name}, {hub['city']}.",
                document_type="clinical_summary",
                classification_confidence=95.0,
                ai_status="AI_PROCESSED",
                condition=hub["diagnosis"],
                verification_status="verified",
                schema_validation_passed=True,
                laboratory_id=lab.id,
            )
            db.add(rec)
            db.flush()
            created_counts["medical_records"] += 1

        # Diagnostic Lab Order
        if has_diag_assign and not db.query(DiagnosticAssignment).filter_by(doctor_id=doc_user.id, request_id=f"SYN-LAB-REQ-{idx+1:04d}").first():
            l_order = LabOrder(
                appointment_id=apt.id if apt else None,
                patient_id=patient.id,
                doctor_id=doc_user.id,
                status="Completed" if idx % 2 == 0 else "Ordered",
                priority="Routine",
                notes=f"Baseline panel for {hub['diagnosis']}",
            )
            db.add(l_order)
            db.flush()
            cat, tname = hub["lab_test"]
            db.add(LabOrderItem(order_id=l_order.id, category=cat, test_name=tname, status=l_order.status))
            assign = DiagnosticAssignment(
                order_id=l_order.id,
                laboratory_id=lab.id,
                doctor_id=doc_user.id,
                organization_id=org.id,
                branch_id=branch.id,
                request_id=f"SYN-LAB-REQ-{idx+1:04d}",
                request_fingerprint=hashlib.sha256(f"SYN-LAB-{idx+1}".encode()).hexdigest(),
                report_id=rec.id if idx % 2 == 0 else None,
            )
            db.add(assign)
            db.flush()
            if has_diag_versions and idx % 2 == 0:
                db.add(DiagnosticResultVersion(
                    order_id=l_order.id,
                    report_id=rec.id,
                    version=1,
                    revision=1,
                    status="Finalized",
                    panels=[{"panel": cat, "test": tname, "value": "Within reference range", "status": "Normal"}],
                    updated_by=lab_user.id,
                    reviewed_by=doc_user.id,
                    finalized_at=now,
                ))
            created_counts["lab_orders"] += 1

    # 8. Seed Government Health Authority Demo Account (anonymized surveillance)
    gov_email = "gov.analytics@demo.vritan.internal"
    gov_user, _ = _get_or_create_user(
        db,
        email=gov_email,
        role="government_authority",
        password_hash=pw_hash,
        vritan_id="VR-SYN-GOV-001",
    )
    if not db.query(GovernmentAuthority).filter_by(user_id=gov_user.id).first():
        db.add(GovernmentAuthority(
            user_id=gov_user.id,
            vritan_id="VR-SYN-GOV-001",
            agency_name="National Digital Health Surveillance Cell (Synthetic Staging)",
            authority_level="National",
            jurisdiction_level="National",
            jurisdiction_region="All India",
            official_email=gov_email,
            authorized_officer_name="Directorate Staging Officer",
            designation="Public Health Informatics Lead",
            verification_status=VerificationState.APPROVED.value,
            is_active=True,
            is_verified=True,
        ))
        created_counts["government_authorities"] += 1

    # Welcome notifications for demo clinicians so dashboard notification bells have real entries
    if created_counts["doctors"] > 0:
        first_doc_user = db.query(User).filter(User.email == NATIONWIDE_HUBS[0]["doc_email"]).first()
        if first_doc_user and not db.query(Notification).filter_by(user_id=first_doc_user.id).first():
            db.add(Notification(
                user_id=first_doc_user.id,
                recipient_user_id=first_doc_user.id,
                recipient_role="doctor",
                title="Staging Clinical Workspace Ready",
                message="Nationwide synthetic healthcare dataset loaded with active patient appointments and consent.",
                priority="Normal",
                category="System",
                type="info",
                source_module="staging_seed",
                channels_supported=["in-app"],
            ))

    from services.medicine_catalog import seed_staging_medicine_catalog
    seed_staging_medicine_catalog(db)

    db.commit()
    return {
        "seeded": True,
        "hubs": len(NATIONWIDE_HUBS),
        "created": created_counts,
        "demo_accounts": [
            {"role": "hospital_admin", "email": "hosp.hyderabad@demo.vritan.internal", "city": "Hyderabad"},
            {"role": "branch_admin", "email": "branch.hyderabad@demo.vritan.internal", "city": "Hyderabad"},
            {"role": "doctor", "email": "dr.srinivas.bhv@demo.vritan.internal", "city": "Bhimavaram"},
            {"role": "doctor", "email": "dr.arjun.hyd@demo.vritan.internal", "city": "Hyderabad"},
            {"role": "pharmacist", "email": "pharmacy.hyderabad@demo.vritan.internal", "city": "Hyderabad"},
            {"role": "lab_tech", "email": "lab.hyderabad@demo.vritan.internal", "city": "Hyderabad"},
            {"role": "government_authority", "email": "gov.analytics@demo.vritan.internal", "city": "All India"},
        ],
    }
