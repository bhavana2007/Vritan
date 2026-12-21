"""Initialize a fresh staging MariaDB schema using the versioned SQL snapshots."""

import argparse
import hashlib
import os
import re
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from database_connection import make_mysql_engine, mysql_url
from settings import app_environment, hosted

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
BASELINES = [
    (1, MIGRATIONS_DIR / "0001_staging_baseline.sql"),
    (2, MIGRATIONS_DIR / "0002_account_identity.sql"),
    (3, MIGRATIONS_DIR / "0003_email_delivery_policy.sql"),
    (4, MIGRATIONS_DIR / "0004_stakeholder_notices.sql"),
    (5, MIGRATIONS_DIR / "0005_dec_2026_features.sql"),
    (6, MIGRATIONS_DIR / "0006_clinical_disease_surveillance.sql"),
    (7, MIGRATIONS_DIR / "0007_surveillance_intel_expansion.sql"),
    (8, MIGRATIONS_DIR / "0008_surveillance_outbox.sql"),
]

# Revisions 1 and 2 were published with MariaDB-specific DEFAULT now()
# and CREATE INDEX IF NOT EXISTS syntax. Pin both sides of the portable
# rewrite so a subsequent edit cannot inherit this compatibility exception.
_PORTABLE_REWRITES = {
    1: (
        "13a8ab932c1da8b05fad4853654aed7db19cf5cc1981532162d9a46b40653344",
        "6d6e1a6bbcb31e9a7d1333562a1d80de121b8c14185a8c0e62ce5a9d6bed355b",
    ),
    2: (
        "e64c4be393bbbd282d6a9ab4bd9ba538baa88f3dde98a2f4f8b6453c8c86ae82",
        "0d3a5bf47a1d74f8a7a73cbcd34e45a3ad9db8fb1cf21c2abff1ee6a4820b987",
    ),
}


def _matches_snapshot(revision: int, installed: str, current: str) -> bool:
    return installed == current or _PORTABLE_REWRITES.get(revision) == (installed, current)


def migration_engine(isolated=False):
    url = mysql_url(os.getenv("MIGRATION_DATABASE_URL", ""), private=not isolated, migration=True)
    if isolated:
        if (hosted() or app_environment() != "test" or url.host != "127.0.0.1" or (url.port or 0) < 20000
                or not url.database.startswith("vritan_phase9_test_") or url.username != "vritan_migrator"):
            raise RuntimeError("Isolated migrations require the dedicated loopback test database")
    elif not ((app_environment() == "staging" and url.database == "vritan_staging")
              or (app_environment() == "production" and url.database == "vritan_production")):
        raise RuntimeError("This migration only accepts the fresh vritan_staging or vritan_production database")
    return make_mysql_engine(url)


def _supported_mysql_family(version_str: str) -> bool:
    lower = (version_str or "").lower()
    if "mariadb" in lower or "tidb" in lower:
        return True
    lead = lower.split(".", 1)[0].strip()
    return lead.isdigit() and int(lead) >= 5


def _split_top_level_clauses(body: str) -> list[str]:
    parts, depth, start, in_quote = [], 0, 0, None
    for idx, ch in enumerate(body):
        if in_quote:
            if ch == in_quote and (idx == 0 or body[idx - 1] != "\\"):
                in_quote = None
            continue
        if ch in {"'", '"', "`"}:
            in_quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            part = body[start:idx].strip()
            if part:
                parts.append(part)
            start = idx + 1
    tail = body[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _normalize_sql_type(type_spec: str) -> tuple[str, int | None]:
    raw = type_spec.strip().upper()
    m = re.match(r"([A-Z]+)(?:\(\s*(\d+))?", raw)
    if not m:
        return raw, None
    base = {"INT": "INTEGER", "TINYINT": "BOOLEAN" if raw.startswith("TINYINT(1)") else "TINYINT",
            "BOOL": "BOOLEAN"}.get(m.group(1), m.group(1))
    length = int(m.group(2)) if m.group(2) and base in {"VARCHAR", "CHAR"} else None
    return base, length


def _verify_existing_column(connection, table: str, column_name: str, definition: str):
    cols = {c["name"]: c for c in inspect(connection).get_columns(table)}
    existing = cols.get(column_name)
    if not existing:
        raise RuntimeError(f"Expected column {table}.{column_name} was not found")
    want_nullable = "NOT NULL" not in definition.upper()
    if bool(existing.get("nullable")) != want_nullable:
        raise RuntimeError(f"Column {table}.{column_name} nullability differs from migration definition")
    want_type, want_len = _normalize_sql_type(definition)
    actual_type, actual_len = _normalize_sql_type(str(existing["type"]))
    compat = ({want_type, actual_type} <= {"INTEGER", "INT", "BIGINT"}) or (
        {want_type, actual_type} <= {"BOOLEAN", "TINYINT"}
    ) or (want_type == actual_type)
    if not compat or (want_len is not None and actual_len is not None and actual_len < want_len):
        raise RuntimeError(
            f"Column {table}.{column_name} type '{existing['type']}' conflicts with intended '{definition.split()[0]}'"
        )


def _verify_existing_index(connection, table: str, index_name: str, cols_sql: str, *, unique: bool | None = None):
    want_cols = [c.strip().strip("`") for c in cols_sql.split(",") if c.strip()]
    for idx in inspect(connection).get_indexes(table):
        if idx["name"] == index_name:
            if list(idx["column_names"]) != want_cols:
                raise RuntimeError(f"Index {table}.{index_name} columns differ from migration definition")
            if unique is not None and bool(idx.get("unique")) != unique:
                raise RuntimeError(f"Index {table}.{index_name} uniqueness differs from migration definition")
            return
    raise RuntimeError(f"Expected index {table}.{index_name} was not found")


def _verify_existing_fk(connection, table: str, fk_name: str, local_cols: str, ref_table: str, ref_cols: str):
    want_local = [c.strip().strip("`") for c in local_cols.split(",") if c.strip()]
    want_ref = [c.strip().strip("`") for c in ref_cols.split(",") if c.strip()]
    for fk in inspect(connection).get_foreign_keys(table):
        if fk.get("name") == fk_name:
            if (list(fk["constrained_columns"]) != want_local
                    or fk["referred_table"] != ref_table.strip("`")
                    or list(fk["referred_columns"]) != want_ref):
                raise RuntimeError(f"Foreign key {table}.{fk_name} differs from migration definition")
            return
    raise RuntimeError(f"Expected foreign key {table}.{fk_name} was not found")


def _mysql_errno(exc: SQLAlchemyError) -> int | None:
    orig = getattr(exc, "orig", None)
    return orig.args[0] if getattr(orig, "args", None) and isinstance(orig.args[0], int) else None


def _verify_or_apply_alter_clause(connection, table: str, clause: str):
    try:
        connection.exec_driver_sql(f"ALTER TABLE {table} {clause}")
        return
    except SQLAlchemyError as exc:
        if _mysql_errno(exc) not in {1060, 1061, 1826}:
            raise
    m_col = re.match(r"ADD\s+COLUMN\s+`?([A-Za-z0-9_]+)`?\s+(.+)$", clause, re.I | re.S)
    if m_col:
        _verify_existing_column(connection, table, m_col.group(1), m_col.group(2))
        return
    m_idx = re.match(r"ADD\s+(UNIQUE\s+)?INDEX\s+`?([A-Za-z0-9_]+)`?\s*\(([^)]+)\)", clause, re.I)
    if m_idx:
        _verify_existing_index(connection, table, m_idx.group(2), m_idx.group(3), unique=bool(m_idx.group(1)))
        return
    m_fk = re.match(
        r"ADD\s+CONSTRAINT\s+`?([A-Za-z0-9_]+)`?\s+FOREIGN\s+KEY\s*\(([^)]+)\)\s+REFERENCES\s+`?([A-Za-z0-9_]+)`?\s*\(([^)]+)\)",
        clause, re.I,
    )
    if m_fk:
        _verify_existing_fk(connection, table, m_fk.group(1), m_fk.group(2), m_fk.group(3), m_fk.group(4))
        return
    raise RuntimeError(f"Could not verify duplicate ALTER clause on {table}: {clause[:80]}")


def _execute_ddl_statement(connection, statement: str):
    """Execute one DDL statement; on duplicate-object retry, verify existing schema matches before continuing."""
    try:
        connection.exec_driver_sql(statement)
    except SQLAlchemyError as exc:
        if _mysql_errno(exc) not in {1060, 1061, 1826}:
            raise
        m_idx = re.match(
            r"CREATE\s+(UNIQUE\s+)?INDEX\s+`?([A-Za-z0-9_]+)`?\s+ON\s+`?([A-Za-z0-9_]+)`?\s*\(([^)]+)\)",
            statement.strip(), re.I,
        )
        if m_idx:
            _verify_existing_index(connection, m_idx.group(3), m_idx.group(2), m_idx.group(4), unique=bool(m_idx.group(1)))
            return
        m_alter = re.match(r"ALTER\s+TABLE\s+`?([A-Za-z0-9_]+)`?\s+(.+)$", statement.strip(), re.I | re.S)
        if m_alter:
            table, body = m_alter.group(1), m_alter.group(2)
            for clause in _split_top_level_clauses(body):
                _verify_or_apply_alter_clause(connection, table, clause)
            return
        raise


def migrate(engine):
    with engine.connect() as connection:
        version, schema = connection.execute(text("SELECT VERSION(), DATABASE()")).one()
        if not _supported_mysql_family(version):
            raise RuntimeError("Hosted migrations require MariaDB, MySQL, or TiDB")
        lock = hashlib.sha256(f"vritan-migration:{schema}".encode()).hexdigest()[:48]
        if connection.execute(text("SELECT GET_LOCK(:lock, 10)"), {"lock": lock}).scalar() != 1:
            raise RuntimeError("Another staging migration is running")
        try:
            tables = set(inspect(connection).get_table_names())
            if tables and "vritan_schema_version" not in tables:
                raise RuntimeError("Refusing to adopt an existing schema without staging migration history")
            connection.execute(text(
                "CREATE TABLE IF NOT EXISTS vritan_schema_version (version INT PRIMARY KEY, "
                "checksum CHAR(64) NOT NULL, applied BOOLEAN NOT NULL DEFAULT FALSE, "
                "applied_at DATETIME NULL) ENGINE=InnoDB"
            ))
            for revision, path in BASELINES:
                sql = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode()).hexdigest()
                saved = connection.execute(text(
                    "SELECT checksum, applied FROM vritan_schema_version WHERE version = :version"
                ), {"version": revision}).one_or_none()
                if saved and not _matches_snapshot(revision, saved.checksum, checksum):
                    raise RuntimeError("An installed migration differs from its checked-in snapshot")
                if saved and saved.applied:
                    continue
                if not saved:
                    connection.execute(text(
                        "INSERT INTO vritan_schema_version (version, checksum) VALUES (:version, :checksum)"
                    ), {"version": revision, "checksum": checksum})
                    connection.commit()
                statements = re.sub(r"(?m)^[ \t]*--(?:[ \t].*)?$", "", sql)
                for statement in statements.split(";\n"):
                    stmt = statement.strip()
                    if stmt:
                        _execute_ddl_statement(connection, stmt)
                connection.execute(text(
                    "UPDATE vritan_schema_version SET applied = TRUE, applied_at = UTC_TIMESTAMP() "
                    "WHERE version = :version"
                ), {"version": revision})
                connection.commit()
        finally:
            connection.execute(text("SELECT RELEASE_LOCK(:lock)"), {"lock": lock})


def migrate_sqlite_surveillance(engine):
    """Bring a preserved SQLite staging database up to the surveillance ORM schema."""
    import appointment_models  # noqa: F401
    import models  # noqa: F401
    from surveillance_models import ConsultationCompletionOutbox, GeoLocation

    if engine.dialect.name != "sqlite":
        raise RuntimeError("SQLite surveillance migration requires a SQLite engine")
    metadata = GeoLocation.metadata
    tables = [
        table for table in metadata.sorted_tables
        if table.name.startswith(("surveillance_", "consultation_"))
        or table.name in {"geo_locations", "patient_address_histories"}
    ]
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        metadata.create_all(connection, tables=tables, checkfirst=True)
        alterations = {
            "patients": (
                ("geo_location_id", "INTEGER REFERENCES geo_locations(id) ON DELETE SET NULL"),
                ("ward", "VARCHAR(100)"), ("address_verified", "BOOLEAN NOT NULL DEFAULT FALSE"),
                ("address_verification_status", "VARCHAR(32) NOT NULL DEFAULT 'UNVERIFIED'"),
                ("address_updated_at", "DATETIME"),
            ),
            "surveillance_cases": (("scenario_key", "VARCHAR(48) NOT NULL DEFAULT 'live'"),),
            "surveillance_alerts": (
                ("scenario_key", "VARCHAR(48) NOT NULL DEFAULT 'live'"),
                ("assigned_to_user_id", "INTEGER"), ("assigned_to_name", "VARCHAR(120)"),
                ("acknowledged_by_user_id", "INTEGER"), ("acknowledged_at", "DATETIME"),
                ("human_verified_by_user_id", "INTEGER"), ("human_verified_at", "DATETIME"),
                ("outbreak_declared", "BOOLEAN NOT NULL DEFAULT FALSE"), ("outbreak_declaration_note", "TEXT"),
                ("closed_by_user_id", "INTEGER"), ("closed_at", "DATETIME"), ("closure_summary", "TEXT"),
            ),
        }
        for table, additions in alterations.items():
            columns = {column["name"] for column in inspect(connection).get_columns(table)}
            for column, definition in additions:
                if column not in columns:
                    connection.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}')
        for table in tables:
            for index in table.indexes:
                index.create(connection, checkfirst=True)
        if ConsultationCompletionOutbox.__tablename__ not in inspect(connection).get_table_names():
            raise RuntimeError("The surveillance outbox schema could not be created")
        connection.commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-test", action="store_true")
    args = parser.parse_args()
    try:
        engine = migration_engine(args.isolated_test)
        try:
            migrate(engine)
        finally:
            engine.dispose()
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    except (OSError, SQLAlchemyError) as error:
        raise SystemExit(f"Staging migration stopped ({type(error).__name__}). Review the migration ledger.") from None
    print("Staging schema migration is current.")
