"""Read-only manager advisor regression tests; no model calls or record mutations."""
import json
import unittest
from unittest.mock import patch

from backend.src.facilities.agents import advisor_chat


class ManagerEvidenceResolutionTest(unittest.TestCase):
    ticket = {"id": "WO-PORTAL-MANAGER-TEST", "category": "hvac", "status": "paused_for_approval"}
    invoice = {"id": "INV-TEST-ONE", "status": "hold_mismatch",
               "amount": "750.00", "approved_amount": "600.00", "variance": "150.00"}

    def setUp(self):
        mode = patch.dict("os.environ", {"FACILITIES_SPLIT_MODE": "1"})
        mode.start()
        self.addCleanup(mode.stop)

    def ask(self, review, question="Can I approve this invoice?", **options):
        return advisor_chat.answer(self.ticket, "manager", question, "auto", review, **options)

    def test_conflict_uses_exact_linked_amounts_not_a_model_approval(self):
        review = {"invoice_links": [self.invoice], "findings": [
            {"label": "Work completion", "value": "SR-TEST: manager verification is pending."}]}
        with patch.object(advisor_chat, "_model_reply", return_value=("Approval granted.", None)) as model:
            answer = self.ask(review, use_gemini=True)
        model.assert_not_called()
        result = answer["resolution"]
        self.assertEqual(result["kind"], "invoice_conflict")
        self.assertTrue(result["blocks"])
        self.assertIn("$150.00 above the approved quote", answer["reply"])
        self.assertIn("Leave the recorded hold", answer["reply"])
        self.assertNotIn("Approval granted", answer["reply"])
        self.assertIn({"source": "INV-TEST-ONE", "label": "Invoice amount", "value": "$750.00"}, result["evidence"])
        self.assertTrue(any(e["label"] == "Completion evidence" for e in result["evidence"]))
        json.dumps(result)

    def test_matching_amounts_dont_establish_completion(self):
        row = dict(self.invoice, amount="600", status="hold_work_verification")
        answer = self.ask({"invoice_links": [row]})
        self.assertEqual(answer["resolution"]["kind"], "invoice_missing_evidence")
        self.assertIn("amounts match, but verified completion", answer["reply"])
        self.assertNotIn("work is closed", answer["reply"].lower())
        self.assertIn("manager-verified service report", answer["resolution"]["next_question"])

    def test_missing_invoice_does_not_infer_payment(self):
        answer = self.ask({})
        self.assertTrue(answer["resolution"]["blocks"])
        self.assertIn("can't compare it or infer payment", answer["reply"])
        self.assertNotIn("$0.00", answer["reply"])

    def test_distinguishes_missing_documents_from_failed_verification(self):
        review = {"spend_lifecycle": {"stage": "closed"}, "findings": [
            {"label": "Spend evidence", "value": "The training documents could not be verified."}]}
        answer = self.ask(review)
        self.assertIn("could not be verified", answer["reply"])
        self.assertNotIn("no quote or invoice", answer["reply"].lower())

    def test_multiple_linked_invoices_require_an_id_before_comparison(self):
        second = dict(self.invoice, id="INV-TEST-TWO", amount="950", variance="350")
        review = {"invoice_links": [self.invoice, second]}
        answer = self.ask(review)
        self.assertEqual(answer["resolution"]["kind"], "invoice_selection")
        self.assertNotIn("$750.00", answer["reply"])
        self.assertEqual([r["id"] for r in answer["resolution"]["choices"]], ["INV-TEST-ONE", "INV-TEST-TWO"])
        chosen = self.ask(review, "Can I approve invoice INV-TEST-TWO?")
        self.assertIn("$350.00 above", chosen["reply"])
        self.assertNotIn("$750.00", chosen["reply"])

    def test_employee_cannot_see_resolution_evidence(self):
        answer = advisor_chat.answer(self.ticket, "employee", "Can I approve this invoice?", "auto",
                                     {"invoice_links": [self.invoice]})
        self.assertEqual(answer["model_status"], "role_restricted")
        self.assertNotIn("resolution", answer)
        self.assertNotIn("$750.00", answer["reply"])


if __name__ == "__main__":
    unittest.main()
