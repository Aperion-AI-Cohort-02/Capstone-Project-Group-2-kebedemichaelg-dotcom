"""Streamlit entry-point tests of offline vendor review and explicit simulated outbox."""
from pathlib import Path
import unittest
from streamlit.testing.v1 import AppTest
from test_app import FakeAPI

HERE=Path(__file__).resolve().parent

class OfflineFake(FakeAPI):
    def __init__(self, role, duty=None, status="none"):
        super().__init__(role);self.duty=duty;self.calls=[];self.contacts=[];self.actions=[]
        self.msg={"message_id":"M1","status":"pending_review","ticket_id":"WO-DEMO-1","vendor_id":"V1","sender":"vendor@example.invalid","subject":"Synthetic quote","body":"Review only","document_sha":"a"*64,"decision_status":status,
                  "draft":None if status=="none" else {"version":1,"revision":"r1","document_sha":"a"*64,"scope":"Inspect fan","recipient":"vendor@example.invalid","amount_cents":12000}}
        if duty=="recommend":self.username="manager-2"

    def user_access(self):return {"users":[],"access_revisions":{},"vendor_companies":[{"vendor_id":"V1","company_name":"Fictional vendor","contract_ids":[]}],"vendor_logins":[]}
    def offline_vendor_contacts(self):return self.contacts
    def offline_vendor_contact_change(self,payload):
        self.calls.append(("contact",payload));self.contacts=[payload|{"revision":1}];return {}
    def offline_vendor_bind_options(self):return [{"vendor_id":"V1","email":"vendor@example.invalid"}]
    def offline_vendor_bind(self,payload):self.calls.append(("bind",payload));return {}
    def offline_vendor_messages(self):
        return {"messages":[self.msg,{"message_id":"HELD","status":"hold_sender","ticket_id":None}],"viewer_duty":self.duty}
    def offline_vendor_document(self,id):return b"%PDF-1.4\n"
    def offline_vendor_draft(self,id,payload):
        self.calls.append(("draft",id,payload))
        self.msg["draft"]={"version":1,"revision":"r1","document_sha":"a"*64,"scope":payload["scope"],"recipient":payload["recipient"],"amount_cents":payload["amount_cents"]}
        self.msg["decision_status"]="pending"
        return {}
    def offline_vendor_decision(self,id,payload):
        self.calls.append(("decision",id,payload))
        self.msg["decision_status"]="recommended" if payload["action"]=="recommend" else "approved_record_only"
        return {}
    def offline_vendor_queue_action(self,id,payload):
        self.calls.append(("queue",id,payload))
        self.actions=[{"action_id":"ACT1","revision":payload["revision"],"ticket_id":"WO-DEMO-1","recipient":"vendor@example.invalid",
                       "scope":"Inspect fan","amount_cents":12000,"status":"queued","attempt":0,"can_simulate":True}]
        return {}
    def offline_vendor_revoke(self,id,payload):self.calls.append(("revoke",id,payload));self.msg["decision_status"]="held_stale";return {}
    def offline_vendor_outbox(self):return self.actions
    def offline_vendor_simulate(self,id,payload):
        self.calls.append(("simulate",id,payload))
        row=self.actions[0];row["attempt"]+=1
        row["status"]="simulated_delivered" if payload["outcome"]=="success" else "delivery_unknown";row["can_simulate"]=False
        return {}
    def offline_vendor_reconcile(self,id,payload):
        self.calls.append(("reconcile",id,payload))
        row=self.actions[0];row["status"]="confirmed_not_delivered";row["can_simulate"]=True
        return {}


class ReviewScreenTest(unittest.TestCase):
    def app(self,api):
        at=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=20)
        at.session_state["api"]=api
        at.run()
        self.assertFalse(at.exception)
        return at
    def widget(self,at,kind,label):
        values=[x for x in getattr(at,kind) if x.label==label]
        self.assertEqual(len(values),1,(kind,label,[x.label for x in getattr(at,kind)]))
        return values[0]
    def button(self,at,label):
        self.widget(at,"button",label).click().run()
        self.assertFalse(at.exception)
    def value(self,at,kind,label,value):
        self.widget(at,kind,label).set_value(value)
    def open_review(self,at):
        self.button(at,"Offline vendor review and outbox")
        self.assertTrue(any(x.value=="Offline vendor document review" for x in at.header))
    def test_employee_no_review_navigation(self):
        at=self.app(OfflineFake("employee"))
        self.assertNotIn("Offline vendor review and outbox",[x.label for x in at.button])
    def test_admin_explicit_contact(self):
        api=OfflineFake("admin");at=self.app(api)
        self.button(at,"Manage verified offline vendor contacts")
        self.value(at,"text_input","Verified fictional work email","vendor@example.invalid")
        self.value(at,"text_input","Independent verification reference","FICTIONAL-REF")
        self.value(at,"text_input","Reason for granting offline access","Fictional contact review")
        self.button(at,"Grant offline vendor intake access")
        self.assertEqual(api.calls,[])
        self.value(at,"checkbox","Screening and address verification are recorded. No live email.",True)
        self.button(at,"Grant offline vendor intake access")
        self.assertEqual(api.calls[0][0],"contact")
        self.assertEqual(api.calls[0][1]["revision"],0)
        self.assertEqual(api.calls[0][1]["email"],"vendor@example.invalid")
    def test_assistant_draft_then_recommend(self):
        api=OfflineFake("manager","recommend");at=self.app(api);self.open_review(at)
        self.assertNotIn("Record exact-version approval",[x.label for x in at.button])
        self.assertNotIn("Queue simulated notice",[x.label for x in at.button])
        self.value(at,"text_area","Reviewed scope","Inspect fan")
        self.value(at,"text_input","Reviewed amount (USD)","120.00")
        self.value(at,"text_input","Reason for this exact review version","Reviewed source")
        self.value(at,"checkbox","I reviewed the source document; this is not approval or dispatch.",True)
        self.button(at,"Save new review version")
        self.assertEqual(api.calls[0][2]["amount_cents"],12000)
        self.assertIsNone(api.calls[0][2]["expected_revision"])
        self.value(at,"text_input","Reason for this recommend","Recommended exact version")
        self.value(at,"checkbox","I reviewed the exact source, scope, amount and recipient.",True)
        self.button(at,"Record exact-version recommendation")
        self.assertEqual(api.calls[1][2]["action"],"recommend")
        self.assertEqual(api.calls[1][2]["revision"],"r1")
    def test_manager_approval_queue_timeout_reconcile_retry(self):
        api=OfflineFake("manager","approve","recommended");at=self.app(api);self.open_review(at)
        self.assertNotIn("Queue simulated notice",[x.label for x in at.button])
        self.value(at,"text_input","Reason for this approve","Approved exact source")
        self.value(at,"checkbox","I reviewed the exact source, scope, amount and recipient.",True)
        self.button(at,"Record exact-version approval")
        self.assertEqual([c[0] for c in api.calls],["decision"])
        self.value(at,"text_input","Reason for queuing simulated notice","Prove queue is separate")
        self.button(at,"Queue simulated notice")
        self.assertEqual([c[0] for c in api.calls],["decision"])
        self.value(at,"checkbox","Queue only this exact approved version. No live delivery.",True)
        self.button(at,"Queue simulated notice")
        self.assertEqual([c[0] for c in api.calls],["decision","queue"])
        self.value(at,"selectbox","Offline test provider outcome","timeout_not_delivered")
        self.value(at,"text_input","Reason for this simulated attempt","Test timeout")
        self.value(at,"checkbox","I confirm a simulated attempt only. No real delivery.",True)
        self.button(at,"Run simulated delivery")
        self.assertEqual(api.calls[-1][2]["expected_attempt"],0)
        self.assertNotIn("Run simulated delivery",[x.label for x in at.button])
        self.value(at,"text_input","Reason for reconciling this attempt","Check receipt")
        self.value(at,"checkbox","Read the simulated provider receipt. Do not retry.",True)
        self.button(at,"Reconcile simulated receipt")
        self.assertEqual(api.calls[-1][0],"reconcile")
        self.value(at,"text_input","Reason for this simulated attempt","Retry verified undelivered")
        self.value(at,"checkbox","I confirm a simulated attempt only. No real delivery.",True)
        self.button(at,"Run simulated delivery")
        self.assertEqual(api.calls[-1][2]["expected_attempt"],1)
        self.assertEqual(api.calls[-1][2]["revision"],"r1")
        self.assertNotIn("Run simulated delivery",[x.label for x in at.button])
        self.button(at,"Back to facilities chat")
        self.assertTrue(at.chat_input)

if __name__=="__main__":
    unittest.main()
