"""Server-owned exact-revision decision rules, shared by both portals."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from secrets import compare_digest
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite, classroom_path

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
    shared = classroom_path() is not None
    db = connect_sqlite(approval_store(), timeout=10)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS votes (
            work_order TEXT, revision TEXT, reviewer TEXT, decision TEXT, reason TEXT, at_utc TEXT,
            PRIMARY KEY (work_order,revision,reviewer)
        )""")
        _ensure_review_flags(db)
        if shared:
            _ensure_intents(db)
        db.execute("BEGIN IMMEDIATE")
        if shared:
            if db.execute("""SELECT 1 FROM approval_intents WHERE work_order=? AND revision<>? AND status<>'complete'""",
                          (work_order_id,answer.approval_revision)).fetchone():
                raise HTTPException(409,"An earlier unresolved approval intent must be reconciled before a new decision.")
            intent = db.execute("SELECT payload,status FROM approval_intents WHERE work_order=? AND revision=?", (work_order_id, answer.approval_revision)).fetchone()
            if intent:
                audit = json.loads(intent[0])
                if (action not in {"approve", "reject"} or audit["reviewer"] != manager
                        or audit["approved"] != answer.approved or audit["reason"] != answer.reason.strip()
                        or intent[1] == "complete"):
                    raise HTTPException(409, "A decision is already recorded for this revision.")
                db.commit()
                return _resume_intent(db, graph, config, read_ticket, state_out, work_order_id, portal, audit)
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
        if shared:
            db.execute("INSERT INTO approval_intents VALUES (?,?,?,?,?)", (
                work_order_id, answer.approval_revision, json.dumps(audit, sort_keys=True), "pending", datetime.now(timezone.utc).isoformat()))
            _intent_event(db, work_order_id, answer.approval_revision, manager, "intent_created", audit["action_reference"])
            db.commit()
            return _resume_intent(db, graph, config, read_ticket, state_out, work_order_id, portal, audit)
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


def _ensure_intents(db):
    db.execute("""CREATE TABLE IF NOT EXISTS approval_intents (
        work_order TEXT NOT NULL, revision TEXT NOT NULL, payload TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','running','complete')),
        changed_at TEXT NOT NULL, PRIMARY KEY(work_order,revision)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS approval_intent_events (
        id INTEGER PRIMARY KEY, work_order TEXT NOT NULL, revision TEXT NOT NULL,
        actor TEXT NOT NULL, event TEXT NOT NULL, reference TEXT NOT NULL,
        note TEXT NOT NULL, at_utc TEXT NOT NULL
    )""")
    for verb in ("UPDATE","DELETE"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS approval_intent_events_no_{verb.lower()}
            BEFORE {verb} ON approval_intent_events
            BEGIN SELECT RAISE(ABORT,'Approval intent history is append-only'); END""")


def _intent_event(db, ident, rev, actor, event, reference, note=""):
    db.execute("""INSERT INTO approval_intent_events
        (work_order,revision,actor,event,reference,note,at_utc)
        VALUES (?,?,?,?,?,?,?)""",
        (ident, rev, actor, event, reference, note, datetime.now(timezone.utc).isoformat()))


def _checkpoint_matches(snapshot, audit):
    values = snapshot.values
    return (values.get("review_action_reference") == audit["action_reference"]
            and values.get("approved_revision") == audit["approved_revision"]
            and values.get("manager_reviewed_by") == audit["reviewer"]
            and values.get("manager_approved") is audit["approved"]
            and not snapshot.next
            and not any(getattr(t, "interrupts", ()) for t in snapshot.tasks))


def unresolved_intent(ident):
    """Read only; never replay or open a second database in split mode."""
    path = classroom_path()
    if path is None:
        return None
    with closing(connect_sqlite(path, timeout=10)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='approval_intents'").fetchone():
            return None
        rows = db.execute("""SELECT revision,payload,status,changed_at FROM approval_intents
                             WHERE work_order=? AND status<>'complete' ORDER BY changed_at DESC""", (ident,)).fetchall()
    if not rows:
        return None
    rev, raw, status, changed_at = rows[0]
    audit = json.loads(raw)
    return {"revision":rev,"status":status if len(rows)==1 else "conflict",
            "reviewer":audit["reviewer"],"approved":audit["approved"],
            "reason":audit["reason"],"reference":audit["action_reference"],"changed_at":changed_at}


def reconcile_intent(ident, revision, operator, reason, *, graph, approval_store, config):
    """A distinct authorized manager may attest matching *persisted* completion.
    
    No call to graph.invoke, no votes/revision changes, no dispatch or payment.
    Any ambiguity remains held; only a fresh separately reviewed workflow could
    replace it after independent investigation. An operator cannot decide outcome.
    """
    if classroom_path() is None or not ident.upper().startswith(PORTAL_PREFIX):
        raise HTTPException(404, "Classroom approval reconciliation is not available.")
    if not reason.strip():
        raise HTTPException(422, "A reconciliation reason is required.")
    with closing(connect_sqlite(approval_store(), timeout=10)) as db:
        _ensure_intents(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload,status FROM approval_intents WHERE work_order=? AND revision=?",
                         (ident,revision)).fetchone()
        if not row or row[1] != "running":
            raise HTTPException(409, "No matching running approval intent; reopen the work order.")
        if db.execute("SELECT count(*) FROM approval_intents WHERE work_order=? AND status<>'complete'",(ident,)).fetchone()[0] != 1:
            raise HTTPException(409, "Conflicting approval intents; hold for investigation.")
        audit = json.loads(row[0])
        snap = graph.get_state(config(ident))
        if (operator == audit["reviewer"] or operator in {snap.values.get("portal_owner"), snap.values.get("requester_id")}
                or db.execute("SELECT 1 FROM votes WHERE work_order=? AND revision=? AND reviewer=?",(ident,revision,operator)).fetchone()):
            raise HTTPException(403, "A different manager who did not vote or request the work must reconcile.")
        if not _checkpoint_matches(snap,audit):
            _intent_event(db,ident,revision,operator,"reconciliation_held",audit["action_reference"],reason.strip())
            db.commit()
            raise HTTPException(409,"No matching terminal checkpoint. Approval remains held; nothing was replayed.")
        db.execute("UPDATE approval_intents SET status='complete',changed_at=? WHERE work_order=? AND revision=? AND status='running'",
                   (datetime.now(timezone.utc).isoformat(),ident,revision))
        _intent_event(db,ident,revision,operator,"operator_reconciled",audit["action_reference"],reason.strip())
        db.commit()
        return {"message":"Saved terminal checkpoint verified; approval journal reconciled. No action was replayed.",
                "reference":audit["action_reference"]}


def _resume_intent(db, graph, config, read_ticket, state_out, ident, portal, audit):
    """Resume only once. An ambiguous running claim needs manual reconciliation.

    A crash before claim leaves pending; a crash after a terminal checkpoint
    can be reconciled without reinvocation. A crash after claim but before a
    provable terminal checkpoint is intentionally not replayed.
    """
    rev = audit["approved_revision"]
    args = (ident, rev)
    db.execute("BEGIN IMMEDIATE")
    status = db.execute("SELECT status FROM approval_intents WHERE work_order=? AND revision=?", args).fetchone()[0]
    snapshot = graph.get_state(config(ident))
    values = snapshot.values
    if _checkpoint_matches(snapshot, audit):
        if status != "complete":
            db.execute("UPDATE approval_intents SET status='complete',changed_at=? WHERE work_order=? AND revision=?",
                       (datetime.now(timezone.utc).isoformat(), *args))
            _intent_event(db,ident,rev,audit["reviewer"],"checkpoint_confirmed",audit["action_reference"])
        db.commit()
        return {"work_order_id": ident, "status":"finished", "state":state_out(values)}
    if status != "pending":
        raise HTTPException(409, "Approval resume is unresolved; manager reconciliation is required.")
    ticket = read_ticket(ident, portal=portal)
    if ticket["status"] != "paused_for_approval" or ticket["approval_revision"] != rev:
        raise HTTPException(409, "Approval checkpoint changed; manager reconciliation is required.")
    db.execute("UPDATE approval_intents SET status='running',changed_at=? WHERE work_order=? AND revision=?",
               (datetime.now(timezone.utc).isoformat(), *args))
    _intent_event(db,ident,rev,audit["reviewer"],"resume_claimed",audit["action_reference"])
    db.commit()
    graph.invoke(Command(resume=audit), config(ident))
    # Re-enter only after the writer in the graph has finished; the stable
    # checkpoint reference is the evidence of completion, not a return value.
    return _resume_intent(db, graph, config, read_ticket, state_out, ident, portal, audit)
