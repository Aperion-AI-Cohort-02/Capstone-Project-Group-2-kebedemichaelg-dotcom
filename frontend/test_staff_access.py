"""Isolated Streamlit tests for staff access pages; fake API and fictional data only."""
import sys
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_app import FakeAPI


class StaffAPI(FakeAPI):
    """Capture the operations selected by the UI without making network calls."""

    SETUP = "synthetic-setup-code-for-test"
    RECOVERY = "synthetic-recovery-code-for-test"

    def __init__(self, role, *, enabled=True, state=None):
        super().__init__(role)
        self.enabled = enabled
        self.staff_calls = []
        self.facilities_reads = 0
        self.audit_calls = 0
        self.rows = [] if state is None else [{
            "id": 41, "username": "fixture-worker", "action": "onboard",
            "state": state, "requested_by": "fixture-manager",
        }]
        self.events = [{"actor": "fixture-admin", "action": "account_initialized"}]

    def identity(self):
        result = super().identity()
        if self.enabled:
            result["staff_workflow_enabled"] = True
        return result

    def tickets(self):
        self.facilities_reads += 1
        return super().tickets()

    def access_requests(self):
        return {"enabled": self.enabled, "requests": [dict(row) for row in self.rows]}

    def request_access(self, payload):
        self.staff_calls.append(("request", payload))
        self.rows = [{"id": 42, "state": "pending_hr", **payload}]
        return {"state": "pending_hr"}

    def decide_access(self, request_id, role, approve, reason):
        self.staff_calls.append(("decide", request_id, role, approve, reason))
        row, = [row for row in self.rows if row["id"] == request_id]
        assert role == self.role
        assert row["state"] == {"hr": "pending_hr", "admin": "pending_admin"}[role]
        row["state"] = (("pending_admin" if role == "hr" else "completed") if approve else "rejected")
        result = {"state": row["state"]}
        if approve and role == "admin":
            result["setup_code"] = self.SETUP
        return result

    def user_access(self):
        return {
            "workflow_enabled": self.enabled,
            "users": [
                {"username": "employee-a", "active": True, "role": "employee"},
                {"username": "manager", "active": True, "role": "manager"},
                {"username": "fixture-admin", "active": True, "role": "admin"},
                {"username": "inactive-worker", "active": False, "role": "employee"},
            ],
            "access_revisions": {"employee-a": 7, "manager": 8, "inactive-worker": 9},
            "vendor_companies": [],
            "vendor_logins": [],
        }

    def issue_recovery(self, username, revision, reason):
        self.staff_calls.append(("recovery", username, revision, reason))
        return {"code": self.RECOVERY}

    def access_audit(self):
        self.audit_calls += 1
        return list(self.events)


class StaffAccessAppTest(unittest.TestCase):
    def start(self, role, **kwargs):
        api = StaffAPI(role, **kwargs)
        at = AppTest.from_file(str(HERE / "streamlit_app.py"), default_timeout=45)
        at.session_state["api"] = api
        at.run()
        self.assertFalse(at.exception)
        return at, api

    def button(self, at, label):
        matches = [button for button in at.button if button.label == label]
        self.assertEqual(len(matches), 1, label)
        return matches[0]

    def text(self, at, label, value):
        field, = [entry for entry in at.text_input if entry.label == label]
        field.set_value(value)

    def test_hr_sees_its_queue_and_decision_but_no_facilities_chat(self):
        at, api = self.start("hr", state="pending_hr")
        self.assertIn("Staff access requests", [field.value for field in at.header])
        self.assertTrue(any("HR Reviewer (fictional)" in element.value for element in at.get("html")))
        self.assertTrue(any("fixture-worker" in table.value.to_string() for table in at.dataframe))
        self.assertFalse(at.chat_input)
        self.assertEqual(api.facilities_reads, 0)
        self.assertEqual(api.chats, [])
        self.assertEqual(api.staff_calls, [])
        self.assertNotIn("Issue one-time recovery code", [button.label for button in at.button])

        self.text(at, "Verified reason", "Synthetic HR verification")
        self.button(at, "Record decision").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(any("pending_admin" in notice.value for notice in at.success))
        self.assertEqual(api.staff_calls, [("decide", 41, "hr", True, "Synthetic HR verification")])
        self.assertFalse(at.code)
        self.assertFalse(at.chat_input)
        self.assertEqual(api.facilities_reads, 0)

    def test_manager_page_depends_on_feature_flag_and_only_requests_review(self):
        unconfigured, _ = self.start("manager", enabled=False)
        self.assertNotIn("Staff access requests", [button.label for button in unconfigured.sidebar.button])
        at, api = self.start("manager")
        self.assertTrue(at.chat_input)
        self.button(at, "Staff access requests").click().run()
        self.assertFalse(at.exception)
        self.assertIn("Staff access requests", [field.value for field in at.header])
        self.assertFalse(at.chat_input)
        self.assertNotIn("Record decision", [button.label for button in at.button])
        self.assertNotIn("Issue one-time recovery code", [button.label for button in at.button])
        self.assertEqual(api.staff_calls, [])

        self.text(at, "Staff username", " Fixture-Worker ")
        self.text(at, "Business reason", "Synthetic onboarding request")
        self.button(at, "Submit request to HR").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(api.staff_calls, [("request", {
            "username": "fixture-worker", "action": "onboard", "role": "employee",
            "reason": "Synthetic onboarding request",
        })])
        self.assertTrue(any("Submitted for HR review" in notice.value for notice in at.success))
        self.assertTrue(any("pending_hr" in table.value.to_string() for table in at.dataframe))
        self.assertFalse(at.code)
        self.button(at, "Back to facilities chat").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(at.chat_input)

    def test_admin_executes_approval_and_recovery_and_sees_audit(self):
        at, api = self.start("admin", state="pending_admin")
        self.assertIn("User access", [field.value for field in at.header])
        self.assertIn("Staff access requests", [field.value for field in at.header])
        self.assertIn("Credential recovery", [field.value for field in at.subheader])
        self.assertIn("Access audit history", [field.value for field in at.subheader])
        self.assertTrue(any("account_initialized" in table.value.to_string() for table in at.dataframe))
        self.assertGreater(api.audit_calls, 0)
        self.assertTrue(self.button(at, "Create one-time setup code").disabled)
        recovery, = [field for field in at.selectbox if field.label == "Verified staff account"]
        self.assertEqual(set(recovery.options), {"employee-a", "manager"})
        self.assertFalse(at.chat_input)
        self.assertFalse(at.code)
        self.assertEqual(api.staff_calls, [])

        self.text(at, "Verified reason", "Synthetic admin confirmation")
        self.button(at, "Record decision").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(api.staff_calls, [("decide", 41, "admin", True, "Synthetic admin confirmation")])
        self.assertIn(api.SETUP, [entry.value for entry in at.code])
        self.assertTrue(any("expires in one hour" in field.value for field in at.caption))

        self.text(at, "Identity verification reason", "Synthetic verified identity")
        self.button(at, "Issue one-time recovery code").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(api.staff_calls[-1], ("recovery", "employee-a", 7, "Synthetic verified identity"))
        self.assertIn(api.RECOVERY, [entry.value for entry in at.code])
        self.assertTrue(any("Expires in 15 minutes" in field.value for field in at.caption))
        self.assertFalse(at.chat_input)
        self.assertEqual(api.facilities_reads, 0)


if __name__ == "__main__":
    unittest.main()
