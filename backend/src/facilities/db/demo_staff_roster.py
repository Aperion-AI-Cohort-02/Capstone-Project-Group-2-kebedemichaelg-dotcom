"""Explicit opt-in bootstrap for the six fictional internal demo accounts."""
import argparse
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
import sys

from .user_access import UserAccess


@dataclass(frozen=True)
class DemoStaff:
    username: str
    title: str
    department: str
    role: str


DEMO_STAFF = (
    DemoStaff("employee-a", "Workplace Services Associate", "Workplace Services", "employee"),
    DemoStaff("employee-b", "Operations Associate", "Operations", "employee"),
    DemoStaff("employee-c", "Finance Associate", "Finance", "employee"),
    DemoStaff("manager", "Facilities Manager", "Facilities", "manager"),
    DemoStaff("manager-2", "Assistant Facilities Manager", "Facilities", "manager"),
    DemoStaff("admin", "Access Administrator", "Access Administration", "admin"),
)


def _current_names(path):
    """Read only username/role data. Do not initialize the database during a dry run."""
    if not path.exists():
        return [], []
    with closing(connect_sqlite(path.as_uri() + "?mode=ro", uri=True)) as db:
        tables = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('user_access', 'vendor_login_access')"
        )}
        staff = list(db.execute("SELECT username, role FROM user_access")) if "user_access" in tables else []
        vendors = [row[0] for row in db.execute("SELECT username FROM vendor_login_access")] if "vendor_login_access" in tables else []
    return staff, vendors


def roster_plan(database):
    """Reject a known case-insensitive collision or mismatched role before any seed."""
    path = Path(database).resolve()
    staff, vendors = _current_names(path)
    by_fold = {}
    for username, role in staff:
        by_fold.setdefault(username.casefold(), []).append((username, role))
    vendor_folds = {username.casefold() for username in vendors}
    missing, existing = [], []
    for person in DEMO_STAFF:
        username = person.username
        folded = username.casefold()
        if folded in vendor_folds:
            raise ValueError(f"Vendor sign-in name collides with demo account: {username}.")
        matches = by_fold.get(folded, [])
        if matches and matches != [(username, person.role)]:
            raise ValueError(f"Existing sign-in name or role collides with demo account: {username}.")
        (existing if matches else missing).append(username)
    return {"missing": missing, "existing": existing}


def _seed_profiles(database):
    """Add missing display metadata only; the access table remains authoritative."""
    with closing(connect_sqlite(database)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("""CREATE TABLE IF NOT EXISTS demo_staff_profiles (
            username TEXT PRIMARY KEY REFERENCES user_access(username),
            job_title TEXT NOT NULL,
            department TEXT NOT NULL
        )""")
        db.executemany("""INSERT OR IGNORE INTO demo_staff_profiles(username, job_title, department)
                          VALUES (?, ?, ?)""",
                       [(person.username, person.title, person.department) for person in DEMO_STAFF])


def bootstrap_roster(database, passwords):
    """Apply only missing accounts. Profile labels never become authorization data."""
    plan = roster_plan(database)
    if not isinstance(passwords, Mapping) or set(passwords) != set(plan["missing"]):
        raise ValueError("Supply passwords for exactly the missing demo usernames.")
    values = [passwords[name] for name in plan["missing"]]
    if any(not isinstance(p, str) or not 12 <= len(p) <= 256 or p != p.strip() or
           any(ord(c) < 32 or ord(c) == 127 for c in p) for p in values):
        raise ValueError("Use a 12–256 character password without surrounding whitespace or control characters for each missing account.")
    if len(set(values)) != len(values):
        raise ValueError("Each newly created account must have a distinct password.")
    database = Path(database).resolve()
    if values:
        roles = {person.username: person.role for person in DEMO_STAFF}
        access = UserAccess(database)
        # UserAccess.bootstrap uses INSERT OR IGNORE; it never resets or reactivates an account.
        access.bootstrap({name: (roles[name], passwords[name]) for name in plan["missing"]})
        after = roster_plan(database)
        if after["missing"]:
            raise ValueError("Some demo usernames could not be provisioned.")
    _seed_profiles(database)
    return {"created": plan["missing"], "existing": plan["existing"]}


def _unique_json_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Password input has duplicate usernames.")
        obj[key] = value
    return obj


def main(argv=None, *, stdin=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Explicit path to the intended demo access database.")
    parser.add_argument("--apply", action="store_true", help="Create missing roster accounts.")
    parser.add_argument("--passwords-stdin", action="store_true",
                        help="Read a JSON object mapping missing usernames to their passwords from stdin.")
    args = parser.parse_args(argv)
    if args.apply != args.passwords_stdin:
        parser.error("Use --apply and --passwords-stdin together.")
    try:
        if not args.apply:
            result = roster_plan(args.database)
        else:
            stream = stdin if stdin is not None else sys.stdin
            raw = stream.read(16385)
            if len(raw) > 16384:
                raise ValueError("Password input exceeds the allowed size.")
            try:
                passwords = json.loads(raw, object_pairs_hook=_unique_json_object)
            except (json.JSONDecodeError, RecursionError):
                raise ValueError("Expected one JSON object on stdin.") from None
            result = bootstrap_roster(args.database, passwords)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error):
        print("Unable to access the selected demo database.", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
