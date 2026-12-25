"""Verify archival rules with synthetic evidence and a disposable SQLite database."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.src.facilities.db.demo_contract_filing import (
    ApprovedRevision, SignatureVerification, file_verified_fixture,
)
from backend.src.facilities.db.demo_spend import _pdf
from backend.src.facilities.db.user_access import UserAccess


class FictionalContractFilingTest(unittest.TestCase):
    def test_filing_requires_verified_signatures_and_exact_revision(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, {"FACILITIES_RUNTIME_MODE": "demo"}):
            accounts = UserAccess(Path(root) / "test-accounts.sqlite")
            accounts.bootstrap({"reviewer": ("manager", "fixture-reviewer-password"),
                                "manager": ("manager", "fixture-manager-password"),
                                "employee": ("employee", "fixture-employee-password")})

            def active_manager(username):
                account = accounts.account(username)
                return account is not None and account[0] == "manager"

            pdf = _pdf(["FICTIONAL FILING FIXTURE - NOT A LEGAL AGREEMENT",
                        "Version R2; synthetic signature evidence exists only in this test."])
            approval = ApprovedRevision("DEMO-VENDOR", "DEMO-CONTRACT", "R2", "TEST-APPROVAL-1")
            verification = SignatureVerification(
                "DEMO-SIGNED-R2", "DEMO-VENDOR", "DEMO-CONTRACT", "R2", sha256(pdf).hexdigest(), True, True,
                "TEST-VERIFICATION-1", "reviewer",
            )
            base = dict(root=root, proposal_id=verification.proposal_id, vendor_id=approval.vendor_id,
                        document_kind="contract_claimed_signed", pdf=pdf, approval=approval,
                        verification=verification, signed_in_actor="manager", active_manager=active_manager)
            for changes, expected in (
                ({"signed_in_actor":"employee"}, "hold_filing_role"),
                ({"document_kind":"contract_draft"}, "hold_document_type"),
                ({"approval":None}, "hold_approval"),
                ({"verification":None}, "hold_signatures"),
                ({"verification":replace(verification, signatures_verified=False)}, "hold_signatures"),
                ({"verification":replace(verification, verified_by="employee")}, "hold_signatures"),
                ({"verification":replace(verification, matches_approved_revision=False)}, "hold_revision_or_document"),
                ({"verification":replace(verification, approved_revision="R1")}, "hold_revision_or_document"),
                ({"verification":replace(verification, vendor_id="OTHER")}, "hold_revision_or_document"),
                ({"verification":replace(verification, contract_id="OTHER")}, "hold_revision_or_document"),
                ({"pdf":pdf+b"% changed document"}, "hold_revision_or_document"),
            ):
                with self.subTest(expected=expected, changes=changes.keys()):
                    self.assertEqual(file_verified_fixture(**(base | changes)), expected)
            archive = Path(root) / "fictional-contract-filing.sqlite"
            self.assertFalse(archive.exists())
            with patch.dict(os.environ, {"FACILITIES_RUNTIME_MODE":"production"}):
                with self.assertRaisesRegex(RuntimeError, "Production startup is disabled"):
                    file_verified_fixture(**base)
            self.assertEqual(file_verified_fixture(**base),"filed_fictional_copy")
            self.assertEqual(file_verified_fixture(**base),"already_filed")
            with closing(sqlite3.connect(archive)) as db:
                self.assertEqual(db.execute(
                    "SELECT signed_pdf, approval_ref, verification_ref, verified_by, filed_by FROM verified_fixture_archive"
                ).fetchall(), [(pdf, approval.approval_ref, verification.evidence_ref, "reviewer", "manager")])
            other = replace(approval, contract_id="OTHER-CONTRACT", approval_ref="TEST-APPROVAL-2")
            other_verification = replace(verification, contract_id=other.contract_id, proposal_id="OTHER-SIGNED",
                                         evidence_ref="TEST-VERIFICATION-2")
            self.assertEqual(file_verified_fixture(**(base | {"approval":other, "verification":other_verification,
                "proposal_id":other_verification.proposal_id})), "filed_fictional_copy")
            self.assertEqual({p.name for p in Path(root).glob("*.sqlite")}, {
                "test-accounts.sqlite", "fictional-contract-filing.sqlite"})

if __name__ == "__main__":
    unittest.main()
