"""Streamlit entry-point test of explicit fictional reference review."""
import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/"frontend"))
from test_offline_vendor_review import ReviewScreenTest,OfflineFake

class ReferenceFake(OfflineFake):
    def __init__(self,role):
        super().__init__(role)
        self.contacts=[{"vendor_id":"V1","email":"vendor@example.invalid","active":True,"revision":1,"verified_ref":"FICTIONAL-CONTACT"}]
        self.refs=[]
    def offline_payment_references(self):return self.refs
    def offline_payment_reference_review(self,payload):
        self.calls.append(("reference",payload))
        self.refs=[{"vendor_id":"V1","reference_label":payload["reference_label"],"revision":payload["expected_revision"]+1}]
        return {}

class ReferenceScreenTest(ReviewScreenTest):
    def test_explicit_review_only(self):
        api=ReferenceFake("admin");at=self.app(api)
        self.button(at,"Manage verified offline vendor contacts")
        self.value(at,"text_input","Synthetic label","SYNTHETIC-OLD-REFERENCE")
        self.value(at,"text_input","Independent fictional verification","OFFLINE-VERIFY-INITIAL")
        self.value(at,"text_input","Reason for reference review","Reviewed fictional independent evidence.")
        self.button(at,"Record reviewed fictional reference")
        self.assertEqual(api.calls,[])
        self.value(at,"checkbox","I verified this separately from vendor email. No real payment information.",True)
        self.button(at,"Record reviewed fictional reference")
        self.assertEqual(len(api.calls),1);self.assertEqual(api.calls[0][0],"reference")
        self.assertEqual(api.calls[0][1]["expected_revision"],0)
        self.assertEqual(api.calls[0][1]["reference_label"],"SYNTHETIC-OLD-REFERENCE")
        self.assertEqual(api.calls[0][1]["verified_ref"],"OFFLINE-VERIFY-INITIAL")
        self.assertTrue(api.calls[0][1]["confirmed"])
    def test_employee_has_no_reference_button(self):
        at=self.app(ReferenceFake("employee"))
        self.assertNotIn("Record reviewed fictional reference",[b.label for b in at.button])
if __name__=="__main__":
    suite=unittest.TestSuite([ReferenceScreenTest("test_explicit_review_only"),ReferenceScreenTest("test_employee_has_no_reference_button")])
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
