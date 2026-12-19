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

    def sign_out(self):
        return self._call("POST", "/portal/api/session/logout", payload={})

    def identity(self):
        return self._call("GET", "/portal/api/session")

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

    def tickets(self):
        return self._call("GET", "/portal/api/tickets")["tickets"]

    def ticket(self, ticket_id):
        return self._call("GET", "/portal/api/tickets/" + _segment(ticket_id))

    def catalog(self):
        return self._call("GET", "/portal/api/facility-catalog")

    def draft_ticket(self, message, use_gemini):
        return self._call("POST", "/portal/api/ticket-drafts",
                          payload={"message": message, "use_gemini": use_gemini})

    def submit_ticket(self, building, category, location_id, description, photo=None):
        payload = dict(building=building, category=category, location_id=location_id, description=description)
        if photo is not None:
            from base64 import b64encode
            payload["photo_base64"] = b64encode(photo).decode("ascii")
        return self._call("POST", "/portal/api/tickets", payload=payload)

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
