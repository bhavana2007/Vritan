"""Restore the seeded branch accounts affected by the legacy startup backfill."""

import argparse
from pathlib import Path
import sqlite3
from uuid import uuid4

from synthetic_seed import guard_sqlite


ELIGIBLE = """
SELECT DISTINCT u.id FROM users u
JOIN organization_memberships m ON m.user_id = u.id
JOIN branches b ON b.id = m.branch_id AND b.organization_id = m.organization_id
JOIN organizations o ON o.id = b.organization_id
WHERE u.role = 'branch_admin' AND u.verification_status = 'PENDING_EMAIL_VERIFICATION'
AND (u.email LIKE '%.india-demo@example.test' OR u.email LIKE 'branch.%@demo.vritan.internal')
AND LOWER(b.admin_email) = LOWER(u.email)
AND m.role = 'branch_admin' AND m.status = 'ACTIVE' AND m.is_deleted = 0
AND b.status = 'ACTIVE' AND b.verification_status = 'APPROVED'
AND b.is_active = 1 AND b.is_deleted = 0 AND b.email_verified = 1 AND b.super_admin_approved = 1
AND o.status = 'ACTIVE' AND o.verification_status = 'APPROVED' AND o.is_deleted = 0 AND o.is_active = 1
"""


def repair(args):
    _, path = guard_sqlite(args)
    if args.apply and args.confirm_target != path:
        raise ValueError("Repeat the isolated SQLite target with --confirm-target")
    mode = "rw" if args.apply else "ro"
    with sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=7) as db:
        if args.apply:
            db.execute("BEGIN IMMEDIATE")
            accounts = db.execute(ELIGIBLE).fetchall()
            restored = db.execute(
                f"UPDATE users SET verification_status = 'APPROVED' WHERE id IN ({ELIGIBLE})"
            ).rowcount
            db.executemany(
                "INSERT INTO audit_logs (event_id, user_id, event_type, entity_type, entity_id, action, status, is_deleted) "
                "VALUES (?, ?, 'synthetic_branch_status_restored', 'stakeholder_account', ?, ?, 'SUCCESS', 0)",
                ((uuid4().hex, user_id, str(user_id), "Restore previously approved synthetic branch assignment")
                 for (user_id,) in accounts),
            )
            return f"Previously approved synthetic branch accounts restored: {restored}"
        eligible = db.execute(f"SELECT COUNT(*) FROM ({ELIGIBLE})").fetchone()[0]
        return f"Previously approved synthetic branch accounts eligible: {eligible}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, required=True)
    parser.add_argument("--confirm-target", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.set_defaults(new_sqlite=None)
    print(repair(parser.parse_args()))
