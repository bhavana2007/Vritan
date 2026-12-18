import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from appointment_models import Appointment, AppointmentSlot
from database import Base, get_db
from lab_models import BranchLaboratoryAffiliation, DiagnosticAssignment, DiagnosticResultVersion, LabOrder, LabOrderItem, PHASE5_TABLES, SampleCollection
from models import AccessRequest, AuditLog, Doctor, Laboratory, LabTechnician, MedicalRecord, Patient, User
from notification_models import Notification
from org_models import Branch, BranchDoctorAffiliation, Department, Organization, OrganizationLab, OrganizationMembership
from pharmacy_models import PHARMACY_FULFILLMENT_TABLES
from routers import auth, lab, organization, patient_portal, profile
from routers.api.v1 import diagnostic_results, laboratory, laboratory_affiliations
from security import create_access_token
from services import private_files
from services.consent import utc_now

API = "/api/v1/laboratory"
VALID_PDF = b"%PDF-1.4\n% Synthetic diagnostic report for automated testing\n"


@pytest.fixture(scope="module")
def diagnostic_engine(tmp_path_factory):
    raw_url = os.environ.get("VRITAN_ISOLATED_DIAGNOSTICS_URL")
    if raw_url:
        url = make_url(raw_url)
        assert url.drivername == "mysql+pymysql" and url.host == "127.0.0.1" and url.port >= 20000
        assert (url.database or "").startswith("vritan_phase4_test_")
        data = Path(os.environ["VRITAN_ISOLATED_DIAGNOSTICS_DATADIR"]).resolve()
        assert data.parent.name.startswith("vritan-phase4-maria-")
        engine = create_engine(url)
        with engine.connect() as connection:
            name, port, datadir, version = connection.exec_driver_sql("SELECT DATABASE(), @@port, @@datadir, VERSION()").one()
            assert (name, port, Path(datadir).resolve()) == (url.database, url.port, data)
            assert "MariaDB" in version and not inspect(connection).get_table_names()
        migrated = PHASE5_TABLES | PHARMACY_FULFILLMENT_TABLES | {DiagnosticAssignment.__tablename__}
        Base.metadata.create_all(engine, tables=[table for table in Base.metadata.sorted_tables if table.name not in migrated])
        migration = Path(__file__).resolve().parents[2] / "database/migrations/2026_11_diagnostic_workflow.sql"
        results_migration = migration.with_name("2026_11_diagnostic_results_and_affiliations.sql")
        pharmacy_migration = migration.with_name("2026_11_pharmacy_fulfillment.sql")
        with engine.begin() as connection:
            legacy_id = connection.execute(LabOrder.__table__.insert().values(status="Ordered")).inserted_primary_key[0]
            for _ in range(2):
                for script in (pharmacy_migration, migration, results_migration):
                    for statement in script.read_text(encoding="utf-8").split(";"):
                        if statement.strip():
                            connection.exec_driver_sql(statement)
            info = inspect(connection)
            assert connection.exec_driver_sql("SELECT status FROM lab_orders WHERE id = %s", (legacy_id,)).scalar_one() == "Ordered"
            assert {item["name"] for item in info.get_columns(DiagnosticAssignment.__tablename__)} == set(DiagnosticAssignment.__table__.columns.keys())
            assert len(info.get_foreign_keys(DiagnosticAssignment.__tablename__)) == 6
            assert {(tuple(item["column_names"]), bool(item["unique"])) for item in info.get_indexes(DiagnosticAssignment.__tablename__)} >= {
                (("doctor_id", "request_id"), True), (("report_id",), True),
                (("laboratory_id", "order_id"), False), (("organization_id", "branch_id"), False),
            }
            for model in (DiagnosticResultVersion, BranchLaboratoryAffiliation):
                table = model.__table__
                assert {column["name"] for column in info.get_columns(table.name)} == set(table.columns.keys())
                assert {(tuple(key["constrained_columns"]), key["referred_table"], tuple(key["referred_columns"]))
                        for key in info.get_foreign_keys(table.name)} == {
                    ((key.parent.name,), key.column.table.name, (key.column.name,)) for key in table.foreign_keys
                }
            assert not connection.exec_driver_sql("SELECT id FROM diagnostic_result_versions").first()
            preflight = migration.parent.parent / "preflight" / "production_schema.sql"
            statements = [query.strip() for query in preflight.read_text(encoding="utf-8").split(";") if query.strip()]
            evidence = [connection.exec_driver_sql(query).mappings().all() for query in statements]
            assert len(evidence) == 9
            assert len(evidence[1]) == 6 and all(row["ENGINE"] == "InnoDB" for row in evidence[1])
            assert all(row["preflight"] == "COMPATIBLE PARENT KEY" for row in evidence[2])
            print("Read-only preflight SQL verified against the three staged migrations.", flush=True)
    else:
        engine = create_engine("sqlite:///" + (tmp_path_factory.mktemp("diagnostics") / "tests.db").as_posix())
        Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def _headers(user):
    token = create_access_token(user_id=user.id, role=user.role, email=None, mobile=None, is_verified=True)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def flow(diagnostic_engine, tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(private_files, "UPLOAD_ROOT", uploads)
    monkeypatch.setattr(auth, "UPLOAD_DIR", uploads)
    app = FastAPI()
    for module in (auth, lab, organization, patient_portal, profile, laboratory, diagnostic_results, laboratory_affiliations):
        app.include_router(module.router)

    def dependency():
        with Session(diagnostic_engine) as db:
            yield db

    app.dependency_overrides[get_db] = dependency
    unique = uuid4().hex[:12]
    roles = ("doctor", "doctor", "patient", "patient", "lab_tech", "lab_tech", "hospital_admin", "branch_admin", "hospital_admin")
    with Session(diagnostic_engine) as db:
        users = [User(role=role, verification_status="APPROVED") for role in roles]
        db.add_all(users)
        db.flush()
        doctor, stranger, owner, outsider, technician, other_tech, hospital_admin, branch_admin, other_admin = users
        first_hospital = Organization(name=f"Test hospital {unique}", verification_status="VERIFIED")
        other_hospital = Organization(name=f"Other hospital {unique}", verification_status="VERIFIED")
        target_lab = Laboratory(name="Synthetic laboratory", license_number=f"L-{unique}", verification_status="APPROVED")
        foreign_lab = Laboratory(name="Other synthetic laboratory", license_number=f"X-{unique}", verification_status="APPROVED")
        patient = Patient(user_id=owner.id, full_name="Synthetic patient", patient_uid=f"P-{unique}")
        other_patient = Patient(user_id=outsider.id, full_name="Other synthetic patient", patient_uid=f"X-{unique}")
        db.add_all([first_hospital, other_hospital, target_lab, foreign_lab, patient, other_patient,
                    Doctor(user_id=doctor.id, full_name="Synthetic doctor", is_verified=True, verification_status="APPROVED"),
                    Doctor(user_id=stranger.id, full_name="Other synthetic doctor", is_verified=True, verification_status="APPROVED")])
        db.flush()
        branch = Branch(organization_id=first_hospital.id, name="Primary branch", status="ACTIVE")
        sibling = Branch(organization_id=first_hospital.id, name="Sibling branch", status="ACTIVE")
        db.add_all([branch, sibling, OrganizationLab(organization_id=first_hospital.id, laboratory_id=target_lab.id),
                    OrganizationLab(organization_id=other_hospital.id, laboratory_id=foreign_lab.id)])
        db.flush()
        db.add_all([
            OrganizationMembership(user_id=hospital_admin.id, organization_id=first_hospital.id, role="admin"),
            OrganizationMembership(user_id=other_admin.id, organization_id=other_hospital.id, role="admin"),
            OrganizationMembership(user_id=branch_admin.id, organization_id=first_hospital.id, branch_id=branch.id, role="branch_admin"),
            LabTechnician(user_id=technician.id, laboratory_id=target_lab.id, full_name="Synthetic technician",
                          employee_id="TEST", email=f"lab-{unique}@example.test"),
            LabTechnician(user_id=other_tech.id, laboratory_id=foreign_lab.id, full_name="Other synthetic technician",
                          employee_id="TEST", email=f"other-lab-{unique}@example.test"),
        ])
        encounters = []
        for current_branch in (branch, sibling):
            department = Department(branch_id=current_branch.id, name="General Medicine")
            db.add(department)
            db.flush()
            db.add(BranchDoctorAffiliation(branch_id=current_branch.id, doctor_id=doctor.id, department_id=department.id))
            slot = AppointmentSlot(doctor_id=doctor.id, branch_id=current_branch.id, date=utc_now().date(),
                                   start_time="09:00", end_time="09:30")
            db.add(slot)
            db.flush()
            item = Appointment(doctor_id=doctor.id, patient_id=patient.id, slot_id=slot.id, branch_id=current_branch.id,
                               department_id=department.id, status="In Progress")
            db.add(item)
            encounters.append(item)
        consent = AccessRequest(patient_id=patient.id, doctor_id=doctor.id, status="approved", expires_at=utc_now() + timedelta(hours=1))
        db.add_all([consent, AccessRequest(patient_id=patient.id, doctor_id=stranger.id, status="approved",
                                           expires_at=utc_now() + timedelta(hours=1))])
        db.commit()
        with TestClient(app) as client:
            yield SimpleNamespace(
                client=client, engine=diagnostic_engine, uploads=uploads, appointment=encounters[0].appointment_uid,
                sibling=encounters[1].appointment_uid, organization=first_hospital.id, branch=branch.id, sibling_branch=sibling.id,
                patient_id=patient.id, other_patient_id=other_patient.id, consent=consent.id, lab_id=target_lab.id, foreign_lab=foreign_lab.id,
                doctor=_headers(doctor), other_doctor=_headers(stranger), patient=_headers(owner), outsider=_headers(outsider),
                lab=_headers(technician), other_lab=_headers(other_tech), hospital=_headers(hospital_admin),
                branch_admin=_headers(branch_admin), other_admin=_headers(other_admin), user_id=owner.id,
            )


def _payload(flow, **changes):
    return {
        "appointment_id": flow.appointment, "laboratory_id": flow.lab_id, "request_id": str(uuid4()),
        "items": [{"category": "Hematology", "test_name": "Synthetic blood test"}], **changes,
    }


def _create(flow, **changes):
    result = flow.client.post(API + "/orders", headers=flow.doctor, json=_payload(flow, **changes))
    assert result.status_code == 200, result.json()
    return result.json()["order_uid"]


def _status(flow, uid, status, *, headers=None, sample=None):
    return flow.client.patch(f"{API}/orders/{uid}/status", headers=headers or flow.lab,
                             json={"status": status, "sample_type": sample})


def _upload(flow, uid, content=VALID_PDF, *, headers=None):
    return flow.client.post(f"{API}/orders/{uid}/report", headers=headers or flow.lab,
                            files={"file": ("synthetic.pdf", content, "application/pdf")})


def test_order_authorization_affiliation_and_replay(flow):
    url = API + "/orders"
    payload = _payload(flow)
    assert flow.client.post(url, json=payload).status_code == 401
    assert flow.client.post(url, headers=flow.patient, json=payload).status_code == 403
    assert flow.client.post(url, headers=flow.other_doctor, json=payload).status_code == 404
    assert flow.client.post(url, headers=flow.doctor, json={**payload, "patient_id": flow.other_patient_id}).status_code == 422
    labs = flow.client.get(f"{API}/appointments/{flow.appointment}/laboratories", headers=flow.doctor).json()["items"]
    assert [item["id"] for item in labs] == [flow.lab_id]
    assert flow.client.post(url, headers=flow.doctor, json={**payload, "laboratory_id": flow.foreign_lab}).status_code == 403
    saved = flow.client.post(url, headers=flow.doctor, json=payload).json()
    assert flow.client.post(url, headers=flow.doctor, json=payload).json() == saved
    assert flow.client.post(url, headers=flow.doctor, json={**payload, "priority": "Urgent"}).status_code == 409
    with Session(flow.engine) as db:
        order = db.query(LabOrder).filter_by(order_uid=saved["order_uid"]).one()
        assert order.patient_id == flow.patient_id
        assert db.query(AuditLog).filter_by(entity_id=str(order.id), event_type="diagnostic_order_created").count() == 1
    assert flow.client.get(API + "/patient/orders", headers=flow.outsider).json()["items"] == []
    assert flow.client.get(f"/lab/patient/{flow.patient_id}", headers=flow.other_lab).status_code == 404
    assert flow.client.get(f"/lab/patient/{flow.patient_id}", headers=flow.lab).status_code == 200
    assert flow.client.get(f"/lab/patient/{flow.other_patient_id}", headers=flow.lab).status_code == 404
    assert flow.client.post("/lab/process-report", headers=flow.lab, data={"patient_id": flow.patient_id},
                            files={"file": ("synthetic.pdf", VALID_PDF, "application/pdf")}).status_code == 404


def test_lab_status_upload_patient_and_doctor_privacy(flow):
    uid = _create(flow)
    assert uid in [entry["order_uid"] for entry in flow.client.get(API + "/queue", headers=flow.lab).json()["items"]]
    assert uid not in [entry["order_uid"] for entry in flow.client.get(API + "/queue", headers=flow.other_lab).json()["items"]]
    assert _status(flow, uid, "Accepted", headers=flow.other_lab).status_code == 404
    assert _upload(flow, uid).status_code == 409
    assert _status(flow, uid, "Processing").status_code == 409
    assert _status(flow, uid, "Accepted").status_code == 200
    assert _status(flow, uid, "Accepted").status_code == 200
    assert _status(flow, uid, "Collected").status_code == 422
    assert _status(flow, uid, "Collected", sample="Blood").status_code == 200
    assert _status(flow, uid, "Collected", sample="Saliva").status_code == 409
    assert _status(flow, uid, "Processing").status_code == 200
    assert _upload(flow, uid, headers=flow.other_lab).status_code == 404
    assert _upload(flow, uid, b"not a PDF").status_code == 415
    assert _upload(flow, uid).json()["status"] == "Completed"
    assert _upload(flow, uid).json()["status"] == "Completed"
    assert _upload(flow, uid, VALID_PDF + b"changed").status_code == 409
    dashboard = flow.client.get("/lab/dashboard-stats", headers=flow.lab).json()
    assert dashboard["total_uploads"] == 1 and dashboard["pending_ai"] == 0
    assert dashboard["success_rate"] is None
    path = f"{API}/orders/{uid}/report"
    for actor in (flow.patient, flow.doctor):
        response = flow.client.get(path, headers=actor)
        assert response.status_code == 200 and response.content == VALID_PDF
        assert response.headers["cache-control"] == "private, no-store"
    for actor in (flow.outsider, flow.other_doctor):
        assert flow.client.get(path, headers=actor).status_code == 404
    assert flow.client.get(path, headers=flow.hospital).status_code == 403
    assert flow.client.post(f"/patient/access-requests/{flow.consent}/revoke", headers=flow.patient).status_code == 200
    assert flow.client.get(path, headers=flow.doctor).status_code == 403
    assert flow.client.get(path, headers=flow.patient).status_code == 200
    assert flow.client.post(API + "/orders", headers=flow.doctor, json=_payload(flow)).status_code == 403
    assert len(list(flow.uploads.iterdir())) == 1
    with Session(flow.engine) as db:
        entry = db.query(DiagnosticAssignment).join(LabOrder).filter(LabOrder.order_uid == uid).one()
        report = db.get(MedicalRecord, entry.report_id)
        assert report.patient_id == flow.patient_id
        assert flow.client.get(f"/records/{report.id}/file", headers=flow.other_doctor).status_code == 403
        assert flow.client.get(report.file_url, headers=flow.patient).status_code == 404
        assert db.query(SampleCollection).filter_by(order_id=entry.order_id).count() == 1
        assert db.query(Notification).filter_by(user_id=flow.user_id, title="Diagnostic report ready").count() == 1
        for action in ("diagnostic_order_accepted", "diagnostic_order_collected", "diagnostic_order_processing", "diagnostic_report_uploaded"):
            assert db.query(AuditLog).filter_by(entity_id=str(entry.order_id), event_type=action).count() == 1


def test_hospital_and_branch_operations_are_isolated(flow):
    primary = _create(flow)
    _create(flow, appointment_id=flow.sibling)
    assert _status(flow, primary, "Rejected").json()["status"] == "Rejected"
    assert _status(flow, primary, "Accepted").status_code == 409
    base = f"/api/v1/organizations/{flow.organization}"
    url = base + "/diagnostic-overview"
    assert flow.client.get(url, headers=flow.hospital).json()["counts"] == {"Ordered": 1, "Rejected": 1}
    assert flow.client.get(url, headers=flow.branch_admin).json()["counts"] == {"Rejected": 1}
    assert flow.client.get(url, headers=flow.other_admin).status_code == 403
    assert flow.client.get(url, headers=flow.branch_admin, params={"branch_id": flow.sibling_branch}).status_code == 403
    assert flow.client.get(base + "/appointments", headers=flow.branch_admin).json()["data"]["total"] == 1
    assert flow.client.get(base + "/appointments", headers=flow.branch_admin, params={"branch_id": flow.sibling_branch}).status_code == 403
    assert [branch["id"] for branch in flow.client.get(base + "/branches", headers=flow.branch_admin).json()["data"]] == [flow.branch]
    for path in ("metrics", "analytics", "staff", "monitoring/appointment", "invitations", "laboratories", "pharmacies"):
        assert flow.client.get(f"{base}/{path}", headers=flow.branch_admin).status_code == 403, path
    assert flow.client.put(f"{base}/branches/{flow.sibling_branch}/location", headers=flow.branch_admin,
                           json={"address": "Out of scope"}).status_code == 403
    operations = flow.client.get("/api/v1/organizations/my/branch-operations", headers=flow.branch_admin).json()
    assert operations["active_doctors"] == operations["patients"] == 1
    assert operations["diagnostic_counts"] == {"Rejected": 1}


def test_mariadb_concurrent_order_and_report_retries(flow):
    if flow.engine.dialect.name != "mysql":
        pytest.skip("Requires an isolated MariaDB instance for row-lock verification")
    payload = _payload(flow)
    with ThreadPoolExecutor(max_workers=2) as executor:
        orders = list(executor.map(lambda _: flow.client.post(API + "/orders", headers=flow.doctor, json=payload), range(2)))
    assert [response.status_code for response in orders] == [200, 200]
    assert orders[0].json() == orders[1].json()
    uid = orders[0].json()["order_uid"]
    assert _status(flow, uid, "Accepted").status_code == 200
    with ThreadPoolExecutor(max_workers=2) as executor:
        collections = list(executor.map(lambda _: _status(flow, uid, "Collected", sample="Blood"), range(2)))
    assert [response.status_code for response in collections] == [200, 200]
    assert _status(flow, uid, "Processing").status_code == 200
    with ThreadPoolExecutor(max_workers=2) as executor:
        uploads = list(executor.map(lambda _: _upload(flow, uid), range(2)))
    assert [response.status_code for response in uploads] == [200, 200]
    assert len(list(flow.uploads.iterdir())) == 1


def _completed_result_order(flow, **changes):
    uid = _create(flow, **changes)
    for status in ("Accepted", "Collected", "Processing"):
        assert _status(flow, uid, status, sample="Blood" if status == "Collected" else None).status_code == 200
    assert _upload(flow, uid).status_code == 200
    return uid


def _draft_payload(flow, uid, *, parameters=None, version=0, revision=0, reason=None):
    with Session(flow.engine) as db:
        item = db.query(LabOrderItem).join(LabOrder).filter(LabOrder.order_uid == uid).first()
        item_id = item.id
    return {
        "version": version, "revision": revision, "change_reason": reason,
        "panels": [{"item_id": item_id, "parameters": parameters if parameters is not None else [
            {"name": "Synthetic concentration", "numeric_value": "4.125", "reference_low": "1.250",
             "reference_high": "4.000", "unit": "synthetic units", "source": "ai_extracted", "uncertain": True},
            {"name": "Appearance", "text_value": "Clear", "reference_text": "Clear", "flag": "Normal"},
        ]}],
    }


def test_structured_result_validation_review_and_corrections(flow):
    uid = _completed_result_order(flow)
    base = f"{API}/orders/{uid}"
    body = _draft_payload(flow, uid)
    draft = f"{base}/result-draft"
    first = f"{base}/results/1/finalize"
    assert flow.client.put(draft, headers=flow.other_lab, json=body).status_code == 404
    assert flow.client.put(draft, headers=flow.patient, json=body).status_code != 200
    for invalid in (
        {"name": "Invalid value", "numeric_value": "Infinity"},
        {"name": "Invalid range", "numeric_value": "2", "reference_low": "4", "reference_high": "1"},
        {"name": "Mixed values", "numeric_value": "2", "text_value": "present"},
        {"name": "Conflicting flag", "numeric_value": "3", "reference_high": "2", "flag": "Normal"},
        {"name": "Text with numeric range", "text_value": "clear", "reference_low": "2"},
        {"name": "Manual with uncertainty", "text_value": "clear", "uncertain": True},
    ):
        assert flow.client.put(draft, headers=flow.lab, json=_draft_payload(flow, uid, parameters=[invalid])).status_code == 422
    saved = flow.client.put(draft, headers=flow.lab, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["status"] == "Draft"
    assert flow.client.put(draft, headers=flow.lab, json=body).status_code == 409
    assert flow.client.get(base + "/results", headers=flow.patient).json()["versions"] == []
    assert flow.client.post(first, headers=flow.lab, json={"revision": 1}).status_code == 422
    finalized = flow.client.post(first, headers=flow.lab, json={"revision": 1, "reviewed_ai_values": True})
    assert finalized.status_code == 200, finalized.text
    assert flow.client.post(first, headers=flow.lab, json={"revision": 1}).json() == finalized.json()
    parameter = finalized.json()["panels"][0]["parameters"][0]
    assert (parameter["numeric_value"], parameter["unit"], parameter["flag"], parameter["uncertain"]) == (
        "4.125", "synthetic units", "High", True,
    )
    assert flow.client.get(base + "/results", headers=flow.patient).headers["cache-control"] == "private, no-store"
    assert flow.client.put(draft, headers=flow.lab, json=_draft_payload(flow, uid, version=1)).status_code == 422
    correction = _draft_payload(flow, uid, version=1, reason="Checked the original report",
                                parameters=[{"name": "Synthetic concentration", "numeric_value": "3.5", "unit": "synthetic units"}])
    assert flow.client.put(draft, headers=flow.lab, json=correction).status_code == 200
    assert flow.client.get(base + "/results", headers=flow.patient).json()["versions"] == [finalized.json()]
    corrected = flow.client.post(f"{base}/results/2/finalize", headers=flow.lab, json={"revision": 1})
    assert corrected.status_code == 200, corrected.text
    versions = flow.client.get(base + "/results", headers=flow.patient).json()["versions"]
    assert versions == [corrected.json(), finalized.json()]
    assert flow.client.get(base + "/report", headers=flow.patient).content == VALID_PDF
    assert len(list(flow.uploads.iterdir())) == 1
    with Session(flow.engine) as db:
        rows = db.query(DiagnosticResultVersion).order_by(DiagnosticResultVersion.version).all()
        order_rows = [row for row in rows if row.report_id == db.query(DiagnosticAssignment.report_id).join(LabOrder)
                      .filter(LabOrder.order_uid == uid).scalar()]
        assert len(order_rows) == 2 and order_rows[0].reviewed_by == order_rows[1].reviewed_by
        for row, action in zip(order_rows, ("diagnostic_result_finalized", "diagnostic_result_corrected")):
            assert db.query(AuditLog).filter_by(entity_type="diagnostic_result_version",
                                                entity_id=str(row.id), event_type=action).count() == 1


def test_result_history_uses_consent_and_ordering_doctor_scope(flow):
    for appointment in (flow.appointment, flow.sibling):
        uid = _completed_result_order(flow, appointment_id=appointment)
        base = f"{API}/orders/{uid}"
        assert flow.client.put(base + "/result-draft", headers=flow.lab, json=_draft_payload(
            flow, uid, parameters=[{"name": "Synthetic concentration", "numeric_value": "2", "unit": "synthetic units"}],
        )).status_code == 200
        assert flow.client.post(base + "/results/1/finalize", headers=flow.lab, json={"revision": 1}).status_code == 200
    url = base + "/results"
    history = f"{API}/appointments/{flow.appointment}/result-history"
    assert flow.client.get(url, headers=flow.other_doctor).status_code == 404
    assert flow.client.get(url, headers=flow.outsider).status_code == 404
    assert flow.client.get(url, headers=flow.hospital).status_code == 403
    assert flow.client.get(url, headers=flow.doctor).status_code == 200
    response = flow.client.get(history, headers=flow.doctor)
    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 2
    with Session(flow.engine) as db:
        consent = db.get(AccessRequest, flow.consent)
        consent.expires_at = utc_now() - timedelta(minutes=1)
        db.commit()
    assert flow.client.get(url, headers=flow.doctor).status_code == 403
    assert flow.client.get(history, headers=flow.doctor).status_code == 403
    with Session(flow.engine) as db:
        db.get(AccessRequest, flow.consent).expires_at = utc_now() + timedelta(minutes=30)
        db.commit()
    assert flow.client.post(f"/patient/access-requests/{flow.consent}/revoke", headers=flow.patient).status_code == 200
    assert flow.client.get(url, headers=flow.doctor).status_code == 403
    assert flow.client.get(url, headers=flow.patient).status_code == 200


def test_branch_affiliation_decisions_and_order_routing(flow):
    root = API + "/affiliations"
    branch = root + f"/branches/{flow.branch}"
    target = branch + f"/laboratories/{flow.foreign_lab}"
    sibling = root + f"/branches/{flow.sibling_branch}"
    labs = f"{API}/appointments/{flow.appointment}/laboratories"
    sibling_labs = f"{API}/appointments/{flow.sibling}/laboratories"

    def eligible(endpoint):
        return {item["id"] for item in flow.client.get(endpoint, headers=flow.doctor).json()["items"]}

    assert flow.client.get(branch, headers=flow.other_admin).status_code == 404
    assert flow.client.get(sibling, headers=flow.branch_admin).status_code == 404
    assert flow.client.put(target, headers=flow.other_admin, json={"action": "request"}).status_code == 404
    assert eligible(labs) == {flow.lab_id}
    pending = flow.client.put(target, headers=flow.branch_admin, json={"action": "request"}).json()
    assert pending["status"] == "Pending"
    lab_action = f"{root}/laboratory/{pending['id']}"
    assert flow.client.put(lab_action, headers=flow.lab, json={"decision": "accept"}).status_code == 404
    assert flow.client.put(lab_action, headers=flow.other_lab, json={"decision": "reject"}).json()["status"] == "Rejected"
    assert eligible(labs) == {flow.lab_id}
    assert flow.client.put(target, headers=flow.hospital, json={"action": "request"}).json()["id"] == pending["id"]
    assert flow.client.put(lab_action, headers=flow.other_lab, json={"decision": "accept"}).json()["status"] == "Active"
    assert eligible(labs) == {flow.lab_id, flow.foreign_lab}
    assert eligible(sibling_labs) == {flow.lab_id}
    _create(flow, laboratory_id=flow.foreign_lab)
    assert flow.client.put(target, headers=flow.branch_admin, json={"action": "suspend"}).json()["status"] == "Suspended"
    assert flow.client.post(API + "/orders", headers=flow.doctor, json=_payload(flow, laboratory_id=flow.foreign_lab)).status_code == 403
    assert flow.client.put(target, headers=flow.hospital, json={"action": "reactivate"}).json()["status"] == "Active"
    assert flow.client.put(target, headers=flow.hospital, json={"action": "terminate"}).json()["status"] == "Terminated"
    history = next(item["history"] for item in flow.client.get(branch, headers=flow.hospital).json()["items"]
                   if item["laboratory_id"] == flow.foreign_lab)
    assert [entry["event"] for entry in history] == ["terminated", "active", "suspended", "active", "pending", "rejected", "pending"]
    inherited = branch + f"/laboratories/{flow.lab_id}"
    assert flow.client.put(inherited, headers=flow.hospital, json={"action": "suspend"}).json()["status"] == "Suspended"
    assert eligible(labs) == set()
    assert eligible(sibling_labs) == {flow.lab_id}


def test_mariadb_concurrent_result_draft_and_finalize(flow):
    if flow.engine.dialect.name != "mysql":
        pytest.skip("Requires MariaDB to verify concurrent result writes")
    uid = _completed_result_order(flow)
    base = f"{API}/orders/{uid}"
    payload = _draft_payload(flow, uid)
    with ThreadPoolExecutor(max_workers=2) as executor:
        drafts = list(executor.map(lambda _: flow.client.put(base + "/result-draft", headers=flow.lab, json=payload), range(2)))
    assert sorted(draft.status_code for draft in drafts) == [200, 409]
    review = {"revision": 1, "reviewed_ai_values": True}
    with ThreadPoolExecutor(max_workers=2) as executor:
        releases = list(executor.map(lambda _: flow.client.post(
            base + "/results/1/finalize", headers=flow.lab, json=review,
        ), range(2)))
    assert [release.status_code for release in releases] == [200, 200]
    assert releases[0].json() == releases[1].json()
    with Session(flow.engine) as db:
        entry = db.query(DiagnosticResultVersion).join(DiagnosticAssignment).join(LabOrder).filter(
            LabOrder.order_uid == uid,
        ).one()
        assert db.query(AuditLog).filter_by(
            entity_type="diagnostic_result_version", entity_id=str(entry.id), event_type="diagnostic_result_finalized",
        ).count() == 1


def test_authenticated_diagnostic_browser_workflow(flow, tmp_path, monkeypatch):
    frontend_root = os.getenv("VRITAN_DIAGNOSTICS_BROWSER_ROOT")
    if not frontend_root:
        pytest.skip("Set VRITAN_DIAGNOSTICS_BROWSER_ROOT to run the isolated Chrome walkthrough")

    import json
    import secrets
    import socket
    import subprocess
    import threading
    import time

    import uvicorn
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    from routers import admin, appointments, doctor, doctor_schedule, notifications, prescriptions, voice
    from routers.api.v1 import government, pharmacy
    from routers.api.v1.notifications import preferences_router
    from security import decode_access_token
    from services import email_service, provider_budget

    monkeypatch.setattr(email_service, "engine", flow.engine)
    monkeypatch.setattr(provider_budget, "engine", flow.engine)
    offline_code = f"{secrets.randbelow(10**6):06d}"
    monkeypatch.setenv("VRITAN_PATIENT_AUTH_MODE", "offline")
    monkeypatch.setenv("VRITAN_OFFLINE_PATIENT_CODE", offline_code)
    monkeypatch.setenv("VRITAN_OFFLINE_PATIENT_KEY", secrets.token_urlsafe(48))

    frontend = Path(frontend_root).resolve()
    dist = tmp_path / "dist"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        result = subprocess.run(
            ["node", str(frontend / "node_modules/vite/bin/vite.js"), "build", frontend.as_posix(),
             "--mode", "test", "--outDir", str(dist)],
            cwd=frontend, env=dict(os.environ, VITE_API_URL=address), capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        assert result.returncode == 0, result.stderr[-3000:]
        print("Frontend production build passed.", flush=True)

        app = flow.client.app
        for module in (admin, appointments, doctor, doctor_schedule, government, notifications, pharmacy, prescriptions, voice):
            app.include_router(module.router)
        app.include_router(preferences_router)
        app.mount("/assets", StaticFiles(directory=dist / "assets"))

        def spa():
            return FileResponse(dist / "index.html")

        for route in ("/doctor/consultation/{ref}", "/doctor", "/doctor/schedule", "/login/{role}", "/register/patient", "/admin/login", "/admin", "/admin/verification",
                      "/lab/queue", "/lab/dashboard", "/dashboard", "/dashboard/{path:path}", "/pharmacy/dashboard",
                      "/org-admin/laboratories", "/org-admin/branches", "/org-admin/dashboard", "/branch-admin/dashboard",
                      "/hospital/dashboard", "/government/dashboard"):
            app.add_api_route(route, spa, methods=["GET"], include_in_schema=False)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, lifespan="off"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        accounts = {}
        for role, headers in (
            ("doctor", flow.doctor), ("patient", flow.patient), ("lab", flow.lab), ("otherLab", flow.other_lab),
            ("hospital", flow.hospital), ("branch", flow.branch_admin),
        ):
            token = headers["Authorization"].split()[1]
            claims = decode_access_token(token)
            accounts[role] = {"token": token, "user": {
                "id": int(claims["sub"]), "role": claims["role"], "organization_id": flow.organization,
                "verification_status": "APPROVED", "is_verified": True,
            }}
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert server.started
            settings = {"url": address, "accounts": accounts, "appointment": flow.appointment,
                        "foreignLaboratory": flow.foreign_lab}
            gap_only = os.getenv("VRITAN_GAP_BROWSER_ONLY") == "1"
            if not gap_only:
                walkthrough = subprocess.run(
                    ["node", str(frontend / "tests/diagnostic-workflow.cjs")], input=json.dumps(settings),
                    cwd=frontend, capture_output=True, text=True, encoding="utf-8", timeout=180,
                )
                print(walkthrough.stdout, end="")
                assert walkthrough.returncode == 0, walkthrough.stderr

            settings.update(_prepare_stakeholder_accounts(flow), consent=flow.consent,
                            branchId=flow.branch, siblingBranchId=flow.sibling_branch)
            pilot = subprocess.run(
                ["node", str(frontend / "tests/stakeholder-pilot.cjs")], input=json.dumps(settings),
                cwd=frontend, capture_output=True, text=True, encoding="utf-8", timeout=180,
            )
            print(pilot.stdout, end="")
            assert pilot.returncode == 0, pilot.stderr
            from appointment_models import DoctorAvailability
            from notification_models import NotificationPreference
            with Session(flow.engine) as db:
                clinician_id = accounts["doctor"]["user"]["id"]
                periods = db.query(DoctorAvailability).filter_by(doctor_id=clinician_id).all()
                assert {(item.branch_id, item.start_time, item.end_time) for item in periods} == {
                    (None, "07:00", "08:00"), (flow.branch, "11:00", "12:00"),
                }
                preference = db.query(NotificationPreference).filter_by(user_id=flow.user_id).one()
                assert preference.channel_in_app is False and preference.channel_email is True
            if not gap_only:
                patient_browser = subprocess.run(
                    ["node", str(frontend / "tests/patient-phone-auth.cjs"), "--offline-fixture"],
                    input=json.dumps({"mobile": "12025550194", "verificationCode": offline_code}),
                    cwd=frontend, env=dict(os.environ, VRITAN_BROWSER_WEB_ORIGIN=address, VRITAN_BROWSER_API_ORIGIN=address),
                    capture_output=True, text=True, encoding="utf-8", timeout=180,
                )
                print(patient_browser.stdout, end="")
                assert patient_browser.returncode == 0, patient_browser.stderr
        finally:
            server.should_exit = True
            thread.join(timeout=8)


def _prepare_stakeholder_accounts(flow):
    from base64 import b64encode
    from models import Admin, GovernmentAuthority
    from pharmacy_models import Pharmacy
    from security import decode_access_token, hash_password

    password = uuid4().hex + "Pilot!"
    password_hash = hash_password(password)
    suffix = uuid4().hex[:12]
    credentials = {}
    for role, entry in (("doctor", flow.doctor), ("lab_tech", flow.lab), ("hospital", flow.hospital),
                        ("branch", flow.branch_admin)):
        token = entry["Authorization"].split()[1]
        credentials[role] = {
            "id": int(decode_access_token(token)["sub"]), "email": f"{role}-{suffix}@example.test", "password": password,
        }

    with Session(flow.engine) as db:
        for role, entry in credentials.items():
            actor = db.get(User, entry["id"])
            actor.email = entry["email"]
            actor.password = password_hash
            actor.verification_status = "APPROVED"
            if role == "doctor":
                actor.verification_status = "PENDING_ADMIN_APPROVAL"
                actor.doctor.verification_status = "PENDING_ADMIN_APPROVAL"
                actor.doctor.is_verified = False
                actor.doctor.email = actor.email
            if role == "lab_tech":
                actor.verification_status = "PENDING_ADMIN_APPROVAL"
                technician = db.query(LabTechnician).filter_by(user_id=actor.id).one()
                technician.email = actor.email
                technician.laboratory.verification_status = "PENDING_ADMIN_APPROVAL"
        organization = db.get(Organization, flow.organization)
        organization.verification_status = "APPROVED"
        organization.vritan_id = f"VR-HOSP-{suffix.upper()}"
        db.get(Branch, flow.branch).verification_status = "APPROVED"
        for role, api_role in (("pharmacy", "pharmacist"), ("government", "government_authority")):
            email = f"{role}-{suffix}@example.test"
            actor = User(role=api_role, email=email, password=password_hash, verification_status="APPROVED")
            db.add(actor)
            db.flush()
            credentials[role] = {"id": actor.id, "email": email, "password": password}
            if role == "pharmacy":
                db.add(Pharmacy(user_id=actor.id, name="Synthetic pilot pharmacy", drug_license_number=f"PILOT-{suffix}",
                                official_email=email, verification_status="APPROVED"))
            else:
                db.add(GovernmentAuthority(user_id=actor.id, agency_name="Synthetic pilot health authority",
                                           official_email=email, authorized_officer_name="Synthetic officer",
                                           designation="Pilot reviewer", verification_status="APPROVED", is_verified=True))
        admin_email = f"admin-{suffix}@example.test"
        db.add(Admin(email=admin_email, password=password_hash, is_active=True))
        credentials["admin"] = {"email": admin_email, "password": password}
        db.commit()

    import fitz
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((36, 45), "Laboratory Report\nSynthetic pilot laboratory report for a test patient\n"
                                    "Department: Hematology, complete blood count diagnostic test\n"
                                    "Hemoglobin | 13.4 | g/dL | 11.0 - 15.0\n"
                                    "The document uses invented laboratory values for integration verification.")
        report = b64encode(document.tobytes()).decode("ascii")
    return {"credentials": credentials, "laboratoryId": flow.lab_id, "patientPdf": report}
