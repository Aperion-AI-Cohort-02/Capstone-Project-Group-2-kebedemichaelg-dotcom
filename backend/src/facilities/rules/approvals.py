"""Server-owned exact-revision decision rules, shared by both portals."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from secrets import compare_digest
import sqlite3

from fastapi import HTTPException
from langgraph.types import Command

PORTAL_PREFIX = "WO-PORTAL-"


def _required_reviewers(state):
    if state.get("ticket_category") == "contract":  # Read-only finding.
        return 1
    if state.get("ticket_category") == "invoice":
        raise HTTPException(409, "Use the manager invoice ledger for invoice decisions.")
    amount = state.get("contract_labor_estimate")
    try:
        value = Decimal(str(amount))
        return 1 if value.is_finite() and Decimal("0") < value <= Decimal("1000") else 2
    except ArithmeticError:
        return 2


def record_review(work_order_id, answer, manager, *, portal=False, action=None,
                  graph, approval_store, read_ticket, config, state_out):
    """Record only a local demonstration review; never send or pay."""
    if work_order_id.upper().startswith(PORTAL_PREFIX) != portal:
        raise HTTPException(404, "Review this ticket through its own portal.")
    action = action or ("approve" if answer.approved else "reject")
    if action != "approve" and not answer.reason.strip():
        raise HTTPException(422, "This decision requires a reason.")
    db = sqlite3.connect(approval_store(), timeout=10)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS votes (
            work_order TEXT, revision TEXT, reviewer TEXT, decision TEXT, reason TEXT, at_utc TEXT,
            PRIMARY KEY (work_order,revision,reviewer)
        )""")
        _ensure_review_flags(db)
        db.execute("BEGIN IMMEDIATE")
        ticket = read_ticket(work_order_id, portal=portal)
        if ticket["status"] != "paused_for_approval" or not ticket["approval_revision"]:
            raise HTTPException(409, "Ticket is not waiting for approval.")
        if not compare_digest(ticket["approval_revision"].encode(), answer.approval_revision.encode()):
            raise HTTPException(409, "Approval is out of date. Reopen the ticket and review the latest details.")
        state = ticket["state"]
        if state.get("portal_owner") == manager or state.get("requester_id") == manager:
            raise HTTPException(403, "A requester cannot approve their own work.")
        if portal and not state.get("portal_owner"):
            raise HTTPException(404, "Ticket not found.")
        hold = _current_review_hold(db, work_order_id, answer.approval_revision)
        if action in {"flag", "clear_flag"}:
            if bool(hold) == (action == "flag"):
                raise HTTPException(409, "This ticket already has that review status.")
            db.execute("INSERT INTO review_flags(work_order,revision,actor,action,note,at_utc) VALUES (?,?,?,?,?,?)", (
                work_order_id, answer.approval_revision, manager, action, answer.reason.strip(),
                datetime.now(timezone.utc).isoformat(),
            ))
            if action == "flag":
                # A flag interrupts the decision and invalidates any earlier partial vote.
                db.execute("DELETE FROM votes WHERE work_order=? AND revision=?", (work_order_id, answer.approval_revision))
            db.commit()
            return ticket
        if hold and answer.approved:
            raise HTTPException(409, "Clear the hold before approving.")
        if answer.approved and state.get("ticket_category") == "review":
            raise HTTPException(409, "Human review is required; this ticket cannot be approved as-is.")
        if (portal and answer.approved and state.get("ticket_category") == "maintenance"
                and not (state.get("vendor_draft") and state.get("contract_citation") not in {None, "", "None"})):
            raise HTTPException(409, "Verify contract coverage and scope before approving vendor work.")
        required = _required_reviewers(state) if answer.approved else 1
        existing = db.execute("SELECT reviewer FROM votes WHERE work_order=? AND revision=?",
                                     (work_order_id, answer.approval_revision)).fetchall()
        if answer.approved and (manager,) in existing:
            raise HTTPException(409, "A different manager must supply the next approval.")
        if not answer.approved and (manager,) in existing:
            db.execute("UPDATE votes SET decision='reject',reason=?,at_utc=? WHERE work_order=? AND revision=? AND reviewer=?",
                       (answer.reason.strip(),datetime.now(timezone.utc).isoformat(),work_order_id,answer.approval_revision,manager))
        else:
            db.execute("INSERT INTO votes VALUES (?,?,?,?,?,?)", (
                work_order_id, answer.approval_revision, manager,
                "approve" if answer.approved else "reject", answer.reason.strip(),
                datetime.now(timezone.utc).isoformat(),
            ))
        if answer.approved and len(existing) + 1 < required:
            db.commit()
            return {**ticket, "approvals_remaining": required - len(existing) - 1}
        scope = ("diagnostic_only" if answer.approved and str(state.get("contract_coverage", "")).startswith("Billable")
                 else "review_only" if answer.approved else "rejected")
        audit = {
            "approved": answer.approved, "reviewer": manager, "reason": answer.reason.strip(), "review_scope": scope,
            "approved_revision": answer.approval_revision,
            "action_reference": hashlib.sha256((work_order_id + ":" + answer.approval_revision).encode()).hexdigest()[:20],
        }
        result = graph.invoke(Command(resume=audit), config(work_order_id))
        db.commit()
        if "__interrupt__" in result:
            return read_ticket(work_order_id, portal=portal)
        return {"work_order_id": work_order_id, "status": "finished", "state": state_out(result)}
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()



def _ensure_review_flags(db):
    db.execute("""CREATE TABLE IF NOT EXISTS review_flags(
       id INTEGER PRIMARY KEY,work_order TEXT,revision TEXT,actor TEXT,action TEXT,note TEXT,at_utc TEXT
    )""")


def _current_review_hold(db, ticket_id, revision):
    row = db.execute(
        "SELECT action,note FROM review_flags WHERE work_order=? AND revision=? ORDER BY id DESC LIMIT 1",
        (ticket_id, revision),
    ).fetchone()
    return row[1] if row and row[0] == "flag" else None
