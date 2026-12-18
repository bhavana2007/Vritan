import asyncio
from datetime import date, timedelta
import json
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from appointment_models import Appointment, AppointmentSlot, DoctorAvailability, DoctorProfile
from database import Base
from models import Doctor, Patient, User
from org_models import Branch, BranchDoctorAffiliation, Department, Organization
from routers.patient_portal import BookAppointmentRequest, book_appointment, cancel_appointment, get_slots
from services.appointment_discovery import discover_appointments, normalize_specialty
from services.voice.agent import VoiceAgentCore, _is_booking_confirmation


@pytest.fixture(name="db")
def fixture_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


def _seed_bhimavaram_and_vijayawada(db):
    p_user = User(role="patient", phone_number="9999900001")
    p2_user = User(role="patient", phone_number="9999900002")
    db.add_all([p_user, p2_user])
    db.flush()
    patient = Patient(user_id=p_user.id, patient_uid="PAT-SYN-1", full_name="Synthetic Voice Patient", is_primary=True)
    patient2 = Patient(user_id=p2_user.id, patient_uid="PAT-SYN-2", full_name="Second Synthetic Patient", is_primary=True)
    db.add_all([patient, patient2])

    org_bvrm = Organization(
        name="Synthetic Vritan Heart Hospital",
        city="Bhimavaram",
        district="West Godavari",
        state="Andhra Pradesh",
        status="ACTIVE",
        verification_status="APPROVED",
    )
    org_vja = Organization(
        name="Synthetic Coastal Care Hospital",
        city="Vijayawada",
        district="NTR",
        state="Andhra Pradesh",
        status="ACTIVE",
        verification_status="APPROVED",
    )
    db.add_all([org_bvrm, org_vja])
    db.flush()

    br_bvrm = Branch(organization_id=org_bvrm.id, name="Bhimavaram Main", address="JP Road, Bhimavaram", status="ACTIVE", is_active=True)
    br_vja = Branch(organization_id=org_vja.id, name="Vijayawada Main", address="MG Road, Vijayawada", status="ACTIVE", is_active=True)
    db.add_all([br_bvrm, br_vja])
    db.flush()

    dept_specs = [
        (br_bvrm.id, "Cardiology", "Dr. Ramesh Rao (Synthetic)", "Cardiologist", 600.0),
        (br_bvrm.id, "Dermatology", "Dr. Anitha Reddy (Synthetic)", "Dermatologist", 500.0),
        (br_bvrm.id, "Orthopedics", "Dr. Suresh Babu (Synthetic)", "Orthopedic Specialist", 550.0),
        (br_bvrm.id, "General Medicine", "Dr. Kiran Kumar (Synthetic)", "General Physician", 400.0),
        (br_vja.id, "Ophthalmology", "Dr. Sneha Verma (Synthetic)", "Ophthalmologist", 500.0),
        (br_vja.id, "Pediatrics", "Dr. Vikram Nair (Synthetic)", "Pediatrician", 450.0),
        (br_vja.id, "ENT", "Dr. Arjun Das (Synthetic)", "ENT Specialist", 450.0),
        (br_vja.id, "Nephrology", "Dr. Kavitha Iyer (Synthetic)", "Nephrologist", 650.0),
    ]
    tomorrow = date.today() + timedelta(days=1)
    created_doctors = {}

    for idx, (branch_id, dept_name, doc_name, spec, fee) in enumerate(dept_specs, start=10):
        dept = Department(branch_id=branch_id, name=dept_name, is_active=True)
        db.add(dept)
        db.flush()

        d_user = User(role="doctor", verification_status="APPROVED", email=f"syn-doc-{idx}@example.invalid")
        db.add(d_user)
        db.flush()

        doctor = Doctor(
            user_id=d_user.id,
            full_name=doc_name,
            email=f"syn-doc-{idx}@example.invalid",
            phone=f"98888000{idx:02d}",
            specialization=spec,
            medical_license_number=f"SYN-LIC-{idx}",
            is_verified=True,
            verification_status="APPROVED",
        )
        db.add(doctor)
        db.flush()

        db.add(BranchDoctorAffiliation(branch_id=branch_id, doctor_id=d_user.id, department_id=dept.id, status="ACTIVE"))
        db.add(DoctorProfile(doctor_id=d_user.id, department_id=dept.id, consultation_fee=fee))
        db.add(DoctorAvailability(
            doctor_id=d_user.id,
            branch_id=branch_id,
            day_of_week=tomorrow.weekday(),
            start_time="10:00",
            end_time="11:30",
            slot_duration_minutes=30,
        ))
        created_doctors[dept_name] = {
            "doctor_id": d_user.id,
            "department_id": dept.id,
            "branch_id": branch_id,
            "organization_id": org_bvrm.id if branch_id == br_bvrm.id else org_vja.id,
        }

    db.commit()
    return patient, patient2, created_doctors, tomorrow


@pytest.mark.parametrize(
    "phrase,expected_label",
    [
        ("heart doctor", "Cardiologist"),
        ("skin doctor", "Dermatologist"),
        ("eye doctor", "Ophthalmologist"),
        ("bone doctor", "Orthopedic specialist"),
        ("child doctor", "Pediatrician"),
        ("ear doctor", "ENT specialist"),
        ("kidney doctor", "Nephrologist"),
        ("general doctor", "General physician"),
    ],
)
def test_natural_language_specialty_mapping_discovers_real_doctors(db, phrase, expected_label):
    patient, _, _, _ = _seed_bhimavaram_and_vijayawada(db)
    assert normalize_specialty(phrase)["label"] == expected_label
    result = discover_appointments(db=db, patient=patient, specialty=phrase)
    assert result["success"] is True
    assert result["status"] == "AVAILABLE"
    assert result["consultation_fee"] >= 400
    assert result["available_slots"]


@pytest.mark.parametrize("city_variant", ["Bhimavaram", "bhimavaram", "Bheemavaram", "Bhimavram"])
def test_bhimavaram_heart_doctor_discovery_without_date_and_spelling_variants(db, city_variant):
    patient, _, _, _ = _seed_bhimavaram_and_vijayawada(db)
    result = discover_appointments(db=db, patient=patient, specialty="heart doctor", city=city_variant)
    assert result["success"] is True
    assert result["doctor"] == "Dr. Ramesh Rao (Synthetic)"
    assert result["organization"] == "Synthetic Vritan Heart Hospital"
    assert result["consultation_fee"] == 600
    assert result["city"] == "Bhimavaram"
    assert len(result["available_slots"]) >= 2


def test_distinguishes_no_doctors_in_location_and_no_slots_on_date(db):
    patient, _, docs, tomorrow = _seed_bhimavaram_and_vijayawada(db)

    # Kidney doctor is only in Vijayawada, not Bhimavaram
    no_loc = discover_appointments(db=db, patient=patient, specialty="kidney doctor", city="Bhimavaram")
    assert no_loc["success"] is False
    assert no_loc["status"] == "NO_DOCTORS_IN_LOCATION"
    assert "Vijayawada" in no_loc["nearby_locations"]
    assert no_loc["available_specialties_in_city"]

    # Cardiologist in Bhimavaram has availability on `tomorrow`, mark `other_day` as doctor leave
    from appointment_models import DoctorAvailabilityException
    other_day_obj = tomorrow + timedelta(days=1)
    db.add(DoctorAvailabilityException(
        doctor_id=docs["Cardiology"]["doctor_id"],
        exception_date=other_day_obj,
        exception_type="Holiday",
        is_recurring=False,
    ))
    db.commit()
    other_day = other_day_obj.isoformat()
    no_date = discover_appointments(
        db=db,
        patient=patient,
        specialty="heart doctor",
        city="Bhimavaram",
        date=other_day,
    )
    assert no_date["success"] is False
    assert no_date["status"] == "NO_SLOTS_ON_DATE"
    assert any(alt["date"] == tomorrow.isoformat() for alt in no_date["alternative_dates"])


def test_booking_duplicate_prevention_rescheduling_and_cancellation(db):
    patient, patient2, docs, tomorrow = _seed_bhimavaram_and_vijayawada(db)
    cardio = docs["Cardiology"]
    disc = discover_appointments(db=db, patient=patient, specialty="heart doctor", city="Bhimavaram", date=tomorrow.isoformat())
    slots = disc["available_slots"]
    assert len(slots) >= 2

    first_booking = book_appointment(
        BookAppointmentRequest(
            doctor_id=cardio["doctor_id"],
            department_id=cardio["department_id"],
            branch_id=cardio["branch_id"],
            organization_id=cardio["organization_id"],
            date=tomorrow.isoformat(),
            time=slots[0]["time"],
            slot_id=slots[0]["slot_id"],
            appointment_type="Hospital",
        ),
        db=db,
        patient=patient,
    )
    apt_uid = first_booking["id"]

    # Same patient booking a second slot with the same doctor on the same day is blocked (409)
    with pytest.raises(HTTPException) as dup_exc:
        book_appointment(
            BookAppointmentRequest(
                doctor_id=cardio["doctor_id"],
                department_id=cardio["department_id"],
                branch_id=cardio["branch_id"],
                organization_id=cardio["organization_id"],
                date=tomorrow.isoformat(),
                time=slots[1]["time"],
                slot_id=slots[1]["slot_id"],
                appointment_type="Hospital",
            ),
            db=db,
            patient=patient,
        )
    assert dup_exc.value.status_code == 409

    # Different patient cannot book already-booked slot[0]
    with pytest.raises(HTTPException) as taken_exc:
        book_appointment(
            BookAppointmentRequest(
                doctor_id=cardio["doctor_id"],
                department_id=cardio["department_id"],
                branch_id=cardio["branch_id"],
                organization_id=cardio["organization_id"],
                date=tomorrow.isoformat(),
                time=slots[0]["time"],
                slot_id=slots[0]["slot_id"],
                appointment_type="Hospital",
            ),
            db=db,
            patient=patient2,
        )
    assert taken_exc.value.status_code == 400

    # Reschedule patient 1 from slot[0] to slot[1]
    from services.voice.tools import VoiceAgentTools
    tools = VoiceAgentTools(db, patient)
    resched = json.loads(tools.reschedule_appointment(
        appointment_uid=apt_uid,
        new_date=tomorrow.isoformat(),
        new_time=slots[1]["time"],
        new_slot_id=slots[1]["slot_id"],
    ))
    assert resched["status"] == "success"
    assert db.get(AppointmentSlot, slots[0]["slot_id"]).status == "AVAILABLE"
    assert db.get(AppointmentSlot, slots[1]["slot_id"]).status == "BOOKED"

    # Cancel frees slot[1]
    cancel_appointment(apt_uid, db=db, patient=patient)
    assert db.get(AppointmentSlot, slots[1]["slot_id"]).status == "AVAILABLE"
    assert db.query(Appointment).filter(Appointment.appointment_uid == apt_uid).one().status == "Cancelled"


def test_voice_agent_casual_confirmation_and_preference_preservation(db):
    patient, _, _, _ = _seed_bhimavaram_and_vijayawada(db)
    assert _is_booking_confirmation("Yeah, sounds good, go ahead and book it") is True
    assert _is_booking_confirmation("Yes please!") is True
    assert _is_booking_confirmation("Yes, but change the time") is False
    assert _is_booking_confirmation("No, maybe tomorrow") is False

    agent = VoiceAgentCore(db, patient)
    agent.client = MagicMock()
    agent.chat = MagicMock()
    agent.chat.get_history.return_value = []

    fc = MagicMock()
    fc.name = "find_doctor_appointment"
    fc.args = {"specialty": "heart doctor", "city": "Bhimavaram"}
    resp = MagicMock()
    resp.function_calls = [fc]
    agent.chat.send_message.return_value = resp

    reply = asyncio.run(agent.process_user_input("I am in Bhimavaram and I want to appointment of heart doctor"))
    assert "Dr. Ramesh Rao (Synthetic)" in reply
    assert "Synthetic Vritan Heart Hospital" in reply
    assert "₹600" in reply
    assert agent.state["appointment_state"] == "READY_FOR_CONFIRMATION"
    assert agent.state["preferences"]["city"] == "Bhimavaram"
    assert agent.state["preferences"]["specialty"] == "heart doctor"

    with pytest.MonkeyPatch.context() as patch:
        book = MagicMock()
        patch.setattr(agent.tools_handler, "book_appointment", book)
        fee_reply = asyncio.run(agent.process_user_input("Yes, how much is the visit?"))
        assert "₹600" in fee_reply and "Want me to book" in fee_reply
        assert agent.state["appointment_state"] == "READY_FOR_CONFIRMATION"
        book.assert_not_called()
    assert not _is_booking_confirmation("Can you book an appointment?")
    assert not _is_booking_confirmation("Is it booked already?")


def test_discovery_does_not_create_default_weekday_slots(db):
    patient, _, doctors, tomorrow = _seed_bhimavaram_and_vijayawada(db)
    doctor_id = doctors["Cardiology"]["doctor_id"]
    for row in db.query(DoctorAvailability).filter_by(doctor_id=doctor_id):
        row.is_deleted = True
    db.commit()
    result = discover_appointments(db=db, patient=patient, specialty="heart doctor", city="Bhimavaram",
                                   date=tomorrow.isoformat())
    assert not result["success"]
    assert db.query(AppointmentSlot).filter_by(doctor_id=doctor_id).count() == 0


def test_doctor_does_not_get_overlapping_slots_at_another_branch(db):
    patient, _, doctors, tomorrow = _seed_bhimavaram_and_vijayawada(db)
    original = doctors["Cardiology"]
    other = doctors["Nephrology"]
    doctor = original["doctor_id"]
    db.add(BranchDoctorAffiliation(doctor_id=doctor, branch_id=other["branch_id"],
                                  department_id=other["department_id"], status="ACTIVE"))
    db.add(DoctorAvailability(doctor_id=doctor, branch_id=other["branch_id"], day_of_week=tomorrow.weekday(),
                              start_time="10:15", end_time="12:15", slot_duration_minutes=30))
    db.commit()
    user = db.get(User, patient.user_id)
    first = get_slots(doctor, tomorrow.isoformat(), db, user, original["branch_id"])
    second = get_slots(doctor, tomorrow.isoformat(), db, user, other["branch_id"])
    assert [slot["time"] for slot in first] == ["10:00 AM", "10:30 AM", "11:00 AM"]
    assert [slot["time"] for slot in second] == ["11:45 AM"]


@pytest.mark.parametrize("action", ["cancel_appointment", "reschedule_appointment"])
def test_voice_reads_back_existing_appointment_before_changing_it(db, action):
    patient, _, _, tomorrow = _seed_bhimavaram_and_vijayawada(db)
    agent = VoiceAgentCore(db, patient)
    agent.client = True
    agent.chat = MagicMock()
    mutation = MagicMock(return_value=json.dumps({"status": "success", "date": tomorrow.isoformat(), "time": "11:00 AM"}))
    setattr(agent.tools_handler, action, mutation)
    agent.tools_handler.get_my_appointments = MagicMock(return_value=json.dumps({"status": "success", "appointments": [
        {"appointment_uid": "APT-TEST", "doctor_name": "Synthetic Doctor", "date": tomorrow.isoformat(),
         "time": "10:00 AM", "can_cancel": True}
    ]}))
    reply = agent._confirm_appointment_change(action, {"new_date": tomorrow.isoformat(), "new_time": "11:00 AM"})
    assert "Synthetic Doctor" in reply and "10:00 AM" in reply
    mutation.assert_not_called()
    asyncio.run(agent.process_user_input("Yes, please"))
    mutation.assert_called_once()
    assert mutation.call_args.kwargs["appointment_uid"] == "APT-TEST"


def test_live_directory_keeps_unscheduled_doctors_separate_from_offers(db):
    patient, _, doctors, tomorrow = _seed_bhimavaram_and_vijayawada(db)
    cardio = doctors["Cardiology"]
    user = User(role="doctor", verification_status="APPROVED")
    db.add(user)
    db.flush()
    db.add(Doctor(user_id=user.id, full_name="Mira Sample", specialization="Cardiology",
                  medical_license_number="TEST-MIXED", is_verified=True, verification_status="APPROVED",
                  practice_type="Hospital / Healthcare Organization"))
    db.add(BranchDoctorAffiliation(doctor_id=user.id, branch_id=cardio["branch_id"],
                                   department_id=cardio["department_id"], status="ACTIVE"))
    db.add(DoctorAvailability(doctor_id=user.id, branch_id=None, day_of_week=tomorrow.weekday(),
                              start_time="10:00", end_time="11:00", slot_duration_minutes=30))
    db.commit()
    agent = VoiceAgentCore(db, patient)
    agent.client = True
    agent.chat = MagicMock()
    tools = agent.tools_handler
    directory = json.loads(tools.search_doctors(cardio["department_id"]))
    assert {d["id"] for d in directory["doctors"]} == {user.id, cardio["doctor_id"]}
    result = json.loads(tools.find_doctor_appointment(specialty="cardiology", city="Bhimavaram"))
    assert [d["doctor_id"] for d in result["doctors_without_slots"]] == [user.id]
    assert [d["doctor_id"] for d in result["options"]] == [cardio["doctor_id"]]
    assert "Mira Sample" in agent._apply_discovery(result)
    assert agent.state["doctor"] == cardio["doctor_id"]
    assert not json.loads(tools.find_available_slots(user.id, tomorrow.isoformat()))["slots"]

    # Asking about a different clinician must not read back or leave the
    # previous offer available for confirmation.
    reply = asyncio.run(agent.process_user_input("What is the fee for Dr. Mira Sample?"))
    assert "Mira Sample" in reply and "600" not in reply
    assert not agent.current_offer and agent.state["slot"] is None
    assert "couldn't find" in asyncio.run(agent.process_user_input("Find Dr. Mira Sample Rao"))

    agent.state["preferences"]["city"] = "Vijayawada"
    reply = asyncio.run(agent.process_user_input("Is Mira Sample available at Synthetic Vritan Heart Hospital?"))
    assert "Mira Sample" in reply and "Bhimavaram Main" in reply and "no open" in reply
    assert not agent.current_offer and not agent.state["candidate_options"]
    assert agent.state["slot"] is None and agent.state["appointment_state"] == "IDLE"
    fallback = agent._try_resilient_fallback("Find Doctor Mira Sample", None)
    assert "Mira Sample" in fallback and "no open" in fallback
    assert "couldn't find" in asyncio.run(agent.process_user_input("Find Dr. Unknown Person"))
    assert json.loads(tools.find_doctor_appointment(
        doctor_name="Mira Sample", hospital_name="Synthetic Coastal Care Hospital"
    ))["status"] == "NO_MATCHING_HOSPITAL"
    assert json.loads(tools.find_doctor_appointment(doctor_name="Mir"))["status"] == "NO_MATCHING_DOCTOR"
    assert db.query(Appointment).count() == 0


def test_voice_slot_selection_rechecks_branch_and_approval(db):
    patient, _, doctors, tomorrow = _seed_bhimavaram_and_vijayawada(db)
    original, other = doctors["Cardiology"], doctors["Nephrology"]
    doctor_id = original["doctor_id"]
    db.add(BranchDoctorAffiliation(doctor_id=doctor_id, branch_id=other["branch_id"],
                                   department_id=other["department_id"], status="ACTIVE"))
    db.add(DoctorAvailability(doctor_id=doctor_id, branch_id=other["branch_id"], day_of_week=tomorrow.weekday(),
                              start_time="14:00", end_time="15:00", slot_duration_minutes=30))
    db.commit()
    tools = VoiceAgentCore(db, patient).tools_handler
    date_str = tomorrow.isoformat()
    slots = json.loads(tools.find_available_slots(doctor_id, date_str, branch_id=other["branch_id"]))["slots"]
    assert len(slots) == 2 and all(s["branch_id"] == other["branch_id"] for s in slots)
    args = dict(doctor_id=doctor_id, date=date_str, time=slots[0]["time"], slot_id=slots[0]["id"])
    selected = json.loads(tools.select_appointment_slot(**args))
    assert selected["branch_id"] == other["branch_id"] and selected["department_id"] == other["department_id"]
    assert not json.loads(tools.select_appointment_slot(**args, branch_id=original["branch_id"]))["success"]
    assert not json.loads(tools.select_appointment_slot(**{**args, "slot_id": slots[1]["id"]}))["success"]
    db.get(Branch, other["branch_id"]).is_active = False
    db.commit()
    assert not json.loads(tools.select_appointment_slot(**args))["success"]
    rejected = json.loads(tools.book_appointment(**args, appointment_type="Hospital",
                          branch_id=other["branch_id"], organization_id=other["organization_id"],
                          department_id=other["department_id"]))
    assert rejected["status_code"] == 409
    assert db.query(Appointment).count() == 0
