"""Tests for the shared evidence handoff, independent of any chat wording."""
import json
import unittest
from backend.src.facilities.agents.evidence_resolution import compare_evidence, make_resolution, resolution_text


class EvidenceResolutionTests(unittest.TestCase):
    def test_difference_is_not_the_same_as_missing_context(self):
        self.assertEqual(compare_evidence(75000, 60000), "conflict")
        self.assertEqual(compare_evidence(75000, None), "missing")
        self.assertEqual(compare_evidence(0, 0), "match")
        self.assertEqual(compare_evidence("206", "204"), "conflict")

    def test_zero_amount_is_a_fact_not_missing_evidence(self):
        result = make_resolution("amount", summary="The verified amount is zero.", next_question=None,
                                 evidence=[{"source":"Ledger", "label":"Authorized amount", "value":0}])
        self.assertEqual(result["evidence"][0]["value"], "0")

    def test_sources_and_choices_are_preserved_without_implying_approval(self):
        report = {"source": "Employee", "label": "Reported room", "value": "206"}
        catalog = {"source": "Directory", "label": "Listed room", "value": "204"}
        resolution = make_resolution(
            "location_mismatch", summary="The reported room isn't in this directory.",
            next_question="Could you double-check the room or building?",
            evidence=[report, catalog, report], choices=[{"id": "204", "label": "Room 204"}], blocks=True,
        )
        self.assertEqual(json.loads(json.dumps(resolution)), resolution)
        self.assertEqual(resolution["evidence"], [report, catalog])
        self.assertTrue(resolution["blocks"])
        self.assertNotIn("approved", resolution_text(resolution))
        self.assertTrue(resolution_text(resolution).endswith("?"))


if __name__ == "__main__":
    unittest.main()
