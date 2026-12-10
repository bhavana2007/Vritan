"""Initialize a fresh staging MariaDB schema using the versioned SQL snapshots."""

import argparse
import hashlib
import os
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
]


def migration_engine(isolated=False):
    url = mysql_url(os.getenv("MIGRATION_DATABASE_URL", ""), private=not isolated, migration=True)
    if isolated:
        if (hosted() or app_environment() != "test" or url.host != "127.0.0.1" or (url.port or 0) < 20000
                or not url.database.startswith("vritan_phase9_test_") or url.username != "vritan_migrator"):
            raise RuntimeError("Isolated migrations require the dedicated loopback test database")
    elif app_environment() != "staging" or url.database != "vritan_staging":
        raise RuntimeError("This migration only accepts the fresh vritan_staging database")
    return make_mysql_engine(url)


def migrate(engine):
    with engine.connect() as connection:
        version, schema = connection.execute(text("SELECT VERSION(), DATABASE()")).one()
        if "mariadb" not in version.lower():
            raise RuntimeError("The staging baseline requires MariaDB")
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
                if saved and saved.checksum != checksum:
                    raise RuntimeError("An installed migration differs from its checked-in snapshot")
                if saved and saved.applied:
                    continue
                if not saved:
                    connection.execute(text(
                        "INSERT INTO vritan_schema_version (version, checksum) VALUES (:version, :checksum)"
                    ), {"version": revision, "checksum": checksum})
                    connection.commit()
                for statement in sql.split(";\n"):
                    if statement.strip():
                        connection.exec_driver_sql(statement.strip())
                connection.execute(text(
                    "UPDATE vritan_schema_version SET applied = TRUE, applied_at = UTC_TIMESTAMP() "
                    "WHERE version = :version"
                ), {"version": revision})
                connection.commit()
        finally:
            connection.execute(text("SELECT RELEASE_LOCK(:lock)"), {"lock": lock})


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
