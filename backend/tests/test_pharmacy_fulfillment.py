from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Integer, String, UniqueConstraint, create_engine, inspect, select
from sqlalchemy.dialects.mysql import LONGTEXT, TINYINT
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from appointment_utils import get_current_ist_time
from database import Base, get_db
from models import AccessRequest, Admin, Appointment, AppointmentSlot, AuditLog, Doctor, Patient, PrescriptionVerification, User
from pharmacy_models import PHARMACY_FULFILLMENT_TABLES, Pharmacy, PharmacyInventoryBatch, PharmacyOrder, PharmacyOrderItem
from routers import auth, patient_portal, prescriptions
from routers.api.v1 import pharmacy
import security
from security import create_access_token
from services.consent import utc_now


def _headers(user_id, role):
    return {"Authorization": "Bearer " + create_access_token(
        user_id=user_id, role=role, email=None, mobile=None, is_verified=True,
    )}


@pytest.fixture(scope="module")
def staged_maria():
    maria_url = os.getenv("VRITAN_ISOLATED_MARIADB_URL")
    if not maria_url:
        yield None
        return
    url = make_url(maria_url)
    assert url.drivername == "mysql+pymysql" and url.host == "127.0.0.1"
    assert url.port and url.port >= 20000 and (url.database or "").startswith("vritan_phase3_test_")
    expected_datadir = Path(os.environ["VRITAN_ISOLATED_MARIADB_DATADIR"]).resolve()
    assert expected_datadir.parent.name.startswith("vritan-phase31-maria-")
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            name, port, datadir, version = connection.exec_driver_sql(
                "SELECT DATABASE(), @@port, @@datadir, VERSION()"
            ).one()
            assert (name, port, Path(datadir).resolve()) == (url.database, url.port, expected_datadir)
            assert "MariaDB" in version and not inspect(connection).get_table_names()

        legacy = [table for table in Base.metadata.sorted_tables if table.name not in PHARMACY_FULFILLMENT_TABLES]
        Base.metadata.create_all(engine, tables=legacy)
        with engine.begin() as connection:
            sentinel = connection.execute(User.__table__.insert().values(role="patient", verification_status="APPROVED"))
            sentinel_id = sentinel.inserted_primary_key[0]
            manual_order_id = connection.execute(
                PharmacyOrder.__table__.insert().values(source="External", status="Pending")
            ).inserted_primary_key[0]
            existing = {
                table.name: connection.exec_driver_sql(f"SHOW CREATE TABLE `{table.name}`").one()[1]
                for table in legacy
            }
            migration = Path(__file__).resolve().parents[2] / "database/migrations/2026_11_pharmacy_fulfillment.sql"
            statements = [statement.strip() for statement in migration.read_text(encoding="utf-8").split(";") if statement.strip()]
            for _ in range(2):
                for statement in statements:
                    connection.exec_driver_sql(statement)

            assert all(connection.exec_driver_sql(f"SHOW CREATE TABLE `{name}`").one()[1] == ddl for name, ddl in existing.items())
            assert connection.execute(select(User.role).where(User.id == sentinel_id)).scalar_one() == "patient"
            assert tuple(connection.execute(
                select(PharmacyOrder.source, PharmacyOrder.status).where(PharmacyOrder.id == manual_order_id)
            ).one()) == ("External", "Pending")
            schema = inspect(connection)
            assert set(schema.get_table_names()) == set(existing) | PHARMACY_FULFILLMENT_TABLES
            for name in PHARMACY_FULFILLMENT_TABLES:
                model = Base.metadata.tables[name]
                actual = {column["name"]: column for column in schema.get_columns(name)}
                assert set(actual) == set(model.columns.keys())
                assert all(actual[column.name]["nullable"] == column.nullable for column in model.columns)
                for column in model.columns:
                    reflected = actual[column.name]["type"]
                    if isinstance(column.type, JSON):
                        assert isinstance(reflected, (JSON, LONGTEXT))
                    elif column.name == "is_deleted":
                        assert isinstance(reflected, TINYINT)
                    else:
                        assert isinstance(reflected, type(column.type))
                        if isinstance(column.type, String):
                            assert reflected.length == column.type.length
                        if isinstance(column.type, Integer):
                            assert not reflected.unsigned
                assert list(schema.get_pk_constraint(name)["constrained_columns"]) == list(model.primary_key.columns.keys())
                database_keys = {
                    (tuple(key["constrained_columns"]), key["referred_table"], tuple(key["referred_columns"]))
                    for key in schema.get_foreign_keys(name)
                }
                assert database_keys == {((key.parent.name,), key.column.table.name, (key.column.name,)) for key in model.foreign_keys}
                indexes = {(tuple(index["column_names"]), bool(index["unique"])) for index in schema.get_indexes(name)}
                assert all((tuple(index.columns.keys()), index.unique) in indexes for index in model.indexes)
                assert all(
                    (tuple(constraint.columns.keys()), True) in indexes
                    for constraint in model.constraints if isinstance(constraint, UniqueConstraint)
                )
            assert "ck_pharmacy_batch_quantity" in {check["name"] for check in schema.get_check_constraints("pharmacy_inventory_batches")}
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def flow(tmp_path, staged_maria):
    maria_url = staged_maria is not None
    engine = staged_maria if maria_url else create_engine("sqlite:///" + (tmp_path / "pharmacy.sqlite3").as_posix())
    if not maria_url:
        Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)
    app = FastAPI()
    for module in (auth, patient_portal, prescriptions, pharmacy):
        app.include_router(module.router)

    def test_db():
        with session() as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    with session() as db:
        unique = uuid4().hex[:12]
        actors = [User(role=role, verification_status="APPROVED")
                  for role in ("doctor", "patient", "patient", "pharmacist", "pharmacist", "pharmacist")]
        db.add_all(actors)
        db.flush()
        clinician, owner, outsider, store, second_store, pending_store = actors
        patient = Patient(user_id=owner.id, full_name="Synthetic patient", patient_uid="PAT-" + unique)
        unrelated = Patient(user_id=outsider.id, full_name="Unrelated patient", patient_uid="OTHER-" + unique)
        db.add_all([patient, unrelated, Doctor(user_id=clinician.id, full_name="Synthetic doctor", verification_status="APPROVED", is_verified=True)])
        for index, user in enumerate((store, second_store, pending_store)):
            db.add(Pharmacy(user_id=user.id, drug_license_number=f"TEST-{unique}-{index}", name="Test pharmacy",
                            verification_status="VERIFIED" if index < 2 else "PENDING_ADMIN_VERIFICATION"))
        db.flush()
        slot = AppointmentSlot(doctor_id=clinician.id, date=get_current_ist_time().date(), start_time="09:00", end_time="09:30")
        db.add(slot)
        db.flush()
        appointment = Appointment(patient_id=patient.id, doctor_id=clinician.id, slot_id=slot.id, status="Completed")
        db.add(appointment)
        db.commit()
        with TestClient(app) as client:
            yield SimpleNamespace(
                db=db, client=client, session=session, maria=bool(maria_url), appointment=appointment.appointment_uid,
                patient_id=patient.id, unrelated_id=unrelated.id, doctor_id=clinician.id,
                doctor=_headers(clinician.id, "doctor"), patient=_headers(owner.id, "patient"),
                other=_headers(outsider.id, "patient"), pharmacy=_headers(store.id, "pharmacist"),
                second=_headers(second_store.id, "pharmacist"), pending=_headers(pending_store.id, "pharmacist"),
            )
    if not maria_url:
        engine.dispose()


def _draft(flow):
    return {
        "appointment_id": flow.appointment, "diagnosis": "Synthetic test diagnosis", "request_id": str(uuid4()),
        "medicines": [{"name": "Synthetic Medicine", "dosage": "10 mg", "quantity": 5, "frequency": "Once daily", "duration": "5 days"}],
    }


def _finalize(flow, draft=None):
    response = flow.client.post("/prescriptions/finalize", json=draft or _draft(flow), headers=flow.doctor)
    assert response.status_code == 200, response.text
    return response.json()


def _stock(flow, quantity, batch="LOT-1", *, headers=None):
    return flow.client.post("/api/v1/pharmacy/inventory/batches", headers=headers or flow.pharmacy, json={
        "medicine_name": "Synthetic Medicine", "strength": "10 mg", "batch_number": batch,
        "expires_on": (get_current_ist_time().date() + timedelta(days=3)).isoformat(), "quantity": quantity,
    })


def _claim(flow, rx, headers=None):
    return flow.client.post("/api/v1/pharmacy/orders/claim", headers=headers or flow.pharmacy,
                            json={"verification_id": rx["verification"]["verification_id"]})


def _confirmation(flow, order, quantity, request_id=None):
    return flow.client.post(f"/api/v1/pharmacy/orders/{order['order_uid']}/dispense", headers=flow.pharmacy, json={
        "request_id": str(request_id or uuid4()), "quantities": {str(order["items"][0]["id"]): quantity},
    })


def test_finalization_issues_one_qr_and_authenticates_participants(flow):
    draft = _draft(flow)
    rx = _finalize(flow, draft)
    assert _finalize(flow, draft)["id"] == rx["id"]
    patient_prescriptions = flow.client.get("/patient/prescriptions", headers=flow.patient).json()
    assert [entry["id"] for entry in patient_prescriptions] == [rx["id"]]
    assert patient_prescriptions[0]["diagnosis"] == draft["diagnosis"]
    assert patient_prescriptions[0]["doctor_name"] == "Synthetic doctor"
    assert patient_prescriptions[0]["medicines"][0]["medicine_name"] == draft["medicines"][0]["name"]
    assert flow.client.get("/patient/prescriptions", headers=flow.other).json() == []
    token = rx["verification"]["verification_id"]
    assert flow.client.post("/prescriptions/verify/generate", headers=flow.patient, json={"prescription_id": rx["id"]}).json()["verification_id"] == token
    with flow.session() as db:
        assert db.query(PrescriptionVerification).filter_by(prescription_id=rx["id"]).count() == 1
    assert flow.client.post("/prescriptions/finalize", headers=flow.doctor, json={**_draft(flow), "patient_id": flow.unrelated_id}).status_code == 409
    url = f"/prescriptions/verify/{token}"
    assert flow.client.get(url).status_code == 401
    assert flow.client.get(url, headers=flow.pending).status_code == 403
    assert flow.client.get(url, headers=flow.other).status_code == 403
    assert flow.client.get("/api/v1/pharmacy/queue", headers=flow.patient).status_code == 403
    for actor in (flow.patient, flow.doctor, flow.pharmacy):
        result = flow.client.get(url, headers=actor).json()
        assert result["valid"] and result["dispensable"] and result["medicines"][0]["quantity"] == 5
        assert "diagnosis" not in result and "patient_name" not in result
    image = flow.client.get("/prescriptions/verify/image", headers=flow.doctor, params={"prescription_id": rx["id"]})
    assert image.status_code == 200 and image.headers["cache-control"] == "private, no-store"
    matrix = cv2.imdecode(np.frombuffer(image.content, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    assert matrix is not None
    decoded = cv2.QRCodeDetector().detectAndDecode(matrix)[0]
    if not decoded:
        try:
            import zxingcpp
        except ImportError:
            pytest.fail("Install backend/tests/requirements.txt for the independent QR interoperability check")
        barcode = zxingcpp.read_barcode(matrix, formats=zxingcpp.BarcodeFormat.QRCode)
        decoded = barcode.text if barcode else ""
    assert decoded == token, "The generated QR image must decode to its exact verification token"
    assert flow.client.post("/prescriptions/verify/generate", headers=flow.patient,
                            json={"prescription_id": rx["id"], "medical_record_id": 1}).status_code == 422
    with flow.session() as db:
        verification_id = db.query(PrescriptionVerification).filter_by(prescription_id=rx["id"]).one().id
        assert db.query(AuditLog).filter_by(event_type="QR_GENERATED", entity_id=str(verification_id)).count() == 1


def test_expiry_and_revocation_recheck_before_dispensing(flow):
    rx = _finalize(flow)
    original = rx["verification"]["verification_id"]
    assert _stock(flow, 5).status_code == 200
    order = _claim(flow, rx).json()["data"]
    with flow.session() as db:
        request = db.query(PrescriptionVerification).filter_by(verification_id=original).one()
        request.expires_at = utc_now() - timedelta(seconds=1)
        db.commit()
    assert flow.client.get(f"/prescriptions/verify/{original}", headers=flow.pharmacy).json()["status"] == "expired"
    assert _confirmation(flow, order, 1).status_code == 409
    renewed = flow.client.post("/prescriptions/verify/generate", headers=flow.patient, json={"prescription_id": rx["id"]}).json()
    assert renewed["verification_id"] != original
    assert _claim(flow, {**rx, "verification": renewed}).json()["data"]["order_uid"] == order["order_uid"]
    result = flow.client.post("/prescriptions/verify/revoke", headers=flow.patient, json={"verification_id": renewed["verification_id"]})
    assert result.status_code == 200
    assert _confirmation(flow, order, 1).status_code == 409


def test_partial_dispensing_atomic_stock_and_idempotency(flow):
    rx = _finalize(flow)
    assert _stock(flow, 2).status_code == 200
    assert _stock(flow, 3, "LOT-2").status_code == 200
    order = _claim(flow, rx).json()["data"]
    own_queue = flow.client.get("/api/v1/pharmacy/queue", headers=flow.pharmacy).json()["data"]["items"]
    assert own_queue[0]["order_uid"] == order["order_uid"]
    assert own_queue[0]["items"][0]["available"] == 5
    other_queue = flow.client.get("/api/v1/pharmacy/queue", headers=flow.second).json()["data"]["items"]
    assert not other_queue
    assert _claim(flow, rx, flow.second).status_code == 409
    assert _confirmation(flow, order, 6).status_code == 409
    retry_key = uuid4()
    receipt = _confirmation(flow, order, 3, retry_key).json()["data"]
    assert receipt["status"] == "Partially Dispensed"
    assert [row["quantity"] for row in receipt["batches"]] == [2, 1]
    assert _confirmation(flow, order, 3, retry_key).json()["data"] == receipt
    assert _confirmation(flow, order, 2, retry_key).status_code == 409
    done = _confirmation(flow, order, 2).json()["data"]
    assert done["status"] == "Dispensed"
    assert flow.client.get("/api/v1/pharmacy/dashboard", headers=flow.pharmacy).json()["data"]["dispensed_today"] == 1
    assert _claim(flow, rx).status_code == 409
    assert _confirmation(flow, order, 1).status_code == 409
    assert flow.client.get(f"/prescriptions/verify/{rx['verification']['verification_id']}", headers=flow.pharmacy).json()["status"] == "used"
    assert flow.client.post("/prescriptions/verify/generate", headers=flow.patient, json={"prescription_id": rx["id"]}).status_code == 409
    with flow.session() as db:
        order_id = db.query(PharmacyOrder.id).filter_by(order_uid=order["order_uid"]).scalar()
        assert db.query(AuditLog).filter_by(
            event_type="pharmacy_prescription_claim", entity_id=str(order_id), status="SUCCESS",
        ).count() == 1
        for receipt_id in (receipt["id"], done["id"]):
            assert db.query(AuditLog).filter_by(
                event_type="pharmacy_dispense_confirmed", entity_id=str(receipt_id), status="SUCCESS",
            ).count() == 1


def test_inventory_batch_replay_and_failed_confirmation_leave_stock_unchanged(flow):
    draft = _draft(flow)
    draft["medicines"].append({**draft["medicines"][0], "name": "Second synthetic medicine"})
    rx = _finalize(flow, draft)
    assert _stock(flow, 5).status_code == 200
    order = _claim(flow, rx).json()["data"]
    path = f"/api/v1/pharmacy/orders/{order['order_uid']}"
    keys = {str(item["id"]): 1 for item in order["items"]}
    response = flow.client.post(path + "/dispense", headers=flow.pharmacy, json={"request_id": str(uuid4()), "quantities": keys})
    assert response.status_code == 409
    assert flow.client.get(path + "/receipts", headers=flow.pharmacy).json()["data"]["items"] == []
    assert _stock(flow, 5).json()["data"]["quantity"] == 5
    assert _confirmation(flow, order, 1).status_code == 200
    assert _stock(flow, 5).json()["data"]["quantity"] == 4


def test_production_rejects_development_credentials(flow, monkeypatch):
    monkeypatch.setattr(security, "JWT_SECRET_KEY", security.DEVELOPMENT_JWT_SECRET)
    with pytest.raises(RuntimeError, match="production JWT secret"):
        security.validate_production_jwt_secret()
    monkeypatch.setattr(security, "JWT_SECRET_KEY", uuid4().hex + uuid4().hex)
    security.validate_production_jwt_secret()
    admin = Admin(email=f"admin-{uuid4().hex}@example.test", is_active=True,
                  password=security.hash_password(security.DEVELOPMENT_ADMIN_PASSWORD))
    flow.db.add(admin)
    flow.db.commit()
    with pytest.raises(RuntimeError, match="development administrator credential"):
        security.reject_default_admin_password(flow.db)
    admin.is_active = False
    flow.db.commit()
    security.reject_default_admin_password(flow.db)


def test_mariadb_concurrent_inventory_and_consent_revocation(flow):
    if not flow.maria:
        pytest.skip("Requires an isolated MariaDB instance to test row locks")
    rx = _finalize(flow)
    assert _stock(flow, 5).status_code == 200
    order = _claim(flow, rx).json()["data"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: _confirmation(flow, order, 4).status_code, range(2)))
    assert sorted(results) == [200, 409]
    with flow.session() as db:
        item = db.get(PharmacyOrderItem, order["items"][0]["id"])
        assert item.quantity_dispensed == 4
        receipt = flow.client.get(f"/api/v1/pharmacy/orders/{order['order_uid']}/receipts", headers=flow.pharmacy).json()["data"]["items"][0]
        assert db.get(PharmacyInventoryBatch, receipt["batches"][0]["batch_id"]).quantity_on_hand == 1
        consent = AccessRequest(patient_id=flow.patient_id, doctor_id=flow.doctor_id,
                                status="approved", expires_at=utc_now() + timedelta(minutes=5))
        db.add(consent)
        db.commit()
        consent_id = consent.id
        assert {"event_type", "entity_id", "action", "status", "created_at"} <= {
            column["name"] for column in inspect(db.connection()).get_columns("audit_logs")
        }
    route = f"/patient/access-requests/{consent_id}/revoke"
    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(executor.map(lambda _: flow.client.post(route, headers=flow.patient).status_code, range(2)))
    assert statuses == [200, 200]
    with flow.session() as db:
        assert db.get(AccessRequest, consent_id).status == "revoked"
        assert db.query(AuditLog).filter_by(event_type="consent_revoked", entity_id=str(consent_id)).count() == 1


def test_mariadb_concurrent_issuance_reuses_one_active_token(flow):
    if not flow.maria:
        pytest.skip("Requires an isolated MariaDB instance to test issuance row locks")
    rx = _finalize(flow, {**_draft(flow), "auto_generate_qr": False})
    def issue(_):
        response = flow.client.post("/prescriptions/verify/generate", headers=flow.patient, json={"prescription_id": rx["id"]})
        assert response.status_code == 200
        return response.json()["verification_id"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        tokens = list(executor.map(issue, range(2)))
    assert len(set(tokens)) == 1
    with flow.session() as db:
        assert db.query(PrescriptionVerification).filter_by(prescription_id=rx["id"]).count() == 1
