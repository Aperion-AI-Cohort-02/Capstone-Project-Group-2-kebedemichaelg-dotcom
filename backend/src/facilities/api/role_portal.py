"""Local-only Facilities intake. Demo identities are never selected by the browser."""
import os
import re
import sqlite3
from pathlib import Path
from datetime import date
from typing import Annotated, Literal
from hashlib import sha256
from hmac import digest
from secrets import compare_digest, token_bytes, token_urlsafe
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field
from ..config import ROOT
from facilities_catalog import read_catalog, validate_choice

PORTAL_PREFIX = "WO-PORTAL-"
NO_STORE = {"Cache-Control": "no-store"}
DEMO_USERS = {
    "employee-a": ("employee", "FACILITIES_EMPLOYEE_A_PASSWORD"),
    "employee-b": ("employee", "FACILITIES_EMPLOYEE_B_PASSWORD"),
    "manager": ("manager", "FACILITIES_MANAGER_PASSWORD"),
}
CATEGORIES = {
    "hvac": r"\b(hvac|ac|air conditioning|heat|heating|thermostat|too hot|too cold|air handler|filter)\b",
    "plumbing": r"\b(plumbing|pipe|sink|toilet|water|faucet|drain|leak)\b",
    "electrical": r"\b(electrical|lighting|light|lights|outlet|breaker|power outage|sparking)\b",
    "building": r"\b(door|lock|ceiling|wall|window|floor|elevator|building repair)\b",
    "elevator": r"\b(elevator|lift|hoistway)\b",
    "generator": r"\b(generator|standby power|backup power)\b",
    "pest": r"\b(pest|ants|rodents|mice|roaches|insects)\b",
    "inspections": r"\b(inspection|maintenance|sprinkler|fire alarm|suppression|service report)\b",
}
OUTSIDE_SCOPE = re.compile(r"\b(laptop|desktop|computer|printer|wi-fi|wifi|software|password reset|email login|monitor|keyboard|payroll|paycheck|employee benefits|vacation balance|reimbursement claim|expense reimbursement|hiring application|recruiting|sales inquiry)\b", re.I)


class ChatMemoryTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speaker: Literal["user", "assistant"]
    text: str = Field(max_length=1000)


class EmployeeChatMemory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    messages: list[ChatMemoryTurn] = Field(max_length=20)
    draft: str | None = Field(default=None, min_length=8, max_length=500)
    waiting: bool = False


class UserAccessChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    username: str = Field(min_length=1, max_length=50)
    active: bool = Field(strict=True)
    revision: int = Field(strict=True, ge=0)
    reason: str = Field(min_length=1, max_length=250)


class FacilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    building: str = Field(min_length=1, max_length=20)
    category: str = Field(min_length=1, max_length=30)
    location_id: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=8, max_length=2000)
    photo_base64: str | None = Field(default=None, max_length=2_000_000)


class PortalReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "flag", "clear_flag"]
    revision: str = Field(min_length=1, max_length=128)
    reason: str = Field(default="", max_length=500)


class FacilityDraftMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=8, max_length=500)
    use_gemini: bool = False


class ServiceReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    completed_on: date
    visit_ref: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{2,59}$")
    summary: str = Field(min_length=15,max_length=800)


class ServiceReportVerification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: str = Field(pattern=r"^SR-[A-F0-9]{16}$")


class AnalyticsContext(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    metric: Literal["visits", "payments", "agreements", "history"]
    scope: str = Field(min_length=1, max_length=80)
    period: str | None = Field(default=None, max_length=45)


class AdvisorChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=500)
    specialty: Literal["auto", "maintenance", "contract", "invoice"] = "auto"
    use_gemini: bool = False
    history: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list)
    conversation_only: bool = False
    conversation: list[ChatMemoryTurn] = Field(default_factory=list, max_length=20)
    analytics_context: AnalyticsContext | None = None


def register_role_portal(app, graph, status_of, sanitize, load_env, *, review_details=None, review_decision=None, preview_page=None, service_transport=None):
    router = APIRouter(prefix="/portal")
    submission_lock = Lock()
    basic = HTTPBasic(auto_error=False)

    session_cookie = ("facilities_room204_preview_session" if preview_page is not None else
                      "facilities_advisor_session" if os.getenv("FACILITIES_ADVISOR_DEMO") == "1" else
                      "facilities_portal_session")
    session_seconds = 4 * 60 * 60
    session_key = token_bytes(32)
    sessions = {}
    failures = []
    session_lock = Lock()

    def form_mode():
        return os.getenv("FACILITIES_PORTAL_FORM_DEMO") == "1"

    def check_local(request):
        if os.getenv("FACILITIES_ROLE_DEMO") != "1":
            raise HTTPException(404, "The local role demo is disabled.")
        if service_transport is not None:
            service_transport(request)
            return
        if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "The role demo is available on this computer only.")

    def accounts():
        settings = load_env()
        passwords = [settings.get(key, "") for _, key in DEMO_USERS.values()]
        if any(len(password) < 12 for password in passwords) or len(set(passwords)) != len(DEMO_USERS):
            raise HTTPException(503, "Configure the local demo sign-ins first.")
        entries = {user: (role, settings[key]) for user, (role, key) in DEMO_USERS.items()}
        second = settings.get("FACILITIES_SECOND_MANAGER_PASSWORD", "")
        if len(second) >= 12 and second not in passwords:
            entries["manager-2"] = ("manager", second)
        return entries

    access = None
    if service_transport is not None and (access_path := os.getenv("FACILITIES_USER_ACCESS_DB")):
        from ..db.user_access import UserAccess

        access = UserAccess(access_path)
        settings = load_env()
        seeds = accounts() if all(settings.get(key) for _, key in DEMO_USERS.values()) else {}
        admin_password = settings.get("FACILITIES_ADMIN_PASSWORD", "")
        if len(admin_password) >= 12 and admin_password not in {password for _, password in seeds.values()}:
            seeds["admin"] = ("admin", admin_password)
        access.bootstrap(seeds)

    def lookup_account(username):
        if access is None:
            return accounts().get(username)
        row = access.account(username)
        return (row[0], f"{row[2].hex()}:{row[3]}") if row else None

    def cookie_key(request):
        token = request.cookies.get(session_cookie, "")
        return sha256(token.encode()).hexdigest() if 30 <= len(token) <= 100 else None

    def fingerprint(password):
        return digest(session_key, password.encode(), "sha256")

    def check_json_write(request):
        check_local(request)
        if not form_mode():
            raise HTTPException(404, "Form sign-in is not enabled on this server.")
        origin = request.headers.get("origin")
        if (origin and origin != str(request.base_url).rstrip("/")) or request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, "Open the sign-in page directly.")
        if request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
            raise HTTPException(415, "JSON is required.")

    def identity(request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)):
        check_local(request)
        if form_mode():
            key = cookie_key(request)
            with session_lock:
                entry = sessions.get(key)
                if entry and entry[2] <= monotonic():
                    sessions.pop(key, None)
                    entry = None
            if not entry:
                raise HTTPException(401, "Sign in to the Facilities portal.", headers=NO_STORE)
            username, role, expires, signature = entry
            acct = lookup_account(username)
            if not acct or acct[0] != role or not compare_digest(signature, fingerprint(acct[1])):
                with session_lock:
                    sessions.pop(key, None)
                raise HTTPException(401, "Sign in to the Facilities portal.", headers=NO_STORE)
            if role == "admin" and request.url.path not in {
                    "/portal/api/session", "/portal/api/admin/user-access"}:
                raise HTTPException(403, "Administrators manage user access only.", headers=NO_STORE)
            return username, role

        acct = accounts().get(credentials.username) if credentials else None
        if not acct or not compare_digest(credentials.password.encode(), acct[1].encode()):
            raise HTTPException(401, "Sign in with a local demo account.",
                                headers={"WWW-Authenticate": 'Basic realm="Facilities demo"', **NO_STORE})
        return credentials.username, acct[0]

    @router.get("/login", include_in_schema=False)
    def login_page(request: Request):
        check_local(request)
        if not form_mode():
            return RedirectResponse("/portal", status_code=303, headers=NO_STORE)
        return FileResponse(ROOT / "role_login.html", headers=NO_STORE)

    @router.post("/api/session")
    async def sign_in(request: Request):
        check_json_write(request)
        try:
            raw = await request.body()
            fields = await request.json() if len(raw) <= 4096 else None
        except (ValueError, UnicodeError):
            fields = None
        now = monotonic()
        with session_lock:
            failures[:] = [t for t in failures if now - t < 60]
            if len(failures) >= 10:
                raise HTTPException(429, "Too many attempts. Wait one minute and try again.")
        username = fields.get("username") if isinstance(fields, dict) else None
        password = fields.get("password") if isinstance(fields, dict) else None
        role = fields.get("role") if isinstance(fields, dict) else None
        if isinstance(username,str) and len(username) <= 50 and isinstance(password,str) and len(password) <= 512:
            if access is None:
                acct = accounts().get(username.strip())
                saved = acct[1] if acct else "not-a-configured-account"
                matched = compare_digest(password.encode(), saved.encode())
            else:
                account = access.account(username.strip())
                matched = access.authenticate(password, account)
                acct = (account[0], f"{account[2].hex()}:{account[3]}") if account else None
        else:
            acct, matched = None, False
        role_unspecified = service_transport is not None and isinstance(fields, dict) and "role" not in fields
        if not acct or not matched or (not role_unspecified and role != acct[0]):
            with session_lock:
                failures.append(now)
            raise HTTPException(401, "The username or password is incorrect." if role_unspecified
                                else "The role, username, or password is incorrect.", headers=NO_STORE)
        token = token_urlsafe(32)
        with session_lock:
            for key in [key for key,value in sessions.items() if value[2] <= now]:
                sessions.pop(key, None)
            previous = cookie_key(request)
            sessions.pop(previous, None)
            if len(sessions) >= 512:
                sessions.pop(next(iter(sessions)))
            sessions[sha256(token.encode()).hexdigest()] = (username.strip(), acct[0], now+session_seconds, fingerprint(acct[1]))
        result = JSONResponse({"role":acct[0]}, headers=NO_STORE)
        result.set_cookie(session_cookie, token, max_age=session_seconds, httponly=True,
                          secure=request.url.scheme=="https", samesite="strict", path="/portal")
        return result

    @router.get("/api/session")
    def read_session(user=Depends(identity)):
        return JSONResponse({"role":user[1],"username":user[0]}, headers=NO_STORE)

    chat_memory = None
    if service_transport is not None and (memory_path := os.getenv("FACILITIES_CHAT_MEMORY_DB")):
        from ..db.chat_memory import ChatMemory
        from ..agents.advisor_chat import SENSITIVE

        chat_memory = ChatMemory(memory_path)

        @router.get("/api/employee/chat-memory")
        def read_chat_memory(user=Depends(identity)):
            if user[1] != "employee":
                raise HTTPException(403, "Only the employee can resume this conversation.", headers=NO_STORE)
            return JSONResponse(chat_memory.read(user[0]), headers=NO_STORE)

        @router.put("/api/employee/chat-memory")
        def save_chat_memory(values: EmployeeChatMemory, request: Request, user=Depends(identity)):
            check_json_write(request)
            if user[1] != "employee":
                raise HTTPException(403, "Only the employee can update this conversation.", headers=NO_STORE)
            messages = []
            for turn in values.messages:
                clean, blocked = sanitize(turn.text)
                text = "[Private or unsupported text omitted.]" if blocked or SENSITIVE.search(turn.text) else clean
                messages.append({"speaker":turn.speaker, "text":text})
            draft, blocked = sanitize(values.draft) if values.draft else (None, False)
            if blocked or (values.draft and SENSITIVE.search(values.draft)) or (draft and len(draft) < 8):
                draft = None
            next_revision = chat_memory.save(user[0],values.revision,
                {"messages":messages, "draft":draft, "waiting":bool(values.waiting and not draft)})
            if next_revision is None:
                raise HTTPException(409, "This conversation was updated in another tab.", headers=NO_STORE)
            return JSONResponse({"revision":next_revision}, headers=NO_STORE)

    if access is not None:
        @router.get("/api/admin/user-access")
        def read_user_access(user=Depends(identity)):
            if user[1] != "admin":
                raise HTTPException(403, "Administrator access is required.", headers=NO_STORE)
            from planned_contracts import list_planned_contracts
            companies = access.vendor_companies()
            contracts = list_planned_contracts()
            for company in companies:
                company["contract_ids"] = sorted({row["document_id"] for row in contracts
                                                  if row["vendor_id"] == company["vendor_id"]})
            return JSONResponse({"users": access.list_access(), "vendor_companies": companies,
                                 "vendor_logins": access.pending_vendor_logins(),
                                 "access_revisions": access.access_revisions()}, headers=NO_STORE)

        @router.post("/api/admin/user-access")
        def change_user_access(values: UserAccessChange, request: Request, user=Depends(identity)):
            check_json_write(request)
            if user[1] != "admin":
                raise HTTPException(403, "Administrator access is required.", headers=NO_STORE)
            if not access.set_active(user[0], values.username, values.active, values.revision, values.reason):
                raise HTTPException(409, "Access was not changed. Refresh and check the account and its current status.",
                                    headers=NO_STORE)
            return JSONResponse({"username": values.username, "active": values.active}, headers=NO_STORE)

    @router.post("/api/session/logout")
    def sign_out(request: Request):
        check_json_write(request)
        with session_lock:
            sessions.pop(cookie_key(request), None)
        result = JSONResponse({"signed_out":True}, headers=NO_STORE)
        result.delete_cookie(session_cookie, path="/portal", samesite="strict", httponly=True)
        return result

    if preview_page is not None:
        # Reuse the local sign-in and session, but never register work mutations here.
        @router.get("", include_in_schema=False)
        def read_only_preview(request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)):
            try:
                user = identity(request, credentials)
            except HTTPException as exc:
                if form_mode() and exc.status_code == 401:
                    return RedirectResponse("/portal/login", status_code=303, headers=NO_STORE)
                raise
            response = preview_page(user)
            response.headers.update(NO_STORE)
            return response

        app.include_router(router)
        return

    def portal_record(ticket_id, user):
        if not ticket_id.startswith(PORTAL_PREFIX):
            raise HTTPException(404, "Ticket not found.")
        snapshot = graph.get_state({"configurable": {"thread_id": ticket_id}})
        state = snapshot.values
        owner = state.get("portal_owner")
        if not owner or (user[1] != "manager" and owner != user[0]):
            raise HTTPException(404, "Ticket not found.")
        status = status_of(ticket_id)
        if status == "finished":
            if state.get("work_verified") is True:
                status = "work_verified"
            elif state.get("manager_approved") is True:
                scope = state.get("manager_review_scope")
                diagnostic = scope == "diagnostic_only" or (
                    not scope and str(state.get("contract_coverage","")).startswith("Billable")
                )
                status = "approved_diagnosis_pending" if diagnostic else "approved_followup_pending"
            elif state.get("manager_reviewed_by"):
                status = "rejected"
        if os.getenv("FACILITIES_SPLIT_MODE") == "1" and ticket_id.startswith("WO-PORTAL-DEMO-SPEND-"):
            from ..db.demo_spend import read_lifecycle
            lifecycle = read_lifecycle(ticket_id)
            if lifecycle:
                status = lifecycle["stage"]
        record = {
            "id": ticket_id, "category": state["facility_category"],
            "location": state["facility_location"], "description": state["employee_request"],
            "status": status, "specialist": state.get("assigned_specialist"),
        }
        if user[1] == "manager":
            record.update(owner=owner, routing_reason=state.get("routing_reason"))
        if service_transport is not None:
            from ..agents.ticket_priority import SAFETY_ACTION, urgency
            record["urgency"] = urgency(status, record["description"])
            if record["urgency"] == "urgent":
                record["safety_action"] = SAFETY_ACTION
        return record

    @router.get("", include_in_schema=False)
    def page(request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)):
        try:
            identity(request, credentials)
        except HTTPException as exc:
            if form_mode() and exc.status_code == 401:
                return RedirectResponse("/portal/login", status_code=303, headers=NO_STORE)
            raise
        page_name = "advisor_role_portal.html" if os.getenv("FACILITIES_ADVISOR_DEMO") == "1" else "role_portal.html"
        return FileResponse(ROOT / page_name, headers=NO_STORE)

    @router.get("/contract-source/{document_id}", include_in_schema=False)
    def advisor_contract_pdf(document_id: str, user=Depends(identity)):
        if os.getenv("FACILITIES_ADVISOR_DEMO") != "1":
            raise HTTPException(404, "Contract preview is disabled.")
        if user[1] != "manager":
            raise HTTPException(403, "Only managers can view contract evidence.")
        from planned_contracts import read_planned_contract_pdf
        try:
            saved = read_planned_contract_pdf(document_id)
        except (ValueError, sqlite3.Error):
            raise HTTPException(503, "Stored contract could not be verified.") from None
        if saved is not None:
            return Response(saved, media_type="application/pdf", headers={**NO_STORE, "X-Content-Type-Options":"nosniff"})
        allowed = {"DEMO-HVAC-2026", "DEMO-HVAC-2025", "DEMO-ELEV-2026", "DEMO-GEN-2026", "DEMO-PEST-2026"}
        if document_id not in allowed:
            raise HTTPException(404, "No matching demo contract.")
        path = ROOT / "demo_data" / f"contract-{document_id}.pdf"
        if not path.is_file():
            raise HTTPException(404, "No matching demo contract.")
        return FileResponse(path, media_type="application/pdf", headers=NO_STORE)

    @router.get("/contracts", include_in_schema=False)
    def advisor_planned_contracts(user=Depends(identity)):
        if os.getenv("FACILITIES_ADVISOR_DEMO") != "1":
            raise HTTPException(404, "Contract library is disabled.")
        if user[1] != "manager":
            raise HTTPException(403, "Only managers can view contracts.")
        from html import escape
        from planned_contracts import list_planned_contracts
        rows = []
        for contract in list_planned_contracts():
            ident = escape(contract["document_id"])
            title = escape(contract["title"])
            cells = "".join(f"<td>{escape(str(contract[key]))}</td>" for key in
                           ("site","revision","effective_date","expires_on","schedule"))
            rows.append(f'<tr><td><a href="/portal/contract-source/{ident}">{title}</a></td>{cells}</tr>')
        return HTMLResponse(
            '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>Planned maintenance contracts</title><style>'
            'body{font:16px system-ui;margin:2rem auto;max-width:70rem;padding:0 1rem;color:#17243a}'
            'main{overflow-x:auto}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:.75rem;'
            'border-bottom:1px solid #cad4df;vertical-align:top}th{background:#edf3fa}</style>'
            '<a href="/portal">Back to tickets</a><h1>Planned maintenance contracts</h1>'
            '<p>Fictional demo agreements. Open a title to view the PDF saved in the database.</p><main>'
            '<table><thead><tr><th>Agreement</th><th>Site</th><th>Revision</th><th>Effective</th>'
            '<th>Expires</th><th>Planned service</th></tr></thead><tbody>'
            + ("".join(rows) or '<tr><td colspan="6">No contracts loaded yet.</td></tr>')
            + '</tbody></table></main></html>', headers=NO_STORE)

    @router.get("/api/contracts")
    def planned_contract_rows(user=Depends(identity)):
        if os.getenv("FACILITIES_ADVISOR_DEMO") != "1":
            raise HTTPException(404, "Contract library is disabled.")
        if user[1] != "manager":
            raise HTTPException(403, "Only managers can view contracts.")
        from planned_contracts import list_planned_contracts
        return JSONResponse({"contracts":list_planned_contracts()}, headers=NO_STORE)

    @router.get("/api/tickets")
    def list_tickets(user=Depends(identity)):
        rows, seen = [], set()
        for checkpoint in list(graph.checkpointer.list(None)):
            ticket_id = checkpoint.config["configurable"]["thread_id"]
            if not ticket_id.startswith(PORTAL_PREFIX) or ticket_id in seen:
                continue
            seen.add(ticket_id)
            try:
                rows.append(portal_record(ticket_id, user))
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
        data = {"role": user[1], "tickets": rows, "session_signout": form_mode()}
        if user[1] == "manager":
            data["features"] = {
                "invoice_ledger": os.getenv("FACILITIES_INVOICE_LEDGER_DEMO") == "1",
                "inspections": os.getenv("FACILITIES_INSPECTION_DEMO") == "1",
            }
        return JSONResponse(data, headers=NO_STORE)

    @router.get("/api/metrics")
    def manager_metrics(user=Depends(identity)):
        if user[1]!="manager":
            raise HTTPException(403,"Only managers can view financial metrics.")
        from ..reporting.metrics import summarize
        rows = list_tickets(user)
        import json
        return JSONResponse(summarize(json.loads(rows.body)["tickets"]),headers=NO_STORE)

    @router.get("/api/tickets/{ticket_id}")
    def read_ticket(ticket_id: str, user=Depends(identity)):
        record = portal_record(ticket_id, user)
        if user[1] == "manager" and review_details:
            record["review"] = review_details(ticket_id)
        return JSONResponse(record, headers=NO_STORE)

    @router.get("/api/tickets/{ticket_id}/service-report")
    def read_service_report(ticket_id: str, user=Depends(identity)):
        if service_transport is None:
            raise HTTPException(404,"Service reports are available in Layout B.")
        portal_record(ticket_id,user)
        from invoice_ledger import current_service_report
        return JSONResponse({"report":current_service_report(ticket_id)},headers=NO_STORE)

    @router.post("/api/tickets/{ticket_id}/service-report", status_code=201)
    def save_service_report(ticket_id: str, values: ServiceReportInput, request: Request, user=Depends(identity)):
        if service_transport is None or user[1] != "employee":
            raise HTTPException(403,"Only the ticket owner can submit a service report.")
        check_json_write(request)
        portal_record(ticket_id,user)
        summary, blocked = sanitize(values.summary)
        if blocked or len(summary)<15:
            raise HTTPException(422,"Describe the completed work without instructions to the system.")
        from invoice_ledger import submit_service_report
        item=submit_service_report(graph,ticket_id,user[0],values.completed_on,values.visit_ref,summary)
        return JSONResponse(item,status_code=201,headers=NO_STORE)

    @router.post("/api/tickets/{ticket_id}/service-report/verify")
    def confirm_service_report(ticket_id: str, values: ServiceReportVerification, request: Request, user=Depends(identity)):
        if service_transport is None or user[1] != "manager":
            raise HTTPException(403,"Only managers can verify a service report.")
        check_json_write(request)
        portal_record(ticket_id,user)
        from invoice_ledger import verify_service_report
        return JSONResponse(verify_service_report(graph,ticket_id,values.report_id,user[0]),headers=NO_STORE)

    def chat_response(values, user, current=None):
        from advisor_chat import answer, _route
        proposed_reply = []
        def accept_reply(mode, text):
            proposed_reply.append((mode, text))
        def conversational_reply():
            return JSONResponse({"agent":"Facilities Assistant", "source":"gemini",
                                 "reply":proposed_reply[0][1]},headers=NO_STORE)
        visible_conversation = [turn.model_dump() for turn in values.conversation
                                if not sanitize(turn.text)[1]]
        ticket_id = current
        explicit = False
        manager_intent = None
        if service_transport is not None:
            from ..agents.chat_coordinator import (MANAGER_REVIEW_VIEWS, employee_chat_intent,
                                                   explicit_review_view, interpret_manager_intent,
                                                   has_reported_room, ticket_references, wants_all_ticket_status,
                                                   wants_contract_inventory, wants_work_scope_guidance, wants_worklist)
            from ..reporting.spending import (answer_cost_class_guidance, answer_spending, answer_spending_forecast,
                                              followup_scope, report_category, single_record, wants_cost_class_guidance,
                                              wants_spending_forecast, wants_spending_report)
            from ..reporting.vendor_activity import answer_vendor_query, vendor_query
            refs = ticket_references(values.message)
            if len(refs) > 1:
                return JSONResponse({"agent":"Facilities Assistant","source":"records",
                                     "reply":"Which of those work orders should I look up first?"},headers=NO_STORE)
            if refs:
                ticket_id, explicit = refs[0], True
            from ..agents.safety_advice import risky_self_service, safety_advice
            from ..agents.contract_payments import (answer_contract_payments, payment_followup,
                                                    wants_contract_payments)
            payment_status = not explicit and (wants_contract_payments(values.message)
                                              or payment_followup(values.message, visible_conversation))
            all_status = not explicit and wants_all_ticket_status(values.message)
            spend_followup = (followup_scope(values.message, visible_conversation)
                              if not explicit else None)
            aggregate_spend = not explicit and (spend_followup or wants_spending_report(values.message))
            from ..agents.advisor_chat import SENSITIVE, SCENARIO
            safe_spend = not (sanitize(values.message)[1] or SENSITIVE.search(values.message)
                              or SCENARIO.match(values.message)
                              or (spend_followup and SENSITIVE.search(spend_followup)))
            if user[1] == "manager":
                if explicit:
                    portal_record(ticket_id, user)  # Failure cannot be swallowed by a suggested route.
                if values.use_gemini and values.specialty == "auto" and not sanitize(values.message)[1]:
                    history = () if explicit and ticket_id != current else values.history
                    manager_intent = interpret_manager_intent(
                        values.message, history, on_reply=accept_reply,
                        conversation=() if explicit and ticket_id != current else visible_conversation)
                from ..agents.ticket_priority import urgency
                if risky_self_service(values.message) or urgency("new_request", values.message) == "urgent":
                    return JSONResponse(safety_advice(values.message), headers=NO_STORE)
                if safe_spend and wants_work_scope_guidance(values.message):
                    return JSONResponse({"agent":"Maintenance & Inspections", "source":"records",
                        "reply":"Keep the vendor within the approved scope. Don't start the extra work until "
                                "an authorized manager reviews and explicitly approves the revised scope and quote. "
                                "An earlier approval doesn't cover the change. Nothing was authorized here."}, headers=NO_STORE)
                if safe_spend and wants_cost_class_guidance(values.message):
                    return JSONResponse(answer_cost_class_guidance(), headers=NO_STORE)
                if not explicit and safe_spend and wants_spending_forecast(values.message):
                    return JSONResponse(answer_spending_forecast(), headers=NO_STORE)
                # A clear request for the dashboard must not become a model-selected invoice or ticket view.
                if not explicit and safe_spend and explicit_review_view(values.message) == "review_dashboard":
                    import json
                    totals = json.loads(manager_metrics(user).body)
                    return JSONResponse({
                        "agent":"Facilities Assistant", "source":"records", "workspace_view":"review_dashboard",
                        "reply":(f"Your dashboard shows {totals['open_tickets']} open tickets, "
                                 f"{totals['awaiting_approval']} awaiting manager approval, and "
                                 f"{totals['invoices_on_hold']} invoices on hold. "
                                 "The side panel separates work, payments, and the fictional budget snapshot."),
                    }, headers=NO_STORE)
                if manager_intent == "safety_advice":
                    return JSONResponse(safety_advice(values.message), headers=NO_STORE)
                if not explicit and safe_spend:
                    pending = values.analytics_context.model_dump() if values.analytics_context else None
                    request = vendor_query(values.message, visible_conversation,
                                           model_requested=manager_intent == "vendor_activity", pending=pending)
                    if request:
                        import json
                        def authorized_vendor_links():
                            rows = json.loads(list_tickets(user).body)["tickets"]
                            return {row["id"]: (graph.get_state({"configurable": {"thread_id": row["id"]}})
                                    .values.get("contract_service_id"), row["category"]) for row in rows}
                        contracts = json.loads(planned_contract_rows(user).body)["contracts"]
                        from ..agents.tool_presentation import present
                        verified = answer_vendor_query(request, contracts, authorized_vendor_links)
                        return JSONResponse(present(verified, kind="analytics_" + request[0],
                                                    use_gemini=values.use_gemini),
                                            headers=NO_STORE)
                if manager_intent == "conversation":
                    if (not explicit and not aggregate_spend and not all_status and not payment_status
                            and not explicit_review_view(values.message) and not wants_contract_inventory(values.message)):
                        return conversational_reply()
                if not explicit and safe_spend and (payment_status or manager_intent == "contract_payments"):
                    if risky_self_service(values.message):
                        return JSONResponse(safety_advice(values.message), headers=NO_STORE)
                    import json
                    def authorized_contract_links():
                        rows = json.loads(list_tickets(user).body)["tickets"]
                        return {row["id"]: graph.get_state({"configurable": {"thread_id": row["id"]}})
                                .values.get("contract_service_id") for row in rows}
                    contracts = json.loads(planned_contract_rows(user).body)["contracts"]
                    return JSONResponse(answer_contract_payments(values.message, contracts,
                                        authorized_contract_links, visible_conversation), headers=NO_STORE)
                if manager_intent == "contract_payments":
                    manager_intent = None
                if not explicit and safe_spend and (aggregate_spend or (
                        manager_intent == "spending_report" and not single_record(values.message))):
                    if risky_self_service(values.message):
                        return JSONResponse(safety_advice(values.message), headers=NO_STORE)
                    def authorized_categories():
                        import json

                        rows = json.loads(list_tickets(user).body)["tickets"]
                        return {row["id"]: report_category(row["category"], graph.get_state(
                            {"configurable": {"thread_id": row["id"]}}).values.get("contract_service_id"))
                                for row in rows}
                    return JSONResponse(answer_spending(spend_followup or values.message,
                                        period_text=values.message if spend_followup else None,
                                        ticket_categories=authorized_categories), headers=NO_STORE)
                if manager_intent == "spending_report":
                    manager_intent = None
                if not explicit and (manager_intent == "contract_inventory" or wants_contract_inventory(values.message)):
                    import json
                    from ..agents.contract_workspace import contract_inventory
                    rows = json.loads(planned_contract_rows(user).body)["contracts"]
                    return JSONResponse(contract_inventory(rows),headers=NO_STORE)
                if not explicit and safe_spend and (all_status or manager_intent in {"ticket_status_board", "review_queue"}
                                                      or explicit_review_view(values.message) == "review_queue"):
                    if risky_self_service(values.message):
                        return JSONResponse(safety_advice(values.message), headers=NO_STORE)
                    import json
                    from ..agents.worklist import manager_worklist
                    rows = json.loads(list_tickets(user).body)["tickets"]
                    return JSONResponse(manager_worklist(rows, review_details or (lambda _: {}),
                                                         include_all=True), headers=NO_STORE)
                view = manager_intent if manager_intent in MANAGER_REVIEW_VIEWS else explicit_review_view(values.message)
                if view and not explicit:
                    return JSONResponse({"agent":"Facilities Assistant", "source":"records",
                                         "reply":"I've opened " + MANAGER_REVIEW_VIEWS[view].lower() +
                                                 " next to our chat. Nothing was changed.",
                                         "workspace_view":view}, headers=NO_STORE)
                if risky_self_service(values.message):
                    return JSONResponse(safety_advice(values.message),headers=NO_STORE)
                if (review_details and not explicit and (manager_intent == "worklist"
                        or (manager_intent is None and wants_worklist(values.message, refs, selected=bool(current))))):
                    import json
                    from ..agents.worklist import manager_worklist
                    rows = json.loads(list_tickets(user).body)["tickets"]
                    return JSONResponse(manager_worklist(rows, review_details), headers=NO_STORE)
                if not explicit and manager_intent in {None, "vendor"}:
                    from ..agents.contract_workspace import request_scope, answer_contract
                    scope = request_scope(values.message, values.history, refs)
                    if scope:
                        import json
                        rows = json.loads(list_tickets(user).body)["tickets"]
                        from ..agents.tool_presentation import present
                        result = present(answer_contract(scope, rows, review_details),
                                         kind="contract_lookup", use_gemini=values.use_gemini)
                        return JSONResponse(result, headers=NO_STORE)
            if user[1] == "employee":
                if (aggregate_spend or payment_status or vendor_query(values.message, visible_conversation)) and safe_spend:
                    return JSONResponse({"agent":"Facilities Request Assistant","source":"records",
                                         "model_status":"role_restricted",
                                         "reply":"I can't share Facilities spending records from an employee account."},
                                        headers=NO_STORE)
                if wants_contract_inventory(values.message):
                    return JSONResponse({"agent":"Facilities Request Assistant","source":"records",
                                         "model_status":"role_restricted",
                                         "reply":"I can't share the contract library from an employee account. If you need a specific agreement, ask Facilities."},
                                        headers=NO_STORE)
                from ..agents.action_boundary import employee_action_reply, employee_close_request, employee_restricted_action
                action = employee_restricted_action(values.message, values.history)
                from ..agents.employee_status import answer_status
                intent = employee_chat_intent(
                    values.message, values.history, selected=bool(current), explicit=explicit,
                    use_model=values.use_gemini and not OUTSIDE_SCOPE.search(values.message)
                    and not sanitize(values.message)[1], on_reply=accept_reply,
                    conversation=() if explicit and ticket_id != current else visible_conversation)
                if intent == "safety_advice":
                    return JSONResponse(safety_advice(values.message),headers=NO_STORE)
                if intent in {"other_employee_record", "ticket_privacy"}:
                    reply = ("I can help with requests you submitted. I can't look up another employee's "
                             "ticket or confirm its status from your account."
                             if intent == "other_employee_record" else
                             "Other employee accounts can't see requests you submitted. "
                             "Authorized Facilities managers can see them so they can review and follow up.")
                    return JSONResponse({"agent":"Facilities Request Assistant", "reply":reply,
                                         "source":"records", "model_status":"role_restricted"}, headers=NO_STORE)
                if intent == "recap":
                    from ..agents.conversation_recap import recap
                    turns = visible_conversation or (
                        chat_memory.read(user[0])["messages"] if chat_memory is not None else [])
                    return JSONResponse(recap(values.message, turns, values.use_gemini), headers=NO_STORE)
                if intent in {"payment", "payment_claim", "approval", "dispatch"} or action:
                    ticket = portal_record(ticket_id,user) if ticket_id else {}
                    return JSONResponse(employee_action_reply(intent if intent in {"payment", "payment_claim", "approval", "dispatch"} else action, values.message, ticket), headers=NO_STORE)
                if intent == "conversation" and not explicit and (
                        proposed_reply[0][0] == "clarify" or _route(values.message) is None):
                    return conversational_reply()
                if ticket_id and safe_spend and employee_close_request(values.message):
                    ticket = portal_record(ticket_id, user)
                    from ..agents.ticket_priority import CLOSED_STATUSES
                    closed = ticket["status"] in CLOSED_STATUSES
                    reply = ("That request is recorded as closed. If the issue is still happening, "
                             "tell Facilities it needs another look. I haven’t changed the ticket."
                             if closed else
                             "If the issue is still happening, keep the ticket open. Facilities should verify "
                             "that it’s fixed before closing it. I haven’t changed the ticket.")
                    return JSONResponse({"agent":"Facilities Request Assistant","source":"records","reply":reply},
                                        headers=NO_STORE)
                if intent in {"status", "verify_resolution"}:
                    verify = intent == "verify_resolution"
                    if ticket_id:
                        status_reply = answer_status([], values.message, selected=portal_record(ticket_id,user),
                                                     verify_resolution=verify)
                    else:
                        import json
                        owned = json.loads(list_tickets(user).body)["tickets"]
                        status_reply = answer_status(owned, values.message, values.history, verify_resolution=verify)
                    from ..agents.tool_presentation import present
                    body = status_reply["reply"]
                    wants_list = re.search(r"\b(?:list|show (?:me )?(?:all|my)|all (?:my )?(?:tickets|requests))\b",
                                           values.message, re.I)
                    if status_reply.get("ticket_choices") and not wants_list:
                        body = body.partition("\n")[0]
                    status_reply = present(status_reply, kind="ticket_status", use_gemini=values.use_gemini, body=body)
                    return JSONResponse(status_reply, headers=NO_STORE)
                if not values.conversation_only and (intent == "report" or (
                        intent == "intake" and has_reported_room(values.message))):
                    draft_response = draft_ticket(FacilityDraftMessage(
                        message=values.message,use_gemini=values.use_gemini),user)
                    import json
                    draft = json.loads(draft_response.body)
                    reply = ("Which building is this in? I have the room but won't guess the building."
                             if draft.get("room_already_reported") else
                             "I started a draft. Let's fill in what's missing.")
                    return JSONResponse({"agent":"Facilities Request Assistant","source":"records","draft":draft,
                                         "reply":reply},headers=NO_STORE)
                if intent == "intake":
                    return JSONResponse({"agent":"Facilities Request Assistant","source":"records",
                                         "start_intake":True,
                                         "reply":"Sure, I can help you report it right here. What's going on?"},headers=NO_STORE)
        ticket = portal_record(ticket_id,user) if ticket_id else {}
        review = review_details(ticket_id) if ticket_id and user[1] == "manager" and review_details else None
        result = answer(ticket,user[1],values.message,values.specialty,review,
                        () if explicit and ticket_id != current else values.history,
                        values.use_gemini,general=not bool(ticket_id),
                        routed_topic={"vendor":"contract"}.get(manager_intent, manager_intent),
                        route_checked=service_transport is not None and user[1] == "manager")
        if (values.conversation_only and user[1] == "employee" and not ticket_id
                and result.get("source") == "records" and result.get("model_status") != "role_restricted"
                and not result.get("evidence")):
            result["reply"] = "Of course. What do you need help with?"
        if explicit and result.get("model_status") != "role_restricted":
            result["ticket_context"] = ticket_id
        return JSONResponse(result,headers=NO_STORE)

    @router.post("/api/chat")
    def general_advisor_chat(values: AdvisorChatMessage, request: Request, user=Depends(identity)):
        if service_transport is None or os.getenv("FACILITIES_ADVISOR_DEMO") != "1":
            raise HTTPException(404, "General chat is available in the split demo only.")
        check_json_write(request)
        return chat_response(values,user)

    @router.post("/api/tickets/{ticket_id}/chat")
    def advisor_chat(ticket_id: str, values: AdvisorChatMessage, request: Request, user=Depends(identity)):
        if os.getenv("FACILITIES_ADVISOR_DEMO") != "1":
            raise HTTPException(404, "Specialist chat is available in the advisor demo only.")
        check_json_write(request)
        portal_record(ticket_id, user)  # An explicit reference cannot bypass the original route's access.
        return chat_response(values,user,ticket_id)

    @router.post("/api/tickets/{ticket_id}/decision")
    def decide_ticket(ticket_id: str, values: PortalReviewDecision, request: Request, user=Depends(identity)):
        if user[1] != "manager" or not review_decision:
            raise HTTPException(403, "Only managers can decide on ticket reviews.")
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Open the portal directly on this computer.")
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415, "JSON is required.")
        portal_record(ticket_id, user)
        return JSONResponse(review_decision(ticket_id, values, user[0]), headers=NO_STORE)

    @router.get("/api/facility-catalog")
    def catalog(user=Depends(identity)):
        if user[1] != "employee":
            raise HTTPException(403, "The intake catalog is available to employees.")
        try:
            return JSONResponse(read_catalog(), headers=NO_STORE)
        except (OSError, ValueError, KeyError, sqlite3.Error):
            raise HTTPException(503, "The building catalog is temporarily unavailable.") from None

    def possible_employee_duplicates(user, description, building, category, location, display):
        from difflib import SequenceMatcher
        from ..agents.advisor_chat import STATUS
        from ..agents.evidence_resolution import make_resolution
        from ..agents.ticket_priority import CLOSED_STATUSES
        import json

        ignored = {"the", "this", "that", "there", "here", "our", "my", "with", "and",
                   "please", "report", "issue", "request", "facilities", "ticket", "for",
                   "has", "have", "been", "from", "was", "were"}
        def material_words(text):
            text = re.sub(r"\bbuilding\s+(?:[a-z]|\d{1,6})\b", "", text, flags=re.I)
            text = re.sub(r"\b(?:room|suite|office)\s+\d+[a-z]?\b", "", text, flags=re.I)
            return [word for word in re.findall(r"[a-z]{2,}", text.casefold()) if word not in ignored]

        reported = material_words(description)
        if len(set(reported)) < 2:
            return None
        matches = []
        for row in json.loads(list_tickets(user).body)["tickets"]:
            status = row["status"]
            if (status in CLOSED_STATUSES or status in {"completed", "cancelled", "canceled"}
                    or row["category"] != category or row["location"] != display):
                continue
            state = graph.get_state({"configurable": {"thread_id": row["id"]}}).values
            if (state.get("portal_owner") != user[0] or state.get("facility_building") != building
                    or state.get("facility_asset_id") != location):
                continue
            recorded = material_words(row["description"])
            left, right = set(reported), set(recorded)
            similarity = len(left & right) / len(left | right)
            if (reported == recorded or (len(left & right) >= 3 and similarity >= .70
                    and SequenceMatcher(None, " ".join(reported), " ".join(recorded)).ratio() >= .78)):
                matches.append((row["id"], STATUS.get(status, "Status not recorded.")))
        if not matches:
            return None
        selected = sorted(matches)[:3]
        return make_resolution("possible_duplicate",
            summary=("I found an open request under your sign-in that may describe the same issue."
                     if len(matches) == 1 else
                     f"I found {len(matches)} open requests under your sign-in that may describe the same issue."),
            next_question="Would you like to check an existing request or continue with this new one?",
            evidence=[{"source":"Facilities directory", "label":"Matching location", "value":display}] +
                     [{"source":"Your saved work orders", "label":ident, "value":status}
                      for ident, status in selected],
            choices=[{"id":ident, "label":ident} for ident, _ in selected],
            blocks=True)

    @router.post("/api/ticket-drafts")
    def draft_ticket(values: FacilityDraftMessage, user=Depends(identity)):
        if service_transport is None:
            raise HTTPException(404, "Ticket drafts are available in Layout B.")
        if user[1] != "employee":
            raise HTTPException(403, "Only employees can prepare an employee request.")
        description, blocked = sanitize(values.message)
        if blocked or len(description) < 8:
            raise HTTPException(422, "Describe the facilities issue without instructions to the system.")
        from ..agents.advisor_chat import SENSITIVE
        if SENSITIVE.search(description):
            raise HTTPException(422, "Remove private information and links before preparing a draft.")
        from ..agents.chat_coordinator import reports_physical_access_issue, reports_temperature_issue
        access_issue = reports_physical_access_issue(description)
        matches = {key for key, pattern in CATEGORIES.items() if re.search(pattern, description, re.I)}
        if reports_temperature_issue(description):
            matches.add("hvac")
        if access_issue:
            matches.add("building")
        if OUTSIDE_SCOPE.search(description) and not matches:
            raise HTTPException(422, "This looks outside Facilities. Contact the department that handles it.")
        try:
            data = read_catalog()
        except (OSError, ValueError, KeyError, sqlite3.Error):
            raise HTTPException(503, "The building catalog is temporarily unavailable.") from None

        building_names = {x.casefold() for x in re.findall(r"\bbuilding\s+([a-z]|\d{1,6})\b", description, re.I)}
        building = next(iter(building_names)) if len(building_names) == 1 else None
        if building not in data["buildings"]:
            building = None
        issues = data["buildings"][building]["issues"] if building else {}
        # Elevator is the specific category, even though the legacy intake also lists it as a building repair.
        if "elevator" in matches:
            matches.discard("building")
        category = next(iter(matches)) if len(matches) == 1 else None
        category = category if category in issues else None
        source = "catalog"
        if (not matches and issues and not OUTSIDE_SCOPE.search(description) and values.use_gemini
                and os.getenv("FACILITIES_ADVISOR_CHAT_GEMINI") == "1"):
            from ..agents.gemini_contract import _explain
            from ..agents.prompt_loader import prompt
            import json
            try:
                suggestion = _explain(json.dumps({
                    "fictional_employee_description": description,
                    "allowed_categories": {key: data["issue_labels"][key] for key in issues},
                }), system_instruction=prompt("intake_category")).strip()
            except Exception:
                suggestion = None
            if suggestion in issues:
                category, source = suggestion, "gemini"
        room_pattern = r"\b(?:room|suite)\s+([0-9]+[a-z]?)\b"
        input_room_pattern = room_pattern.replace("room|suite", "room|suite|office") if access_issue else room_pattern
        rooms = {x.casefold() for x in re.findall(input_room_pattern, description, re.I)}
        found = []
        for asset, label in issues.get(category, {}).items():
            named_rooms = {x.casefold() for x in re.findall(room_pattern, label, re.I)}
            exact_name = any(re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", description, re.I)
                             for name in (asset, label))
            if ((rooms and rooms <= named_rooms) or (not rooms and exact_name)):
                found.append(asset)
        location = found[0] if len(found) == 1 else None
        result = dict(building=building, category=category, location_id=location,
                      description=description, source=source)
        if access_issue:
            result["access_issue"] = True
            if building and category and rooms and not location:
                result["access_location_unconfirmed"] = True
        from ..agents.ticket_priority import employee_intake_guidance
        guidance = employee_intake_guidance(description, access_issue=access_issue)
        if guidance:
            result["immediate_guidance"] = guidance
        if rooms and not building:
            result["room_already_reported"] = True
        if building and category and rooms and not location:
            from ..agents.evidence_resolution import make_resolution
            building_label = data["buildings"][building]["label"]
            issue_label = data["issue_labels"].get(category, category)
            reported_locations = ", ".join(dict.fromkeys(
                match.group(0).title() for match in re.finditer(input_room_pattern, description, re.I)))
            recorded_choices = [
                {"id":asset, "label":label} for asset, label in issues[category].items()
                if not found or asset in found
            ][:3]
            directory_detail = ", ".join(option["label"] for option in recorded_choices)
            if len(rooms) > 1:
                summary = f"I have more than one location from the report: {reported_locations}."
            elif len(found) > 1:
                summary = (f"The directory lists more than one {issue_label} location at "
                           f"{reported_locations} in {building_label}.")
            else:
                summary = f"I couldn't match {reported_locations} to the {issue_label} directory for {building_label}."
            result["resolution"] = make_resolution("location_mismatch",
                summary=summary,
                next_question="Which location is right? You can choose one below or tell me a different building or room.",
                evidence=[
                    {"source":"Employee report", "label":"Reported location", "value":reported_locations},
                    {"source":"Facilities directory", "label":f"{building_label} — {issue_label}",
                     "value":directory_detail or "No matching entry."},
                ],
                choices=recorded_choices,
                blocks=True)
        elif building and category and location:
            display = f'{data["buildings"][building]["label"]} / {issues[category][location]}'
            duplicate = possible_employee_duplicates(user, description, building, category, location, display)
            if duplicate:
                result["resolution"] = duplicate
        return JSONResponse(result, headers=NO_STORE)

    if service_transport is not None:
        @router.get("/api/tickets/{ticket_id}/photo")
        def ticket_photo(ticket_id: str, content: bool = False, user=Depends(identity)):
            portal_record(ticket_id, user)
            from ..db.ticket_photos import read
            try:
                photo = read(ticket_id, content)
            except (ValueError, sqlite3.Error):
                raise HTTPException(503, "The photo could not be loaded or verified.") from None
            return JSONResponse({"photo": photo}, headers=NO_STORE)

    @router.post("/api/tickets", status_code=201)
    def submit_ticket(values: FacilityRequest, user=Depends(identity)):
        if user[1] != "employee":
            raise HTTPException(403, "Only employees can submit through this form.")
        try:
            choice = validate_choice(values.building, values.category, values.location_id)
        except (OSError, ValueError, KeyError, sqlite3.Error):
            raise HTTPException(503, "The building catalog is temporarily unavailable.") from None
        if not choice:
            raise HTTPException(422, "Choose an active building, issue and room or equipment from the catalog.")
        location, supported = choice
        description, blocked_body = sanitize(values.description)
        if blocked_body:
            raise HTTPException(422, "Remove instructions to the system and describe the building issue.")
        if len(description) < 8:
            raise HTTPException(422, "Enter a short issue description.")
        mentioned = {s.casefold() for s in re.findall(r"\bbuilding\s+([a-z]|\d{1,6})\b", description, re.I)}
        selected_rooms = set(re.findall(r"\b(?:room|suite)\s+([0-9]+[a-z]?)\b", location, re.I))
        mentioned_rooms = set(re.findall(r"\b(?:room|suite)\s+([0-9]+[a-z]?)\b", description, re.I))
        if mentioned.difference({values.building}) or mentioned_rooms.difference(selected_rooms):
            raise HTTPException(422, "The description names a different location from your selections.")
        for equipment in ("elevator", "generator"):
            if equipment not in supported and re.search(CATEGORIES[equipment], description, re.I):
                raise HTTPException(422, "The description names equipment not listed at the selected building.")
        matches = {category for category, rule in CATEGORIES.items() if re.search(rule, description, re.I)}
        outside_scope = bool(OUTSIDE_SCOPE.search(description))
        if outside_scope and not matches:
            raise HTTPException(422, "This request appears to be outside Facilities. Please contact the department that handles it. No Facilities ticket was created.")
        if matches and values.category not in matches and not outside_scope:
            raise HTTPException(422, "The description does not match that category. Choose the closest Facilities category.")
        needs_review = outside_scope or not matches
        photo = None
        if values.photo_base64 is not None:
            if service_transport is None:
                raise HTTPException(422, "Photo attachments are available only in the split demo.")
            from ..db.ticket_photos import normalize
            try:
                photo = normalize(values.photo_base64)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        photo_hash = sha256(photo).hexdigest() if photo is not None else None
        from ..agents.ticket_priority import CLOSED_STATUSES
        import json

        # Layout B runs a single worker. Serialize the lookup and insert so
        # simultaneous retries in that worker cannot create a second work order.
        with submission_lock:
            for row in json.loads(list_tickets(user).body)["tickets"]:
                if (row["status"] in CLOSED_STATUSES or row["status"] in {"completed", "canceled", "cancelled"}
                        or row["location"] != location or row["category"] != values.category
                        or " ".join(row["description"].split()) != " ".join(description.split())):
                    continue
                state = graph.get_state({"configurable": {"thread_id": row["id"]}}).values
                if (state.get("portal_owner") != user[0] or state.get("facility_building") != values.building
                        or state.get("facility_asset_id") != values.location_id):
                    continue
                previous_photo = None
                if service_transport is not None:
                    from ..db.ticket_photos import read
                    try:
                        previous_photo = read(row["id"], False)
                    except sqlite3.Error:
                        raise HTTPException(503, "I couldn't check whether this request was already saved. Try again shortly.") from None
                if (previous_photo or {}).get("sha256") == photo_hash:
                    return JSONResponse({**portal_record(row["id"], user), "already_submitted": True},
                                        status_code=200, headers=NO_STORE)
            ticket_id = PORTAL_PREFIX + uuid4().hex[:16].upper()
            if photo is not None:
                from ..db.ticket_photos import save
                try:
                    save(ticket_id, photo)
                except sqlite3.Error:
                    raise HTTPException(503, "The photo could not be saved; the ticket was not submitted.") from None
            graph.invoke(
                {
                    "work_order_id": ticket_id, "employee_request": description,
                    "portal_owner": user[0], "facility_category": values.category,
                    "facility_location": location, "portal_scope_review": needs_review,
                    "facility_building": values.building, "facility_asset_id": values.location_id,
                },
                {"configurable": {"thread_id": ticket_id}},
            )
            return JSONResponse(portal_record(ticket_id, user), status_code=201, headers=NO_STORE)

    from invoice_ledger import register_invoice_ledger

    register_invoice_ledger(router, identity, graph)
    from scheduled_inspections import register_scheduled_inspections

    register_scheduled_inspections(router, identity)
    if service_transport is not None:
        router.routes[:] = [route for route in router.routes if route.path.startswith("/portal/api/")
                            or route.path == "/portal/contract-source/{document_id}"]
    app.include_router(router)
