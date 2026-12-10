"""Plan, preflight and explicitly load an isolated synthetic dataset. Run from backend/."""

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from time import perf_counter
from uuid import NAMESPACE_URL, uuid5

from services.synthetic_seed_plan import CITIES, get_profile


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "preflight", "apply"))
    parser.add_argument("--profile", choices=("small", "demo", "stress"), default="small")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--dataset")
    parser.add_argument("--stress-multiplier", type=int, default=1)
    parser.add_argument("--approve-stress", action="store_true")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--new-sqlite", type=Path, help="A new Vritan-Manual-Test-* directory for a disposable database")
    target.add_argument("--sqlite", type=Path, help="An existing isolated test_vritan.db")
    target.add_argument("--maria-datadir", type=Path, help="Isolated MariaDB datadir with a vritan-synthetic-maria-* basename")
    parser.add_argument("--confirm-target", type=Path, help="Repeat the target directory or SQLite filename for apply")
    parser.add_argument("--indic-font", type=Path, help="Font for multilingual PDFs outside Windows")
    return parser.parse_args()


def local_path(path, *, existing):
    if not path.is_absolute() or path != path.resolve(strict=existing):
        raise ValueError("Use a canonical absolute target path with no symlinks or junctions")
    if path.drive.startswith("\\\\"):
        raise ValueError("Use a local target path")
    return path


def guard_sqlite(args):
    target = args.new_sqlite or args.sqlite
    path = local_path(target, existing=args.sqlite is not None)
    root = path if args.new_sqlite else path.parent
    if not root.name.startswith("Vritan-Manual-Test-") or (root / ".env").exists():
        raise ValueError("The target must be an isolated Vritan-Manual-Test-* directory without a local .env")
    if args.new_sqlite:
        if root.exists():
            raise ValueError("The disposable directory already exists. Use --sqlite for an existing isolated database")
        return root, root / "test_vritan.db"
    if path.name != "test_vritan.db" or not path.is_file():
        raise ValueError("The existing database must be named test_vritan.db")
    with path.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            raise ValueError("The existing target is not a SQLite database")
    return root, path


def schema_check(connection):
    from sqlalchemy import inspect

    from services import synthetic_ecosystem as fixture
    from lab_models import DiagnosticResultVersion
    from models import Prescription, PrescriptionActivity, PrescriptionMedicine, PrescriptionVerification
    from pharmacy_models import PharmacyDispenseReceipt, PharmacyOrderItem

    mapped = (
        fixture.User, fixture.Patient, fixture.Doctor, fixture.Admin, fixture.GovernmentAuthority, fixture.Organization,
        fixture.Branch, fixture.Department, fixture.OrganizationMembership, fixture.OrganizationEmployeeAssignment,
        fixture.OrganizationInvitation, fixture.BranchDoctorAffiliation, fixture.DoctorProfile, fixture.DoctorAvailability,
        fixture.AppointmentSlot, fixture.Appointment, fixture.AppointmentHistory, fixture.MedicalTimelineEvent,
        fixture.MedicalRecord, fixture.AccessRequest, fixture.Notification, fixture.AuditLog, fixture.Laboratory,
        fixture.LabTechnician, fixture.LabOrder, fixture.LabOrderItem, fixture.SampleCollection, fixture.DiagnosticAssignment,
        fixture.BranchLaboratoryAffiliation, DiagnosticResultVersion, Prescription, PrescriptionActivity,
        PrescriptionMedicine, PrescriptionVerification, fixture.Pharmacy, fixture.PharmacyInventoryBatch,
        fixture.PharmacyOrder, fixture.PharmacyPrescriptionOrder, PharmacyDispenseReceipt, PharmacyOrderItem,
    )
    inspector = inspect(connection)
    available = set(inspector.get_table_names())
    missing = []
    for model in mapped:
        table = model.__table__
        if table.name not in available:
            missing.append(table.name)
            continue
        columns = {column["name"]: column for column in inspector.get_columns(table.name)}
        missing.extend(f"{table.name}.{column.name}" for column in table.columns if column.name not in columns)
        if table.name == "medical_records" and connection.dialect.name in {"mysql", "mariadb"}:
            length = getattr(columns.get("record_type", {}).get("type"), "length", None)
            if length is not None and length < 25:
                missing.append("medical_records.record_type capacity for ordered_diagnostic_report")
    if missing:
        raise ValueError("Target schema requires owner-approved setup: " + ", ".join(sorted(missing)))


@contextmanager
def target_connection(args, root, database):
    from sqlalchemy import create_engine, event, text

    from database import Base
    from database_connection import make_mysql_engine, mysql_url

    if database:
        mode = "ro" if args.action == "preflight" else "rw"
        if args.new_sqlite:
            root.mkdir(mode=0o700)
            database.touch(exist_ok=False)
        uri = f"{database.as_uri()}?mode={mode}"
        engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True, timeout=7), hide_parameters=True)

        @event.listens_for(engine, "connect")
        def foreign_keys(dbapi, _record):
            dbapi.execute("PRAGMA foreign_keys=ON")

        if args.new_sqlite:
            Base.metadata.create_all(engine)
    else:
        url = mysql_url(os.environ.get("VRITAN_SYNTHETIC_MARIA_URL", ""), private=False)
        if url.host not in {"127.0.0.1", "::1", "localhost"} or not url.port or url.port < 1024 or url.port == 3306:
            raise ValueError("MariaDB requires an explicitly ported isolated loopback instance on a non-default port")
        if not re.fullmatch(r"vritan_synthetic_[a-z0-9_]+", url.database or "") or set(url.query) != {"charset"}:
            raise ValueError("MariaDB requires a dedicated vritan_synthetic_* schema")
        engine = make_mysql_engine(url)

    try:
        with engine.connect() as connection:
            lock = None
            if database:
                if args.action == "apply":
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                check = connection.exec_driver_sql("PRAGMA quick_check").scalar()
                if check != "ok":
                    raise ValueError("SQLite quick_check failed")
            else:
                live_database, datadir, version = connection.execute(text("SELECT DATABASE(), @@datadir, VERSION()")).one()
                if (live_database != url.database or Path(datadir).resolve() != root or "mariadb" not in version.lower()):
                    raise ValueError("MariaDB runtime does not match the explicitly approved disposable target")
                if args.action == "apply":
                    lock = "vritan-synthetic-" + sha256(live_database.encode()).hexdigest()[:32]
                    if connection.execute(text("SELECT GET_LOCK(:lock, 7)"), {"lock": lock}).scalar() != 1:
                        raise ValueError("Could not acquire the isolated dataset write lock")
            try:
                schema_check(connection)
                if not database and args.action == "apply":
                    nontransactional = connection.execute(text(
                        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() "
                        "AND table_type = 'BASE TABLE' AND engine <> 'InnoDB'"
                    )).scalar_one()
                    if nontransactional:
                        raise ValueError("The isolated MariaDB schema must use transactional InnoDB tables")
                yield connection
            finally:
                if lock:
                    connection.rollback()
                    connection.execute(text("SELECT RELEASE_LOCK(:lock)"), {"lock": lock})
    finally:
        engine.dispose()


def validate_relationships(db, ecosystem):
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from appointment_models import AppointmentSlot
    from lab_models import DiagnosticAssignment, LabOrder
    from models import MedicalRecord
    from pharmacy_models import PharmacyInventoryBatch, PharmacyOrder, PharmacyPrescriptionOrder
    from services.appointment_discovery import discover_appointments

    for region in ecosystem.regions:
        ids = [patient.id for patient in region.patients]
        mismatched = db.scalar(select(func.count()).select_from(DiagnosticAssignment).join(LabOrder).join(
            MedicalRecord, MedicalRecord.id == DiagnosticAssignment.report_id,
        ).where(LabOrder.patient_id.in_(ids), MedicalRecord.patient_id != LabOrder.patient_id))
        if mismatched:
            raise ValueError("A diagnostic report does not match its order patient")
        if db.scalar(select(func.count()).select_from(MedicalRecord).where(MedicalRecord.patient_id.in_(ids))) != region.limits["medical_records"]:
            raise ValueError("Medical record totals do not match the generated region")
        overlaps = db.execute(select(AppointmentSlot.doctor_id).where(
            AppointmentSlot.doctor_id.in_([doctor.user_id for doctor, _ in region.doctors]),
        ).group_by(AppointmentSlot.doctor_id, AppointmentSlot.date, AppointmentSlot.start_time).having(func.count() > 1)).first()
        if overlaps:
            raise ValueError("A clinician has overlapping appointment slots")
        pharmacy_count = db.scalar(select(func.count()).select_from(PharmacyPrescriptionOrder).join(PharmacyOrder).where(
            PharmacyOrder.patient_id.in_(ids),
        ))
        if pharmacy_count != region.limits["pharmacy_transactions"]:
            raise ValueError("Pharmacy order totals do not match the generated region")
        broken_inventory = db.scalar(select(func.count()).select_from(PharmacyInventoryBatch).where(
            PharmacyInventoryBatch.pharmacy_id.in_([site.id for site in region.pharmacies]),
            (PharmacyInventoryBatch.quantity_on_hand < 0) | (PharmacyInventoryBatch.quantity_on_hand > PharmacyInventoryBatch.received_quantity),
        ))
        if broken_inventory:
            raise ValueError("A synthetic pharmacy batch has an invalid stock balance")
    next_date = ecosystem.today + timedelta(days=1)
    if next_date.weekday() == 6:
        next_date += timedelta(days=1)
    # The discovery APIs can generate new slots. Discard those validation writes.
    connection = db.connection()
    nested = connection.begin_nested()
    try:
        with Session(connection, join_transaction_mode="create_savepoint") as reader:
            discovery = discover_appointments(reader, ecosystem.regions[0].patients[0], specialty="Cardiology",
                                              city="Bhimavaram", date=next_date.isoformat())
    finally:
        nested.rollback()
    local_ids = {doctor.user_id for doctor, _ in ecosystem.regions[0].doctors}
    eligible = {option["doctor_id"] for option in discovery.get("options", [])}
    if len(eligible & local_ids) < 2:
        raise ValueError("Bhimavaram voice discovery requires at least two eligible synthetic cardiologists")
    for region in ecosystem.regions:
        actual = db.scalar(select(func.count()).select_from(AppointmentSlot).where(
            AppointmentSlot.doctor_id.in_([doctor.user_id for doctor, _ in region.doctors]),
            AppointmentSlot.date > ecosystem.today, AppointmentSlot.status == "AVAILABLE",
        ))
        if actual != region.limits["available_slots"]:
            raise ValueError("Future availability totals do not match the generated region")


def apply(args, root, connection, report):
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from models import Admin, User
    from org_models import AuditLog
    from services.synthetic_ecosystem import Ecosystem, login_accounts
    from services.synthetic_seed_files import create_documents, credentials

    dataset = report["dataset"]
    config = (args.profile, args.stress_multiplier, args.seed, 1)
    marker_id = uuid5(NAMESPACE_URL, f"vritan.example.test/synthetic-dataset/{dataset}").hex
    credential_path = root / ".patient-test-private" / f"synthetic-{dataset}.dpapi" if os.name == "nt" else root / ".patient-test-private" / f"synthetic-{dataset}.json"
    with Session(connection, join_transaction_mode="create_savepoint", expire_on_commit=False) as db:
        marker = db.scalar(select(AuditLog).where(AuditLog.event_id == marker_id))
        if marker:
            saved = json.loads(marker.action)
            if saved["config"] != list(config):
                raise ValueError("This dataset identifier is already bound to another seed or profile")
            return {**report, "already_applied": True, "original_application": saved["result"]}
        accounts = login_accounts(dataset)
        if db.scalar(select(User.id).where(User.email.like(f"%.{dataset}@example.test")).limit(1)) or db.scalar(
            select(Admin.id).where(Admin.email == accounts["admin"]),
        ):
            raise ValueError("Existing synthetic account addresses collide with this dataset identifier")
        before = db.scalar(select(func.count(AuditLog.id)))
        hashes = create_documents(root / "uploads", dataset, args.indic_font)
        passwords = credentials(credential_path, accounts)
        ecosystem = Ecosystem(db, dataset, get_profile(args.profile, args.stress_multiplier), args.seed, passwords)
        regions = ecosystem.generate()
        validate_relationships(db, ecosystem)
        result = {"as_of_ist": ecosystem.now.isoformat(), "regions": regions, "document_sha256": hashes,
                  "audit_events_created": db.scalar(select(func.count(AuditLog.id))) - before + 1,
                  "credential_manifest": str(credential_path)}
        db.add(AuditLog(event_id=marker_id, event_type="SyntheticDatasetApplied", entity_type="SyntheticDataset",
                        entity_id=dataset, action=json.dumps({"config": config, "result": result}), status="SUCCESS"))
        db.commit()
    connection.commit()
    return {**report, "already_applied": False, "result": result}


def run(args):
    started = perf_counter()
    profile = get_profile(args.profile, args.stress_multiplier)
    dataset = args.dataset or f"india-{args.profile}"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,27}", dataset):
        raise ValueError("The dataset identifier must contain 2–28 lowercase letters, digits or hyphens")
    regional = {city.name: counts for city, counts in zip(CITIES, profile.distribution())}
    total = Counter()
    for counts in regional.values():
        total.update(counts)
    if total != Counter({key: value for key, value in asdict(profile).items() if key != "cities"}):
        raise ValueError("The requested distribution does not match profile totals")
    report = {"dataset": dataset, "profile": args.profile, "seed": args.seed, "counts": asdict(profile), "regions": regional}
    if args.action == "plan":
        return report
    if not (args.new_sqlite or args.sqlite or args.maria_datadir):
        raise ValueError("Choose an explicit isolated database target")
    if args.new_sqlite and args.action == "preflight":
        raise ValueError("Use plan for a not-yet-created disposable target")
    if args.action == "apply" and args.profile == "stress" and not args.approve_stress:
        raise ValueError("The stress profile requires separate approval and --approve-stress")
    target = args.new_sqlite or args.sqlite or args.maria_datadir
    if args.action == "apply" and args.confirm_target != target:
        raise ValueError("Repeat the explicit target path with --confirm-target")
    root, database = guard_sqlite(args) if not args.maria_datadir else (local_path(args.maria_datadir, existing=True), None)
    if not database and (not root.name.startswith("vritan-synthetic-maria-") or not root.is_dir()):
        raise ValueError("Use a dedicated vritan-synthetic-maria-* datadir")
    available = shutil.disk_usage(root.parent if args.new_sqlite else root).free
    minimum = max(32 * 1024**2, 16_384 * sum(total.values()))
    if available < minimum:
        raise ValueError(f"Insufficient free space for validated writes (need {minimum} bytes)")

    # Use test imports and a separately constructed target-bound connection. No application startup.
    for key in ("VRITAN_MANUAL_SQLITE", "VRITAN_HOSTED", "RAILWAY_ENVIRONMENT_ID"):
        os.environ.pop(key, None)
    os.environ["APP_ENV"] = "test"
    import services.synthetic_ecosystem  # noqa: F401 — register ORM tables before disposable setup

    initial_bytes = database.stat().st_size if database and database.exists() else None
    with target_connection(args, root, database) as connection:
        if args.action == "apply":
            artifact_root = root if database else root.with_name(f"{root.name}-artifacts")
            report = apply(args, artifact_root, connection, report)
        else:
            report["schema"] = "compatible"
    report.update({"target": str(target), "free_bytes_at_start": available, "database_bytes_before": initial_bytes,
                   "database_bytes_after": database.stat().st_size if database else None,
                   "elapsed_seconds": round(perf_counter() - started, 2)})
    return report


if __name__ == "__main__":
    try:
        print(json.dumps(run(arguments()), indent=2, ensure_ascii=True))
    except (OSError, ValueError) as error:
        print(f"Synthetic dataset stopped: {error}", file=sys.stderr)
        sys.exit(1)
