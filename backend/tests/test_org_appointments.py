from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from appointment_models import Appointment, AppointmentSlot
from database import Base, get_db
from main import app
from models import Doctor, Patient, User
from org_models import Branch, Organization, OrganizationMembership
from security import create_access_token


@pytest.fixture
def organization_appointments(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            doctor_user = User(role="doctor")
            patient_user = User(role="patient")
            outsider = User(role="doctor")
            organization = Organization(name="Test hospital", vritan_id="VR-HOSP-000001")
            other_organization = Organization(name="Other test hospital")
            db.add_all([doctor_user, patient_user, outsider, organization, other_organization])
            db.flush()
            doctor = Doctor(user_id=doctor_user.id, full_name="Test Doctor")
            patient = Patient(user_id=patient_user.id, full_name="Test Patient")
            branch = Branch(organization_id=organization.id, name="Main Branch")
            other_branch = Branch(organization_id=other_organization.id, name="Other Branch")
            db.add_all([doctor, patient, branch, other_branch])
            db.flush()
            db.add(OrganizationMembership(organization_id=organization.id, user_id=doctor_user.id, role="doctor"))
            slot = AppointmentSlot(
                doctor_id=doctor.user_id, branch_id=branch.id, date=date(2026, 11, 24),
                start_time="09:00", end_time="09:30",
            )
            other_slot = AppointmentSlot(
                doctor_id=doctor.user_id, branch_id=other_branch.id, date=date(2026, 11, 24),
                start_time="10:00", end_time="10:30",
            )
            db.add_all([slot, other_slot])
            db.flush()
            appointment = Appointment(patient_id=patient.id, doctor_id=doctor.user_id, branch_id=branch.id, slot_id=slot.id)
            db.add_all([appointment, Appointment(
                patient_id=patient.id, doctor_id=doctor.user_id, branch_id=other_branch.id, slot_id=other_slot.id,
            )])
            db.commit()
            appointment_uid = appointment.appointment_uid
            foreign_branch_id = other_branch.id
            headers = [
                {"Authorization": f"Bearer {create_access_token(user_id=user.id, role=user.role, email=None, mobile=None, is_verified=True)}"}
                for user in (doctor_user, outsider)
            ]

        def override_get_db():
            with Session(engine) as db:
                yield db

        monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
        yield TestClient(app), headers, appointment_uid, foreign_branch_id
    finally:
        engine.dispose()


APPOINTMENTS_URL = "/api/v1/organizations/VR-HOSP-000001/appointments"


def test_get_organization_appointments_unauthorized():
    response = TestClient(app).get(APPOINTMENTS_URL)
    assert response.status_code in (401, 403)


def test_get_organization_appointments_valid(organization_appointments):
    client, (member, outsider), appointment_uid, foreign_branch_id = organization_appointments
    response = client.get(APPOINTMENTS_URL, headers=member)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 1
    assert [appointment["appointment_uid"] for appointment in data["appointments"]] == [appointment_uid]
    assert client.get(APPOINTMENTS_URL, headers=outsider).status_code == 403
    assert client.get(APPOINTMENTS_URL, headers=member, params={"branch_id": foreign_branch_id}).status_code == 403
