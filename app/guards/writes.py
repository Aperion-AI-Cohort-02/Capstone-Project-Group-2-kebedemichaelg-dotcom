"""Guarded write functions: the only code that sends (simulated) email or changes records.

Call these only as the `write` callback of app.guards.approvals.execute_once,
which has already verified the manager's decision and opened the transaction.
They must not commit or open their own transaction (no `with conn:`), so the
write-once claim and the write succeed or fail together.

There is no real email and no payment: email goes to the simulated outbox
(the messages table), and "posting" moves an amount from committed to actual.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.data_loader import ledger_from_db
from app.finance.invoice_matching import MatchContext, match_invoice
from app.guards.approvals import ProposedAction
from app.models import Invoice, normalize_invoice_number

FACILITIES_ADDRESS = "facilities@meridianplaza.example"


class WriteRefused(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _wo_exists(conn: sqlite3.Connection, wo_id: str | None) -> bool:
    return bool(wo_id) and conn.execute(
        "SELECT 1 FROM work_orders WHERE work_order_id = ?", (wo_id,)).fetchone() is not None


def audit(conn: sqlite3.Connection, work_order_id: str | None, event: str, detail: dict[str, Any]) -> None:
    conn.execute("INSERT INTO audit_log (work_order_id, event, detail_json, created_at) VALUES (?, ?, ?, ?)",
                 (work_order_id, event, json.dumps(detail, default=str), _now()))


def allowed_recipient(conn: sqlite3.Connection, recipient: str) -> bool:
    """Only directory addresses: approved vendor contacts, our own users, or Facilities."""
    if recipient == FACILITIES_ADDRESS:
        return True
    if conn.execute("SELECT 1 FROM vendor_contacts WHERE email = ?", (recipient,)).fetchone():
        return True
    user = recipient.removesuffix("@meridianplaza.example")
    return user != recipient and conn.execute(
        "SELECT 1 FROM users WHERE user_id = ? AND active = 1", (user,)).fetchone() is not None


def send_simulated_email(conn: sqlite3.Connection, action: ProposedAction) -> dict[str, Any]:
    p = action.payload
    if not action.recipient or not allowed_recipient(conn, action.recipient):
        raise WriteRefused(f"recipient {action.recipient!r} is not in the directory")
    message_id = f"OUT-{uuid.uuid4().hex[:10]}"
    conn.execute(
        "INSERT INTO messages (message_id, thread_id, work_order_id, direction, audience, sender, recipient,"
        " subject, body, sent_at) VALUES (?, ?, ?, 'outbound', ?, ?, ?, ?, ?, ?)",
        (message_id, p.get("thread_id"), action.work_order_id if _wo_exists(conn, action.work_order_id) else None,
         p["audience"], FACILITIES_ADDRESS, action.recipient, p["subject"], p["body"], _now()),
    )
    audit(conn, action.work_order_id, "outcome", {"sent": message_id, "to": action.recipient,
                                                  "option": action.option})
    return {"message_id": message_id, "recipient": action.recipient, "outbox": "simulated"}


def post_invoice(conn: sqlite3.Connection, action: ProposedAction) -> dict[str, Any]:
    """Move an invoice from committed to actual, re-checking the match right before writing."""
    p = action.payload
    inv = p["invoice"]
    invoice = Invoice(inv["vendor_id"], inv["invoice_number"], inv["work_order_id"], Decimal(inv["amount"]),
                      inv.get("remit_to"))
    ledger = ledger_from_db(conn)
    if p.get("revise_commitment_to"):
        ledger.revise_commitment(invoice.work_order_id, Decimal(p["revise_commitment_to"]))
    commitment = ledger.commitments.get(invoice.work_order_id)
    if commitment is None:
        raise WriteRefused(f"no open commitment for {invoice.work_order_id}")
    wo = conn.execute("SELECT * FROM work_orders WHERE work_order_id = ?", (invoice.work_order_id,)).fetchone()
    vendor = conn.execute("SELECT remit_to FROM vendors WHERE vendor_id = ?", (wo["vendor_id"],)).fetchone()
    match = match_invoice(invoice, MatchContext(
        invoice.work_order_id, wo["vendor_id"], commitment.amount, wo["service_status"] == "resolved",
        vendor["remit_to"] if vendor else None, tuple(ledger.postings.values())))
    accept = Decimal(p["accept_amount"]) if p.get("accept_amount") else None
    posting = ledger.post(invoice, match, manager_approved=True, accept_amount=accept)  # raises if not allowed

    key = normalize_invoice_number(invoice.invoice_number)
    if not conn.execute("SELECT 1 FROM invoices WHERE vendor_id = ? AND invoice_key = ?",
                        (invoice.vendor_id, key)).fetchone():
        conn.execute("INSERT INTO invoices (vendor_id, invoice_number, invoice_key, work_order_id, amount,"
                     " remit_to, received_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (invoice.vendor_id, invoice.invoice_number, key, invoice.work_order_id,
                      str(invoice.amount), invoice.remit_to, _now()))
    conn.execute("DELETE FROM commitments WHERE work_order_id = ?", (invoice.work_order_id,))
    conn.execute("INSERT INTO postings (vendor_id, invoice_key, work_order_id, amount, disputed, category,"
                 " period, posted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (posting.vendor_id, key, posting.work_order_id, str(posting.amount), str(posting.disputed),
                  posting.category.value, posting.period, _now()))
    conn.execute("UPDATE work_orders SET finance_status = 'posted', version = version + 1, updated_at = ?"
                 " WHERE work_order_id = ?", (_now(), invoice.work_order_id))
    audit(conn, invoice.work_order_id, "outcome", {"posted": str(posting.amount), "disputed": str(posting.disputed),
                                                   "invoice": invoice.invoice_number})
    return {"posted": str(posting.amount), "disputed": str(posting.disputed), "invoice": invoice.invoice_number}


def record_decision_outcome(conn: sqlite3.Connection, action: ProposedAction) -> dict[str, Any]:
    """Record-only actions (close a duplicate, open a linked ticket, create a work order entry)."""
    audit(conn, action.work_order_id, "outcome", {"action": action.action_type, "option": action.option,
                                                  **action.payload})
    return {"recorded": action.action_type, "option": action.option}


WRITERS = {
    "send_email": send_simulated_email,
    "post_invoice": post_invoice,
    "record": record_decision_outcome,
}


def perform(conn: sqlite3.Connection, action: ProposedAction) -> dict[str, Any]:
    writer = WRITERS.get(action.action_type)
    if writer is None:
        raise WriteRefused(f"no guarded writer for {action.action_type}")
    return writer(conn, action)
