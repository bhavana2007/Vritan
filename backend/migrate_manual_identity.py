"""Prepare only the account identity tables in an approved manual SQLite sandbox."""

import argparse
import os
from pathlib import Path
import sqlite3

from synthetic_seed import guard_sqlite


def migrate(args):
    _, path = guard_sqlite(args)
    if args.apply and args.confirm_target != path:
        raise ValueError("Repeat the isolated SQLite path with --confirm-target")

    os.environ["APP_ENV"] = "test"
    os.environ.pop("VRITAN_MANUAL_SQLITE", None)
    from sqlalchemy import create_engine, inspect
    from database import Base
    from identity_models import AdminGoogleCredential, FirebaseSubject, Identity, IdentityCredential, IdentityRole
    from identity_models import IdentitySession, ProfessionalAddress, RoleDraft, RoleEvidence
    from models import Admin, User  # Register the foreign-key targets in the same metadata.

    tables = [model.__table__ for model in (Identity, IdentityRole, IdentityCredential, FirebaseSubject,
                                            IdentitySession, RoleDraft, ProfessionalAddress, RoleEvidence,
                                            AdminGoogleCredential)]
    mode = "rw" if args.apply else "ro"
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True),
                           hide_parameters=True)
    try:
        with engine.begin() as connection:
            if args.apply:
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            schema = inspect(connection)
            for parent in (User, Admin):
                if not schema.has_table(parent.__tablename__) or not schema.get_pk_constraint(parent.__tablename__)["constrained_columns"] == ["id"]:
                    raise ValueError("The target is missing a compatible account parent table")
            missing = []
            for table in tables:
                if not schema.has_table(table.name):
                    missing.append(table)
                elif not set(table.columns.keys()) <= {column["name"] for column in schema.get_columns(table.name)}:
                    raise ValueError(f"An existing identity table requires manual schema review: {table.name}")
            if args.apply:
                Base.metadata.create_all(connection, tables=missing)
                if connection.exec_driver_sql("PRAGMA quick_check").scalar_one() != "ok":
                    raise ValueError("SQLite integrity check failed")
            return [table.name for table in missing]
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, required=True)
    parser.add_argument("--confirm-target", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--require-complete", action="store_true")
    parser.set_defaults(new_sqlite=None)
    options = parser.parse_args()
    selected = migrate(options)
    print(f"Identity tables {'created' if options.apply else 'missing'}: {len(selected)}")
    for name in selected:
        print(name)
    if options.require_complete and selected and not options.apply:
        raise SystemExit(2)
