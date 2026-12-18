"""Provision synthetic staging accounts with unique operator-generated passwords."""

import argparse
import json
import os
import re

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import engine
from appointment_models import DoctorAvailability, DoctorProfile
from models import Admin, Doctor, GovernmentAuthority, Laboratory, LabTechnician, MedicineMaster, Patient, User
from org_models import Branch, BranchDoctorAffiliation, Department, Organization, OrganizationMembership
from pharmacy_models import Pharmacy
from security import hash_password
from settings import app_environment, configured_values

PASSWORD_ROLES = ("admin", "doctor", "hospital_admin", "branch_admin", "pharmacist", "lab_tech", "government_authority")
APPROVED = "APPROVED"


def ensure(db, model, key, **values):
    item = db.query(model).filter_by(**key).one_or_none()
    if item is None:
        item = model(**key, **values)
        db.add(item)
        db.flush()
    return item


def seed(db, passwords, phone):
    def password_account(role):
        email = f"{role}@vritan-staging.example.invalid"
        row = db.query(User).filter_by(role=role, email=email).one_or_none()
        if row is None:
            row = ensure(db, User, {"role": role, "email": email}, password=hash_password(passwords[role]),
                         verification_status=APPROVED)
        return row

    admin_email = "admin@vritan-staging.example.invalid"
    if not db.query(Admin.id).filter_by(email=admin_email).first():
        ensure(db, Admin, {"email": admin_email}, password=hash_password(passwords["admin"]), is_active=True)

    patient = ensure(db, User, {"role": "patient", "phone_number": phone.lstrip("+")}, verification_status=APPROVED)
    ensure(db, Patient, {"user_id": patient.id, "is_primary": True}, full_name="Staging Patient",
           patient_uid=f"VR-STG-PAT-{patient.id}", mobile=phone.lstrip("+"))

    hospital = ensure(db, Organization, {"name": "VRITAN Staging Hospital"},
                      vritan_id="VR-HOSP-STAGING", verification_status=APPROVED, status="ACTIVE")
    main_branch = ensure(db, Branch, {"organization_id": hospital.id, "name": "Staging Main"},
                         is_default=True, verification_status=APPROVED, status="ACTIVE", is_active=True)
    ensure(db, Branch, {"organization_id": hospital.id, "name": "Staging Sibling"},
           verification_status=APPROVED, status="ACTIVE", is_active=True)
    department = ensure(db, Department, {"branch_id": main_branch.id, "name": "General Medicine"})
    ensure(db, Organization, {"name": "VRITAN Staging External Hospital"},
           vritan_id="VR-HOSP-STAGING-SECOND", verification_status=APPROVED, status="ACTIVE")
    for login_role, member_role, branch_id in (("hospital_admin", "admin", None),
                                               ("branch_admin", "branch_admin", main_branch.id),
                                               ("doctor", "doctor", main_branch.id)):
        user = password_account(login_role)
        ensure(db, OrganizationMembership, {"organization_id": hospital.id, "user_id": user.id, "role": member_role},
               branch_id=branch_id, status="ACTIVE")

    doctor = password_account("doctor")
    ensure(db, Doctor, {"user_id": doctor.id}, email=doctor.email, full_name="Staging Doctor",
           medical_license_number="VRITAN-SYNTHETIC-DOCTOR", is_verified=True, verification_status=APPROVED,
           hospital_vritan_id=hospital.vritan_id, specialization="General Medicine", vritan_id="VR-DOC-STAGING")
    ensure(db, DoctorProfile, {"doctor_id": doctor.id}, department_id=department.id)
    ensure(db, BranchDoctorAffiliation, {"branch_id": main_branch.id, "doctor_id": doctor.id},
           department_id=department.id, status="ACTIVE")
    for weekday in range(5):
        ensure(db, DoctorAvailability, {"doctor_id": doctor.id, "day_of_week": weekday},
               branch_id=main_branch.id, start_time="09:00", end_time="12:00", slot_duration_minutes=30)

    pharma = password_account("pharmacist")
    ensure(db, Pharmacy, {"user_id": pharma.id}, name="Staging Pharmacy", official_email=pharma.email,
           drug_license_number="VRITAN-SYNTHETIC-PHARMACY", verification_status=APPROVED, vritan_id="VR-PHAR-STAGING")

    lab = ensure(db, Laboratory, {"license_number": "VRITAN-SYNTHETIC-LAB"}, name="Staging Laboratory",
                 verification_status=APPROVED, vritan_id="VR-LAB-STAGING")
    technician = password_account("lab_tech")
    ensure(db, LabTechnician, {"user_id": technician.id}, laboratory_id=lab.id, full_name="Staging Lab Technician",
           email=technician.email, employee_id="VRITAN-SYNTHETIC-TECH")

    government = password_account("government_authority")
    ensure(db, GovernmentAuthority, {"user_id": government.id}, agency_name="Staging Authority",
           authorized_officer_name="Staging Officer", designation="Demo Reviewer", official_email=government.email,
           verification_status=APPROVED, is_verified=True, vritan_id="VR-GOV-STAGING")
    ensure(db, MedicineMaster, {"name": "VRITAN Demonstration Item"}, generic_name="VRITAN Demonstration Item",
           source="synthetic staging fixture")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nationwide", action="store_true",
                        help="Also load the nationwide synthetic healthcare demonstration dataset.")
    args = parser.parse_args()
    if app_environment() != "staging" or engine.url.database != "vritan_staging":
        raise SystemExit("The fixture command only accepts the dedicated staging database.")
    try:
        passwords = json.loads(os.environ["STAGING_SEED_PASSWORDS_JSON"])
        if (not isinstance(passwords, dict) or set(passwords) != set(PASSWORD_ROLES)
                or any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,72}", value) for value in passwords.values())
                or len(set(passwords.values())) != len(PASSWORD_ROLES)):
            raise ValueError
        phone = os.environ["STAGING_SEED_PATIENT_PHONE"]
        if not re.fullmatch(r"\+120255501[0-9]{2}", phone) or phone not in configured_values("STAGING_TEST_PHONES"):
            raise ValueError
    except (ValueError, KeyError):
        raise SystemExit("Supply unique synthetic role passwords and an allowlisted patient fixture number.") from None
    try:
        with engine.connect() as connection:
            if connection.execute(text("SELECT applied FROM vritan_schema_version WHERE version=1")).scalar() != 1:
                raise RuntimeError
            if connection.execute(text("SELECT GET_LOCK('vritan-staging-fixtures', 10)")).scalar() != 1:
                raise RuntimeError
            connection.commit()
            try:
                with Session(connection) as session, session.begin():
                    seed(session, passwords, phone)
                if args.nationwide:
                    from services.nationwide_synthetic_seed import seed_nationwide_ecosystem

                    with Session(connection) as session:
                        summary = seed_nationwide_ecosystem(session)
                        print(f"Nationwide synthetic hubs loaded: {summary.get('hubs', 0)}")
            finally:
                connection.execute(text("SELECT RELEASE_LOCK('vritan-staging-fixtures')"))
    except (RuntimeError, SQLAlchemyError, ValueError):
        raise SystemExit("Fixture creation stopped. Check the migration and existing staging fixture rows.") from None
    print("Synthetic staging accounts are present. Existing passwords were preserved.")
