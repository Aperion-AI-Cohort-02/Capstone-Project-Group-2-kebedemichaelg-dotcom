"""Local-only Facilities intake. Demo identities are never selected by the browser."""
import os
import re
import sqlite3
from pathlib import Path
from typing import Literal
from hashlib import sha256
from hmac import digest
from secrets import compare_digest, token_bytes, token_urlsafe
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field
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


class FacilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    building: str = Field(min_length=1, max_length=20)
    category: str = Field(min_length=1, max_length=30)
    location_id: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=8, max_length=2000)


class PortalReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "flag", "clear_flag"]
    revision: str = Field(min_length=1, max_length=128)
    reason: str = Field(default="", max_length=500)


def register_role_portal(app, graph, status_of, sanitize, load_env, *, review_details=None, review_decision=None):
    router = APIRouter(prefix="/portal")
    basic = HTTPBasic(auto_error=False)

    session_cookie = "facilities_portal_session"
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
            acct = accounts().get(username)
            if not acct or acct[0] != role or not compare_digest(signature, fingerprint(acct[1])):
                with session_lock:
                    sessions.pop(key, None)
                raise HTTPException(401, "Sign in to the Facilities portal.", headers=NO_STORE)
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
        return FileResponse(Path(__file__).with_name("role_login.html"), headers=NO_STORE)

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
            acct = accounts().get(username.strip())
            saved = acct[1] if acct else "not-a-configured-account"
            matched = compare_digest(password.encode(), saved.encode())
        else:
            acct, matched = None, False
        if not acct or not matched or role != acct[0]:
            with session_lock:
                failures.append(now)
            raise HTTPException(401, "The role, username, or password is incorrect.", headers=NO_STORE)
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

    @router.post("/api/session/logout")
    def sign_out(request: Request):
        check_json_write(request)
        with session_lock:
            sessions.pop(cookie_key(request), None)
        result = JSONResponse({"signed_out":True}, headers=NO_STORE)
        result.delete_cookie(session_cookie, path="/portal", samesite="strict", httponly=True)
        return result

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
        record = {
            "id": ticket_id, "category": state["facility_category"],
            "location": state["facility_location"], "description": state["employee_request"],
            "status": status, "specialist": state.get("assigned_specialist"),
        }
        if user[1] == "manager":
            record.update(owner=owner, routing_reason=state.get("routing_reason"))
        return record

    @router.get("", include_in_schema=False)
    def page(request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)):
        try:
            identity(request, credentials)
        except HTTPException as exc:
            if form_mode() and exc.status_code == 401:
                return RedirectResponse("/portal/login", status_code=303, headers=NO_STORE)
            raise
        return FileResponse(Path(__file__).with_name("role_portal.html"), headers=NO_STORE)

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

    @router.get("/api/tickets/{ticket_id}")
    def read_ticket(ticket_id: str, user=Depends(identity)):
        record = portal_record(ticket_id, user)
        if user[1] == "manager" and review_details:
            record["review"] = review_details(ticket_id)
        return JSONResponse(record, headers=NO_STORE)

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
        ticket_id = PORTAL_PREFIX + uuid4().hex[:16].upper()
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
    app.include_router(router)
