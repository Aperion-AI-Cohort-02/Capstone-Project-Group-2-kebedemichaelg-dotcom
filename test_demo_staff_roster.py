"""Opt-in internal account bootstrap tests, using temporary local databases only."""
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.src.facilities.db.demo_staff_roster import DEMO_STAFF, bootstrap_roster, main, roster_plan
from backend.src.facilities.db.user_access import UserAccess


class DemoStaffRosterTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "isolated.sqlite"
        self.passwords = {person.username: f"Fictional-Test-{index:04}" for index, person in enumerate(DEMO_STAFF)}

    def test_dry_run_creates_no_file_and_lists_six(self):
        output = StringIO()
        with redirect_stdout(output):
            rc = main(["--database", str(self.database)])
        self.assertEqual(rc, 0)
        self.assertFalse(self.database.exists())
        self.assertEqual(json.loads(output.getvalue())["missing"], list(self.passwords))

    def test_cli_applies_only_missing_and_outputs_no_passwords(self):
        output = StringIO()
        args = ["--database", str(self.database), "--apply", "--passwords-stdin"]
        with redirect_stdout(output):
            rc = main(args, stdin=StringIO(json.dumps(self.passwords)))
        self.assertEqual(rc, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result, {"created": list(self.passwords), "existing": []})
        self.assertTrue(all(password not in output.getvalue() for password in self.passwords.values()))
        roles = {item["username"]: item["role"] for item in UserAccess(self.database).list_access()}
        self.assertEqual(roles, {"employee-a": "employee", "employee-b": "employee", "employee-c": "employee",
                                 "manager": "manager", "manager-2": "manager", "admin": "admin"})
        with closing(sqlite3.connect(self.database)) as db, db:
            profiles = db.execute("SELECT username, job_title, department FROM demo_staff_profiles ORDER BY username").fetchall()
            db.execute("UPDATE demo_staff_profiles SET department='Local label' WHERE username='employee-c'")
        self.assertEqual(profiles, sorted((p.username, p.title, p.department) for p in DEMO_STAFF))
        with patch.object(UserAccess, "bootstrap") as seed:
            self.assertEqual(bootstrap_roster(self.database, {})["created"], [])
        seed.assert_not_called()
        with closing(sqlite3.connect(self.database)) as db, db:
            self.assertEqual(db.execute("SELECT department FROM demo_staff_profiles WHERE username='employee-c'").fetchone(),
                             ("Local label",))
        self.assertEqual({item["username"]: item["role"] for item in UserAccess(self.database).list_access()}, roles)

    def test_existing_disabled_account_is_not_reset_or_reenabled(self):
        access = UserAccess(self.database)
        access.bootstrap({"admin": ("admin", "Original-Admin-Password"),
                          "employee-a": ("employee", "Original-Employee-Password")})
        self.assertTrue(access.set_active("admin", "employee-a", False, 0, "Demo roster test"))
        missing = roster_plan(self.database)["missing"]
        original_bootstrap = UserAccess.bootstrap
        provided = {}
        def observe(store, entries):
            provided.update(entries)
            return original_bootstrap(store, entries)
        with patch.object(UserAccess, "bootstrap", observe):
            outcome = bootstrap_roster(self.database, {name: self.passwords[name] for name in missing})
        self.assertEqual(set(provided), set(missing))
        self.assertEqual(outcome["existing"], ["employee-a", "admin"])
        staff = {item["username"]: item for item in access.list_access()}
        self.assertFalse(staff["employee-a"]["active"])
        self.assertEqual(access.access_revisions()["employee-a"], 1)

    def test_rejects_missing_or_duplicate_passwords_before_creating_db(self):
        with self.assertRaisesRegex(ValueError, "exactly"):
            bootstrap_roster(self.database, {})
        with self.assertRaisesRegex(ValueError, "distinct"):
            bootstrap_roster(self.database, dict.fromkeys(self.passwords, "Shared-Test-Password"))
        self.assertFalse(self.database.exists())

    def test_rejects_wrong_role_and_casefold_collision_without_creating_other_accounts(self):
        for index, collision in enumerate([("employee-a", "manager"), ("Employee-A", "employee")]):
            with self.subTest(collision=collision):
                database = self.database.with_name(f"collision{index}.sqlite")
                access = UserAccess(database)
                access.bootstrap({collision[0]: (collision[1], "Fictional-Collision-Password")})
                with self.assertRaisesRegex(ValueError, "collides"):
                    bootstrap_roster(database, self.passwords)
                self.assertEqual(len(access.list_access()), 1)

    def test_invalid_json_never_echoes_payload(self):
        output, err = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(err):
            rc = main(["--database", str(self.database), "--apply", "--passwords-stdin"],
                      stdin=StringIO('{"employee-a":"TEST-SECRET-PAYLOAD",'))
        self.assertEqual(rc, 1)
        self.assertNotIn("TEST-SECRET-PAYLOAD", output.getvalue() + err.getvalue())
        self.assertFalse(self.database.exists())


if __name__ == "__main__":
    unittest.main()
