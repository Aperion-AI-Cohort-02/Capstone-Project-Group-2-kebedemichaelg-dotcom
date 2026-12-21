"""Workflow steps as plain functions: analyze -> decide -> draft -> (manager) -> execute.

Each step takes the run state and returns the keys it updates, plus a trace
entry. app/graph/workflow.py wires them into LangGraph; app/graph/engine.py
also runs them without LangGraph. The order and rules are the same in both.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from app.contracts import Clause
from app.graph.routing import (
    Recommendation,
    RunContext,
    route_invoice,
    route_message,
    route_schedule,
    route_ticket,
)
from app.guards.approvals import (
    ApprovalError,
    Decision,
    ProposedAction,
    execute_once,
    record_decision,
)
from app.guards.decisions import ALL_SITUATIONS, Effect
from app.guards.writes import FACILITIES_ADDRESS, WriteRefused, audit, perform
from app.llm import BudgetedModel, LanguageModel, ModelError
from app.specialists.contract import ContractSpecialist
from app.specialists.ticket_reply import TicketReplySpecialist

REDACTED = "[REDACTED]"


@dataclass
class Deps:
    conn: sqlite3.Connection
    model: LanguageModel
    clauses: list[Clause]
    budget: BudgetedModel | None = field(default=None, init=False)

    def for_run(self) -> tuple[TicketReplySpecialist, ContractSpecialist]:
        """Both specialists share one model with a fresh step budget for each workflow step."""
        self.budget = BudgetedModel(self.model)
        return TicketReplySpecialist(self.budget), ContractSpecialist(self.budget, self.clauses)


def _trace(node: str, **data: Any) -> dict[str, Any]:
    return {"node": node, "at": datetime.now(UTC).isoformat(timespec="seconds"), **data}


def redact(value: Any, excerpts: list[str]) -> Any:
    """Replace sensitive excerpts everywhere in a value (for traces, logs and vendor drafts)."""
    if not excerpts:
        return value
    if isinstance(value, str):
        for e in excerpts:
            value = value.replace(e, REDACTED)
        return value
    if isinstance(value, dict):
        return {k: redact(v, excerpts) for k, v in value.items() if k != "sensitive_excerpts"}
    if isinstance(value, list):
        return [redact(v, excerpts) for v in value]
    return value


def _excerpts(state: dict[str, Any]) -> list[str]:
    return (state.get("facts") or {}).get("sensitive_excerpts", [])


def _ctx(state: dict[str, Any], deps: Deps) -> RunContext:
    return RunContext.from_state(deps.conn, date.fromisoformat(state["as_of"]), state.get("context", {}))


def _record_version(deps: Deps, wo_id: str) -> int:
    row = deps.conn.execute("SELECT version FROM work_orders WHERE work_order_id = ?", (wo_id,)).fetchone()
    return row["version"] if row else 1


# --- 1. analyze: the ticket/reply specialist reads untrusted text -----------------


def analyze(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    ticket_reply, _ = deps.for_run()
    kind, record = state["input"]["type"], state["input"]["record"]
    facts, error = None, None
    try:
        if kind == "ticket":
            facts = ticket_reply.ticket_facts(record)
        elif kind == "message":
            facts = ticket_reply.message_facts(record)
    except ModelError as exc:
        error = str(exc)
    trace = _trace("analyze", input_type=kind, facts=redact(facts, (facts or {}).get("sensitive_excerpts", [])),
                   model_calls=list(deps.budget.calls), error=error)
    return {"facts": facts, "error": error, "trace": [trace]}


# --- 2. decide: code chooses the next allowed step ----------------------------------


def decide(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    _, contract = deps.for_run()
    kind, record, facts = state["input"]["type"], state["input"]["record"], state.get("facts")
    ctx = _ctx(state, deps)
    if state.get("error") or (kind in ("ticket", "message") and facts is None):
        rec = Recommendation("hold_for_review", "midway_failure",
                             rationale=[f"could not read the input safely: {state.get('error')}"])
    else:
        try:
            if kind == "ticket":
                rec = route_ticket(record, facts, ctx, contract)
            elif kind == "message":
                rec = route_message(record, facts, ctx, contract)
            elif kind == "invoice":
                rec = route_invoice(record, ctx, contract)
            else:
                rec = route_schedule(record, ctx, contract)
        except ModelError as exc:
            rec = Recommendation("hold_for_review", "midway_failure", rationale=[f"model step failed: {exc}"])
    out = rec.as_dict()
    out["options"] = [{"key": o.key, "label": o.label, "effect": o.effect.value}
                      for o in ALL_SITUATIONS[rec.decision_situation].options]
    trace = _trace("decide", recommendation=redact(out, _excerpts(state)), model_calls=list(deps.budget.calls))
    return {"recommendation": out, "trace": [trace]}


# --- 3. draft: proposed actions, one per PROCEED option the demo supports ----------

EMAIL_PURPOSE = {
    "draft_covered_service_request": ("vendor", "Request a service visit for covered work under the agreement. Ask the vendor to propose a visit time."),
    "draft_quote_request": ("vendor", "This work is outside the agreement. Ask for a written quote with scope, labor, parts and total before any work starts."),
    "redact_before_sharing": ("vendor", "Request service for the room and equipment. Share only the room, equipment and symptom."),
    "request_missing_detail": ("employee", "Ask the employee for the building, room number and, if known, the equipment."),
    "confirm_site": ("employee", "Ask the employee which building the room is in."),
    "emergency_escalation": ("internal", "Alert Facilities to follow the emergency procedure now. Do not wait for the normal queue."),
    "close_as_duplicate": ("employee", "Tell the employee their earlier ticket is already open and this copy is closed as a duplicate."),
    "link_to_existing_work_order": ("employee", "Tell the employee their report is linked to the open work order for the same fault and they will get updates."),
    "handle_in_house": ("internal", "Assign this fix to Facilities staff."),
    "present_quote_for_approval": ("vendor", "Authorize the quoted amount exactly. Say the visit time is not confirmed yet and ask the vendor to confirm a time."),
    "present_time_for_confirmation": ("vendor", "Confirm the proposed visit time."),
    "request_reapproval": ("vendor", "Approve the new visit time and the added work at the stated price."),
}
RECORD_ONLY = {"create_scheduled_work_order", "open_linked_ticket", "close_duplicate_invoice", "skip_duplicate_schedule"}


def _first_proceed(situation: str) -> str | None:
    return next((o.key for o in ALL_SITUATIONS[situation].options if o.effect is Effect.PROCEED), None)


def _recipient(state: dict[str, Any], deps: Deps, audience: str) -> str:
    record, kind = state["input"]["record"], state["input"]["type"]
    if audience == "internal":
        return FACILITIES_ADDRESS
    if audience == "employee":
        return f"{record['submitted_by']}@meridianplaza.example"
    if kind == "message":
        return record["sender"]  # already verified against the directory by routing
    row = deps.conn.execute(
        "SELECT c.email FROM vendor_contacts c JOIN contract_clauses k ON k.vendor_id = c.vendor_id"
        " WHERE k.site_id = ? ORDER BY (c.email LIKE 'service@%') DESC, c.email LIMIT 1", (record.get("site_id") or "MP",)).fetchone()
    return row["email"]


def draft(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    ticket_reply, _ = deps.for_run()
    rec, wo_id = state["recommendation"], state["work_order_id"]
    action, situation = rec["next_action"], rec["decision_situation"]
    record, version = state["input"]["record"], _record_version(deps, wo_id)
    excerpts = _excerpts(state)
    proposals: dict[str, dict[str, Any]] = {}

    def add(option: str, action_type: str, recipient: str | None, payload: dict[str, Any]) -> None:
        proposals[option] = {"action_type": action_type, "work_order_id": wo_id, "record_version": version,
                             "situation": situation, "option": option, "recipient": recipient, "payload": payload}

    error = None
    option = _first_proceed(situation)
    if action in EMAIL_PURPOSE and option:
        audience, purpose = EMAIL_PURPOSE[action]
        verified = {
            "work_order_id": wo_id,
            "input": redact(record, excerpts) if audience != "internal" else record,
            "facts": redact(state.get("facts"), excerpts),
            "contract_citations": rec["citations"],
            "reason": redact(rec["rationale"], excerpts),
        }
        if audience == "employee":
            verified["facts"] = {"symptom": (state.get("facts") or {}).get("symptom")}
            verified.pop("contract_citations")
        try:
            d = ticket_reply.draft(purpose=purpose, audience=audience, facts=verified)
            add(option, "send_email", _recipient(state, deps, audience),
                {"audience": audience, "subject": d.subject, "body": redact(d.body, excerpts),
                 "thread_id": record.get("thread_id")})
        except ModelError as exc:
            error = f"draft failed: {exc}"
    elif action in RECORD_ONLY and option:
        add(option, "record", None, {"next_action": action, "evidence": rec["rationale"]})
    elif action == "propose_posting":
        add("approve_posting", "post_invoice", None, {"invoice": record})
    elif action == "invoice_mismatch_review":
        add("approve_revised_amount", "post_invoice", None,
            {"invoice": record, "revise_commitment_to": record["amount"]})
        approved = deps.conn.execute("SELECT amount FROM commitments WHERE work_order_id = ?",
                                     (record["work_order_id"],)).fetchone()
        if approved:
            add("reject_excess_post_approved", "post_invoice", None,
                {"invoice": record, "accept_amount": approved["amount"]})

    for p in proposals.values():
        p["action_fingerprint"] = ProposedAction(**{k: p[k] for k in (
            "action_type", "work_order_id", "record_version", "situation", "option", "recipient", "payload")}
        ).fingerprint()
    trace = _trace("draft", proposals=redact(proposals, excerpts), model_calls=list(deps.budget.calls), error=error)
    return {"proposals": proposals, "trace": [trace]}


def approval_request(state: dict[str, Any]) -> dict[str, Any]:
    """What the manager sees while the workflow is paused."""
    excerpts = _excerpts(state)
    return {"work_order_id": state["work_order_id"],
            "recommendation": redact(state["recommendation"], excerpts),
            "proposals": redact(state.get("proposals", {}), excerpts)}


# --- 4. execute: only after a manager decision, only through guarded writes --------


def execute(state: dict[str, Any], deps: Deps) -> dict[str, Any]:
    decision = state["decision"]
    rec, wo_id = state["recommendation"], state["work_order_id"]
    situation = rec["decision_situation"]
    option = decision.get("option")
    outcome: dict[str, Any]
    try:
        opt = ALL_SITUATIONS[situation].option(option)
    except KeyError:
        outcome = {"executed": False, "error": f"option {option!r} does not fit situation {situation!r}"}
        return {"outcome": outcome, "trace": [_trace("execute", decision=decision, outcome=outcome)]}

    try:
        if opt.effect is not Effect.PROCEED:
            record_decision(deps.conn, Decision(decision["approver_id"], wo_id, situation, option))
            with deps.conn:
                audit(deps.conn, wo_id, "decision", {"option": option, "effect": opt.effect.value})
            outcome = {"executed": False, "effect": opt.effect.value, "option": option}
        else:
            p = state.get("proposals", {}).get(option)
            if p is None:
                raise ApprovalError(f"no proposed action for {option!r} in this demo")
            action = ProposedAction(**{k: p[k] for k in (
                "action_type", "work_order_id", "record_version", "situation", "option", "recipient", "payload")})
            seen = decision.get("action_fingerprint")
            if seen and seen != action.fingerprint():
                raise ApprovalError("the manager approved a different version of this action")
            decision_id = record_decision(deps.conn, Decision(
                decision["approver_id"], wo_id, situation, option, action_fingerprint=action.fingerprint()))
            result = execute_once(deps.conn, decision_id, action, _record_version(deps, wo_id),
                                  lambda: perform(deps.conn, action))
            outcome = {"executed": True, "replayed": result.replayed, "option": option, "result": result.result}
    except (ApprovalError, WriteRefused, ValueError) as exc:
        outcome = {"executed": False, "error": str(exc), "option": option}
    return {"outcome": outcome, "trace": [_trace("execute", decision=decision, outcome=outcome)]}


PIPELINE = (analyze, decide, draft)
