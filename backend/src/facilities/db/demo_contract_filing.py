"""Fictional-only filing gate. Not connected to any route or real contract library."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite, derived_path

from ..api.split_app import require_demo_mode

SCHEMA = """
CREATE TABLE IF NOT EXISTS verified_fixture_archive (
    proposal_id TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL,
    contract_id TEXT NOT NULL,
    approved_revision TEXT NOT NULL,
    signed_digest TEXT NOT NULL,
    signed_pdf BLOB NOT NULL,
    approval_ref TEXT NOT NULL,
    verification_ref TEXT NOT NULL,
    verified_by TEXT NOT NULL,
    filed_by TEXT NOT NULL,
    filed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(vendor_id, contract_id, approved_revision)
)
"""


@dataclass(frozen=True)
class ApprovedRevision:
    vendor_id: str
    contract_id: str
    revision: str
    approval_ref: str


@dataclass(frozen=True)
class SignatureVerification:
    proposal_id: str
    vendor_id: str
    contract_id: str
    approved_revision: str
    pdf_digest: str
    signatures_verified: bool
    matches_approved_revision: bool
    evidence_ref: str
    verified_by: str


def file_verified_fixture(*, root, proposal_id, vendor_id, document_kind, pdf,
                          approval, verification, signed_in_actor, active_manager):
    """Receives trusted fixture evidence and a server-provided active-manager lookup.

    No claim in the vendor email or PDF counts as verification. This function
    does not perform signature verification or issue approval itself.
    """
    require_demo_mode()
    if not signed_in_actor or not active_manager(signed_in_actor):
        return "hold_filing_role"
    if document_kind != "contract_claimed_signed":
        return "hold_document_type"
    if (not isinstance(pdf, bytes) or len(pdf) > 2 * 1024 * 1024
            or not pdf.startswith(b"%PDF-")
            or b"FICTIONAL FILING FIXTURE - NOT A LEGAL AGREEMENT" not in pdf):
        return "hold_fixture"
    if (approval is None or not approval.approval_ref or not approval.contract_id
            or not approval.revision or approval.vendor_id != vendor_id):
        return "hold_approval"
    digest = sha256(pdf).hexdigest()
    if (verification is None or verification.signatures_verified is not True
            or not verification.evidence_ref or not verification.verified_by
            or not active_manager(verification.verified_by)):
        return "hold_signatures"
    if (verification.matches_approved_revision is not True or verification.proposal_id != proposal_id
            or verification.vendor_id != vendor_id or verification.contract_id != approval.contract_id
            or verification.approved_revision != approval.revision
            or verification.pdf_digest != digest):
        return "hold_revision_or_document"
    path = derived_path(root, "fictional-contract-filing.sqlite")
    with closing(connect_sqlite(path)) as db, db:
        db.execute(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("""SELECT vendor_id, contract_id, approved_revision, signed_digest
                                 FROM verified_fixture_archive WHERE proposal_id=?
                                 OR (vendor_id=? AND contract_id=? AND approved_revision=?)""",
                              (proposal_id, vendor_id, approval.contract_id, approval.revision)).fetchall()
        if existing:
            key = (vendor_id, approval.contract_id, approval.revision, digest)
            return "already_filed" if all(row == key for row in existing) else "hold_archive_conflict"
        db.execute("""INSERT INTO verified_fixture_archive
                      (proposal_id,vendor_id,contract_id,approved_revision,signed_digest,signed_pdf,approval_ref,
                       verification_ref,verified_by,filed_by) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (proposal_id, vendor_id, approval.contract_id, approval.revision, digest, pdf,
                    approval.approval_ref, verification.evidence_ref, verification.verified_by, signed_in_actor))
    return "filed_fictional_copy"
