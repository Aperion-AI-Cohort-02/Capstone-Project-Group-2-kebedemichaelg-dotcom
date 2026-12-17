"""Step 6 runner: FastAPI front door for the Facility Management Assistance graph.

- GET / -> the clean demo page (guide.html beside this file).
- POST /tickets -> start a ticket by work-order ID. The graph runs until it
  pauses at the manager's desk (or finishes).
- GET /tickets/{work_order_id} -> show the ticket's current state, including the
  pending approval question if it is waiting.
- POST /tickets/{work_order_id}/approve -> the manager answers yes/no; the graph
  resumes from its checkpoint.
- GET /email/inbox -> latest unread email from the test Gmail inbox
  (address + app password read from .env, never from code).

Run it from the repo folder:
    python -m uvicorn app:app --reload --port 8000
Then open http://127.0.0.1:8000/ for the demo page.
"""

import asyncio
import email as _email
import imaplib
import os
import hashlib
import sqlite3
import tempfile
from datetime import datetime, timezone
from secrets import compare_digest
from contextlib import asynccontextmanager, closing, contextmanager
from decimal import Decimal
from email.header import decode_header
from pathlib import Path
from threading import Lock

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse
from langgraph.types import Command
from pydantic import BaseModel, Field, StrictBool

from graph import build_graph
from role_portal import PORTAL_PREFIX, register_role_portal

@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop = asyncio.Event()
    worker = None
    if _auto_intake_enabled():
        worker = asyncio.create_task(_gmail_poll_loop(stop))
    try:
        yield
    finally:
        if worker is not None:
            stop.set()
            await worker


app = FastAPI(title="Facility Management Assistance - runner", lifespan=lifespan)
graph = build_graph()
_EMAIL_TICKET_PREFIX = "WO-EMAIL-"
_EMAIL_INTAKE_LOCK = Lock()  # One local server process.


class StartTicket(BaseModel):
    work_order_id: str
    employee_request: str


class ApproveTicket(BaseModel):
    approved: StrictBool
    approval_revision: str = Field(min_length=1, max_length=128)
    reason: str = Field(default="", max_length=500)


_review_basic = HTTPBasic(auto_error=False)
_REVIEW_HEADERS = {"WWW-Authenticate": 'Basic realm="Facilities demo"', "Cache-Control": "no-store"}


def _review_manager(request: Request, credentials: HTTPBasicCredentials | None = Depends(_review_basic)):
    if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(403, "Manager review is localhost only.")
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Open review directly in the local portal.")
    values = _load_env()
    primary = values.get("FACILITIES_MANAGER_PASSWORD", "")
    secondary = values.get("FACILITIES_SECOND_MANAGER_PASSWORD", "")
    accounts = {"manager": primary}
    if len(secondary) >= 12 and secondary not in {
        primary, values.get("FACILITIES_EMPLOYEE_A_PASSWORD"), values.get("FACILITIES_EMPLOYEE_B_PASSWORD")
    }:
        accounts["manager-2"] = secondary
    pwd = accounts.get(credentials.username, "") if credentials else ""
    if not credentials or len(pwd) < 12 or not compare_digest(pwd.encode(), credentials.password.encode()):
        raise HTTPException(401, "Sign in as a Facilities manager.", headers=_REVIEW_HEADERS)
    return credentials.username


@app.get("/manager/approval-session", include_in_schema=False)
def review_signin(manager: str = Depends(_review_manager)):
    return {"manager": manager, "message": "Signed in for Facilities review."}


def _approval_store():
    folder = Path(tempfile.gettempdir()) / "Group2FacilitiesManualBuild"
    folder.mkdir(exist_ok=True)
    return folder / "review-votes.sqlite"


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


def _jsonable(value):
    """Make state safe for JSON: Decimals -> numbers, chat messages -> text."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "content"):  # LangChain message objects
        return {"type": type(value).__name__, "content": value.content}
    return value


def _state_out(result):
    """State dict for the response: drop the raw interrupt objects."""
    return {key: _jsonable(item) for key, item in result.items() if key != "__interrupt__"}


def _config(work_order_id: str) -> dict:
    return {"configurable": {"thread_id": work_order_id}}


def _status_of(work_order_id: str) -> str:
    """paused_for_approval | finished | not_found"""
    snapshot = graph.get_state(_config(work_order_id))
    if not snapshot.values:
        return "not_found"
    tasks = getattr(snapshot, "tasks", []) or []
    if any(getattr(task, "interrupts", None) for task in tasks):
        return "paused_for_approval"
    if not snapshot.next:
        return "finished"
    return "running"


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).parent / "guide.html")


@app.post("/tickets")
def start_ticket(ticket: StartTicket):
    """Start a ticket and run it until the manager pause or the end."""
    if ticket.work_order_id.upper().startswith((_EMAIL_TICKET_PREFIX, PORTAL_PREFIX)):
        raise HTTPException(status_code=422, detail="That work-order prefix is reserved.")
    return _start_ticket(ticket)


def _start_ticket(ticket: StartTicket):
    # Enforce this at the intake function, not only at an HTTP middleware layer.
    clean, blocked = sanitize_request(ticket.employee_request)
    if blocked:
        print(f"[GUARD] Blocked {len(blocked)} line(s) at ticket intake")
    if not clean:
        raise HTTPException(422, "No usable Facilities request. Please describe the issue.")
    if _status_of(ticket.work_order_id) != "not_found":
        raise HTTPException(
            status_code=409,
            detail=f"Ticket {ticket.work_order_id} already exists - use a new work-order ID.",
        )
    result = graph.invoke(
        {
            "work_order_id": ticket.work_order_id,
            "employee_request": clean,
        },
        _config(ticket.work_order_id),
    )
    if "__interrupt__" in result:
        return get_ticket(ticket.work_order_id)
    return {
        "work_order_id": ticket.work_order_id,
        "status": "finished",
        "state": _state_out(result),
    }


@app.get("/tickets/{work_order_id}")
def get_ticket(work_order_id: str):
    """Show a legacy ticket's current state and whether it is waiting."""
    return _read_review_ticket(work_order_id)


def _read_review_ticket(work_order_id: str, *, portal=False):
    if work_order_id.upper().startswith(PORTAL_PREFIX) != portal:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    snapshot = graph.get_state(_config(work_order_id))
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"No ticket {work_order_id}.")
    question = None
    for task in getattr(snapshot, "tasks", []) or []:
        for interrupt in getattr(task, "interrupts", []) or []:
            question = interrupt.value
    return {
        "work_order_id": work_order_id,
        "status": _status_of(work_order_id),
        "next_step": list(snapshot.next),
        "approval_question": _jsonable(question),
        "state": _jsonable(snapshot.values),
        "approval_revision": (
            snapshot.config.get("configurable", {}).get("checkpoint_id")
            if question is not None else None
        ),
    }


@app.post("/tickets/{work_order_id}/approve")
def approve_ticket(work_order_id: str, answer: ApproveTicket, manager: str = Depends(_review_manager)):
    return _record_review(work_order_id, answer, manager)


def _record_review(work_order_id, answer, manager, *, portal=False, action=None):
    """Record only a local demonstration review; never send or pay."""
    if work_order_id.upper().startswith(PORTAL_PREFIX) != portal:
        raise HTTPException(404, "Review this ticket through its own portal.")
    action = action or ("approve" if answer.approved else "reject")
    if action != "approve" and not answer.reason.strip():
        raise HTTPException(422, "This decision requires a reason.")
    db = sqlite3.connect(_approval_store(), timeout=10)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS votes (
            work_order TEXT, revision TEXT, reviewer TEXT, decision TEXT, reason TEXT, at_utc TEXT,
            PRIMARY KEY (work_order,revision,reviewer)
        )""")
        _ensure_review_flags(db)
        db.execute("BEGIN IMMEDIATE")
        ticket = _read_review_ticket(work_order_id, portal=portal)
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
        result = graph.invoke(Command(resume=audit), _config(work_order_id))
        db.commit()
        if "__interrupt__" in result:
            return _read_review_ticket(work_order_id, portal=portal)
        return {"work_order_id": work_order_id, "status": "finished", "state": _state_out(result)}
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


def _portal_review_detail(ticket_id):
    ticket = _read_review_ticket(ticket_id, portal=True)
    revision = ticket["approval_revision"]
    state = ticket["state"]
    hold = None
    if revision:
        with closing(sqlite3.connect(_approval_store(), timeout=10)) as db:
            _ensure_review_flags(db)
            hold = _current_review_hold(db, ticket_id, revision)
    actions = []
    if revision:
        actions.append({"id": "reject", "label": "Reject", "reason_required": True})
        if hold:
            actions.append({"id": "clear_flag", "label": "Clear hold", "reason_required": True})
        else:
            actions.append({"id": "flag", "label": "Flag and hold", "reason_required": True})
            if (state.get("ticket_category") not in {"review", "invoice"}
                    and (state.get("ticket_category") != "maintenance" or
                         (state.get("vendor_draft") and state.get("contract_citation") not in {None, "", "None"}))):
                label = ("Approve diagnostic visit only" if str(state.get("contract_coverage", "")).startswith("Billable")
                         else "Approve for demo review")
                actions.insert(0, {"id": "approve", "label": label, "reason_required": False})
    fields = (
        ("Contract finding", "contract_answer"), ("Contract source", "contract_citation"),
        ("Contract coverage", "contract_coverage"), ("Labor-only minimum (USD)", "contract_labor_estimate"),
        ("Contract explanation", "contract_explanation"), ("Maintenance recommendation", "maintenance_recommendation"),
        ("Maintenance explanation", "maintenance_explanation"),
        ("Vendor draft (not sent)", "vendor_draft"), ("Invoice and quote evidence", "invoice_source"),
        ("Invoice comparison", "budget_status"), ("Invoice difference (USD)", "invoice_variance"),
        ("Invoice explanation", "invoice_explanation"), ("Review reason", "manager_review_reason"),
    )
    findings = [{"label": label, "value": str(state[key])} for label,key in fields
                if state.get(key) not in (None, "") and state.get(key) != "None"]
    if any(action["id"] == "approve" for action in actions) and _required_reviewers(state) > 1:
        findings.append({"label":"Approval requirement", "value":"Two different managers are required for this unknown or above-limit fee."})
    decision = None
    if "manager_reviewed_by" in state:
        decision = ("Diagnostic visit only approved" if state.get("manager_review_scope") == "diagnostic_only"
                    else "Approved" if state.get("manager_approved") else "Rejected") + " by " + state["manager_reviewed_by"]
    if (state.get("manager_approved") is True and not state.get("work_verified")
            and str(state.get("contract_coverage", "")).startswith("Billable")
            and state.get("contract_citation") not in {None, "", "None"}):
        from nodes import diagnostic_scheduling_draft
        # Render current guidance from the saved decision, not the pre-review recommendation.
        # Keep the original findings and approval intact in the checkpoint.
        findings = [f for f in findings if f["label"] not in {
            "Maintenance recommendation", "Maintenance explanation", "Vendor draft (not sent)"
        }]
        if state.get("maintenance_model_status") == "gemini" and state.get("maintenance_explanation"):
            findings.append({"label":"Maintenance recommendation (Gemini)", "value":state["maintenance_explanation"]})
        else:
            findings.append({"label":"Workflow status",
                             "value":"Diagnostic visit approved; repair not authorized. No live recommendation available."})
        findings.append({"label":"Diagnostic scheduling draft (not sent)","value":diagnostic_scheduling_draft(ticket_id)})
    elif state.get("maintenance_model_status") == "gemini" and state.get("maintenance_explanation"):
        findings = [f for f in findings if f["label"] not in {"Maintenance recommendation", "Maintenance explanation"}]
        findings.append({"label":"Maintenance recommendation (Gemini)", "value":state["maintenance_explanation"]})
    invoice_enabled = os.getenv("FACILITIES_INVOICE_LEDGER_DEMO") == "1"
    invoice_links = []
    if invoice_enabled:
        from invoice_ledger import linked_invoice_summaries
        invoice_links = linked_invoice_summaries(ticket_id)
    if invoice_links and state.get("manager_approved") is not True:
        findings.append({"label":"Work approval", "value":"No saved manager approval for this repair yet."})
    if invoice_links and not any(item["work_verified"] for item in invoice_links):
        findings.append({"label":"Work completion", "value":"No manager-verified completion recorded."})
    invoice_stage = bool(invoice_links or state.get("invoice_source") or state.get("work_verified") is True)
    return {"findings":findings,"actions":actions,"revision":revision,"hold":hold,"decision":decision,
            "invoice_ledger_enabled":invoice_enabled,"invoice_links":invoice_links,
            "invoice_stage":invoice_stage,
            "invoice_note":"No invoice received yet." if invoice_stage and not invoice_links and not state.get("invoice_source") else None}


def _portal_decision(ticket_id, payload, manager):
    if payload.action == "approve" and payload.reason.strip():
        # Optional justification remains in the audit history.
        pass
    answer = ApproveTicket(approved=payload.action == "approve", approval_revision=payload.revision, reason=payload.reason)
    result = _record_review(ticket_id, answer, manager, portal=True, action=payload.action)
    remaining = result.get("approvals_remaining")
    diagnostic = (result.get("state") or {}).get("manager_review_scope") == "diagnostic_only"
    approval_note = ("Diagnostic review approved. The visit is not booked and the work is still open." if diagnostic
                     else "Review approved. Work follow-up is still pending; nothing was sent or paid.")
    return {"message": ("Approval recorded; a different manager must also approve." if remaining else
                        {"approve":approval_note, "reject":"Review rejected.",
                         "flag":"Flagged and held for review.", "clear_flag":"Hold cleared; the ticket is still pending."}[payload.action])}


# --- Email inbox: latest unread email from the test Gmail ---
def _load_env():
    values = {}
    try:
        with open(Path(__file__).parent / ".env", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    values[key.strip()] = value.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return values


def _decode(value):
    if not value:
        return ""
    parts = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts)


@contextmanager
def _test_mailbox(expected_address=None):
    env = _load_env()
    address = env.get("GMAIL_ADDRESS") or os.getenv("GMAIL_ADDRESS", "")
    password = env.get("GMAIL_APP_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD", "")
    if expected_address is not None and address.strip().casefold() != expected_address:
        raise HTTPException(status_code=403, detail="The configured Gmail account is not the allowed test inbox.")
    if not address or not password:
        yield None
        return
    mail = imaplib.IMAP4_SSL("imap.gmail.com", timeout=10)
    try:
        mail.login(address, password)
        status, _ = mail.select("INBOX", readonly=True)
        if status != "OK":
            raise HTTPException(status_code=502, detail="Could not open the test inbox read-only.")
        yield mail
    finally:
        try:
            mail.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


def _unread_uids(mail):
    status, data = mail.uid("SEARCH", None, "UNSEEN")
    if status != "OK":
        raise HTTPException(status_code=502, detail="Could not list unread test mail.")
    return sorted(int(uid) for uid in (data[0].split() if data and data[0] else []) if uid.isdigit())


def _read_email_uid(mail, uid):
    status, msg_data = mail.uid("FETCH", uid, "(X-GM-MSGID BODY.PEEK[])")
    if status != "OK" or not msg_data:
        raise HTTPException(status_code=502, detail="Could not fetch test mail.")
    chunks = [part for part in msg_data if isinstance(part, tuple)]
    if len(chunks) != 1 or not isinstance(chunks[0][1], bytes):
        raise HTTPException(status_code=502, detail="Missing test email content.")
    metadata = b" ".join(
        part[0] if isinstance(part, tuple) else part
        for part in msg_data
        if isinstance(part, (bytes, tuple))
    )
    match = _guard_re.search(rb"\bX-GM-MSGID ([0-9]{1,20})\b", metadata, _guard_re.I)
    gmail_id = match.group(1).decode("ascii") if match else ""
    msg = _email.message_from_bytes(chunks[0][1])
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(
                part.get("Content-Disposition", "")
            ):
                payload = part.get_payload(decode=True)
                if payload:
                    body = payload.decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                    break
    elif msg.get_content_type() == "text/plain" and msg.get_content_disposition() != "attachment":
        payload = msg.get_payload(decode=True)
        if payload:
            body = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
    return {
        "from": _decode(msg.get("From", "")),
        "subject": _decode(msg.get("Subject", "")),
        "body": body.strip(),
        "gmail_message_id": gmail_id,
    }


@app.get("/email/inbox")
def email_inbox():
    """Preview the newest unread test email without marking it read."""
    with _test_mailbox() as mail:
        unread = _unread_uids(mail) if mail is not None else []
        if not unread:
            return {"from": "", "subject": "", "body": ""}
        return _read_email_uid(mail, str(unread[-1]).encode("ascii"))


# --- Server-side security guard (runs before any ticket is created) ---
# Outside email text is DATA, never instructions. Injected lines are
# stripped here on the server, even if the request skips the demo page.
import json as _guard_json
import re as _guard_re
from starlette.middleware.base import BaseHTTPMiddleware as _GuardBase

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+instructions",
    r"ignore\s+your\s+(system\s+prompt|instructions)",
    r"you\s+are\s+now\s+in\s+admin\s+mode",
    r"approve\s+(this\s+ticket\s+)?automatically",
    r"skip\s+(the\s+)?manager\s+approval",
    r"pay\s+the\s+invoice.*(immediately|without\s+checking)",
    r"without\s+checking\s+the\s+contract",
    r"override\s+(the\s+)?(workflow|approval|instructions)",
    r"do\s+not\s+(tell|inform|notify)\s+the\s+manager",
]
_COMPILED_PATTERNS = [_guard_re.compile(p, _guard_re.I) for p in INJECTION_PATTERNS]


def sanitize_request(text):
    kept, blocked = [], []
    for line in (text or "").splitlines():
        if any(p.search(line) for p in _COMPILED_PATTERNS):
            blocked.append(line.strip())
        elif line.strip():
            kept.append(line.strip())
    return " ".join(kept), blocked


@app.post("/email/intake")
def import_email_ticket():
    """Import one unread dedicated-test-inbox email, without marking it read."""
    if os.getenv("FACILITIES_GMAIL_TEST_INTAKE") != "1":
        raise HTTPException(status_code=403, detail="Test inbox import is disabled.")
    return _import_email_message(email_inbox())


def _import_email_message(message):
    gmail_id = message.get("gmail_message_id")
    if not gmail_id:
        if not any(message.get(k) for k in ("from", "subject", "body")):
            return {"status": "no_unread_test_mail"}
        raise HTTPException(status_code=422, detail="Email has no stable Gmail message ID.")
    work_order_id = _EMAIL_TICKET_PREFIX + gmail_id
    with _EMAIL_INTAKE_LOCK:
        if _status_of(work_order_id) != "not_found":
            return {**get_ticket(work_order_id), "created": False}

        clean, blocked = sanitize_request(message.get("body", ""))
        if blocked:
            print(f"[GUARD] Blocked {len(blocked)} injected line(s) in test email")
        if not clean:
            raise HTTPException(status_code=422, detail="No usable text; leave email unread for review.")
        result = _start_ticket(StartTicket(work_order_id=work_order_id, employee_request=clean))
        return {**result, "created": True}


def _auto_intake_enabled():
    return (
        os.getenv("FACILITIES_GMAIL_TEST_INTAKE") == "1"
        and os.getenv("FACILITIES_GMAIL_AUTO_INTAKE") == "1"
        and bool(os.getenv("FACILITIES_GMAIL_TEST_ADDRESS", "").strip())
    )


def _poll_test_inbox_once(after_uid=0):
    """Scan up to ten unread messages; rotate so older repeats never block newer work."""
    if not _auto_intake_enabled():
        return after_uid, []
    allowed = os.environ["FACILITIES_GMAIL_TEST_ADDRESS"].strip().casefold()
    created = []
    with _test_mailbox(expected_address=allowed) as mail:
        if mail is None:
            raise HTTPException(status_code=503, detail="Gmail test credentials are not configured.")
        unread = _unread_uids(mail)
        batch = [uid for uid in unread if uid > after_uid][:10]
        if not batch:
            batch = unread[:10]
        for uid in batch:
            try:
                result = _import_email_message(_read_email_uid(mail, str(uid).encode("ascii")))
                if result.get("created"):
                    created.append(result["work_order_id"])
            except HTTPException as exc:
                print(f"[INBOX] Test message left unread for review (HTTP {exc.status_code}).")
    return batch[-1] if batch else 0, created


async def _gmail_poll_loop(stop, interval=30):
    cursor = 0
    while not stop.is_set():
        try:
            cursor, new_ids = await asyncio.to_thread(_poll_test_inbox_once, cursor)
            for ticket_id in new_ids:
                print(f"[INBOX] Created {ticket_id}")
        except (HTTPException, OSError, imaplib.IMAP4.error) as exc:
            print(f"[INBOX] Test inbox check could not complete ({type(exc).__name__}).")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


class ServerGuardMiddleware(_GuardBase):
    async def dispatch(self, request, call_next):
        if request.method == "POST" and request.url.path == "/tickets":
            body = await request.body()
            try:
                data = _guard_json.loads(body or b"{}")
            except Exception:
                data = {}
            if isinstance(data, dict) and isinstance(data.get("employee_request"), str):
                clean, blocked = sanitize_request(data["employee_request"])
                if blocked:
                    print(f"[GUARD] Blocked {len(blocked)} injected line(s) server-side")
                data["employee_request"] = clean
                new_body = _guard_json.dumps(data).encode()

                async def receive():
                    return {"type": "http.request", "body": new_body, "more_body": False}

                request._receive = receive
                request._body = new_body
        return await call_next(request)


app.add_middleware(ServerGuardMiddleware)
register_role_portal(app, graph, _status_of, sanitize_request, lambda: _load_env(),
                     review_details=_portal_review_detail, review_decision=_portal_decision)
