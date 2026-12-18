from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from appointment_models import Appointment, AppointmentSlot, DoctorAvailability
from appointment_utils import get_current_ist_time
from database import Base, get_db
from models import Admin, Doctor, Patient, User
from notification_models import NotificationPreference
from org_models import Branch, BranchDoctorAffiliation, Organization, OrganizationMembership
from routers import appointments, doctor, doctor_schedule
from routers.api.v1.notifications import preferences_router
from security import create_access_token
from services.governance import enforce_governance_access

SCHEDULE = "/api/v1/doctor-schedule"
PREF = "/api/v1/notification-preferences"


def headers(user_id, role):
    return {"Authorization": "Bearer " + create_access_token(
        user_id=user_id, role=role, email=None, mobile=None, is_verified=True,
    )}


def period(day, start, end):
    return {"day_of_week": day, "start_time": start, "end_time": end}


@pytest.fixture
def env():
    target = os.environ.get("VRITAN_ISOLATED_CLINICIAN_SCHEDULE_URL")
    if target:
        url = make_url(target)
        assert url.drivername == "mysql+pymysql" and url.host == "127.0.0.1" and url.port >= 20000
        assert url.database.startswith("vritan_schedule_test_")
        expected_data = Path(os.environ["VRITAN_ISOLATED_CLINICIAN_SCHEDULE_DATADIR"]).resolve()
        assert expected_data.parent.name.startswith("vritan-schedule-maria-")
        engine = create_engine(url, hide_parameters=True)
        with engine.connect() as connection:
            name, port, datadir, version = connection.exec_driver_sql("SELECT DATABASE(), @@port, @@datadir, VERSION()").one()
            assert (name, port, Path(datadir).resolve()) == (url.database, url.port, expected_data)
            assert "MariaDB" in version and not inspect(connection).get_table_names()
    else:
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    app = FastAPI(dependencies=[Depends(enforce_governance_access)])
    for router in (doctor_schedule.router, doctor.router, appointments.router, preferences_router):
        app.include_router(router)

    def db_session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = db_session
    day = get_current_ist_time().date() + timedelta(days=12)
    with Session(engine, expire_on_commit=False) as db:
        roles = {"doctor": "doctor", "other": "doctor", "pending": "doctor", "suspended": "doctor",
                 "hospital": "hospital_admin", "branch_admin": "branch_admin", "foreign": "hospital_admin",
                 "patient": "patient", "second_patient": "patient"}
        users = {key: User(role=role, verification_status={"pending": "PENDING", "suspended": "SUSPENDED"}.get(key, "APPROVED"))
                 for key, role in roles.items()}
        db.add_all(users.values())
        administrator = Admin(email="schedule-admin@example.test", password="unused-fixture", is_active=True)
        db.add(administrator)
        db.flush()
        for i, key in enumerate(("doctor", "other", "pending", "suspended")):
            db.add(Doctor(user_id=users[key].id, full_name=f"Fictional Doctor {i}", email=f"doctor-{i}@example.test",
                          phone=f"20255501{i:02}", medical_license_number=f"FIXTURE-{i}",
                          verification_status="PENDING" if key == "pending" else "APPROVED", is_verified=key != "pending"))
        hospitals = [Organization(name=name, is_active=True, verification_status="APPROVED")
                     for name in ("Fixture Hospital", "Other Hospital")]
        db.add_all(hospitals)
        db.flush()
        branches = [Branch(organization_id=hospitals[owner].id, name=name, status="ACTIVE", is_active=True)
                    for owner, name in ((0, "North"), (0, "South"), (1, "East"), (1, "Unaffiliated"))]
        db.add_all(branches)
        patient = Patient(user_id=users["patient"].id, patient_uid="PAT-FIXTURE", full_name="Fictional Person",
                          mobile="2025550108", is_primary=True)
        db.add(patient)
        db.flush()
        db.add_all([
            OrganizationMembership(user_id=users["hospital"].id, organization_id=hospitals[0].id, role="admin", status="ACTIVE"),
            OrganizationMembership(user_id=users["foreign"].id, organization_id=hospitals[1].id, role="admin", status="ACTIVE"),
            OrganizationMembership(user_id=users["branch_admin"].id, organization_id=hospitals[0].id, branch_id=branches[0].id,
                                   role="branch_admin", status="ACTIVE"),
        ])
        db.add_all(BranchDoctorAffiliation(doctor_id=users["doctor"].id, branch_id=branch.id, status="ACTIVE")
                   for branch in branches[:3])
        db.commit()
        ids = {key: user.id for key, user in users.items()}
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, db=db, ids=ids, day=day, week=day.weekday(),
                                  branch=[branch.id for branch in branches],
                                  headers={**{key: headers(user.id, user.role) for key, user in users.items()},
                                           "admin": headers(administrator.id, "admin")},
                                  patient=patient.id)
    engine.dispose()


def write(env, branch, start, end, key="doctor", status=200):
    data = {"branch_id": branch, "slot_duration_minutes": 30,
            "availability": [period(env.week, start, end)] if start else []}
    result = env.client.put(SCHEDULE + "/availability", headers=env.headers[key], json=data)
    assert result.status_code == status, result.text
    return result


def test_weekly_crud_isolated_by_doctor_branch_and_hospital(env):
    assert env.client.get(SCHEDULE + "/availability").status_code == 401
    doctor, other = env.ids["doctor"], env.ids["other"]
    north, south, east, foreign = env.branch
    assert env.client.get(SCHEDULE + "/scopes", headers=env.headers["doctor"]).json()["independent"] is True
    write(env, None, "07:00", "08:00")
    write(env, north, "09:00", "10:00")
    write(env, south, "11:00", "12:00")
    write(env, east, "13:00", "14:00")
    write(env, None, "09:00", "10:00", "other")
    write(env, north, "09:30", "10:30")
    write(env, north, "09:30", "10:30")  # Idempotent replay.
    write(env, foreign, "15:00", "16:00", status=403)
    write(env, south, "09:30", "10:30", status=409)
    write(env, south, None, None)
    rows = {(a.doctor_id, a.branch_id, a.start_time) for a in env.db.query(DoctorAvailability)}
    assert rows == {(doctor, None, "07:00"), (doctor, north, "09:30"),
                    (doctor, east, "13:00"), (other, None, "09:00")}
    for actor, allowed, denied in (("hospital", north, east), ("branch_admin", north, south), ("foreign", east, north)):
        query = {"doctor_id": doctor, "branch_id": allowed}
        result = env.client.get(SCHEDULE + "/availability", headers=env.headers[actor], params=query)
        assert result.status_code == 200
        assert result.json()["branch_id"] == allowed
        query["branch_id"] = denied
        assert env.client.get(SCHEDULE + "/availability", headers=env.headers[actor], params=query).status_code == 403
        write(env, allowed, "15:00", "16:00", actor, status=403)
    assert env.client.get(SCHEDULE + "/availability", headers=env.headers["other"], params={"doctor_id": doctor}).status_code == 403
    assert env.client.get(SCHEDULE + "/availability", headers=env.headers["admin"],
                          params={"doctor_id": doctor, "branch_id": east}).status_code == 200
    for actor in ("pending", "suspended"):
        write(env, None, "09:00", "10:00", actor, status=403)
    legacy = env.client.post("/doctor/availability", headers=env.headers["doctor"],
                             json={"availabilities": [period(env.week, "07:30", "08:30")]})
    assert legacy.status_code == 200, legacy.text
    assert [a["start_time"] for a in env.client.get("/doctor/availability", headers=env.headers["doctor"]).json()] == ["07:30"]
    assert env.db.query(DoctorAvailability).filter_by(doctor_id=doctor, branch_id=north).count() == 1


@pytest.mark.parametrize("entries", [
    [("10:00", "09:00")], [("25:00", "26:00")], [("09:00", "09:10")],
    [("09:00", "10:00"), ("09:00", "10:00")], [("09:00", "10:00"), ("09:30", "11:00")],
])
def test_invalid_schedule_keeps_saved_period(env, entries):
    write(env, None, "07:00", "08:00")
    data = {"availability": [period(env.week, start, end) for start, end in entries]}
    assert env.client.put(SCHEDULE + "/availability", headers=env.headers["doctor"], json=data).status_code == 422
    assert env.client.get(SCHEDULE + "/availability", headers=env.headers["doctor"]).json()["availability"] == [
        period(env.week, "07:00", "08:00")
    ]


def test_schedule_edits_keep_bookings_and_protect_dates(env):
    doctor, branch = env.ids["doctor"], env.branch[0]
    write(env, branch, "09:00", "11:00")
    write(env, None, "13:00", "14:00")
    booked = AppointmentSlot(doctor_id=doctor, branch_id=branch, date=env.day, start_time="09:00", end_time="09:30", status="BOOKED")
    stale = AppointmentSlot(doctor_id=doctor, branch_id=branch, date=env.day, start_time="10:30", end_time="11:00")
    unrelated = AppointmentSlot(doctor_id=doctor, date=env.day, start_time="13:00", end_time="13:30")
    env.db.add_all([booked, stale, unrelated])
    env.db.flush()
    env.db.add(Appointment(doctor_id=doctor, patient_id=env.patient, branch_id=branch, slot_id=booked.id, status="Confirmed"))
    env.db.commit()

    write(env, branch, None, None, status=409)
    leave = {"exception_date": env.day.isoformat(), "exception_type": "Leave"}
    assert env.client.post(SCHEDULE + "/exceptions", headers=env.headers["doctor"], json=leave).status_code == 409
    write(env, branch, "09:00", "10:00")
    for slot in (booked, stale, unrelated):
        env.db.refresh(slot)
    assert booked.status == "BOOKED" and not booked.is_deleted
    assert stale.is_deleted and not unrelated.is_deleted

    future = env.day + timedelta(days=1)
    leave["exception_date"] = future.isoformat()
    result = env.client.post(SCHEDULE + "/exceptions", headers=env.headers["doctor"], json=leave)
    assert result.status_code == 200, result.text
    exception = result.json()["id"]
    changed = env.client.post(SCHEDULE + "/exceptions", headers=env.headers["doctor"],
                              json={**leave, "exception_type": "Partial", "start_time": "09:00", "end_time": "10:00"})
    assert changed.json()["id"] == exception
    assert env.client.delete(f"{SCHEDULE}/exceptions/{exception}", headers=env.headers["other"]).status_code == 404
    assert env.client.delete(f"{SCHEDULE}/exceptions/{exception}", headers=env.headers["doctor"]).status_code == 200
    assert env.client.get(SCHEDULE + "/exceptions", headers=env.headers["doctor"]).json() == []


def test_notification_preferences_persist_and_reject_other_account_fields(env):
    client = env.client
    assert client.get(PREF).status_code == 401
    first, second = env.headers["patient"], env.headers["second_patient"]
    assert client.get(PREF, headers=first).json()["data"]["channel_email"] is False
    data = {"channel_in_app": False, "channel_email": True}
    assert client.patch(PREF, headers=first, json=data).status_code == 200
    assert client.get(PREF, headers=first).json()["data"]["channel_email"] is True
    assert client.get(PREF, headers=second).json()["data"]["channel_email"] is False
    for invalid in ({**data, "user_id": env.ids["second_patient"]}, {**data, "channel_email": "true"}):
        assert client.patch(PREF, headers=first, json=invalid).status_code == 422
    assert client.patch(PREF, headers=first, json={"channel_in_app": True, "channel_email": False}).status_code == 200
    pref = env.db.query(NotificationPreference).one()
    assert pref.user_id == env.ids["patient"] and pref.channel_in_app and not pref.channel_email


def test_legacy_schedule_overrides_use_the_same_owner_scope(env):
    location = "/doctor/availability/exceptions"
    payload = {"exception_date": env.day.isoformat(), "exception_type": "Leave"}
    result = env.client.post(location, headers=env.headers["doctor"], json=payload)
    assert result.status_code == 200, result.text
    owned = env.client.get(location, headers=env.headers["doctor"]).json()
    assert len(owned) == 1 and owned[0]["exception_date"] == env.day.isoformat()
    assert env.client.get(location, headers=env.headers["other"]).json() == []
    denied = env.client.post(location, headers=env.headers["suspended"], json=payload)
    assert denied.status_code == 403


def test_mariadb_concurrent_branch_edits_cannot_overlap(env):
    if env.db.bind.dialect.name != "mysql":
        pytest.skip("Requires a fresh isolated MariaDB schedule schema")
    barrier = Barrier(2, timeout=8)

    def update(branch_id):
        barrier.wait()
        return env.client.put(SCHEDULE + "/availability", headers=env.headers["doctor"],
                              json={"branch_id": branch_id, "availability": [period(env.week, "09:00", "10:00")]}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(update, env.branch[:2]))
    assert sorted(statuses) == [200, 409]
    assert env.db.query(DoctorAvailability).filter_by(doctor_id=env.ids["doctor"]).count() == 1

