"""Generate an aggregate-only integrity snapshot outside the request path."""

import argparse
import ctypes
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from dotenv import dotenv_values
import pymysql


REPO = Path(__file__).resolve().parents[2]
PRIVATE = REPO / ".codex-runtime" / "vritan-local-db"
INSTALLATION = Path(r"D:\VritanMariaDB")
REFERENCE_COLUMNS = (
    ("medical_records", "file_url"),
    ("hospital_documents", "document_url"),
)
ROLE_ENUMS = ("organization_employee_assignments", "organization_invitations")
MIGRATIONS = {
    "2026_11_branch_document_audit_columns.sql": {
        "branch_documents": {"created_by", "updated_by", "deleted_by", "deleted_at", "is_deleted"},
    },
    "2026_11_pharmacy_fulfillment.sql": {
        "pharmacy_prescription_orders": {"order_id", "prescription_id", "verification_id"},
        "pharmacy_inventory_batches": {"id", "quantity_on_hand"},
        "pharmacy_dispense_receipts": {"id"},
    },
    "2026_11_diagnostic_workflow.sql": {"diagnostic_order_assignments": {"order_id"}},
    "2026_11_diagnostic_results_and_affiliations.sql": {
        "diagnostic_result_versions": {"id"}, "branch_laboratory_affiliations": {"id"},
    },
}


def identifier(value):
    return chr(96) + value.replace(chr(96), chr(96) * 2) + chr(96)


def orphan_counts(cursor):
    cursor.execute("""
        SELECT TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
        FROM information_schema.KEY_COLUMN_USAGE
        WHERE TABLE_SCHEMA=DATABASE() AND REFERENCED_TABLE_SCHEMA=DATABASE()
        ORDER BY TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION
    """)
    relationships = defaultdict(list)
    for child, constraint, column, parent, key in cursor.fetchall():
        relationships[child, constraint, parent].append((column, key))
    total = 0
    for (child, _, parent), columns in relationships.items():
        match = " AND ".join(f"p.{identifier(key)}=c.{identifier(column)}" for column, key in columns)
        present = " AND ".join(f"c.{identifier(column)} IS NOT NULL" for column, _ in columns)
        cursor.execute(
            f"SELECT COUNT(*) FROM {identifier(child)} c WHERE {present} AND "
            f"NOT EXISTS (SELECT 1 FROM {identifier(parent)} p WHERE {match})",
        )
        total += cursor.fetchone()[0]
    unmatched = {}
    for column, parent in (("laboratory_id", "laboratories"), ("technician_id", "lab_technicians")):
        child_key = f"c.{identifier(column)}"
        cursor.execute(
            f"SELECT COUNT(*) FROM medical_records c WHERE {child_key} IS NOT NULL "
            f"AND NOT EXISTS (SELECT 1 FROM {identifier(parent)} p WHERE p.id={child_key})",
        )
        unmatched[column] = cursor.fetchone()[0]
    return total, unmatched


def document_status(reference: str, root: Path, *, verify_pdf: bool):
    value = reference.strip().replace(chr(92), "/")
    if not value or any(char in value for char in ("?", "#", chr(0))) or value.startswith("//"):
        return "unresolved"
    if value.lower().startswith(("http://", "https://", "s3://", "gs://")):
        return "unresolved"
    if value.startswith(("/uploads/", "uploads/")):
        local = root / value.lstrip("/").removeprefix("uploads/")
    else:
        path = Path(value)
        if ".." in path.parts or any(":" in part for part in path.parts[1:]):
            return "unresolved"
        local = path if path.is_absolute() else root / path
    try:
        if not local.is_relative_to(root) or local.resolve(strict=True) != local or not local.is_file():
            return "unresolved"
        if verify_pdf and local.suffix.lower() == ".pdf":
            with local.open("rb") as file:
                if file.read(5) != b"%PDF-":
                    return "invalid_pdf"
    except (OSError, ValueError, RuntimeError):
        return "unresolved"
    return "available"


def document_counts(cursor, root):
    counts = {"missing_hospital_documents": 0, "invalid_medical_pdf_signatures": 0,
              "other_unresolved_medical_documents": 0}
    for table, column in REFERENCE_COLUMNS:
        cursor.execute(f"SELECT {identifier(column)} FROM {identifier(table)} WHERE {identifier(column)} IS NOT NULL")
        for (reference,) in cursor:
            status = document_status(reference, root, verify_pdf=table == "medical_records")
            if table == "hospital_documents":
                counts["missing_hospital_documents"] += status == "unresolved"
            else:
                counts["invalid_medical_pdf_signatures"] += status == "invalid_pdf"
                counts["other_unresolved_medical_documents"] += status == "unresolved"
    return counts


def schema_status(cursor):
    cursor.execute("""
        SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA=DATABASE()
    """)
    schema = defaultdict(dict)
    for table, column, shape in cursor:
        schema[table][column] = shape
    return {
        "branch_admin_enum_missing": [table for table in ROLE_ENUMS
                                      if "'BRANCH_ADMIN'" not in schema[table].get("role", "")],
        "migration_footprints": {
            name: "present" if all(columns <= schema[table].keys() for table, columns in requirements.items())
            else "review_required" for name, requirements in MIGRATIONS.items()
        },
    }


def backup_status(backup_dir, restore_log):
    try:
        backups = sorted(backup_dir.glob("medilocker-*.sql.gz.cms"))
        if not backups:
            return "unknown"
        latest = backups[-1]
        match = re.fullmatch(r"medilocker-(\d{8}T\d{6}Z)-[0-9a-f]+\.sql\.gz\.cms", latest.name)
        if match is None:
            return "action_required"
        created = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - created).total_seconds() > 36 * 3600:
            return "action_required"
        manifest = latest.with_name(latest.name.removesuffix(".sql.gz.cms") + ".sha256")
        digest, basename = manifest.read_text(encoding="utf-8-sig").split()
        if basename != latest.name or not re.fullmatch("[0-9a-fA-F]{64}", digest):
            return "action_required"
        with latest.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest.lower():
                return "action_required"
        if restore_log.is_file():
            restored = any(f" OK {latest.name} " in line for line in restore_log.read_text(encoding="utf-8-sig").splitlines())
            if restored:
                return "restore_verified"
        return "checksum_verified"
    except PermissionError:
        return "unknown"
    except (OSError, ValueError):
        return "action_required"


def local_backup_password():
    class DataBlob(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    protected = (PRIVATE / "vritan_backup.dpapi").read_bytes()
    buffer = (ctypes.c_ubyte * len(protected)).from_buffer_copy(protected)
    incoming = DataBlob(len(protected), buffer)
    result = DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(result),
    ):
        raise RuntimeError("The operator's read-only credential could not be unlocked")
    try:
        return ctypes.string_at(result.data, result.length).decode("utf-8")
    finally:
        ctypes.memset(result.data, 0, result.length)
        ctypes.windll.kernel32.LocalFree(ctypes.cast(result.data, ctypes.c_void_p))


def make_report():
    cfg = dotenv_values(REPO / "backend" / ".env")
    if cfg.get("DATABASE_URL") or tuple(cfg.get(key) for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER")) != (
        "127.0.0.1", "3316", "medilocker", "vritan_app",
    ):
        raise RuntimeError("The backend configuration does not select the dedicated local database")
    with pymysql.connect(host="127.0.0.1", port=3316, user="vritan_backup", password=local_backup_password(),
                         database="medilocker", connect_timeout=5, read_timeout=30) as db, db.cursor() as cursor:
        cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        cursor.execute("SELECT @@datadir, @@port, DATABASE()")
        datadir, port, schema = cursor.fetchone()
        if Path(datadir).resolve() != INSTALLATION / "data" or port != 3316 or schema != "medilocker":
            raise RuntimeError("Unexpected database identity")
        orphans, unmatched = orphan_counts(cursor)
        scan = {
            "orphan_references": orphans,
            "unmatched_medical_relationships": unmatched,
            **schema_status(cursor),
            **document_counts(cursor, (REPO / "backend" / "uploads").resolve(strict=True)),
        }
        db.rollback()
    return {"measured_at": datetime.now(timezone.utc).isoformat(), **scan,
            "backup": backup_status(INSTALLATION / "backups", PRIVATE / "periodic-restore.log")}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--publish", action="store_true", help="Update the restricted local aggregate report")
    options = cli.parse_args()
    try:
        report = make_report()
        if options.publish:
            if not PRIVATE.is_dir() or PRIVATE.resolve() != PRIVATE:
                raise RuntimeError("Restricted operator directory is unavailable")
            with tempfile.NamedTemporaryFile(dir=PRIVATE, suffix=".tmp", mode="w", encoding="utf-8", delete=False) as file:
                json.dump(report, file)
                temporary = Path(file.name)
            try:
                os.replace(temporary, PRIVATE / "governance-integrity.json")
            finally:
                temporary.unlink(missing_ok=True)
        print(json.dumps(report, indent=2))
    except Exception as error:
        cli.exit(1, f"Integrity snapshot failed ({type(error).__name__})\n")


if __name__ == "__main__":
    main()
