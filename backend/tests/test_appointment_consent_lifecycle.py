from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import appointment_utils
from database import Base, get_db
from models import AccessRequest, Appointment, AppointmentSlot, Doctor, DoctorAvailability, Patient, User
from routers import appointments, auth, doctor, patient_portal
from security import create_access_token


NOW_IST = datetime(2026, 7, 12, 10, 0, tzinfo=appointment_utils.IST)


def headers(user: User) -> dict[str, str]:
    token = create_access_token(user_id=user.id, role=user.role, email=None, mobile=None, is_verified=True)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def flow(monkeypatch):
    for module in (appointment_utils, appointments, patient_portal):
        monkeypatch.setattr(module, "get_current_ist_time", lambda: NOW_IST)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    app = FastAPI()
    for module in (appointments, auth, doctor, patient_portal):
        app.include_router(module.router)

    def test_db():
        with session() as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    with session() as db, TestClient(app) as client:
        patient_user = User(role="patient")
        other_patient_user = User(role="patient")
        doctor_user = User(role="doctor", verification_status="APPROVED")
        other_doctor_user = User(role="doctor", verification_status="APPROVED")
        db.add_all([patient_user, other_patient_user, doctor_user, other_doctor_user])
        db.flush()
        patient = Patient(user_id=patient_user.id, patient_uid="PAT-TEST", full_name="Test Patient")
        other_patient = Patient(user_id=other_patient_user.id, patient_uid="PAT-OTHER", full_name="Other Patient")
        for user in (doctor_user, other_doctor_user):
            db.add(Doctor(user_id=user.id, full_name="Test Doctor", is_verified=True, verification_status="APPROVED"))
        db.add_all([patient, other_patient])
        db.commit()
        yield SimpleNamespace(
            db=db, client=client, patient=patient, other_patient=other_patient,
            patient_user=patient_user, other_patient_user=other_patient_user,
            doctor=doctor_user, other_doctor=other_doctor_user,
        )
    engine.dispose()


def add_appointment(flow, status="Confirmed", *, days=0, start="10:00", end="10:30", **fields):
    doctor_id = fields.pop("doctor_id", flow.doctor.id)
    slot = AppointmentSlot(
        doctor_id=fields.pop("slot_doctor_id", doctor_id),
        date=NOW_IST.date() + timedelta(days=days), start_time=start, end_time=end,
        status="BOOKED", is_deleted=fields.pop("slot_deleted", False),
    )
    flow.db.add(slot)
    flow.db.flush()
    apt = Appointment(
        patient_id=fields.pop("patient_id", flow.patient.id), doctor_id=doctor_id,
        slot_id=slot.id, status=status, **fields,
    )
    flow.db.add(apt)
    flow.db.commit()
    return apt, slot


def request_access(flow, user=None, uid=None):
    return flow.client.post(
        f"/doctor/request-access/{uid or flow.patient.patient_uid}",
        headers=headers(user or flow.doctor),
    )


@pytest.mark.parametrize("initial_status", ["Confirmed", "Booked", "Checked-In", "Waiting", "Consultation Started"])
def test_own_doctor_can_start_continue_and_complete(flow, initial_status):
    apt, _ = add_appointment(flow, initial_status)
    base = "/api/v1/appointments"
    doctor_headers = headers(flow.doctor)
    assert flow.client.put(f"{base}/{apt.id}/start", headers=doctor_headers).status_code == 200
    assert flow.client.put(f"{base}/{apt.appointment_uid}/start", headers=doctor_headers).status_code == 200
    flow.db.refresh(apt)
    assert apt.status == (initial_status if initial_status == "Consultation Started" else "In Progress")
    assert flow.client.put(f"{base}/{apt.appointment_uid}/complete", headers=doctor_headers).status_code == 200
    flow.db.refresh(apt)
    assert apt.status == "Completed"
    completed_at = apt.completed_at
    assert completed_at is not None
    assert flow.client.put(f"{base}/{apt.id}/complete", headers=doctor_headers).status_code == 200
    assert flow.client.put(f"{base}/{apt.id}/start", headers=doctor_headers).status_code == 409
    flow.db.refresh(apt)
    assert apt.completed_at == completed_at


@pytest.mark.parametrize("status,days,start,end", [
    ("Requested", 0, "10:00", "10:30"),
    ("Cancelled", 0, "10:00", "10:30"),
    ("Missed", 0, "10:00", "10:30"),
    ("Rescheduled", 0, "10:00", "10:30"),
    ("Confirmed", 1, "10:00", "10:30"),
    ("Confirmed", 0, "09:30", "10:00"),
])
def test_doctor_cannot_start_or_complete_ineligible_state(flow, status, days, start, end):
    apt, _ = add_appointment(flow, status, days=days, start=start, end=end)
    for action in ("start", "complete"):
        response = flow.client.put(f"/api/v1/appointments/{apt.id}/{action}", headers=headers(flow.doctor))
        assert response.status_code == 409
    flow.db.refresh(apt)
    assert apt.status == status
    assert apt.completed_at is None


def test_lifecycle_roles_ownership_and_cancel_retry(flow):
    apt, slot = add_appointment(flow)
    for action in ("start", "complete"):
        path = f"/api/v1/appointments/{apt.id}/{action}"
        assert flow.client.put(path, headers=headers(flow.other_doctor)).status_code == 403
        assert flow.client.put(path, headers=headers(flow.patient_user)).status_code == 403

    path = f"/patient/appointments/{apt.appointment_uid}/cancel"
    assert flow.client.post(path, headers=headers(flow.other_patient_user)).status_code == 404
    assert flow.client.post(path, headers=headers(flow.patient_user)).status_code == 200
    flow.db.refresh(slot)
    assert slot.status == "AVAILABLE"
    slot.status = "LOCKED"
    flow.db.commit()
    assert flow.client.post(path, headers=headers(flow.patient_user)).status_code == 200
    flow.db.refresh(slot)
    assert slot.status == "LOCKED"


def test_cancelled_slot_is_visible_and_can_be_rebooked(flow):
    apt, slot = add_appointment(flow, days=1)
    flow.db.add(DoctorAvailability(
        doctor_id=flow.doctor.id, day_of_week=slot.date.weekday(),
        start_time=slot.start_time, end_time=slot.end_time, slot_duration_minutes=30,
    ))
    flow.db.commit()
    cancel = f"/patient/appointments/{apt.appointment_uid}/cancel"
    assert flow.client.post(cancel, headers=headers(flow.patient_user)).status_code == 200

    other_patient_headers = headers(flow.other_patient_user)
    slots = flow.client.get(
        "/api/v1/appointments/slots", headers=other_patient_headers,
        params={"doctor_id": flow.doctor.id, "date": slot.date.isoformat()},
    )
    assert slots.status_code == 200
    assert next(row for row in slots.json() if row["id"] == slot.id)["available"] is True

    payload = {"doctor_id": flow.doctor.id, "date": slot.date.isoformat(), "start_time": slot.start_time}
    locked = flow.client.post("/api/v1/appointments/slots/lock", headers=other_patient_headers, json=payload)
    assert locked.status_code == 200
    booked = flow.client.post(
        "/api/v1/appointments/book", headers=other_patient_headers,
        json={**payload, "slot_id": locked.json()["slot_id"], "time": slot.start_time},
    )
    assert booked.status_code == 201
    assert booked.json()["patient_id"] == flow.other_patient.id


def test_lists_mark_elapsed_appointments_missed_and_preserve_unfinished_consultations(flow):
    elapsed, _ = add_appointment(flow, start="09:30", end="10:00")
    unfinished, _ = add_appointment(flow, "In Progress", days=-1)
    today, _ = add_appointment(flow, "Booked")
    response = flow.client.get("/api/v1/appointments/my-appointments", headers=headers(flow.doctor))
    assert response.status_code == 200
    result = {row["id"]: row for row in response.json()}
    assert result[elapsed.id]["status"] == "Missed"
    assert result[unfinished.id]["status"] == "In Progress"
    assert result[today.id]["can_start"] is True

    response = flow.client.get("/patient/appointments", headers=headers(flow.patient_user))
    result = {row["id"]: row for row in response.json()}
    assert result[elapsed.id]["can_cancel"] is False
    assert result[unfinished.id]["can_cancel"] is False
    assert result[today.id]["can_cancel"] is True


@pytest.mark.parametrize("status,fields", [
    ("Cancelled", {}), ("Completed", {}), ("Missed", {}), ("Requested", {}),
    ("Rescheduled", {}), ("Confirmed", {"days": -1}), ("In Progress", {"days": -1}),
    ("In Progress", {"days": 1}), ("Confirmed", {"is_deleted": True}),
    ("Confirmed", {"slot_deleted": True}), ("Confirmed", {"start": "09:30", "end": "10:00"}),
    ("Confirmed", {"end": "bad"}),
])
def test_ineligible_appointment_cannot_justify_access(flow, status, fields):
    add_appointment(flow, status, **fields)
    assert request_access(flow).status_code == 403
    assert flow.db.query(AccessRequest).count() == 0


def test_doctor_cannot_use_another_doctors_slot_or_another_patients_appointment(flow):
    add_appointment(flow, doctor_id=flow.other_doctor.id)
    add_appointment(flow, slot_doctor_id=flow.other_doctor.id)
    add_appointment(flow, patient_id=flow.other_patient.id)
    assert request_access(flow).status_code == 403


def test_both_booking_routes_reject_slots_for_another_doctor(flow):
    _, slot = add_appointment(flow, "Cancelled", days=1)
    slot.status = "AVAILABLE"
    flow.db.commit()
    payload = {
        "doctor_id": flow.other_doctor.id, "date": slot.date.isoformat(),
        "time": slot.start_time, "slot_id": slot.id, "appointment_type": "Independent Clinic",
    }
    for path in ("/api/v1/appointments/book", "/patient/appointments/book"):
        assert flow.client.post(path, headers=headers(flow.patient_user), json=payload).status_code == 400
    flow.db.refresh(slot)
    assert slot.status == "AVAILABLE"
    assert flow.db.query(Appointment).count() == 1


def test_access_request_requires_authentication_verification_and_an_existing_patient(flow):
    add_appointment(flow)
    path = f"/doctor/request-access/{flow.patient.patient_uid}"
    assert flow.client.post(path).status_code == 401
    assert request_access(flow, flow.patient_user).status_code == 403
    assert request_access(flow, uid="PAT-UNKNOWN").status_code == 404
    flow.db.get(Doctor, flow.doctor.id).is_verified = False
    flow.db.commit()
    assert request_access(flow).status_code == 403


def test_pending_requests_require_current_eligibility_for_retry_and_approval(flow):
    apt, _ = add_appointment(flow)
    request = request_access(flow).json()
    assert request["status"] == "pending"
    apt.status = "Cancelled"
    flow.db.commit()
    assert request_access(flow).status_code == 403
    response = flow.client.post(
        f"/patient/access-requests/{request['id']}/approve", headers=headers(flow.patient_user),
    )
    assert response.status_code == 409
    assert flow.db.get(AccessRequest, request["id"]).status == "pending"


def test_valid_consultation_requests_consent_and_record_reads_require_unexpired_approval(flow):
    add_appointment(flow, "Cancelled", days=-1)
    add_appointment(flow, "In Progress", start="09:00", end="09:30")
    record_paths = (
        f"/doctor/patient/{flow.patient.patient_uid}/records",
        f"/doctor/patient/{flow.patient.id}/medical-records",
    )
    doctor_headers = headers(flow.doctor)
    request = request_access(flow).json()
    assert request["status"] == "pending"
    assert request_access(flow).json()["id"] == request["id"]
    status_path = f"/doctor/patient/{flow.patient.patient_uid}/access-status"
    assert flow.client.get(status_path, headers=doctor_headers).json()["status"] == "pending"
    for path in record_paths:
        assert flow.client.get(path, headers=doctor_headers).status_code == 403

    approval_path = f"/patient/access-requests/{request['id']}/approve"
    assert flow.client.post(approval_path, headers=headers(flow.other_patient_user)).status_code == 404
    approval = flow.client.post(approval_path, headers=headers(flow.patient_user))
    assert approval.status_code == 200
    assert approval.json()["status"] == "approved"
    assert flow.client.get(status_path, headers=doctor_headers).json()["status"] == "approved"
    for path in record_paths:
        assert flow.client.get(path, headers=doctor_headers).status_code == 200

    consent = flow.db.get(AccessRequest, request["id"])
    consent.expires_at = auth._now_utc() - timedelta(seconds=1)
    flow.db.commit()
    for path in record_paths:
        assert flow.client.get(path, headers=doctor_headers).status_code == 403
    replacement = request_access(flow).json()
    assert replacement["status"] == "pending"
    assert replacement["id"] != request["id"]


@pytest.mark.parametrize("status,expires_at", [("revoked", datetime(2099, 1, 1)), ("approved", None)])
def test_revoked_or_open_ended_consent_does_not_allow_record_access(flow, status, expires_at):
    flow.db.add(AccessRequest(
        patient_id=flow.patient.id, doctor_id=flow.doctor.id, status=status, expires_at=expires_at,
    ))
    flow.db.commit()
    for path in (
        f"/doctor/patient/{flow.patient.patient_uid}/records",
        f"/doctor/patient/{flow.patient.id}/medical-records",
    ):
        assert flow.client.get(path, headers=headers(flow.doctor)).status_code == 403
