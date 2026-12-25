import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.src.facilities.api.role_portal import register_role_portal
from backend.src.facilities.db.chat_memory import ChatMemory
from backend.src.facilities.db.user_access import UserAccess


class IndependentTimeoutsTest(unittest.TestCase):
    def test_idle_session_locks_without_canceling_unsubmitted_draft(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "FACILITIES_SESSION_IDLE_SECONDS":"1800",
            "FACILITIES_DRAFT_IDLE_SECONDS":"28800",
            "FACILITIES_CHAT_MEMORY_DB":str(Path(tmp)/"draft.sqlite"),
        }, clear=True):
            access = UserAccess(Path(tmp)/"staff.sqlite")
            access.bootstrap({"fixture-staff":("employee","fictional-test-password")})
            app = FastAPI()
            register_role_portal(app,None,None,lambda value:(value,False),lambda:{},
                                 service_transport=lambda request:None,access_store=access)
            session = "/portal/api/session"
            memory = "/portal/api/employee/chat-memory"
            creds = {"username":"fixture-staff","password":"fictional-test-password"}
            with TestClient(app) as client, patch("backend.src.facilities.api.role_portal.monotonic", return_value=1000) as clock:
                self.assertEqual(client.post(session,json=creds).status_code,200)
                result = client.put(memory,json={"revision":0,"draft":"The room is too warm.",
                    "messages":[{"speaker":"user","text":"Must not be stored"}]})
                self.assertEqual(result.status_code,200,result.text)
                clock.return_value=2000
                self.assertEqual(client.get(session).status_code,200)
                clock.return_value=3800
                self.assertEqual(client.get(memory).status_code,401)
                self.assertEqual(client.post(session,json=creds).status_code,200)
                saved=client.get(memory).json()
                self.assertEqual(saved["draft"],"The room is too warm.")
                self.assertEqual(saved["messages"],[])
                with closing(sqlite3.connect(Path(tmp)/"draft.sqlite")) as db:
                    self.assertNotIn("Must not be stored",db.execute("SELECT snapshot FROM employee_chat_memory").fetchone()[0])

    def test_expired_revision_cannot_be_resurrected_and_fresh_draft_has_no_old_data(self):
        with TemporaryDirectory() as tmp:
            tick=[1000]
            path=Path(tmp)/"draft.sqlite"
            store=ChatMemory(path, clock=lambda:tick[0], idle_seconds=28800)
            rev=store.save("staff",0,{"draft":"Building A has a leak","messages":["do not persist"]})
            tick[0]+=28799
            self.assertEqual(store.read("staff")["draft"],"Building A has a leak")
            tick[0]+=1
            reopened=ChatMemory(path,clock=lambda:tick[0],idle_seconds=28800)
            self.assertIsNone(reopened.save("staff",rev,{"draft":"stale rewrite"}))
            gone=reopened.read("staff")
            self.assertTrue(gone["draft_expired"])
            self.assertIsNone(gone["draft"])
            rev2=reopened.save("staff",gone["revision"],{"draft":"A/C is out in Building B"})
            self.assertEqual(reopened.read("staff")["revision"],rev2)
            self.assertEqual(reopened.read("staff")["draft"],"A/C is out in Building B")
            self.assertFalse(reopened.read("staff")["draft_expired"])
