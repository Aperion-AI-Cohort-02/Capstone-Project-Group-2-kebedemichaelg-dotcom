"""Offline fictional vendor quote queue. No email, document upload, or approval actions."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite, derived_path
from uuid import uuid4

from .demo_spend import _pdf
from .vendor_directory import VENDOR_DIRECTORY


CONTACT = "quotes@cedar-peak.example.invalid"
VENDOR = "DEMO-MECHANICAL"
# Fictional contacts only; no portal account or mailbox credentials are created.
DEMO_ENROLLMENT = {
    CONTACT: (VENDOR, True, True),  # company, screening complete, email intake granted
    "screened-no-access@cedar-peak.example.invalid": (VENDOR, True, False),
    "screening-pending@cedar-peak.example.invalid": (VENDOR, False, True),
}
THREAD = "fictional-room204-quote"
WORK_ORDER = "WO-PORTAL-DEMO-HVAC204"
TITLE = "Fictional quote: Room 204 HVAC follow-up"
# A trusted demo assignment, not a relation inferred from text in a vendor email.
DEMO_SIGNED_CANDIDATES = {"DEMO-CONTRACT-SIGNATURE": "DEMO-CONTRACT-DRAFT"}
DOCUMENT_KINDS = {
    "quote": (TITLE, "Contract Specialist", "Review quote price and scope before any approval."),
    "proposal": ("Fictional proposal: Room 204 HVAC repair", "Contract Specialist",
                 "Compare the proposed scope, price, and terms with the requested work. Route to a manager for decision."),
    "invoice": ("Fictional invoice: Room 204 HVAC service", "Invoice & Budget Specialist",
                "Match the invoice to the approved quote and verified completion. Hold discrepancies for review."),
    "contract_draft": ("Fictional draft: Room 204 HVAC agreement", "Contract Specialist",
                       "Review scope, price, term, and obligations. Record changes or approve the draft for signature."),
    "contract_claimed_signed": ("Fictional agreement: signature verification required", "Contract Specialist",
                                "Verify signatures and match the exact approved revision before filing."),
    "correspondence": ("Fictional vendor correspondence", "Facilities work-order review",
                       "Review the message on the linked work order before acting."),
}
MESSAGE_SCOPE = re.compile(
    r"\b(?:vendor|contractor|contract)\s+(?:quotes?|proposals?)\b|"
    r"\b(?:quotes?|proposals?)\s+(?:from\s+(?:our\s+)?(?:vendors?|contractors?)|pending|awaiting)\b|"
    r"\bpending\s+(?:quotes?|proposals?)\b|"
    r"\b(?:proposal|quote)\s+(?:inbox|queue)\b", re.I,
)
REVIEW_WORD = re.compile(r"\b(?:show|open|list|see|pending|waiting|awaiting|queue|inbox)\b", re.I)
ACTION_WORD = re.compile(r"\b(?:approve|accept|reject|pay|send|delete|schedule)\b", re.I)


def wants_proposal_queue(message):
    return bool(MESSAGE_SCOPE.search(message) and REVIEW_WORD.search(message)
                and not ACTION_WORD.search(message))


def _database():
    from ..api.split_app import require_demo_mode
    require_demo_mode()
    return derived_path(os.environ["FACILITIES_SPLIT_DATA_DIR"], "demo-vendor-proposals.sqlite")


def _fictional_pdf():
    return _pdf(["FICTIONAL VENDOR QUOTE - DEMO ONLY", VENDOR_DIRECTORY[VENDOR],
                 f"Work order: {WORK_ORDER}", "Scope: diagnose the Room 204 air-handler issue.",
                 "Proposed price: USD 600.00. Pending manager review."])


def _document_bytes(kind):
    if kind == "quote":
        return _fictional_pdf()
    if kind in {"proposal", "invoice"}:
        return _pdf(["FICTIONAL TRAINING COPY - DO NOT APPROVE OR PAY", DOCUMENT_KINDS[kind][0],
                     VENDOR_DIRECTORY[VENDOR], f"Work order: {WORK_ORDER}",
                     "Scope: Room 204 air-handler maintenance follow-up.",
                     "Proposed or billed amount: USD 600.00. Pending evidence check."])
    if kind in {"contract_draft", "contract_claimed_signed"}:
        return _pdf(["FICTIONAL TRAINING COPY - NOT AN EXECUTED CONTRACT",
                     DOCUMENT_KINDS[kind][0], VENDOR_DIRECTORY[VENDOR],
                     f"Work order: {WORK_ORDER}",
                     "Scope: Room 204 air-handler maintenance follow-up.",
                     "Term: review proposed dates. No signatures verified."])
    return None


def store_demo_reply(*, message_id, sender, thread, verified, claimed_work_order, note=None,
                     document_kind="quote"):
    """An offline fixture adapter. Never pass a live message or attachment here."""
    if note is not None and (not isinstance(note, str) or not note.startswith("Fictional: ") or len(note) > 500):
        raise ValueError("Only bounded fictional correspondence is supported.")
    if note is not None:
        note = note.strip()
    if document_kind not in DOCUMENT_KINDS or document_kind == "correspondence":
        raise ValueError("Unknown fictional document type.")
    if note is not None and document_kind != "quote":
        raise ValueError("Use one fictional document or one correspondence note.")
    kind = "correspondence" if note is not None else document_kind
    envelope = (sender, thread, verified, claimed_work_order)
    if note is not None:
        envelope += (note,)
    if document_kind != "quote":
        envelope += (document_kind,)
    digest = sha256(json.dumps(envelope, separators=(",", ":")).encode()).hexdigest()
    enrollment = DEMO_ENROLLMENT.get(sender)
    if verified is not True or enrollment is None:
        status, work_order, vendor, title, pdf = "hold_sender", None, None, "Sender needs verification", None
    elif not enrollment[1] or not enrollment[2]:
        status, work_order, vendor, title, pdf = (
            "hold_sender", None, None, "Vendor screening or email access needs review", None)
    elif enrollment[0] != VENDOR or thread != THREAD or claimed_work_order != WORK_ORDER:
        status, work_order, vendor, title, pdf = "hold_thread", None, None, "Work-order match needs review", None
    else:
        status, work_order, vendor = "pending_review", WORK_ORDER, VENDOR
        title = DOCUMENT_KINDS[kind][0]
        pdf = _document_bytes(kind)
    if status != "pending_review":
        note, kind = None, "hold"  # Never present unverified mail as matched evidence.
    path = _database()
    with closing(connect_sqlite(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS proposal_inbox (
            message_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending_review','hold_sender','hold_thread')),
            work_order TEXT, vendor TEXT, title TEXT NOT NULL, pdf BLOB, note TEXT,
            intake_kind TEXT NOT NULL DEFAULT 'quote'
        )""")
        columns = {row[1] for row in db.execute("PRAGMA table_info(proposal_inbox)")}
        if "note" not in columns:
            db.execute("ALTER TABLE proposal_inbox ADD COLUMN note TEXT")
        if "intake_kind" not in columns:
            db.execute("ALTER TABLE proposal_inbox ADD COLUMN intake_kind TEXT NOT NULL DEFAULT 'quote'")
        db.execute("""CREATE TABLE IF NOT EXISTS duplicate_proposal_receipts (
            message_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
            original_id TEXT NOT NULL REFERENCES proposal_inbox(message_id),
            kind TEXT NOT NULL DEFAULT 'duplicate_document'
        )""")
        if "kind" not in {row[1] for row in db.execute("PRAGMA table_info(duplicate_proposal_receipts)")}:
            db.execute("ALTER TABLE duplicate_proposal_receipts ADD COLUMN kind TEXT NOT NULL DEFAULT 'duplicate_document'")
        prior = db.execute("""SELECT digest, status FROM proposal_inbox WHERE message_id=?
                              UNION ALL SELECT digest, kind
                              FROM duplicate_proposal_receipts WHERE message_id=?""",
                           (message_id, message_id)).fetchone()
        if prior:
            if prior[0] != digest:
                raise ValueError("Conflicting fixture message ID. Original retained.")
            return prior[1]
        if pdf is not None or note is not None:
            original = db.execute("""SELECT message_id FROM proposal_inbox
                                      WHERE status='pending_review' AND vendor=? AND work_order=?
                                      AND (pdf=? OR note=?) ORDER BY rowid LIMIT 1""",
                                  (vendor, work_order, pdf, note)).fetchone()
            if original:
                kind = "duplicate_document" if pdf is not None else "duplicate_correspondence"
                db.execute("INSERT INTO duplicate_proposal_receipts VALUES (?, ?, ?, ?)",
                           (message_id, digest, original[0], kind))
                return kind
        db.execute("""INSERT INTO proposal_inbox
                      (message_id,digest,status,work_order,vendor,title,pdf,note,intake_kind)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (message_id, digest, status, work_order, vendor, title, pdf, note, kind))
    return status


def queue():
    path = _database()
    if not path.is_file():
        return []
    with closing(connect_sqlite(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        duplicates = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='duplicate_proposal_receipts'").fetchone():
            duplicates = dict(db.execute(
                "SELECT original_id, COUNT(*) FROM duplicate_proposal_receipts GROUP BY original_id"))
        columns = {row[1] for row in db.execute("PRAGMA table_info(proposal_inbox)")}
        note_column = "note" if "note" in columns else "NULL"
        kind_column = "intake_kind" if "intake_kind" in columns else "'quote'"
        rows = []
        for ident, status, work, vendor, title, pdf, note, kind in db.execute(
                f"""SELECT message_id, status, work_order, vendor, title, pdf IS NOT NULL,
                           {note_column}, {kind_column}
                    FROM proposal_inbox ORDER BY status!='pending_review', message_id"""):
            if status != "pending_review":
                kind = "hold"
            elif note:
                kind = "correspondence"
            _, specialist, next_step = DOCUMENT_KINDS.get(kind, ("", None, None))
            rows.append({"id": ident, "status": status, "work_order": work, "title": title,
                         "vendor_name": VENDOR_DIRECTORY.get(vendor), "has_pdf": bool(pdf),
                         "note": note, "duplicate_count": duplicates.get(ident, 0), "intake_kind": kind,
                         "specialist": specialist, "next_step": next_step})
        return rows


def document(ident):
    path = _database()
    if not path.is_file():
        return None
    with closing(connect_sqlite(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(proposal_inbox)")}
        kind_column = "intake_kind" if "intake_kind" in columns else "'quote'"
        row = db.execute(f"SELECT pdf, {kind_column} FROM proposal_inbox WHERE message_id=? AND status='pending_review'",
                         (ident,)).fetchone()
    if row and row[0] is not None and row[0] == _document_bytes(row[1]):
        return row[0]
    return None


def reply_preview(ident):
    # Recipient and subject come from the known fixture, never from message text.
    if document(ident) != _fictional_pdf():
        return None
    return {
        "to": CONTACT,
        "subject": f"Re: Quote for {WORK_ORDER}",
        "body": ("Thanks for sending the quote. Our Facilities team will review it and follow up. "
                 "This note confirms receipt only; it does not authorize work or payment."),
        "fictional": True,
        "send_enabled": False,
    }


def _review_source(db, ident):
    row = db.execute("""SELECT pdf, NULLIF(note, '') FROM proposal_inbox
                      WHERE message_id=? AND status='pending_review'""",
                     (ident,)).fetchone()
    if not row:
        return None
    pdf, note = row
    if pdf is not None:
        if pdf not in tuple(_document_bytes(k) for k in DOCUMENT_KINDS if k != "correspondence"):
            return None
        return sha256(pdf).hexdigest()
    return sha256(note.encode()).hexdigest() if note else None


def review_history(ident):
    path = _database()
    if not path.is_file():
        return None
    with closing(connect_sqlite(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        try:
            revision = _review_source(db, ident)
        except sqlite3.OperationalError as exc:
            if "no such column: note" not in str(exc):
                raise
            return None  # Restart the fictional seed to update pre-review demo databases.
        if revision is None:
            return None
        comments = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vendor_review_comments'").fetchone():
            comments = [
                dict(action=action, comment=comment, reviewer=reviewer, created_at=created_at)
                for action, comment, reviewer, created_at in db.execute(
                    """SELECT action, comment, reviewer, created_at FROM vendor_review_comments
                       WHERE proposal_id=? AND revision=? ORDER BY id DESC LIMIT 50""",
                    (ident, revision))
            ]
        return {"revision": revision, "comments": comments,
                "draft_approval": _draft_approval(db, ident, revision),
                "draft_recommendation": _draft_recommendation(db, ident, revision),
                "signature_review": _signature_review(db, ident, revision)}


def save_review(ident, *, revision, action, comment, reviewer):
    # Only internal notes and requests for changes are written. There is no approval or filing transition here.
    if action not in {"comment", "request_changes"} or not 3 <= len(comment.strip()) <= 800:
        raise ValueError("Choose an internal review action and enter a comment.")
    path = _database()
    if not path.is_file():
        return False
    with closing(connect_sqlite(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if _review_source(db, ident) != revision:
            return False
        db.execute("""CREATE TABLE IF NOT EXISTS vendor_review_comments (
            id INTEGER PRIMARY KEY, proposal_id TEXT NOT NULL REFERENCES proposal_inbox(message_id),
            revision TEXT NOT NULL, reviewer TEXT NOT NULL,
            action TEXT NOT NULL CHECK(action IN ('comment','request_changes')),
            comment TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(proposal_id, revision, reviewer, action, comment)
        )""")
        db.execute("""INSERT INTO vendor_review_comments (proposal_id, revision, reviewer, action, comment)
                      VALUES (?, ?, ?, ?, ?)
                      ON CONFLICT(proposal_id, revision, reviewer, action, comment) DO NOTHING""",
                   (ident, revision, reviewer, action, comment.strip()))
        if (action == "request_changes" and _draft_recommendation(db, ident, revision)
                and not _draft_approval(db, ident, revision)):
            db.execute("""UPDATE fictional_draft_recommendations SET invalidated=1
                          WHERE proposal_id=? AND revision=? AND invalidated=0""", (ident, revision))
    return True


def _signature_review(db, ident, candidate_revision):
    draft_id = DEMO_SIGNED_CANDIDATES.get(ident)
    if draft_id is None:
        return None
    hold = {"status": "awaiting_approved_draft", "signatures_verified": False, "filing_allowed": False,
            "candidate_revision": candidate_revision}
    columns = {row[1] for row in db.execute("PRAGMA table_info(proposal_inbox)")}
    if "intake_kind" not in columns:
        return hold
    candidate = db.execute("""SELECT vendor, work_order, intake_kind
                              FROM proposal_inbox WHERE message_id=? AND status='pending_review'""",
                           (ident,)).fetchone()
    draft = db.execute("""SELECT vendor, work_order, intake_kind, title
                          FROM proposal_inbox WHERE message_id=? AND status='pending_review'""",
                       (draft_id,)).fetchone()
    if (not candidate or not draft or candidate[2] != "contract_claimed_signed"
            or draft[2] != "contract_draft" or not candidate[0] or not candidate[1]
            or candidate[:2] != draft[:2]):
        return hold | {"status": "needs_manual_link_review"}
    draft_revision = _review_source(db, draft_id)
    approval = _draft_approval(db, draft_id, draft_revision) if draft_revision else None
    if not approval:
        return hold
    return hold | {"status": "ready_for_signature_review", "draft_id": draft_id,
                   "draft_title": draft[3], "draft_revision": draft_revision,
                   "approval_reference": approval["reference"], "approval_reviewer": approval["reviewer"]}


def _draft_revision_matches(db, ident, revision):
    if "intake_kind" not in {field[1] for field in db.execute("PRAGMA table_info(proposal_inbox)")}:
        return False
    row = db.execute("""SELECT pdf FROM proposal_inbox
                        WHERE message_id=? AND status='pending_review' AND intake_kind='contract_draft'""",
                     (ident,)).fetchone()
    return bool(row and row[0] == _document_bytes("contract_draft") and sha256(row[0]).hexdigest() == revision)


def _draft_recommendation(db, ident, revision):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='fictional_draft_recommendations' AND type='table'").fetchone():
        return None
    row = db.execute("""SELECT id, reviewer, reason, recorded_at FROM fictional_draft_recommendations
                        WHERE proposal_id=? AND revision=? AND invalidated=0""", (ident, revision)).fetchone()
    return dict(zip(("id", "reviewer", "reason", "recorded_at"), row)) if row else None


def recommend_draft_for_signature(ident, *, revision, reviewer, reason, confirmed):
    if confirmed is not True or not reviewer or not 3 <= len(reason.strip()) <= 800:
        return None
    path = _database()
    if not path.is_file():
        return None
    with closing(connect_sqlite(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if not _draft_revision_matches(db, ident, revision) or _draft_approval(db, ident, revision):
            return None
        db.execute("""CREATE TABLE IF NOT EXISTS fictional_draft_recommendations (
            id INTEGER PRIMARY KEY, proposal_id TEXT NOT NULL REFERENCES proposal_inbox(message_id),
            revision TEXT NOT NULL, reviewer TEXT NOT NULL, reason TEXT NOT NULL,
            invalidated INTEGER NOT NULL DEFAULT 0, recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_active_draft_recommendation
                      ON fictional_draft_recommendations(proposal_id, revision) WHERE invalidated=0""")
        existing = _draft_recommendation(db, ident, revision)
        if existing:
            return existing if existing["reviewer"] == reviewer and existing["reason"] == reason.strip() else None
        db.execute("""INSERT INTO fictional_draft_recommendations (proposal_id,revision,reviewer,reason)
                      VALUES (?, ?, ?, ?)""", (ident, revision, reviewer, reason.strip()))
        return _draft_recommendation(db, ident, revision)


def _draft_approval(db, ident, revision):
    # Old one-person demo approvals never qualify under the two-person rule.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='fictional_two_person_draft_approvals' AND type='table'").fetchone():
        return None
    row = db.execute("""SELECT approval_ref, reviewer, reason, recorded_at, recommended_by
                        FROM fictional_two_person_draft_approvals WHERE proposal_id=? AND revision=?""",
                     (ident, revision)).fetchone()
    return dict(zip(("reference", "reviewer", "reason", "recorded_at", "recommended_by"), row)) if row else None


def approve_draft_for_signature(ident, *, revision, reviewer, reason, confirmed, lookup_duty):
    """Record internal fictional approval, not signing, filing, authorization, or a send."""
    if confirmed is not True or not reviewer or not 3 <= len(reason.strip()) <= 800:
        return None
    path = _database()
    if not path.is_file():
        return None
    with closing(connect_sqlite(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if not _draft_revision_matches(db, ident, revision) or lookup_duty(reviewer) != "approve":
            return None
        recommendation = _draft_recommendation(db, ident, revision)
        if not recommendation or lookup_duty(recommendation["reviewer"]) != "recommend":
            return None
        if db.execute("""SELECT 1 FROM fictional_draft_recommendations
                         WHERE proposal_id=? AND revision=? AND reviewer=?""",
                      (ident, revision, reviewer)).fetchone():
            return None
        db.execute("""CREATE TABLE IF NOT EXISTS fictional_two_person_draft_approvals (
            proposal_id TEXT NOT NULL REFERENCES proposal_inbox(message_id), revision TEXT NOT NULL,
            approval_ref TEXT NOT NULL UNIQUE, reviewer TEXT NOT NULL, reason TEXT NOT NULL,
            recommendation_id INTEGER NOT NULL REFERENCES fictional_draft_recommendations(id),
            recommended_by TEXT NOT NULL CHECK(recommended_by != reviewer),
            recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(proposal_id, revision)
        )""")
        already = _draft_approval(db, ident, revision)
        if already:
            return already if already["reviewer"] == reviewer else None
        reference = "DEMO-DRAFT-APPROVAL-" + uuid4().hex
        db.execute("""INSERT INTO fictional_two_person_draft_approvals
                      (proposal_id,revision,approval_ref,reviewer,reason,recommendation_id,recommended_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   (ident, revision, reference, reviewer, reason.strip(), recommendation["id"], recommendation["reviewer"]))
        return _draft_approval(db, ident, revision)


def seed():
    base = dict(sender=CONTACT, thread=THREAD, verified=True, claimed_work_order=WORK_ORDER)
    for ident, fields in (("DEMO-QUOTE-204", base),
                          ("DEMO-QUOTE-HOLD", base | {"verified": False}),
                          ("DEMO-PROPOSAL-204", base | {"document_kind": "proposal"}),
                          ("DEMO-INVOICE-204", base | {"document_kind": "invoice"}),
                          ("DEMO-CONTRACT-DRAFT", base | {"document_kind": "contract_draft"}),
                          ("DEMO-CONTRACT-SIGNATURE", base | {"document_kind": "contract_claimed_signed"})):
        store_demo_reply(message_id=ident, **fields)


if __name__ == "__main__":
    raise SystemExit("Run fictional proposal seeding through the explicit Layout B demo seed command.")
