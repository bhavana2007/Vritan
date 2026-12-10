from datetime import datetime
import json
import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot, DoctorProfile
from appointment_utils import can_cancel_appointment, get_current_ist_time, slot_time
from models import Doctor, MedicalRecord, Patient, Prescription, User
from org_models import Branch, BranchDoctorAffiliation, Department, Organization
from services.location_service import appointment_location_details
from services.medicine_alternatives import evaluate_prescription_alternatives
from services.appointment_discovery import (
    ACTIVE_APPOINTMENT_STATUSES,
    discover_appointments,
    location_matches,
    parse_preferred_date,
    reschedule_patient_appointment,
)

logger = logging.getLogger(__name__)


class VoiceAgentTools:
    def __init__(self, db: Session, patient: Patient):
        self.db = db
        self.patient = patient

    def get_tool_definitions(self):
        return [
            {
                "name": "find_doctor_appointment",
                "description": (
                    "Finds verified doctors and available appointment slots for any specialty or symptom "
                    "(e.g., heart doctor, skin doctor, eye doctor, bone doctor, child doctor, ear doctor, "
                    "kidney doctor, general doctor) in an optional city. If date is omitted, searches "
                    "upcoming availability across the next 10 days."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "specialty": {
                            "type": "string",
                            "description": "Medical specialty or plain-language doctor type (e.g. 'heart doctor', 'cardiologist', 'skin doctor', 'general doctor')",
                        },
                        "city": {
                            "type": "string",
                            "description": "City, town, or location requested by the patient (e.g. 'Bhimavaram', 'Vijayawada')",
                        },
                        "date": {
                            "type": "string",
                            "description": "Optional preferred date in YYYY-MM-DD or 'today'/'tomorrow'",
                        },
                        "preferred_time": {
                            "type": "string",
                            "description": "Optional time preference such as 'morning', 'afternoon', 'evening', or '10:00 AM'",
                        },
                        "doctor_name": {
                            "type": "string",
                            "description": "Optional specific doctor name if requested",
                        },
                    },
                    "required": ["specialty"],
                },
            },
            {
                "name": "select_appointment_slot",
                "description": "Selects and verifies a specific doctor, date, and slot time from previously discovered options before asking the patient to confirm.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "doctor_id": {"type": "integer"},
                        "date": {"type": "string", "description": "YYYY-MM-DD"},
                        "time": {"type": "string", "description": "e.g. '10:00 AM'"},
                        "slot_id": {"type": "integer"},
                    },
                    "required": ["doctor_id", "date", "time"],
                },
            },
            {
                "name": "book_appointment",
                "description": "CRITICAL: Books an appointment. ONLY CALL THIS AFTER EXPLICIT CONFIRMATION FROM THE PATIENT.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "doctor_id": {"type": "integer"},
                        "department_id": {"type": "integer"},
                        "branch_id": {"type": "integer"},
                        "organization_id": {"type": "integer"},
                        "date": {"type": "string", "description": "YYYY-MM-DD"},
                        "time": {"type": "string"},
                        "slot_id": {"type": "integer"},
                        "appointment_type": {"type": "string", "description": "E.g. 'Hospital', 'Independent Clinic', 'Telemedicine'"},
                    },
                    "required": ["doctor_id", "date", "time", "slot_id", "appointment_type"],
                },
            },
            {
                "name": "get_my_appointments",
                "description": "Retrieves the authenticated patient's upcoming and recent appointments.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                },
            },
            {
                "name": "cancel_appointment",
                "description": "Cancels an upcoming appointment after explicit patient confirmation.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "appointment_uid": {"type": "string", "description": "UID of the appointment to cancel"},
                    },
                },
            },
            {
                "name": "reschedule_appointment",
                "description": "Reschedules an upcoming appointment to a new date and available slot after explicit patient confirmation.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "appointment_uid": {"type": "string"},
                        "new_date": {"type": "string", "description": "YYYY-MM-DD"},
                        "new_time": {"type": "string", "description": "e.g. '11:00 AM'"},
                        "new_slot_id": {"type": "integer"},
                    },
                    "required": ["appointment_uid", "new_date", "new_time"],
                },
            },
            {
                "name": "get_patient_profile",
                "description": "Retrieves basic profile information for the authenticated patient.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                },
            },
            {
                "name": "search_organizations",
                "description": "Searches for active hospitals or organizations. Use this to find hospitals.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "city": {"type": "string"},
                    },
                },
            },
            {
                "name": "search_branches",
                "description": "Searches for branches within an organization.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "organization_id": {"type": "integer"},
                    },
                    "required": ["organization_id"],
                },
            },
            {
                "name": "search_departments",
                "description": "Searches for medical departments (like General Medicine, Cardiology) within a hospital branch.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "branch_id": {"type": "integer"},
                    },
                    "required": ["branch_id"],
                },
            },
            {
                "name": "search_doctors",
                "description": "Searches for verified doctors available in a specific department.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "department_id": {"type": "integer"},
                    },
                    "required": ["department_id"],
                },
            },
            {
                "name": "find_available_slots",
                "description": "Finds available appointment slots for a specific doctor on a specific date.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "doctor_id": {"type": "integer"},
                        "date": {"type": "string", "description": "YYYY-MM-DD"},
                    },
                    "required": ["doctor_id", "date"],
                },
            },
            {
                "name": "find_affordable_medicine_alternatives",
                "description": (
                    "Finds verified equivalent affordable medicine alternatives and potential savings for "
                    "the authenticated patient's latest digital or uploaded prescription."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "prescription_ref": {
                            "type": "string",
                            "description": "Optional prescription reference (otherwise uses latest prescription)",
                        },
                    },
                },
            },
            {
                "name": "get_consultation_location",
                "description": (
                    "Retrieves the verified hospital, branch, clinic address, landmark, and verification status "
                    "for the patient's upcoming or specified appointment or doctor."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "appointment_uid": {"type": "string"},
                        "doctor_name": {"type": "string"},
                    },
                },
            },
            {
                "name": "prepare_hospital_navigation",
                "description": (
                    "Prepares external Google Maps navigation for an appointment's verified location. "
                    "NEVER opens navigation automatically; returns location details so the assistant must ask "
                    "the patient for explicit confirmation before opening Google Maps."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "appointment_uid": {"type": "string"},
                        "doctor_name": {"type": "string"},
                    },
                },
            },
        ]

    def search_organizations(self, name: str = None, city: str = None) -> str:
        logger.info("VOICE_ORGANIZATION_SEARCH: name=%s, city=%s", name, city)
        try:
            query = self.db.query(Organization).filter(
                Organization.is_deleted.is_(False),
                Organization.status == "ACTIVE",
                Organization.verification_status.in_(["VERIFIED", "APPROVED"]),
            )
            if name:
                query = query.filter(Organization.name.ilike(f"%{name.strip()}%"))
            orgs = query.all()
            if city:
                filtered = []
                for org in orgs:
                    branches = self.db.query(Branch).filter(
                        Branch.organization_id == org.id,
                        Branch.is_deleted.is_(False),
                        Branch.status == "ACTIVE",
                    ).all()
                    branch_texts = [b.address for b in branches] + [b.name for b in branches]
                    if location_matches(city, org.city, org.district, org.address, *branch_texts):
                        filtered.append(org)
                orgs = filtered

            results = [{"id": o.id, "name": o.name, "city": o.city} for o in orgs[:10]]
            return json.dumps({"status": "success", "organizations": results})
        except Exception as e:
            logger.error("Error in search_organizations: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to search organizations."})

    def search_branches(self, organization_id: int) -> str:
        try:
            branches = self.db.query(Branch).filter(
                Branch.organization_id == organization_id,
                Branch.is_deleted.is_(False),
                Branch.status == "ACTIVE",
            ).all()
            results = [{"id": b.id, "name": b.name, "address": b.address} for b in branches]
            return json.dumps({"status": "success", "branches": results})
        except Exception as e:
            logger.error("Error in search_branches: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to search branches."})

    def search_departments(self, branch_id: int) -> str:
        try:
            depts = self.db.query(Department).filter(
                Department.branch_id == branch_id,
                Department.is_deleted.is_(False),
                Department.is_active.is_(True),
            ).all()
            results = [{"id": d.id, "name": d.name} for d in depts]
            return json.dumps({"status": "success", "departments": results})
        except Exception as e:
            logger.error("Error in search_departments: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to search departments."})

    def search_doctors(self, department_id: int) -> str:
        logger.info("VOICE_DOCTOR_SEARCH: department_id=%s", department_id)
        try:
            affiliations = self.db.query(BranchDoctorAffiliation).filter(
                BranchDoctorAffiliation.department_id == department_id,
                BranchDoctorAffiliation.is_deleted.is_(False),
                BranchDoctorAffiliation.status == "ACTIVE",
            ).all()
            doctor_ids = [aff.doctor_id for aff in affiliations]
            doctors = self.db.query(Doctor).filter(
                Doctor.user_id.in_(doctor_ids or [-1]),
                Doctor.is_verified.is_(True),
                Doctor.verification_status == "APPROVED",
            ).all()
            profiles = {
                p.doctor_id: p
                for p in self.db.query(DoctorProfile).filter(
                    DoctorProfile.doctor_id.in_(doctor_ids or [-1]),
                    DoctorProfile.is_deleted.is_(False),
                ).all()
            }
            results = [
                {
                    "id": d.user_id,
                    "name": d.full_name,
                    "specialization": d.specialization,
                    "consultation_fee": int(profiles[d.user_id].consultation_fee)
                    if d.user_id in profiles and profiles[d.user_id].consultation_fee
                    else 500,
                }
                for d in doctors
            ]
            return json.dumps({"status": "success", "doctors": results})
        except Exception as e:
            logger.error("Error in search_doctors: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to search doctors."})

    def find_available_slots(self, doctor_id: int, date: str) -> str:
        logger.info("VOICE_SLOT_SEARCH: doctor_id=%s, date=%s", doctor_id, date)
        try:
            from routers.patient_portal import get_slots

            parsed = parse_preferred_date(date) or date
            dummy_user = User(id=self.patient.user_id, role="patient")
            slots = get_slots(doctor_id=doctor_id, date=parsed, db=self.db, current_user=dummy_user)
            now_ist = get_current_ist_time()
            today_str = now_ist.date().isoformat()
            available = []
            for s in slots:
                if not s.get("available"):
                    continue
                if parsed == today_str:
                    parsed_t = slot_time(now_ist.date(), s["time"])
                    if parsed_t and parsed_t <= now_ist:
                        continue
                available.append(s)
            return json.dumps({"status": "success", "date": parsed, "slots": available})
        except Exception as e:
            logger.error("Error in find_available_slots: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to find slots."})

    def select_appointment_slot(
        self,
        doctor_id: int,
        date: str,
        time: str,
        slot_id: int = None,
    ) -> str:
        try:
            from routers.patient_portal import get_slots

            parsed_date = parse_preferred_date(date) or date
            doc = self.db.query(Doctor).filter(
                Doctor.user_id == doctor_id,
                Doctor.is_verified.is_(True),
                Doctor.verification_status == "APPROVED",
            ).first()
            if not doc:
                return json.dumps({"success": False, "message": "Doctor is not available."})

            dummy_user = User(id=self.patient.user_id, role="patient")
            slots = get_slots(doctor_id=doctor_id, date=parsed_date, db=self.db, current_user=dummy_user)
            available = [s for s in slots if s.get("available")]
            chosen = None
            norm_time = time.strip().lower()
            for s in available:
                if slot_id and s.get("id") == slot_id:
                    chosen = s
                    break
                if norm_time == s.get("time", "").strip().lower():
                    chosen = s
                    break
            if not chosen:
                return json.dumps({
                    "success": False,
                    "reason": "SLOT_UNAVAILABLE",
                    "message": "That time slot isn't open anymore.",
                    "available_slots": [s["time"] for s in available[:6]],
                })

            aff = self.db.query(BranchDoctorAffiliation).filter(
                BranchDoctorAffiliation.doctor_id == doctor_id,
                BranchDoctorAffiliation.is_deleted.is_(False),
                BranchDoctorAffiliation.status == "ACTIVE",
            ).first()
            branch = self.db.query(Branch).filter(Branch.id == aff.branch_id).first() if aff else None
            dept = self.db.query(Department).filter(Department.id == aff.department_id).first() if (aff and aff.department_id) else None
            org = self.db.query(Organization).filter(Organization.id == branch.organization_id).first() if branch else None
            profile = self.db.query(DoctorProfile).filter(DoctorProfile.doctor_id == doctor_id).first()
            fee = profile.consultation_fee if profile and profile.consultation_fee is not None else None

            apt_type = "Hospital" if org else ("Telemedicine" if "telemedicine" in (doc.practice_type or "").lower() else "Independent Clinic")
            return json.dumps({
                "success": True,
                "doctor": doc.full_name,
                "doctor_id": doc.user_id,
                "consultation_fee": fee,
                "organization": org.name if org else (doc.clinic_name or "VRITAN Clinic"),
                "organization_id": org.id if org else None,
                "branch": branch.name if branch else None,
                "branch_id": branch.id if branch else None,
                "department": dept.name if dept else doc.specialization,
                "department_id": dept.id if dept else None,
                "date": parsed_date,
                "time": chosen["time"],
                "slot_id": chosen["id"],
                "appointment_type": apt_type,
                "available_slots": [{"slot_id": s["id"], "time": s["time"]} for s in available[:6]],
            })
        except Exception as e:
            logger.error("Error in select_appointment_slot: %s", type(e).__name__)
            return json.dumps({"success": False, "reason": "ERROR", "message": "Unable to verify that slot right now."})

    def book_appointment(
        self,
        doctor_id: int,
        date: str,
        time: str,
        slot_id: int,
        appointment_type: str,
        department_id: int = None,
        branch_id: int = None,
        organization_id: int = None,
    ) -> str:
        logger.info("VOICE_APPOINTMENT_BOOKED (attempt)")
        try:
            from routers.patient_portal import BookAppointmentRequest
            import routers.patient_portal as patient_portal_router

            req = BookAppointmentRequest(
                doctor_id=doctor_id,
                department_id=department_id,
                branch_id=branch_id,
                organization_id=organization_id,
                date=date,
                time=time,
                slot_id=slot_id,
                appointment_type=appointment_type,
            )
            result = patient_portal_router.book_appointment(req=req, db=self.db, patient=self.patient)
            logger.info("VOICE_APPOINTMENT_BOOKED (success)")
            return json.dumps({"status": "success", "appointment": result})
        except HTTPException as he:
            logger.warning("VOICE_APPOINTMENT_BOOKING_REJECTED: %s", he.status_code)
            return json.dumps({"status": "error", "status_code": he.status_code, "message": he.detail})
        except Exception as e:
            logger.error("VOICE_APPOINTMENT_BOOKING_FAILED: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Booking failed. Please check slot availability."})

    def find_doctor_appointment(
        self,
        specialty: str,
        date: str = None,
        city: str = None,
        preferred_time: str = None,
        doctor_name: str = None,
    ) -> str:
        logger.info("VOICE_MACRO_SEARCH: specialty=%s, date=%s, city=%s", specialty, date, city)
        try:
            result = discover_appointments(
                db=self.db,
                patient=self.patient,
                specialty=specialty,
                date=date,
                city=city,
                preferred_time=preferred_time,
                doctor_name=doctor_name,
            )
            return json.dumps(result)
        except Exception as e:
            logger.error("Error in find_doctor_appointment: %s", type(e).__name__)
            return json.dumps({"success": False, "status": "ERROR", "reason": "ERROR", "message": "Unable to search appointments right now."})

    def get_my_appointments(self) -> str:
        try:
            appointments = self.db.query(Appointment).filter(
                Appointment.patient_id == self.patient.id,
                Appointment.is_deleted.is_(False),
            ).order_by(Appointment.id.desc()).all()
            now_ist = get_current_ist_time()
            results = []
            for a in appointments:
                slot = self.db.query(AppointmentSlot).filter(AppointmentSlot.id == a.slot_id).first()
                doctor = self.db.query(Doctor).filter(Doctor.user_id == a.doctor_id).first()
                hospital_name = "Clinic / Telemedicine"
                if a.branch_id:
                    branch = self.db.query(Branch).filter(Branch.id == a.branch_id).first()
                    if branch:
                        org = self.db.query(Organization).filter(Organization.id == branch.organization_id).first()
                        if org:
                            hospital_name = org.name
                parsed_start = slot_time(slot.date, slot.start_time) if slot else None
                time_display = parsed_start.strftime("%I:%M %p") if parsed_start else (slot.start_time if slot else "")
                results.append({
                    "id": a.appointment_uid,
                    "appointment_uid": a.appointment_uid,
                    "doctor_id": a.doctor_id,
                    "doctor_name": doctor.full_name if doctor else "Doctor",
                    "hospital_name": hospital_name,
                    "date": slot.date.isoformat() if slot and slot.date else "",
                    "time": time_display,
                    "status": a.status,
                    "token": a.token_number or f"TKN-{a.id}",
                    "can_cancel": can_cancel_appointment(a, slot, now_ist),
                })
            return json.dumps({"status": "success", "appointments": results})
        except Exception as e:
            logger.error("Error in get_my_appointments: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to retrieve appointments."})

    def cancel_appointment(self, appointment_uid: str = None) -> str:
        try:
            from routers.patient_portal import cancel_appointment as portal_cancel

            if not appointment_uid:
                now_ist = get_current_ist_time()
                upcoming = []
                apts = self.db.query(Appointment).filter(
                    Appointment.patient_id == self.patient.id,
                    Appointment.is_deleted.is_(False),
                    Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
                ).all()
                for a in apts:
                    slot = self.db.query(AppointmentSlot).filter(AppointmentSlot.id == a.slot_id).first()
                    if can_cancel_appointment(a, slot, now_ist):
                        upcoming.append(a)
                if len(upcoming) == 1:
                    appointment_uid = upcoming[0].appointment_uid
                elif len(upcoming) == 0:
                    return json.dumps({"status": "error", "message": "You don't have any upcoming appointments to cancel."})
                else:
                    return json.dumps({"status": "error", "message": "You have multiple upcoming appointments. Please say which doctor or date you want to cancel."})

            result = portal_cancel(appointment_uid=appointment_uid, db=self.db, patient=self.patient)
            return json.dumps({
                "status": "success",
                "appointment": result,
                "date": result.get("date"),
                "time": result.get("time"),
                "appointment_uid": result.get("appointment_uid"),
            })
        except HTTPException as he:
            return json.dumps({"status": "error", "message": he.detail})
        except Exception as e:
            logger.error("Error in cancel_appointment: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to cancel the appointment."})

    def reschedule_appointment(
        self,
        appointment_uid: str,
        new_date: str,
        new_time: str,
        new_slot_id: int = None,
    ) -> str:
        try:
            result = reschedule_patient_appointment(
                db=self.db,
                patient=self.patient,
                appointment_uid=appointment_uid,
                new_date=new_date,
                new_time=new_time,
                new_slot_id=new_slot_id,
            )
            return json.dumps({
                "status": "success",
                "appointment": result,
                "date": result.get("date"),
                "time": result.get("time"),
                "appointment_uid": result.get("appointment_uid"),
            })
        except HTTPException as he:
            return json.dumps({"status": "error", "message": he.detail})
        except Exception as e:
            logger.error("Error in reschedule_appointment: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to reschedule the appointment."})

    def get_patient_profile(self) -> str:
        try:
            return json.dumps({
                "status": "success",
                "profile": {
                    "name": self.patient.full_name,
                    "gender": self.patient.gender,
                    "blood_group": self.patient.blood_group,
                },
            })
        except Exception as e:
            logger.error("Error in get_patient_profile: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to retrieve profile."})

    def _resolve_latest_prescription(self, prescription_ref: str = None):
        if prescription_ref:
            rx = self.db.query(Prescription).filter(
                Prescription.patient_id == self.patient.id,
                Prescription.prescription_id == prescription_ref,
                Prescription.deleted_at.is_(None),
            ).first()
            if rx:
                return rx, None

        latest_rx = (
            self.db.query(Prescription)
            .filter(Prescription.patient_id == self.patient.id, Prescription.deleted_at.is_(None))
            .order_by(Prescription.created_at.desc(), Prescription.id.desc())
            .first()
        )
        latest_rec = (
            self.db.query(MedicalRecord)
            .filter(
                MedicalRecord.patient_id == self.patient.id,
                MedicalRecord.record_type == "prescription",
            )
            .order_by(MedicalRecord.uploaded_at.desc(), MedicalRecord.id.desc())
            .first()
        )
        if latest_rx and latest_rec:
            rx_dt = latest_rx.created_at or datetime.min
            rec_dt = latest_rec.uploaded_at or datetime.min
            return (latest_rx, None) if rx_dt >= rec_dt else (None, latest_rec)
        return latest_rx, latest_rec

    def find_affordable_medicine_alternatives(self, prescription_ref: str = None) -> str:
        try:
            rx, rec = self._resolve_latest_prescription(prescription_ref)
            if not rx and not rec:
                return json.dumps({
                    "status": "not_found",
                    "message": "No digital or uploaded prescriptions found for your profile.",
                })
            evaluation = evaluate_prescription_alternatives(self.db, prescription=rx, medical_record=rec)
            return json.dumps({"status": "success", **evaluation})
        except Exception as e:
            logger.error("Error in find_affordable_medicine_alternatives: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Unable to evaluate prescription alternatives right now."})

    def _resolve_target_appointment(self, appointment_uid: str = None, doctor_name: str = None):
        apts = self.db.query(Appointment).filter(
            Appointment.patient_id == self.patient.id,
            Appointment.is_deleted.is_(False),
            Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
        ).order_by(Appointment.id.desc()).all()
        if not apts:
            apts = self.db.query(Appointment).filter(
                Appointment.patient_id == self.patient.id,
                Appointment.is_deleted.is_(False),
            ).order_by(Appointment.id.desc()).all()
        if not apts:
            return None
        if appointment_uid:
            for a in apts:
                if a.appointment_uid == appointment_uid:
                    return a
        if doctor_name:
            dn = doctor_name.strip().lower().replace("dr.", "").replace("dr ", "").strip()
            for a in apts:
                doc = self.db.query(Doctor).filter(Doctor.user_id == a.doctor_id).first()
                if doc and dn in (doc.full_name or "").lower():
                    return a
        return apts[0]

    def get_consultation_location(self, appointment_uid: str = None, doctor_name: str = None) -> str:
        try:
            apt = self._resolve_target_appointment(appointment_uid=appointment_uid, doctor_name=doctor_name)
            if not apt:
                return json.dumps({"status": "not_found", "message": "You do not have any appointments on file."})
            doc = self.db.query(Doctor).filter(Doctor.user_id == apt.doctor_id).first()
            slot = self.db.query(AppointmentSlot).filter(AppointmentSlot.id == apt.slot_id).first()
            loc_info = appointment_location_details(self.db, apt)
            return json.dumps({
                "status": "success",
                "appointment_uid": apt.appointment_uid,
                "doctor_name": doc.full_name if doc else "Doctor",
                "date": slot.date.isoformat() if slot and slot.date else None,
                "time": slot.start_time if slot else None,
                "appointment_type": apt.appointment_type,
                **loc_info,
            })
        except Exception as e:
            logger.error("Error in get_consultation_location: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to retrieve consultation location."})

    def prepare_hospital_navigation(self, appointment_uid: str = None, doctor_name: str = None) -> str:
        try:
            raw = json.loads(self.get_consultation_location(appointment_uid=appointment_uid, doctor_name=doctor_name))
            if raw.get("status") != "success":
                return json.dumps(raw)
            if raw.get("is_telemedicine"):
                return json.dumps({
                    "status": "telemedicine",
                    "message": "Your appointment is an online Telemedicine consultation, so no hospital travel is required.",
                })
            if raw.get("location_change_required"):
                return json.dumps({
                    "status": "location_change_pending",
                    "requires_confirmation": False,
                    "location_change_notice": raw.get("location_change_notice"),
                    "location": raw.get("location"),
                    "pending_location": raw.get("pending_location"),
                    "message": (
                        "The consultation location for this appointment changed recently. "
                        "Please review and confirm the updated branch/clinic location in your Appointments tab before navigating."
                    ),
                })
            loc = raw.get("location") or {}
            return json.dumps({
                "status": "ready_for_confirmation",
                "requires_confirmation": True,
                "appointment_uid": raw.get("appointment_uid"),
                "doctor_name": raw.get("doctor_name"),
                "destination_name": loc.get("location_name"),
                "branch_name": loc.get("branch_name"),
                "full_address": loc.get("full_address"),
                "landmark": loc.get("landmark"),
                "has_coordinates": loc.get("has_coordinates"),
                "coordinate_warning": loc.get("coordinate_warning"),
                "directions_url": loc.get("directions_url"),
                "view_url": loc.get("view_url"),
            })
        except Exception as e:
            logger.error("Error in prepare_hospital_navigation: %s", type(e).__name__)
            return json.dumps({"status": "error", "message": "Failed to prepare navigation."})
