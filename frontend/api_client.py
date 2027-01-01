"""The only frontend module allowed to communicate with FastAPI."""
from __future__ import annotations

import os
from urllib.parse import quote, urlsplit

import requests


class APIError(RuntimeError):
    def __init__(self, status: int, detail: str):
        self.status = status
        super().__init__(detail)


def _segment(identifier: str) -> str:
    return quote(str(identifier), safe="")


class APIClient:
    """One instance per Streamlit session, never a shared or cached client."""

    def __init__(self):
        self._base = os.getenv("FACILITIES_API_URL", "http://127.0.0.1:8001").rstrip("/")
        key = os.getenv("FACILITIES_FRONTEND_KEY", "")
        target = urlsplit(self._base)
        if (not key or target.scheme not in {"http", "https"} or not target.hostname
                or target.username or target.password or target.path or target.query or target.fragment):
            raise APIError(0, "The frontend connection to Facilities API is not configured.")
        self._session = requests.Session()
        self._session.trust_env = False
        self._session.headers.update({"X-Facilities-Frontend-Key": key})

    def close(self):
        self._session.cookies.clear()
        self._session.close()

    def _call(self, method, path, *, payload=None, params=None, pdf=False):
        try:
            with self._session.request(
                method, self._base + path, json=payload, params=params,
                timeout=(3, 28), allow_redirects=False, stream=pdf,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise APIError(response.status_code, "Unexpected response from Facilities API.")
                if not response.ok:
                    try:
                        detail = response.json().get("detail")
                    except (ValueError, AttributeError):
                        detail = None
                    raise APIError(
                        response.status_code,
                        detail[:400] if isinstance(detail, str) else "The backend rejected this request.",
                    )
                if pdf:
                    if response.headers.get("Content-Type", "").split(";")[0] != "application/pdf":
                        raise APIError(502, "The selected document is not a PDF.")
                    output = bytearray()
                    for chunk in response.iter_content(65536):
                        output.extend(chunk)
                        if len(output) > 5 * 1024 * 1024:
                            raise APIError(502, "The selected PDF is too large.")
                    if not output.startswith(b"%PDF-"):
                        raise APIError(502, "The PDF could not be verified.")
                    return bytes(output)
                return response.json()
        except (requests.RequestException, ValueError) as exc:
            raise APIError(0, "Facilities API did not respond. Check the saved state before retrying a write.") from exc

    def sign_in(self, username, password):
        return self._call("POST", "/portal/api/session", payload={"username": username, "password": password})

    def activate_staff(self, code, password):
        return self._call("POST", "/portal/api/session/activate", payload={"code": code, "password": password})

    def invite_staff(self, username, role, reason):
        return self._call("POST", "/portal/api/admin/staff-invites",
                          payload={"username": username, "role": role, "reason": reason})

    def access_requests(self):
        return self._call("GET", "/portal/api/access-requests")

    def request_access(self, payload):
        return self._call("POST", "/portal/api/access-requests", payload=payload)

    def decide_access(self, request_id, role, approve, reason):
        return self._call("POST", f"/portal/api/access-requests/{_segment(request_id)}/{_segment(role)}",
                          payload={"approve":approve,"reason":reason})

    def access_audit(self):
        return self._call("GET", "/portal/api/admin/access-audit")["events"]

    def issue_recovery(self, username, revision, reason):
        return self._call("POST", "/portal/api/admin/recovery",
                          payload={"username":username,"revision":revision,"reason":reason})

    def recover_password(self, code, password):
        return self._call("POST", "/portal/api/session/recover",payload={"code":code,"password":password})

    def sign_out(self):
        return self._call("POST", "/portal/api/session/logout", payload={})

    def identity(self):
        return self._call("GET", "/portal/api/session")

    def ticket_notices(self):
        return self._call("GET", "/portal/api/ticket-notices")["notices"]

    def acknowledge_ticket_alert(self, ticket_id):
        return self._call("POST", f"/portal/api/tickets/{_segment(ticket_id)}/acknowledge-alert", payload={})

    def chat_memory(self):
        return self._call("GET", "/portal/api/employee/chat-memory")

    def save_chat_memory(self, revision, messages, draft, waiting):
        return self._call("PUT", "/portal/api/employee/chat-memory",
                          payload={"revision": revision, "messages": messages, "draft": draft, "waiting": waiting})

    def user_access(self):
        return self._call("GET", "/portal/api/admin/user-access")

    def change_user_access(self, username, active, revision, reason):
        return self._call("POST", "/portal/api/admin/user-access",
                          payload={"username": username, "active": active, "revision": revision, "reason": reason})

    def vendor_proposals(self):
        return self._call("GET", "/portal/api/vendor-proposals")["proposals"]

    def analyze_vendor_proposal(self, proposal_id, use_gemini=False):
        return self._call("POST", "/portal/api/vendor-proposals/" + _segment(proposal_id) + "/evidence",
                          payload={"use_gemini": use_gemini})

    def vendor_proposal_review(self, proposal_id):
        return self._call("GET", "/portal/api/vendor-proposals/" + _segment(proposal_id) + "/review")

    def save_vendor_proposal_review(self, proposal_id, revision, action, comment):
        return self._call("POST", "/portal/api/vendor-proposals/" + _segment(proposal_id) + "/review",
                          payload={"revision": revision, "action": action, "comment": comment})

    def recommend_vendor_draft(self, proposal_id, revision, reason, confirmed):
        return self._call("POST", "/portal/api/vendor-proposals/" + _segment(proposal_id) + "/draft-recommendation",
                          payload={"revision": revision, "reason": reason, "confirmed": confirmed})

    def approve_vendor_draft(self, proposal_id, revision, reason, confirmed):
        return self._call("POST", "/portal/api/vendor-proposals/" + _segment(proposal_id) + "/draft-approval",
                          payload={"revision": revision, "reason": reason, "confirmed": confirmed})

    def vendor_proposal_reply_preview(self, proposal_id):
        return self._call("GET", "/portal/api/vendor-proposals/" + _segment(proposal_id) + "/reply-preview")

    def vendor_proposal_pdf(self, proposal_id):
        return self._call("GET", "/portal/api/vendor-proposals/" + _segment(proposal_id) + "/pdf", pdf=True)

    def offline_vendor_contacts(self):
        return self._call("GET", "/portal/api/admin/vendor-intake-access")["contacts"]

    def offline_vendor_contact_change(self, payload):
        return self._call("POST", "/portal/api/admin/vendor-intake-access", payload=payload)

    def offline_payment_references(self):
        return self._call("GET","/portal/api/admin/vendor-payment-references")["references"]

    def offline_payment_reference_review(self,payload):
        return self._call("POST","/portal/api/admin/vendor-payment-references",payload=payload)

    def offline_vendor_bind_options(self):
        return self._call("GET", "/portal/api/vendor-intake/bind-options")["contacts"]

    def offline_vendor_bind(self, payload):
        return self._call("POST", "/portal/api/vendor-intake/threads", payload=payload)

    def offline_vendor_messages(self):
        return self._call("GET", "/portal/api/vendor-intake")

    def offline_vendor_document(self, message_id):
        return self._call("GET", "/portal/api/vendor-intake/" + _segment(message_id) + "/document", pdf=True)

    def offline_vendor_draft(self, message_id, payload):
        return self._call("POST", "/portal/api/vendor-intake/" + _segment(message_id) + "/draft", payload=payload)

    def offline_vendor_decision(self, message_id, payload):
        return self._call("POST", "/portal/api/vendor-intake/" + _segment(message_id) + "/decision", payload=payload)

    def offline_vendor_queue_action(self, message_id, payload):
        return self._call("POST", "/portal/api/vendor-intake/" + _segment(message_id) + "/queue-action", payload=payload)

    def offline_vendor_revoke(self, message_id, payload):
        return self._call("POST", "/portal/api/vendor-intake/" + _segment(message_id) + "/revoke", payload=payload)

    def offline_vendor_outbox(self):
        return self._call("GET", "/portal/api/vendor-intake/outbox")["actions"]

    def offline_vendor_simulate(self, action_id, payload):
        return self._call("POST", "/portal/api/vendor-intake/outbox/" + _segment(action_id) + "/simulate", payload=payload)

    def offline_vendor_reconcile(self, action_id, payload):
        return self._call("POST", "/portal/api/vendor-intake/outbox/" + _segment(action_id) + "/reconcile", payload=payload)


    def ticket_visits(self,ticket_id):
        return self._call("GET","/portal/api/tickets/"+_segment(ticket_id)+"/visits")

    def propose_ticket_visit(self,ticket_id,payload):
        return self._call("POST","/portal/api/tickets/"+_segment(ticket_id)+"/visits/propose",payload=payload)

    def confirm_ticket_visit(self,ticket_id,payload):
        return self._call("POST","/portal/api/tickets/"+_segment(ticket_id)+"/visits/confirm",payload=payload)

    def offline_schedule(self):
        return self._call("GET", "/portal/api/offline-schedule")

    def offline_schedule_register(self, payload):
        return self._call("POST", "/portal/api/offline-schedule/register", payload=payload)

    def offline_schedule_update(self, job_id, payload):
        return self._call("POST", "/portal/api/offline-schedule/" + _segment(job_id) + "/update", payload=payload)

    def offline_schedule_reminder(self, job_id, payload):
        return self._call("POST", "/portal/api/offline-schedule/" + _segment(job_id) + "/reminder", payload=payload)

    def offline_invoice_forecast(self,months,category):
        return self._call("GET","/portal/api/offline-invoices/forecast",params={"months":months,"category":category})

    def offline_invoice_followups(self):
        return self._call("GET","/portal/api/offline-invoices/followups")["followups"]

    def offline_invoice_followups_refresh(self,payload):
        return self._call("POST","/portal/api/offline-invoices/followups/refresh",payload=payload)

    def offline_invoice_finance_request(self,key,payload):
        return self._call("POST","/portal/api/offline-invoices/"+_segment(key)+"/finance-request",payload=payload)

    def offline_finance_queue(self):
        return self._call("GET","/portal/api/offline-finance")["requests"]

    def offline_finance_source(self,key,revision,kind):
        return self._call("GET","/portal/api/offline-finance/"+_segment(key)+"/source/"+_segment(kind),params={"revision":revision},pdf=True)

    def offline_finance_classify(self,key,payload):
        return self._call("POST","/portal/api/offline-finance/"+_segment(key)+"/classify",payload=payload)

    def offline_invoice_ledger(self):
        return self._call("GET", "/portal/api/offline-invoices")

    def offline_invoice_register(self, payload):
        return self._call("POST", "/portal/api/offline-invoices/register", payload=payload)

    def offline_invoice_review(self, invoice_key, payload):
        return self._call("POST", "/portal/api/offline-invoices/" + _segment(invoice_key) + "/review", payload=payload)

    def offline_invoice_post(self, invoice_key, payload):
        return self._call("POST", "/portal/api/offline-invoices/" + _segment(invoice_key) + "/post", payload=payload)

    def offline_invoice_audit(self):
        return self._call("GET", "/portal/api/offline-invoices/audit")

    def offline_invoice_audit_verify(self, sequence, tail_hash):
        return self._call("POST", "/portal/api/offline-invoices/audit/verify", payload={"sequence":sequence,"tail_hash":tail_hash})


    def tickets(self):
        return self._call("GET", "/portal/api/tickets")["tickets"]

    def ticket(self, ticket_id):
        return self._call("GET", "/portal/api/tickets/" + _segment(ticket_id))

    def catalog(self):
        return self._call("GET", "/portal/api/facility-catalog")

    def draft_ticket(self, message, use_gemini):
        return self._call("POST", "/portal/api/ticket-drafts",
                          payload={"message": message, "use_gemini": use_gemini})

    def interpret_draft_turn(self, draft, message):
        return self._call("POST", "/portal/api/ticket-drafts/turn",
                          payload={"draft": draft, "message": message})

    def submit_ticket(self, building, category, location_id, description, photo=None, *, draft_revision=None,request_id=None):
        payload = dict(building=building, category=category, location_id=location_id, description=description)
        if draft_revision is not None:
            payload["draft_revision"] = draft_revision
        if request_id is not None:
            payload["request_id"] = request_id
        if photo is not None:
            from base64 import b64encode
            payload["photo_base64"] = b64encode(photo).decode("ascii")
        return self._call("POST", "/portal/api/tickets", payload=payload)

    def audit_checkpoint(self):
        return self._call("GET","/portal/api/audit/checkpoint")

    def audit_verify(self,payload):
        return self._call("POST","/portal/api/audit/verify",payload=payload)

    def audit_ticket(self,ticket):
        return self._call("GET","/portal/api/audit/tickets/"+_segment(ticket))

    def audit_correction(self,ticket,payload):
        return self._call("POST","/portal/api/audit/tickets/"+_segment(ticket)+"/correction",payload=payload)

    def audit_correction_decision(self,ticket,ident,payload):
        return self._call("POST","/portal/api/audit/tickets/"+_segment(ticket)+"/correction/"+_segment(ident)+"/decision",payload=payload)

    def ticket_relationships(self):
        return self._call("GET","/portal/api/ticket-relationships")

    def ticket_relationship_decision(self,payload):
        return self._call("POST","/portal/api/ticket-relationships/decision",payload=payload)

    def ticket_photo(self, ticket_id, *, content=False):
        return self._call("GET", "/portal/api/tickets/" + _segment(ticket_id) + "/photo",
                          params={"content": content})["photo"]

    def ask(self, ticket_id, message, specialty, use_gemini, history, conversation_only=False, *, conversation=(), analytics_context=None):
        path = "/portal/api/chat" if ticket_id is None else "/portal/api/tickets/" + _segment(ticket_id) + "/chat"
        return self._call("POST", path, payload=dict(
            message=message, specialty=specialty, use_gemini=use_gemini, history=history,
            **({"conversation_only": True} if conversation_only else {}),
            **({"conversation": conversation} if conversation else {}),
            **({"analytics_context": analytics_context} if analytics_context else {})))

    def ticket_decision(self, ticket_id, action, revision, reason):
        return self._call("POST", "/portal/api/tickets/" + _segment(ticket_id) + "/decision",
                          payload=dict(action=action, revision=revision, reason=reason))

    def ticket_lifecycle(self, ticket_id, action, revision, *, reason="", resolved=None, evidence_ref=None, summary=None):
        payload = dict(action=action, revision=revision, reason=reason, confirmed=True)
        if resolved is not None:
            payload.update(resolved=resolved, evidence_ref=evidence_ref, summary=summary)
        return self._call("POST", "/portal/api/tickets/" + _segment(ticket_id) + "/lifecycle", payload=payload)

    def service_report(self, ticket_id):
        return self._call("GET","/portal/api/tickets/"+_segment(ticket_id)+"/service-report")["report"]

    def submit_service_report(self, ticket_id, completed_on, visit_ref, summary):
        return self._call("POST","/portal/api/tickets/"+_segment(ticket_id)+"/service-report",
                          payload=dict(completed_on=completed_on,visit_ref=visit_ref,summary=summary))

    def verify_service_report(self, ticket_id, report_id):
        return self._call("POST","/portal/api/tickets/"+_segment(ticket_id)+"/service-report/verify",
                          payload={"report_id":report_id})

    def metrics(self):
        return self._call("GET", "/portal/api/metrics")

    def contracts(self):
        return self._call("GET", "/portal/api/contracts")["contracts"]

    def contract_pdf(self, document_id):
        return self._call("GET", "/portal/contract-source/" + _segment(document_id), pdf=True)

    def invoice_ledger(self, invoice=None):
        return self._call("GET", "/portal/api/invoice-ledger", params={"invoice": invoice} if invoice else None)

    def invoice_decision(self, invoice, action, revision, reason, work_verified_for_demo):
        return self._call("POST", "/portal/api/invoice-ledger/" + _segment(invoice) + "/decision",
                          payload=dict(action=action, revision=revision, reason=reason,
                                       work_verified_for_demo=work_verified_for_demo))

    def inspections(self):
        return self._call("GET", "/portal/api/inspections")

    def inspection_schedules(self, today):
        return self._call("GET", "/portal/api/inspections/schedules", params={"today": today})["schedules"]

    def run_inspections(self, today, schedule_id):
        return self._call("POST", "/portal/api/inspections/run", payload=dict(today=today, schedule_id=schedule_id))

    def inspection_decision(self, job_id, today, decision, note):
        return self._call("POST", "/portal/api/inspections/" + _segment(job_id),
                          payload=dict(today=today, decision=decision, note=note))
