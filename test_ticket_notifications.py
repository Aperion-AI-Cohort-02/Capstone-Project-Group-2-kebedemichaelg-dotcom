import tempfile
import unittest
from pathlib import Path

from backend.src.facilities.db.ticket_notifications import TicketNotifications


class TicketNotificationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "notices.sqlite"
        self.now = 100
        self.active = {"manager", "manager-2", "employee-a", "employee-b"}
        self.reopen()

    def reopen(self):
        self.box = TicketNotifications(self.path, self.active.__contains__,
                                       clock=lambda: self.now, escalation_seconds=30)

    def open(self, ticket="T1", owner="employee-a", urgent=True):
        self.box.observe(ticket, owner, "open", urgent, enroll=True)

    def test_acknowledge_stops_escalation_and_only_owner_sees_status(self):
        self.open()
        self.open()
        self.assertEqual(len(self.box.view("manager")), 1)
        self.assertFalse(self.box.acknowledge("T1", "employee-a"))
        self.assertFalse(self.box.acknowledge("T1", "manager-2"))
        self.assertTrue(self.box.acknowledge("T1", "manager"))
        self.now = 131
        self.box.observe("T1", "employee-a", "in_progress", True)
        self.box.observe("T1", "employee-a", "in_progress", True)
        self.assertEqual(self.box.view("manager-2"), [])
        self.assertEqual(self.box.view("employee-b"), [])
        self.assertEqual([r["status"] for r in self.box.view("employee-a")], ["in_progress", "open"])

    def test_restart_escalates_only_once_and_backup_can_acknowledge(self):
        self.open()
        self.reopen()
        self.now = 140
        for _ in range(3):
            self.box.observe("T1", "employee-a", "open", True)
        self.assertEqual([r["event"] for r in self.box.view("manager-2")], ["escalated"])
        self.assertTrue(self.box.acknowledge("T1", "manager-2"))
        self.assertFalse(self.box.acknowledge("T1", "manager"))

    def test_closed_ticket_does_not_escalate_and_reopen_notifies(self):
        self.open()
        self.now = 131
        self.box.observe("T1", "employee-a", "closed", True)
        self.assertEqual(self.box.view("manager-2"), [])
        self.box.observe("T1", "employee-a", "open", True)
        self.assertEqual([r["status"] for r in self.box.view("employee-a")], ["open","closed","open"])

    def test_routine_and_unverified_contacts(self):
        self.open(owner="employee-b", urgent=False)
        self.assertEqual(self.box.view("manager"), [])
        self.assertEqual(self.box.view("employee-b")[0]["state"], "held_unverified")
        self.assertIsNone(self.box.view("employee-b")[0]["recipient"])

    def test_owner_does_not_change_from_subsequent_observation(self):
        self.open(urgent=False)
        self.box.observe("T1", "employee-b", "changed", False)
        self.assertEqual(len(self.box.view("employee-a")), 1)
        self.assertEqual(self.box.view("employee-b"), [])
