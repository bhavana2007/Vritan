"""Build linked synthetic stakeholder and clinical fixtures on a caller-owned transaction."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
import json
from random import Random
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, select

from appointment_models import (
    Appointment, AppointmentHistory, AppointmentSlot, DoctorAvailability, DoctorProfile, MedicalTimelineEvent,
)
from appointment_utils import get_current_ist_time
from lab_models import (
    DIAGNOSTIC_REPORT_TYPE, BranchLaboratoryAffiliation, DiagnosticAssignment, LabOrder, LabOrderItem, SampleCollection,
)
from models import AccessRequest, Admin, Doctor, GovernmentAuthority, Laboratory, LabTechnician, MedicalRecord, Patient, User
from notification_models import Notification
from org_models import (
    AuditLog, Branch, BranchDoctorAffiliation, Department, EmploymentType, InvitationStatus, Organization,
    OrganizationEmployeeAssignment, OrganizationInvitation, OrganizationMembership, StaffRole,
)
from pharmacy_models import Pharmacy, PharmacyInventoryBatch, PharmacyOrder, PharmacyPrescriptionOrder
from routers.api.v1 import diagnostic_results, pharmacy
from routers.prescriptions import FinalizePrescriptionRequest, finalize_prescription
from security import hash_password
from services.audit_service import log_privacy_event
from services.prescription_verification import require_verified_pharmacy
from services.synthetic_seed_files import LABEL, TEMPLATES
from services.synthetic_seed_plan import CITIES


SPECIALTIES = (
    "General Medicine", "Cardiology", "Neurology", "Orthopedics", "Dermatology", "Pediatrics", "Gynecology",
    "ENT", "Ophthalmology", "Nephrology", "Gastroenterology", "Pulmonology", "Endocrinology", "Oncology",
    "Psychiatry", "Dentistry",
)
NAMES = (
    ("Ananya", "Meghana", "Kavitha", "Diya", "Lakshmi", "Tara", "Aditi", "Nila"),
    ("Arjun", "Karthik", "Rohan", "Vikram", "Dev", "Nikhil", "Srinivas", "Kabir"),
    ("Kiran", "Sai", "Aman", "Ari", "Ish", "Harsha"),
)
SURNAMES = ("Rao", "Varma", "Patil", "Sen", "Shah", "Menon", "Das", "Naik", "Sharma", "Shetty", "Iyer")
FACILITY_NAMES = ("Silver Banyan", "Indigo Lantern", "Marigold Haven", "Cobalt Grove", "Amber Quill")
MEDICINES = {"Paracetamol": "500 mg", "Cetirizine": "10 mg", "Demo Placebo": "50 mg"}
TESTS = (
    ("Hematology", "Complete Blood Count", "Haemoglobin", 13.4, "g/dL"),
    ("Biochemistry", "Lipid Profile", "Total cholesterol", 168, "mg/dL"),
    ("Biochemistry", "HbA1c", "Haemoglobin A1c", 5.4, "%"),
)
LOGIN_ROLES = ("admin", "hospital_admin", "branch_admin", "doctor", "pharmacist", "lab_tech", "government_authority")


def login_accounts(dataset: str) -> dict[str, str]:
    return {role: f"{role.replace('_', '-')}.{dataset}@example.test" for role in LOGIN_ROLES}


@dataclass
class Region:
    index: int
    city: object
    limits: dict
    counts: Counter = field(default_factory=Counter)
    patients: list = field(default_factory=list)
    doctors: list = field(default_factory=list)
    branches: list = field(default_factory=list)
    pharmacies: list = field(default_factory=list)
    labs: list = field(default_factory=list)
    appointments: list = field(default_factory=list)


class Ecosystem:
    def __init__(self, db, dataset, profile, seed, passwords):
        self.db = db
        self.dataset = dataset
        self.random = Random(seed)
        self.now = get_current_ist_time()
        self.today = self.now.date()
        self.utc = self.now.astimezone(timezone.utc).replace(tzinfo=None)
        self.accounts = login_accounts(dataset)
        self.passwords = passwords
        self.regions = [Region(i, CITIES[i], limits) for i, limits in enumerate(profile.distribution())]

    def uid(self, key):
        return uuid5(NAMESPACE_URL, f"vritan.example.test/{self.dataset}/{key}")

    def identifier(self, key):
        return f"VR-SYN-{self.uid(key).hex.upper()}"

    def email(self, key):
        return f"{key}.{self.dataset}@example.test"

    def user(self, role, key, *, login=False, status="APPROVED"):
        user = User(
            role=role, vritan_id=self.identifier(key), verification_status=status,
            email=self.accounts[role] if login else self.email(key),
            password=hash_password(self.passwords[role]) if login else None,
        )
        self.db.add(user)
        self.db.flush()
        return user

    @staticmethod
    def status(index):
        return {1: "PENDING_ADMIN_APPROVAL", 2: "REJECTED", 3: "SUSPENDED"}.get(index % 19, "APPROVED")

    def name(self, gender, pool=None):
        return f"{self.random.choice(NAMES[gender])} {pool or self.random.choice(SURNAMES)} (Synthetic)"

    def staff(self, org, branch, user, role, *, department=None, employment=EmploymentType.EMPLOYED):
        self.db.add(OrganizationMembership(organization_id=org.id, branch_id=branch.id if branch else None,
                                           user_id=user.id, role=role, status="ACTIVE"))
        if branch:
            declared = {"receptionist": StaffRole.STAFF, "lab_tech": StaffRole.LAB_TECHNICIAN}.get(role)
            self.db.add(OrganizationEmployeeAssignment(
                organization_id=org.id, branch_id=branch.id, user_id=user.id,
                department_id=department.id if department else None,
                role=declared or StaffRole(role), designation=role.replace("_", " ").title(),
                employment_type=employment, status="ACTIVE",
            ))

    def facilities(self, region):
        city, limits, idx = region.city, region.limits, region.index
        address = f"Synthetic Demo Quarter, {city.name}, {city.state}"
        hospitals, all_branches, active_branches = [], [], []
        for i in range(limits["hospitals"]):
            key = f"hospital-{idx}-{i}"
            state = self.status(idx + i) if i else "APPROVED"
            user = self.user("hospital_admin", key, login=idx == i == 0, status=state)
            kind = ("Multispecialty Hospital", "Specialty Hospital", "Regional Health Centre", "Clinic")[i % 4]
            name = f"Synthetic Demo {FACILITY_NAMES[i % len(FACILITY_NAMES)]} {kind} {i + 1}, {city.name} [{self.dataset}]"
            org = Organization(
                vritan_id=user.vritan_id, organization_uid=str(self.uid(f"org-{key}")), name=name,
                legal_name=name, registration_number=self.identifier(f"reg-{key}"), city=city.name,
                district=city.district, state=city.state, country="India", address=address,
                organization_type="HOSPITAL_NETWORK" if i == 0 else "SMALL_HOSPITAL",
                verification_status=state, status="ACTIVE" if state == "APPROVED" else "PENDING",
                is_active=state == "APPROVED", official_email=user.email, email=user.email, created_by=user.id,
            )
            self.db.add(org)
            self.db.flush()
            hospitals.append((org, user))
            self.staff(org, None, user, "admin")
        for i in range(limits["branches"]):
            key = f"branch-{idx}-{i}"
            org, hospital_admin = hospitals[i % len(hospitals)]
            active = org.is_active
            branch = Branch(
                organization_id=org.id, branch_uid=str(self.uid(key)), name=f"Synthetic Demo {'Main' if i < len(hospitals) else 'Outpatient'} Branch {i + 1}",
                address=address, is_default=i < len(hospitals), is_active=active,
                status="ACTIVE" if active else "DOCUMENTS_REQUIRED", verification_status=org.verification_status,
                email_verified=active, super_admin_approved=active, created_by=hospital_admin.id,
            )
            self.db.add(branch)
            self.db.flush()
            all_branches.append((branch, org, hospital_admin))
            if active:
                active_branches.append((branch, org, hospital_admin))
                admin = self.user("branch_admin", key, login=idx == i == 0)
                branch.admin_name, branch.admin_email = "Synthetic Demo Branch Administrator", admin.email
                self.staff(org, branch, admin, "branch_admin")
        region.branches = active_branches
        for j, (branch, org, admin) in enumerate(active_branches):
            for role in ("nurse", "receptionist"):
                key = f"{role}-{idx}-{j}"
                employee = self.user(role, key)
                self.staff(org, branch, employee, role, employment=EmploymentType.CONTRACT)
            self.db.add(OrganizationInvitation(
                organization_id=org.id, branch_id=branch.id, email=self.email(f"invite-{idx}-{j}"),
                role=StaffRole.NURSE, invite_token_hash=sha256(self.uid(f"inv-{idx}-{j}").bytes).hexdigest(),
                status=InvitationStatus.EXPIRED if j % 2 else InvitationStatus.PENDING,
                expires_at=self.utc + timedelta(days=-2 if j % 2 else 14), invited_by_id=admin.id,
                message="Synthetic Demo staffing invitation fixture",
            ))
        for i in range(limits["pharmacies"]):
            key = f"pharmacy-{idx}-{i}"
            state = self.status(idx + i) if i else "APPROVED"
            user = self.user("pharmacist", key, login=idx == i == 0, status=state)
            facility = Pharmacy(
                user_id=user.id, pharmacy_uid=str(self.uid(key)), vritan_id=user.vritan_id,
                name=f"Synthetic Demo {FACILITY_NAMES[i % len(FACILITY_NAMES)]} Pharmacy {i + 1}, {city.name}",
                registered_pharmacist_name=self.name(i % len(NAMES)), drug_license_number=self.identifier(f"lic-{key}"),
                official_email=user.email, city=city.name, district=city.district, state=city.state, address=address,
                verification_status=state, is_active=state == "APPROVED",
            )
            self.db.add(facility)
            self.db.flush()
            if facility.is_active:
                region.pharmacies.append(facility)
                branch, org, _ = active_branches[i % len(active_branches)]
                self.staff(org, branch, user, "pharmacist")
                for name, strength in MEDICINES.items():
                    for variant, quantity, days in (("stock", max(100, limits["pharmacy_transactions"] * 14), 180),
                                                    ("expired", 18, -1), ("empty", 0, 90)):
                        if name == "Demo Placebo" and variant == "stock":
                            continue
                        self.db.add(PharmacyInventoryBatch(
                            pharmacy_id=facility.id, product_key=pharmacy._product_key(name, strength), medicine_name=name,
                            strength=strength, batch_number=f"SYN-{idx}-{i}-{variant}", expires_on=self.today + timedelta(days=days),
                            received_quantity=max(quantity, 18), quantity_on_hand=quantity,
                        ))
        for i in range(limits["laboratories"]):
            key = f"lab-{idx}-{i}"
            state = self.status(idx + i) if i else "APPROVED"
            user = self.user("lab_tech", key, login=idx == i == 0, status=state)
            lab = Laboratory(
                vritan_id=user.vritan_id, name=f"Synthetic Demo {FACILITY_NAMES[i % len(FACILITY_NAMES)]} Diagnostics {i + 1}, {city.name}",
                license_number=self.identifier(f"lic-{key}"), address=address, verification_status=state,
                is_active=state == "APPROVED",
            )
            self.db.add(lab)
            self.db.flush()
            tech = LabTechnician(laboratory_id=lab.id, user_id=user.id, email=user.email,
                                  full_name=self.name(i % len(NAMES)), employee_id=self.identifier(key), is_active=lab.is_active)
            self.db.add(tech)
            if lab.is_active:
                region.labs.append((lab, tech))
                for branch, org, admin in active_branches:
                    self.db.add(BranchLaboratoryAffiliation(branch_id=branch.id, laboratory_id=lab.id,
                                                           status="ACTIVE", updated_by=admin.id))
                branch, org, _ = active_branches[i % len(active_branches)]
                self.staff(org, branch, user, "lab_tech")
        region.counts.update({"hospitals": len(hospitals), "branches": len(all_branches),
                              "pharmacies": limits["pharmacies"], "laboratories": limits["laboratories"]})

    def clinicians_and_patients(self, region):
        idx, city, limits, branches = region.index, region.city, region.limits, region.branches
        departments = {}
        for i in range(limits["doctors"]):
            key = f"doctor-{idx}-{i}"
            specialty = "Cardiology" if idx == 0 and i < 3 else SPECIALTIES[(idx * 3 + i) % len(SPECIALTIES)]
            state = "APPROVED" if i < 3 else self.status(idx + i)
            user = self.user("doctor", key, login=idx == i == 0, status=state)
            branch, org, _ = branches[i % len(branches)]
            doctor = Doctor(
                user_id=user.id, vritan_id=user.vritan_id, full_name=self.name(i % len(NAMES)), email=user.email,
                hospital=org.name[:100], hospital_vritan_id=org.vritan_id, specialization=specialty,
                clinic_city=city.name, clinic_district=city.district, clinic_state=city.state,
                qualification="Synthetic MD" if specialty != "Dentistry" else "Synthetic BDS",
                registration_council="Synthetic Demo Registration Board", medical_license_number=self.identifier(f"med-{key}"),
                years_of_experience=self.random.randint(3, 29), languages_spoken=f"English, {city.language}",
                consultation_modes="Physical", is_verified=state == "APPROVED", verification_status=state,
            )
            self.db.add(doctor)
            self.db.flush()
            locations = [(branch, org)]
            if i % 4 == 1 and len(branches) > 1:
                second, second_org, _ = branches[(i + 1) % len(branches)]
                locations.append((second, second_org))
            for j, (site, org) in enumerate(locations):
                department_key = (site.id, specialty)
                if department_key not in departments:
                    dept = Department(branch_id=site.id, name=specialty,
                                      department_uid=str(self.uid(f"department-{site.branch_uid}-{specialty}")))
                    self.db.add(dept)
                    self.db.flush()
                    departments[department_key] = dept
                dept = departments[department_key]
                employment = EmploymentType.VISITING if j or i % 4 == 1 else EmploymentType.EMPLOYED
                self.db.add(BranchDoctorAffiliation(
                    branch_id=site.id, doctor_id=user.id, department_id=dept.id,
                    designation="Synthetic Demo Consultant", employment_type=employment.value,
                    status="ACTIVE" if doctor.is_verified else "PENDING_VERIFICATION",
                ))
                if doctor.is_verified:
                    self.staff(org, site, user, "doctor", department=dept, employment=employment)
                    days = range(6) if len(locations) == 1 else range(j, 6, 2)
                    self.db.add_all(DoctorAvailability(
                        doctor_id=user.id, branch_id=site.id, day_of_week=day,
                        start_time="09:00", end_time="16:00", slot_duration_minutes=20,
                    ) for day in days)
            main = departments[(branch.id, specialty)]
            self.db.add(DoctorProfile(doctor_id=user.id, department_id=main.id, doctor_uid=str(self.uid(f"profile-{key}")),
                                      consultation_fee=400 + 100 * (i % 8), languages=doctor.languages_spoken,
                                      qualification=doctor.qualification, max_appointments_per_day=21, advance_booking_window_days=60))
            if doctor.is_verified:
                region.doctors.append((doctor, [(site, org, departments[(site.id, specialty)]) for site, org in locations]))

        for i in range(limits["patients"] + limits["family_members"]):
            primary = i < limits["patients"]
            key = f"patient-{idx}-{i}"
            user = self.user("patient", key) if primary else region.patients[i % limits["patients"]].user
            gender = i % len(NAMES)
            age_days = self.random.randint(18 * 365, 85 * 365) if primary else self.random.randint(3 * 365, 17 * 365)
            patient = Patient(
                user=user, patient_uid=self.identifier(f"profile-{key}"), full_name=self.name(gender),
                is_primary=primary, relationship_to_account="Self" if primary else "Child",
                date_of_birth=self.today - timedelta(days=age_days), gender=("Female", "Male", "Other")[gender],
                blood_group=self.random.choice(("A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-")),
                height=self.random.randint(148 if primary else 102, 185 if primary else 161),
                weight=self.random.randint(46 if primary else 16, 92 if primary else 50),
                allergies=("None recorded", "Dust sensitivity", "Synthetic penicillin allergy")[i % 3],
                email=user.email if primary else self.email(key), state=city.state, district=city.district,
                city=city.name, urban_rural="Urban" if i % 7 else "Rural", created_at=self.utc - timedelta(days=180),
            )
            self.db.add(patient)
            region.patients.append(patient)
        self.db.flush()
        region.counts.update({"patients": limits["patients"], "doctors": limits["doctors"],
                              "family_members": limits["family_members"]})

    def scheduling(self, region):
        limits, idx = region.limits, region.index
        doctor_count = len(region.doctors)
        busy = set()
        completed = max(limits["prescriptions"], limits["diagnostic_orders"])
        for i in range(limits["appointments"]):
            key = f"appointment-{idx}-{i}"
            doctor, locations = region.doctors[i % doctor_count]
            turn = i // doctor_count
            status = "Completed" if i < completed else ("Confirmed", "Requested", "Cancelled", "Rescheduled", "Missed")[i % 5]
            days = -25 + turn // 21 if status == "Completed" else (0 if i % 5 == 0 else 2 + turn // 21)
            if status in {"Missed", "Cancelled"}:
                days = -2 - turn // 21
            day = self.today + timedelta(days=days)
            if day.weekday() == 6:
                day += timedelta(days=1)
            slot_number = (turn % 21 + i % doctor_count) % 21
            while (doctor.user_id, day, slot_number) in busy:
                day += timedelta(days=1 if days >= 0 else -1)
                if day.weekday() == 6:
                    day += timedelta(days=1 if days >= 0 else -1)
            busy.add((doctor.user_id, day, slot_number))
            branch, _, dept = locations[day.weekday() % len(locations)]
            slot = self.slot(key, doctor, branch, day, slot_number, "BOOKED" if status != "Cancelled" else "AVAILABLE")
            patient = region.patients[(i + i // len(region.patients)) % len(region.patients)]
            created = datetime.combine(day - timedelta(days=2), time(8), tzinfo=self.now.tzinfo)
            created = min(created.astimezone(timezone.utc).replace(tzinfo=None), self.utc)
            appointment = Appointment(
                appointment_uid=str(self.uid(key)), token_number=f"SYN-{idx}-{i}", patient_id=patient.id,
                doctor_id=doctor.user_id, branch_id=branch.id, department_id=dept.id, slot_id=slot.id, status=status,
                created_at=created, created_by=patient.user_id,
                completed_at=(datetime.combine(day, time(11), tzinfo=self.now.tzinfo).astimezone(timezone.utc).replace(tzinfo=None)
                              if status == "Completed" else None),
            )
            self.db.add(appointment)
            self.db.flush()
            self.db.add(AppointmentHistory(appointment_id=appointment.id, status=status, changed_at=appointment.completed_at or created,
                                           changed_by=doctor.user_id if status == "Completed" else patient.user_id,
                                           notes="Synthetic Demo snapshot"))
            if status == "Completed":
                self.db.add(MedicalTimelineEvent(patient_id=patient.id, appointment_id=appointment.id,
                                                 event_type="APPOINTMENT_COMPLETED", event_date=appointment.completed_at))
            region.appointments.append((appointment, patient, doctor))

        future_slots = []
        for offset in range(1, 61):
            day = self.today + timedelta(days=offset)
            if day.weekday() == 6:
                continue
            for doctor, locations in region.doctors:
                branch, _, _ = locations[day.weekday() % len(locations)]
                for number in range(21):
                    if (doctor.user_id, day, number) in busy:
                        continue
                    key = f"available-{idx}-{len(future_slots)}"
                    future_slots.append(self.slot(key, doctor, branch, day, number, "AVAILABLE", persist=False))
                    if len(future_slots) == limits["available_slots"]:
                        break
                if len(future_slots) == limits["available_slots"]:
                    break
            if len(future_slots) == limits["available_slots"]:
                break
        self.db.add_all(future_slots)
        self.db.flush()
        region.counts.update({"appointments": len(region.appointments), "available_slots": len(future_slots)})

    def slot(self, key, doctor, branch, day, number, status, *, persist=True):
        start = datetime.combine(day, time(9)) + timedelta(minutes=20 * number)
        slot = AppointmentSlot(slot_uid=str(self.uid(f"slot-{key}")), doctor_id=doctor.user_id, branch_id=branch.id,
                               date=day, start_time=start.strftime("%H:%M"), end_time=(start + timedelta(minutes=20)).strftime("%H:%M"),
                               status=status)
        if persist:
            self.db.add(slot)
            self.db.flush()
        return slot

    def consent(self, region):
        seen = set()
        for i in range(region.limits["consent_requests"]):
            if i < len(region.appointments):
                _, patient, doctor = region.appointments[i]
            else:
                patient = region.patients[i % len(region.patients)]
                doctor, _ = region.doctors[i % len(region.doctors)]
            if (patient.id, doctor.user_id) in seen:
                patient, doctor = next(
                    (member, provider) for member in region.patients for provider, _ in region.doctors
                    if (member.id, provider.user_id) not in seen
                )
            seen.add((patient.id, doctor.user_id))
            effective = ("approved", "pending", "denied", "revoked", "expired")[i % 5]
            if i == 0:
                effective = "approved"
            self.db.add(AccessRequest(
                doctor_id=doctor.user_id, patient_id=patient.id, created_at=self.utc - timedelta(days=5),
                status="approved" if effective == "expired" else effective,
                expires_at=self.utc + timedelta(days=21 if effective == "approved" else -1) if effective in {"approved", "expired"} else None,
            ))
        self.db.flush()
        region.counts["consent_requests"] = len(seen)

    def record(self, patient, template, *, appointment=None, lab=None, tech=None, text=None):
        key, title, language, example, record_type = template
        filename = f"synthetic-{self.dataset}-{key}.pdf"
        body = f"{LABEL}\n{title}\n{text or example}\nFixture for software testing only."
        record = MedicalRecord(
            patient_id=patient.id, uploaded_by=tech.user_id if tech else patient.user_id,
            record_type=DIAGNOSTIC_REPORT_TYPE if lab else record_type,
            file_url=f"/uploads/{filename}", original_filename=filename,
            notes=f"{LABEL} | {language}" + (f" | Encounter {appointment.appointment_uid}" if appointment else ""),
            extracted_text=body, cleaned_text=body, ai_summary=body,
            ai_structured_data=json.dumps({"fixture": True, "language": language, "document_type": record_type,
                                           "document_title": title}, ensure_ascii=False),
            document_title=f"Synthetic Demo {title}", document_type="lab_report" if lab else record_type,
            confidence_score=1.0, ai_status="completed", ai_version="synthetic-v1", schema_validation_passed=True,
            laboratory_id=lab.id if lab else None, technician_id=tech.id if tech else None,
            verification_status="verified" if lab else None,
            uploaded_at=(appointment.completed_at + timedelta(hours=4)) if appointment else self.utc,
        )
        self.db.add(record)
        return record

    def diagnostics(self, region):
        limits, idx = region.limits, region.index
        for i in range(limits["diagnostic_orders"]):
            key = f"diagnostic-{idx}-{i}"
            appointment, patient, doctor = region.appointments[i]
            lab, tech = region.labs[i % len(region.labs)]
            category, test, parameter, result, unit = TESTS[i % len(TESTS)]
            testing_date = appointment.completed_at + timedelta(hours=2)
            has_report = i < limits["laboratory_reports"]
            status = "Completed" if has_report else ("Ordered", "Collection", "Processing")[i % 3]
            order = LabOrder(
                order_uid=str(self.uid(key)), patient_id=patient.id, doctor_id=doctor.user_id, appointment_id=appointment.id,
                status=status, priority="Routine", notes="Synthetic Demo diagnostic request", created_at=appointment.completed_at,
                created_by=doctor.user_id, items=[LabOrderItem(category=category, test_name=test, status=status)],
            )
            if status in {"Collection", "Processing", "Completed"}:
                order.collection = SampleCollection(sample_type="Blood", barcode=self.identifier(f"sample-{key}"),
                                                    technician_id=tech.user_id, collection_time=testing_date,
                                                    status="Received" if status != "Collection" else "Collected")
            branch = self.db.get(Branch, appointment.branch_id)
            self.db.add(order)
            self.db.flush()
            report = None
            if has_report:
                report = self.record(patient, TEMPLATES[(2, 5, 6)[i % 3]], appointment=appointment, lab=lab, tech=tech,
                                     text=f"{test}: {parameter} {result} {unit}, fictional value")
                self.db.flush()
            self.db.add(DiagnosticAssignment(
                order_id=order.id, laboratory_id=lab.id, doctor_id=doctor.user_id, organization_id=branch.organization_id,
                branch_id=branch.id, request_id=str(self.uid(f"request-{key}")),
                request_fingerprint=sha256(self.uid(key).bytes).hexdigest(), report_id=report.id if report else None,
            ))
            if has_report:
                self.db.add(MedicalTimelineEvent(patient_id=patient.id, appointment_id=appointment.id,
                                                 event_type="LAB_RESULT_ADDED", event_date=report.uploaded_at))
                self.db.flush()
                panel = diagnostic_results.ResultPanel(
                    item_id=order.items[0].id,
                    parameters=[diagnostic_results.ResultParameter(name=parameter, numeric_value=result, unit=unit)],
                )
                diagnostic_results.save_draft(order.order_uid, diagnostic_results.DraftRequest(
                    version=0, revision=0, panels=[panel],
                ), tech=tech, db=self.db)
                if i % 7 != 1 or i % 13 == 0:
                    diagnostic_results.finalize(order.order_uid, 1, diagnostic_results.FinalizeRequest(revision=1), tech=tech, db=self.db)
                if i % 13 == 0:
                    corrected_panel = panel.model_copy(update={"parameters": [
                        diagnostic_results.ResultParameter(name=parameter, numeric_value=result + .1, unit=unit),
                    ]})
                    diagnostic_results.save_draft(order.order_uid, diagnostic_results.DraftRequest(
                        version=1, revision=0, panels=[corrected_panel], change_reason="Synthetic transcription correction",
                    ), tech=tech, db=self.db)
                    diagnostic_results.finalize(order.order_uid, 2, diagnostic_results.FinalizeRequest(revision=1), tech=tech, db=self.db)

        region.counts.update({"diagnostic_orders": limits["diagnostic_orders"], "laboratory_reports": limits["laboratory_reports"]})
        for i in range(limits["medical_records"] - limits["laboratory_reports"]):
            appointment, _, _ = region.appointments[i % len(region.appointments)]
            patient = region.patients[i % len(region.patients)]
            linked = appointment if appointment.patient_id == patient.id and appointment.completed_at else None
            self.record(patient, TEMPLATES[i % len(TEMPLATES)], appointment=linked)
        self.db.flush()
        region.counts["medical_records"] = limits["medical_records"]

    def prescriptions(self, region):
        idx, limits = region.index, region.limits
        for i in range(limits["prescriptions"]):
            key = f"rx-{idx}-{i}"
            appointment, patient, doctor = region.appointments[i]
            medicine = "Demo Placebo" if i % 7 == 6 else self.random.choice(tuple(MEDICINES)[:2])
            result = finalize_prescription(FinalizePrescriptionRequest(
                request_id=self.uid(key), appointment_id=appointment.appointment_uid, patient_id=patient.id,
                diagnosis=("Synthetic follow-up", "Synthetic seasonal allergy", "Synthetic fatigue review")[i % 3],
                chief_complaint="Fictional routine consultation", clinical_notes=f"{LABEL}. Encounter {appointment.appointment_uid}.",
                auto_generate_qr=True, medicines=[{
                    "name": medicine, "dosage": MEDICINES[medicine], "route": "Synthetic fixture only", "quantity": 14,
                    "frequency": "Fixture", "duration": "Fixture", "instructions": "Demonstration data only",
                }],
            ), user_id=doctor.user_id, user_role="doctor", db=self.db)
            if i >= limits["pharmacy_transactions"]:
                continue
            site = require_verified_pharmacy(self.db, region.pharmacies[i % len(region.pharmacies)].user_id)
            pharmacy.claim_prescription(pharmacy.ClaimPrescription(verification_id=result["verification"]["verification_id"]),
                                        db=self.db, pharmacy=site)
            link = self.db.query(PharmacyPrescriptionOrder).filter_by(prescription_id=result["id"]).one()
            order = self.db.get(PharmacyOrder, link.order_id)
            order.appointment_id, order.notes = appointment.id, "Synthetic Demo dispensing fixture"
            self.db.flush()
            if i % 3 and medicine != "Demo Placebo":
                pharmacy.dispense_order(order.order_uid, pharmacy.DispensePrescription(
                    request_id=self.uid(f"dispense-{key}"), quantities={order.items[0].id: 14 if i % 3 == 1 else 5},
                ), db=self.db, pharmacy=site)
            region.counts["pharmacy_transactions"] += 1
        region.counts["prescriptions"] = limits["prescriptions"]

    def notifications(self, region):
        user_ids = [person.user_id for person in region.patients if person.is_primary]
        existing = self.db.scalar(select(func.count(Notification.id)).where(Notification.user_id.in_(user_ids)))
        for i in range(region.limits["notifications"] - existing):
            appointment, patient, _ = region.appointments[i % len(region.appointments)]
            self.db.add(Notification(
                user_id=patient.user_id, recipient_user_id=patient.user_id, recipient_role="patient", is_read=i % 3 == 2,
                title="Synthetic Demo appointment update", message=f"Your demonstration appointment is {appointment.status.lower()}.",
                source_module="synthetic_seed", category="Appointment", type="info", channels_supported=["in-app"],
                entity_uid=appointment.appointment_uid, action_url="/dashboard/appointments",
            ))
        self.db.flush()
        region.counts["notifications"] = self.db.scalar(select(func.count(Notification.id)).where(Notification.user_id.in_(user_ids)))

    def generate(self):
        self.db.add(Admin(email=self.accounts["admin"], password=hash_password(self.passwords["admin"]), is_active=True))
        gov = self.user("government_authority", "government", login=True)
        self.db.add(GovernmentAuthority(
            user_id=gov.id, authority_uid=self.identifier("government-authority"), official_email=gov.email,
            agency_name="Synthetic Demo Public Health Office", authorized_officer_name="Synthetic Demo Officer",
            designation="Analytics reviewer", jurisdiction_region="All India", verification_status="APPROVED",
            is_active=True, is_verified=True,
        ))
        for region in self.regions:
            self.facilities(region)
            self.clinicians_and_patients(region)
            self.scheduling(region)
            self.consent(region)
            self.diagnostics(region)
            self.prescriptions(region)
            self.notifications(region)
            if dict(region.counts) != region.limits:
                raise ValueError(f"Generated counts differ from the approved profile for {region.city.name}")
        log_privacy_event(self.db, actor_id=gov.id, actor_role=gov.role, resource="synthetic_dataset", resource_id=gov.id,
                          action="SYNTHETIC_DATASET_GENERATED", commit=False)
        self.db.flush()
        return {region.city.name: dict(region.counts) for region in self.regions}
