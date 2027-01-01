"""Offline AppTest of the exact appointment review panel."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/"frontend"))
from streamlit.testing.v1 import AppTest
from test_offline_vendor_review import OfflineFake,ReviewScreenTest
class VisitFake(OfflineFake):
    def __init__(self,role,duty=None,visits=None,status="none"):
        super().__init__(role,duty,status);self.visits=visits or []
    def ticket_visits(self,ticket):
        return {"visits":self.visits}
    def propose_ticket_visit(self,ticket,payload):
        self.calls.append(("proposal",ticket,payload))
        self.visits=[dict(revision=1,status="proposed",start_at=payload["start_at"],scope=payload["scope"],amount_cents=payload["amount_cents"])]
        return {}
    def confirm_ticket_visit(self,ticket,payload):
        self.calls.append(("confirm",ticket,payload));self.visits[-1]["status"]="confirmed";return {}
class VisitScreenTest(ReviewScreenTest):
    def app(self,api):
        at=AppTest.from_string("""import streamlit as st
from offline_ticket_visits_review import render_ticket_visits
render_ticket_visits(st.session_state['api'],{'id':'WO-DEMO-1','status':'open'},st.session_state['role'])
""",default_timeout=20)
        at.session_state["api"]=api;at.session_state["role"]=getattr(api,"role",None) or ("employee" if api.duty is None else "manager")
        at.run();self.assertFalse(at.exception);return at
    def test_employee_cannot_review(self):
        at=self.app(VisitFake("employee"));self.assertNotIn("Open explicit visit review",[q.label for q in at.checkbox])
    def test_proposal_requires_exact_confirmation(self):
        api=VisitFake("manager","recommend");at=self.app(api)
        self.assertNotIn("Record tentative visit",[b.label for b in at.button])
        self.value(at,"checkbox","Open explicit visit review",True);at.run()
        self.value(at,"text_input","Exact proposed timestamp (include time zone)","2030-01-15T10:00:00-05:00")
        self.value(at,"text_input","Reason","Review exact fictional time")
        self.button(at,"Record tentative visit");self.assertEqual(api.calls,[])
        self.value(at,"checkbox","I reviewed the exact vendor message and propose only this time.",True)
        self.button(at,"Record tentative visit");self.assertEqual(len(api.calls),1);self.assertEqual(api.calls[0][2]["expected_revision"],0)
    def test_confirmation_requires_matching_quote_and_checkbox(self):
        row={"revision":1,"status":"proposed","start_at":"2030-01-15T10:00:00-05:00","scope":"Inspect fan","amount_cents":12000}
        api=VisitFake("manager","approve",[row.copy()],"recommended");at=self.app(api)
        self.value(at,"checkbox","Open explicit visit review",True);at.run()
        self.assertNotIn("Confirm simulated visit",[b.label for b in at.button])
        api=VisitFake("manager","approve",[row.copy()],"approved_record_only");at=self.app(api)
        self.value(at,"checkbox","Open explicit visit review",True);at.run()
        self.value(at,"text_input","Confirmation reason","Exact fictional review")
        self.button(at,"Confirm simulated visit");self.assertEqual(api.calls,[])
        self.value(at,"checkbox","Confirm this exact simulated appointment; no external booking or spending.",True)
        self.button(at,"Confirm simulated visit")
        self.assertEqual(len(api.calls),1);self.assertEqual(api.calls[0][2]["approval_revision"],"r1")
        self.assertEqual(api.calls[0][2]["start_at"],row["start_at"])
if __name__=="__main__":
    suite=unittest.TestSuite(VisitScreenTest(x) for x in ("test_employee_cannot_review","test_proposal_requires_exact_confirmation","test_confirmation_requires_matching_quote_and_checkbox"))
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())