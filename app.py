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

import email as _email
import imaplib
import os
from decimal import Decimal
from email.header import decode_header
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from langgraph.types import Command
from pydantic import BaseModel

from graph import build_graph

app = FastAPI(title="Facility Management Assistance - runner")
graph = build_graph()


class StartTicket(BaseModel):
    work_order_id: str
    employee_request: str


class ApproveTicket(BaseModel):
    approved: bool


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
    """Start a ticket. Runs the graph until the manager pause (or the end)."""
    if _status_of(ticket.work_order_id) != "not_found":
        raise HTTPException(
            status_code=409,
            detail=f"Ticket {ticket.work_order_id} already exists - use a new work-order ID.",
        )
    result = graph.invoke(
        {
            "work_order_id": ticket.work_order_id,
            "employee_request": ticket.employee_request,
        },
        _config(ticket.work_order_id),
    )
    if "__interrupt__" in result:
        question = result["__interrupt__"][0].value
        return {
            "work_order_id": ticket.work_order_id,
            "status": "paused_for_approval",
            "approval_question": _jsonable(question),
            "state": _state_out(result),
        }
    return {
        "work_order_id": ticket.work_order_id,
        "status": "finished",
        "state": _state_out(result),
    }


@app.get("/tickets/{work_order_id}")
def get_ticket(work_order_id: str):
    """Show a ticket's current state and whether it is waiting on the manager."""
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
    }


@app.post("/tickets/{work_order_id}/approve")
def approve_ticket(work_order_id: str, answer: ApproveTicket):
    """The manager's answer. True = approved, False = rejected. Resumes the graph."""
    if _status_of(work_order_id) != "paused_for_approval":
        raise HTTPException(
            status_code=409,
            detail=f"Ticket {work_order_id} is not waiting for approval.",
        )
    result = graph.invoke(Command(resume=answer.approved), _config(work_order_id))
    if "__interrupt__" in result:
        return {
            "work_order_id": work_order_id,
            "status": "paused_for_approval",
            "approval_question": _jsonable(result["__interrupt__"][0].value),
            "state": _state_out(result),
        }
    return {
        "work_order_id": work_order_id,
        "status": "finished",
        "state": _state_out(result),
    }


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


@app.get("/email/inbox")
def email_inbox():
    """MaintWatch intake door: read the newest unread email so the demo page
    can turn it into a ticket. The agents then handle the ticket."""
    env = _load_env()
    address = env.get("GMAIL_ADDRESS") or os.getenv("GMAIL_ADDRESS", "")
    password = env.get("GMAIL_APP_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD", "")
    if not address or not password:
        return {"from": "", "subject": "", "body": ""}
    mail = imaplib.IMAP4_SSL("imap.gmail.com")
    try:
        mail.login(address, password)
        mail.select("INBOX")
        status, data = mail.search(None, "UNSEEN")
        ids = data[0].split() if data and data[0] else []
        if not ids:
            return {"from": "", "subject": "", "body": ""}
        latest = ids[-1]
        status, msg_data = mail.fetch(latest, "(RFC822)")
        msg = _email.message_from_bytes(msg_data[0][1])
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
        else:
            payload = msg.get_payload(decode=True)
            if payload:
                body = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
        mail.store(latest, "+FLAGS", "\\Seen")
        return {
            "from": _decode(msg.get("From", "")),
            "subject": _decode(msg.get("Subject", "")),
            "body": body.strip(),
        }
    finally:
        try:
            mail.logout()
        except Exception:
            pass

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
