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
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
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

from ..workflow.graph import build_graph
from ..config import ROOT, runtime_variables
from ..db.storage import store_path
from ..rules.approvals import record_review, _required_reviewers, _ensure_review_flags, _current_review_hold, unresolved_intent, reconcile_intent
from .role_portal import PORTAL_PREFIX, register_role_portal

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
_BOUND_CHECKPOINT = Path(os.getenv("FACILITIES_CHECKPOINT_DB","checkpoints.sqlite")).resolve()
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
    return store_path("FACILITIES_APPROVAL_DB", "review-votes.sqlite")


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
    return FileResponse(ROOT / "guide.html")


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
    return record_review(work_order_id, answer, manager, portal=portal, action=action,
                         graph=graph, approval_store=_approval_store, read_ticket=_read_review_ticket,
                         config=_config, state_out=_state_out)


def _portal_review_detail(ticket_id):
    ticket = _read_review_ticket(ticket_id, portal=True)
    revision = ticket["approval_revision"]
    state = ticket["state"]
    hold = None
    if revision:
        with closing(connect_sqlite(_approval_store(), timeout=10)) as db:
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
        from ..workflow.nodes import diagnostic_scheduling_draft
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
    if os.getenv("FACILITIES_SPLIT_MODE") == "1" and (invoice_links or state.get("manager_approved") is True):
        from invoice_ledger import _db, _ledger_path, _verified_report, _report
        with _db(_ledger_path()) as db:
            verified = _verified_report(db,graph,ticket_id)
            report = _report(db,ticket_id)
        if verified:
            findings.append({"label":"Work completion","value":f'{verified["report_id"]}: verified service report.'})
        elif report:
            findings.append({"label":"Work completion","value":f'{report["report_id"]}: manager verification is pending.'})
        else:
            findings.append({"label":"Work completion","value":"No verified service report is recorded."})
    elif invoice_links and not any(item["work_verified"] for item in invoice_links):
        findings.append({"label":"Work completion", "value":"No manager-verified completion recorded."})
    spend_documents = []
    spend_lifecycle = None
    if os.getenv("FACILITIES_SPLIT_MODE") == "1" and ticket_id.startswith("WO-PORTAL-DEMO-SPEND-"):
        from ..db.demo_spend import STAGE_TEXT, read_lifecycle, read_spend_documents
        actions, revision = [], None  # Saved lifecycle snapshots are read-only practice.
        try:
            spend_lifecycle = read_lifecycle(ticket_id)
            spend_documents = read_spend_documents(ticket_id)
            if spend_lifecycle:
                findings.append({"label":"Fictional work stage","value":STAGE_TEXT[spend_lifecycle["stage"]]})
                if spend_lifecycle["completed_at"]:
                    completion = ("Verified " + spend_lifecycle["verified_at"] if spend_lifecycle["verified_at"]
                                  else "Closed work; manager verification has not been recorded")
                    findings.append({"label":"Work completion","value":completion + ". Record: " + spend_lifecycle["completion_ref"] + "."})
        except (OSError, ValueError, KeyError, sqlite3.Error):
            findings.append({"label":"Spend evidence","value":"The training documents could not be verified."})
        for row in spend_documents:
            findings.append({"label":"Fictional " + row["kind"] + " (read-only)",
                             "value":f'{row["source"]}: USD {row["amount"]}. {row["scope"]}'})
    recovery = unresolved_intent(ticket_id)
    if recovery:
        revision = recovery["revision"]
        actions = []
        decision = "Approval journal requires reconciliation; work is held."
        findings.append({"label":"Approval recovery", "value":f'{recovery["status"]}: saved decision by {recovery["reviewer"]}. Reference {recovery["reference"]}. No dispatch or payment is authorized.'})
        if recovery["status"] == "running":
            findings.append({"label":"Operator procedure","value":"A different manager who did not vote may verify matching terminal checkpoint evidence. If inconclusive, hold the work order; never replay it."})
            actions.append({"id":"reconcile_intent","label":"Verify saved approval checkpoint","reason_required":True})
        elif recovery["status"] == "pending":
            findings.append({"label":"Original decision","value":("Approve" if recovery["approved"] else "Reject") + ": " + recovery["reason"]})
            findings.append({"label":"Operator procedure","value":"The original reviewer must retry the exact saved decision and reason; a new vote is not permitted."})
            actions.append({"id":"approve" if recovery["approved"] else "reject","label":"Resume exact recorded decision","reason_required":bool(recovery["reason"])})
    invoice_stage = bool(invoice_links or state.get("invoice_source") or state.get("work_verified") is True)
    return {"findings":findings,"actions":actions,"revision":revision,"hold":hold,"decision":decision,
            "approval_recovery": recovery,
            "spend_documents":spend_documents,"spend_lifecycle":spend_lifecycle,
            "invoice_ledger_enabled":invoice_enabled,"invoice_links":invoice_links,
            "invoice_stage":invoice_stage,
            "invoice_note":"No invoice received yet." if invoice_stage and not invoice_links and not state.get("invoice_source") else None}


def _portal_decision(ticket_id, payload, manager):
    if os.getenv("FACILITIES_SPLIT_MODE") == "1" and ticket_id.startswith("WO-PORTAL-DEMO-SPEND-"):
        raise HTTPException(409,"This saved practice lifecycle is read-only.")
    if payload.action == "reconcile_intent":
        return reconcile_intent(ticket_id,payload.revision,manager,payload.reason,graph=graph,
                                approval_store=_approval_store,config=_config)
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
    return runtime_variables()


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
