"""UI test-only fake API for the fictional invoice and audit screen."""
from pathlib import Path
import unittest
from streamlit.testing.v1 import AppTest
from test_offline_vendor_review import OfflineFake

HERE=Path(__file__).resolve().parent

class InvoiceFake(OfflineFake):
    def __init__(self,duty,status):
        super().__init__("manager",duty)
        self.status=status
        self.row={"invoice_key":"KEY-1","revision":"rev1","version":1,"number":"INV-1",
                  "vendor_id":"V1","ticket_id":"WO-DEMO-1","message_id":"M1","quote_message_id":"Q1",
                  "quote_revision":"q1","document_sha":"a"*64,"quote_cents":120000,
                  "claimed_cents":135000 if status=="quote_mismatch" else 120000,
                  "computed_cents":135000 if status=="quote_mismatch" else 120000,"status":status}
    def offline_invoice_ledger(self):
        return {"invoices":[dict(self.row)],"simulated_committed_cents":0 if self.row["status"]=="simulated_posted" else 120000,
                "simulated_posted_cents":120000 if self.row["status"]=="simulated_posted" else 0,
                "viewer_duty":self.duty,"audit":{"status":"internal_chain_only"}}
    def offline_invoice_register(self,payload):
        self.calls.append(("register",payload));self.row["status"]="pending_review";return {}
    def offline_invoice_review(self,key,payload):
        self.calls.append(("invoice_review",key,payload))
        self.row["status"]={"recommend":"recommended","approve":"approved_unposted","request_correction":"correction_requested"}[payload["action"]]
        return {}
    def offline_invoice_post(self,key,payload):
        self.calls.append(("invoice_post",key,payload));self.row["status"]="simulated_posted";return {}
    def offline_invoice_audit(self):return {"status":"internal_chain_only","sequence":7,"tail_hash":"a"*64}
    def offline_invoice_audit_verify(self,sequence,tail_hash):
        self.calls.append(("verify_audit",sequence,tail_hash));return {"status":"integrity_failure","reason":"Previously retained audit tail is missing."}

class InvoiceScreenTest(unittest.TestCase):
    def widget(self,at,kind,label):
        hits=[x for x in getattr(at,kind) if x.label==label]
        self.assertEqual(len(hits),1,(label,[x.label for x in getattr(at,kind)]));return hits[0]
    def click(self,at,label):
        self.widget(at,"button",label).click().run();self.assertFalse(at.exception)
    def set(self,at,kind,label,value):
        self.widget(at,kind,label).set_value(value)
    def app(self,api):
        at=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=20)
        at.session_state["api"]=api;at.run();self.assertFalse(at.exception)
        self.click(at,"Offline vendor review and outbox")
        self.click(at,"Open offline invoice ledger")
        self.assertTrue(any(x.value=="Offline invoice reconciliation" for x in at.header))
        return at
    def test_hold_blocks_post_and_allows_internal_correction(self):
        api=InvoiceFake("approve","quote_mismatch");at=self.app(api)
        self.assertNotIn("Approve exact invoice",[b.label for b in at.button])
        self.assertNotIn("Record simulated invoice posting",[b.label for b in at.button])
        self.set(at,"text_input","Reason for invoice request correction","Quote and invoice differ.")
        self.set(at,"checkbox","I reviewed this exact invoice source and current evidence.",True)
        self.click(at,"Request internal invoice correction")
        self.assertEqual(api.calls[0][2]["action"],"request_correction")
        self.assertNotIn("Record simulated invoice posting",[b.label for b in at.button])
    def test_assistant_register_and_recommend_no_post(self):
        api=InvoiceFake("recommend","pending_review");at=self.app(api)
        self.set(at,"text_input","Reason for invoice registration","Synthetic source")
        self.set(at,"checkbox","I checked this exact fictional invoice source. Registration is not approval.",True)
        self.click(at,"Register invoice for review")
        self.assertEqual(api.calls[0][0],"register")
        self.assertFalse(any(b.label=="Approve exact invoice" for b in at.button))
        self.set(at,"text_input","Reason for invoice recommend","Verified source and work")
        self.set(at,"checkbox","I reviewed this exact invoice source and current evidence.",True)
        self.click(at,"Recommend exact invoice")
        self.assertEqual(api.calls[-1][2]["revision"],"rev1")
        self.assertNotIn("Record simulated invoice posting",[b.label for b in at.button])
    def test_manager_approve_then_separate_post_and_audit_failure(self):
        api=InvoiceFake("approve","recommended");at=self.app(api)
        self.assertNotIn("Record simulated invoice posting",[b.label for b in at.button])
        self.set(at,"text_input","Reason for invoice approve","Exact invoice verified")
        self.set(at,"checkbox","I reviewed this exact invoice source and current evidence.",True)
        self.click(at,"Approve exact invoice")
        self.assertEqual([x[0] for x in api.calls],["invoice_review"])
        self.set(at,"text_input","Reason for separate simulated posting","Separate simulated posting")
        self.click(at,"Record simulated invoice posting")
        self.assertEqual([x[0] for x in api.calls],["invoice_review"])
        self.set(at,"checkbox","Confirm this exact invoice for simulated accounting only. No payment.",True)
        self.click(at,"Record simulated invoice posting")
        self.assertEqual(api.calls[-1][0],"invoice_post")
        self.assertNotIn("Record simulated invoice posting",[b.label for b in at.button])
        self.set(at,"number_input","Previously retained sequence",7)
        self.set(at,"text_input","Previously retained tail SHA256","a"*64)
        self.click(at,"Verify against retained checkpoint")
        self.assertTrue(any("Integrity failure" in x.value for x in at.error))
        self.assertEqual(api.calls[-1],("verify_audit",7,"a"*64))

if __name__=="__main__":
    unittest.main()
