"""Sign-in can use pre-provisioned staff, with no demo flags or sample accounts."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.src.facilities.api.role_portal import register_role_portal
from backend.src.facilities.db.demo_accounts import provision_demo_access
from backend.src.facilities.db.user_access import UserAccess


class PortalAuthBoundaryTest(unittest.TestCase):
    def test_sign_in_uses_only_the_provisioned_store(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            store = UserAccess(Path(tmp) / "staff.sqlite")
            self.assertEqual(store.list_access(), [])
            self.assertEqual(store.vendor_companies(), [])
            store.bootstrap({"fixture-user": ("employee", "fixture-only-password")})
            demo_settings = Mock(side_effect=AssertionError("Must not read demo sign-in settings"))
            app = FastAPI()

            def transport(request):
                if request.headers.get("x-test-transport") != "fixture":
                    raise HTTPException(403, "Use the Facilities frontend.")

            register_role_portal(app, None, None, None, demo_settings,
                                 service_transport=transport, access_store=store)
            with TestClient(app) as client:
                route = "/portal/api/session"
                credentials = {"username": "fixture-user", "password": "fixture-only-password"}
                self.assertEqual(client.post(route, json=credentials).status_code, 403)
                client.headers["x-test-transport"] = "fixture"
                self.assertEqual(client.post(route, json={**credentials, "role": "manager"}).status_code, 401)
                self.assertEqual(client.post(route, json={**credentials, "username": "employee-a"}).status_code, 401)
                self.assertEqual(client.post(route, json=credentials).status_code, 200)
                self.assertEqual(client.get(route).json(), {"role": "employee", "username": "fixture-user"})
            demo_settings.assert_not_called()
            self.assertEqual(store.vendor_companies(), [])

    def test_admin_invite_persists_after_fresh_app_and_cannot_be_reused(self):
        import sqlite3
        from contextlib import closing

        def client_for(store):
            app = FastAPI()
            def transport(request):
                if request.headers.get("x-test-transport") != "fixture":
                    raise HTTPException(403, "Use the Facilities frontend.")
            register_role_portal(app, None, None, None,
                                 Mock(side_effect=AssertionError("Demo settings read")),
                                 service_transport=transport, access_store=store)
            return TestClient(app, headers={"x-test-transport": "fixture"})

        with TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            path = Path(tmp) / "user-access.sqlite"
            store = UserAccess(path)
            store.bootstrap({"fixture-admin": ("admin", "test-admin-password"),
                             "fixture-manager": ("manager", "test-manager-password")})
            route = "/portal/api/admin/staff-invites"
            session = "/portal/api/session"
            payload = {"username": "fixture-new", "role": "employee", "reason": "Fictional staff test"}
            with client_for(store) as manager, client_for(store) as admin:
                self.assertEqual(manager.post(session, json={"username": "fixture-manager",
                                                              "password": "test-manager-password"}).status_code, 200)
                self.assertEqual(manager.post(route, json=payload).status_code, 403)
                self.assertEqual(admin.post(session, json={"username": "fixture-admin",
                                                            "password": "test-admin-password"}).status_code, 200)
                self.assertEqual(admin.post(route, json={**payload, "role": "admin"}).status_code, 422)
                issued = admin.post(route, json=payload)
                self.assertEqual(issued.status_code, 201)
                code = issued.json()["setup_code"]
                self.assertIsNone(store.account("fixture-new"))
            credentials = {"code": code, "password": "fixture-new-password"}
            with client_for(UserAccess(path)) as recipient:
                self.assertEqual(recipient.post(session + "/activate", json=credentials).status_code, 200)
                self.assertEqual(recipient.post(session + "/activate", json=credentials).status_code, 400)
            with client_for(UserAccess(path)) as restarted:
                self.assertEqual(restarted.post(session, json={"username": "fixture-new",
                                                               "password": credentials["password"]}).status_code, 200)
                self.assertEqual(restarted.get(session).json(), {"username":"fixture-new", "role":"employee"})
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT action FROM staff_invite_audit ORDER BY id").fetchall(),
                                 [("issued",), ("activated",)])
                code_hash, = db.execute("SELECT token_hash FROM staff_invites").fetchone()
                self.assertNotEqual(code_hash, code.encode())
                self.assertNotEqual(UserAccess(path).account("fixture-new")[2], credentials["password"].encode())

    def test_production_cannot_run_demo_account_provisioning(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"FACILITIES_RUNTIME_MODE": "production"}, clear=True):
            path = Path(tmp) / "must-not-exist.sqlite"
            with self.assertRaisesRegex(RuntimeError, "Production startup is disabled"):
                provision_demo_access(path, {})
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
