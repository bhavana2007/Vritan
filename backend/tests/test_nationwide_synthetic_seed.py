from argparse import Namespace
import json
import os
from pathlib import Path
import sqlite3

import pytest

from synthetic_seed import run


def _options(**overrides):
    args = dict(action="plan", profile="small", seed=42, dataset=None, stress_multiplier=1, approve_stress=False,
                sqlite=None, new_sqlite=None, maria_datadir=None, confirm_target=None, indic_font=None)
    return Namespace(**{**args, **overrides})


def test_plan_has_exact_targets_and_no_files(tmp_path):
    report = run(_options(profile="demo"))
    assert report["counts"]["patients"] == 1500
    assert sum(city["available_slots"] for city in report["regions"].values()) == 15000
    assert len(report["regions"]) == 15
    assert not list(tmp_path.iterdir())


def test_existing_target_guard_and_stress_approval(tmp_path):
    wrong = tmp_path / "production.db"
    wrong.write_bytes(b"unrelated file")
    with pytest.raises(ValueError, match="isolated"):
        run(_options(action="apply", sqlite=wrong, confirm_target=wrong))
    with pytest.raises(ValueError, match="separate approval"):
        run(_options(action="apply", profile="stress", stress_multiplier=2, sqlite=wrong, confirm_target=wrong))
    assert wrong.read_bytes() == b"unrelated file"


def test_disposable_small_seed_integrity_and_idempotence(tmp_path):
    if not Path("C:/Windows/Fonts/Nirmala.ttc").is_file():
        pytest.skip("Requires a fixture font covering the Hindi, Telugu and Tamil scripts")
    sandbox = tmp_path / "Vritan-Manual-Test-Nationwide"
    result = run(_options(action="apply", new_sqlite=sandbox, confirm_target=sandbox))
    path = sandbox / "test_vritan.db"
    assert result["result"]["audit_events_created"] >= 200
    assert len(result["result"]["document_sha256"]) == 7
    assert Path(result["result"]["credential_manifest"]).is_file()
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("SELECT COUNT(*) FROM users WHERE role = 'patient' AND (firebase_uid IS NOT NULL OR phone_number IS NOT NULL)").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM diagnostic_order_assignments WHERE report_id IS NOT NULL").fetchone() == (35,)
        assert db.execute("SELECT COUNT(*) FROM pharmacy_prescription_orders").fetchone() == (50,)
        marker = db.execute("SELECT action FROM audit_logs WHERE event_type = 'SyntheticDatasetApplied'").fetchone()
        assert json.loads(marker[0])["result"]["regions"]["Bhimavaram"]["available_slots"] == 100
    again = run(_options(action="apply", sqlite=path, confirm_target=path))
    assert again["already_applied"]
    with pytest.raises(ValueError, match="already bound"):
        run(_options(action="apply", seed=99, sqlite=path, confirm_target=path))


def test_government_suppresses_rare_patients_and_free_text():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from database import Base
    from models import Admin, Doctor, Patient, Prescription, User
    from routers.api.v1.government import get_anonymized_public_health_analytics

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            clinician = User(role="doctor")
            owner = User(role="patient")
            db.add_all([clinician, owner])
            db.flush()
            db.add(Doctor(user_id=clinician.id))
            people = [Patient(user_id=owner.id, full_name="Private fixture patient") for _ in range(10)]
            db.add_all(people)
            db.flush()
            for patient in people:
                for label in ("Asthma", "Confidential Person Example"):
                    db.add(Prescription(prescription_id=f"{patient.id}-{label}", patient_id=patient.id,
                                        doctor_id=clinician.id, created_by=clinician.id, diagnosis=label, symptoms="fixture"))
            for i in range(12):
                db.add(Prescription(prescription_id=f"rare-{i}", patient_id=people[0].id, doctor_id=clinician.id,
                                    created_by=clinician.id, diagnosis="Hypertension", symptoms="fixture"))
            db.flush()
            response = get_anonymized_public_health_analytics(current_user=Admin(id=1), db=db)
            assert response["disease_surveillance"] == [{"condition": "Asthma", "cases": 10}]
            assert "Private fixture patient" not in json.dumps(response)
            assert "Confidential Person Example" not in json.dumps(response)
    finally:
        engine.dispose()


def test_mariadb_voice_and_patient_portal_cannot_double_book(monkeypatch):
    if os.getenv("VRITAN_RUN_SEEDED_MARIA_RACE") != "1":
        pytest.skip("Requires a freshly seeded disposable MariaDB database")
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from fastapi import HTTPException
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from appointment_models import Appointment, AppointmentSlot
    from appointment_utils import get_current_ist_time
    from database_connection import make_mysql_engine, mysql_url
    from models import Patient, User
    from routers.patient_portal import BookAppointmentRequest, book_appointment
    from services import email_service
    from services.appointment_discovery import discover_appointments
    from services.voice.tools import VoiceAgentTools

    url = mysql_url(os.environ["VRITAN_SYNTHETIC_MARIA_URL"])
    assert url.host == "127.0.0.1" and url.port >= 20000 and url.database.startswith("vritan_synthetic_")
    expected = Path(os.environ["VRITAN_SEEDED_MARIA_DATADIR"]).resolve()
    assert expected.name.startswith("vritan-synthetic-maria-")
    engine = make_mysql_engine(url)
    monkeypatch.setattr(email_service, "send_appointment_confirmation_email", lambda **_: None)
    try:
        with Session(engine) as db:
            database, datadir, version = db.connection().exec_driver_sql("SELECT DATABASE(), @@datadir, VERSION()").one()
            assert (database, Path(datadir).resolve()) == (url.database, expected)
            assert "mariadb" in version.lower()
            patients = db.scalars(select(Patient.id).join(User).where(
                User.email.like("patient-%.india-small@example.test"), Patient.city == "Bhimavaram", Patient.is_primary.is_(True),
            ).limit(2)).all()
            assert len(patients) == 2
            date = db.scalar(select(func.min(AppointmentSlot.date)).where(
                AppointmentSlot.date > get_current_ist_time().date(), AppointmentSlot.status == "AVAILABLE",
            ))
            result = discover_appointments(db, db.get(Patient, patients[0]), specialty="Cardiology", city="Bhimavaram", date=date.isoformat())
            assert result["status"] == "AVAILABLE"
            fields = ("doctor_id", "department_id", "branch_id", "organization_id", "date", "time", "slot_id", "appointment_type")
            payload = {key: result[key] for key in fields}

        start = Barrier(2, timeout=5)

        def booking(index):
            with Session(engine) as db:
                patient = db.get(Patient, patients[index])
                start.wait()
                if index == 0:
                    return json.loads(VoiceAgentTools(db, patient).book_appointment(**payload))["status"]
                try:
                    book_appointment(BookAppointmentRequest(**payload), db, patient)
                    return "success"
                except HTTPException as error:
                    assert error.status_code == 400
                    return "error"

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(booking, range(2))) == ["error", "success"]
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(Appointment).where(Appointment.slot_id == payload["slot_id"])) == 1
            assert db.get(AppointmentSlot, payload["slot_id"]).status == "BOOKED"
    finally:
        engine.dispose()
