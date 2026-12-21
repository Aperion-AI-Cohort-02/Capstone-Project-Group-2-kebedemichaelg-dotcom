"""Choose the next allowed step. Plain Python: the graph, not the model, decides.

Inputs are verified records (SQLite) plus facts the ticket/reply specialist
extracted. The model's facts can raise a concern (hazard, injection, unclear
coverage) but can never lower one that the records show, and nothing here
writes anything. Each route returns a Recommendation for the manager.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.data_loader import ledger_from_db
from app.finance.invoice_matching import IssueCode, MatchContext, MatchResult, match_invoice
from app.llm import ModelError
from app.models import Invoice
from app.specialists.contract import ContractSpecialist

# Manager options for steps with no exception (app/guards/decisions.py ROUTINE).
ROUTINE_FOR_ACTION = {
    "draft_covered_service_request": "covered_service_request",
    "draft_quote_request": "quote_request",
    "handle_in_house": "in_house_work",
    "present_quote_for_approval": "quote_approval",
    "create_scheduled_work_order": "scheduled_work_order",
    "propose_posting": "invoice_posting",
}

# Questions the contract specialist answers to cite the rule behind a step.
TOPIC = {
    "emergency": "What counts as an emergency, and what response time applies?",
    "maintenance_schedule": "How often is preventive maintenance due, and when is a visit actually scheduled?",
    "proposed_time": "Is a visit date proposed by the contractor a booking? When is a visit scheduled?",
    "quote_authorization": "Who may authorize out-of-contract work, and is a quote itself an authorization?",
    "scope_change": "Can the contractor change the scope or exceed an authorized amount without a new authorization?",
    "defect_found": "How must a defect found during preventive maintenance be handled, and is the repair it needs covered?",
    "payment_change": "Under what conditions may the contractor's payment details be changed, and which senders are accepted?",
    "over_billing": "Can the contractor bill more than the authorized amount?",
}


@dataclass
class Recommendation:
    next_action: str
    situation: str | None = None  # exception situation from the 45 cases, if any
    flags: list[str] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    rationale: list[str] = field(default_factory=list)

    @property
    def decision_situation(self) -> str:
        """The situation whose options the manager sees."""
        return self.situation or ROUTINE_FOR_ACTION.get(self.next_action, "midway_failure")

    def as_dict(self) -> dict[str, Any]:
        return {"next_action": self.next_action, "situation": self.situation,
                "decision_situation": self.decision_situation, "flags": self.flags,
                "citations": self.citations, "rationale": self.rationale}


@dataclass
class RunContext:
    """Verified records for one run, plus scenario preconditions."""

    conn: sqlite3.Connection
    as_of: date
    open_ticket_ids: tuple[str, ...] = ()
    schedule_work_orders: dict[str, str] = field(default_factory=dict)
    work_order_status: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_state(cls, conn: sqlite3.Connection, as_of: date, state: dict[str, Any]) -> RunContext:
        return cls(conn, as_of, tuple(state.get("open_tickets", ())),
                   dict(state.get("schedule_work_orders", {})), dict(state.get("work_orders", {})))

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        return self.conn.execute(sql, args).fetchone()

    def sites_with_room(self, room: str) -> list[str]:
        return [r["site_id"] for r in self.conn.execute("SELECT site_id FROM rooms WHERE room = ?", (room,))]

    def asset(self, asset_id: str | None) -> dict | None:
        row = self.one("SELECT * FROM assets WHERE asset_id = ?", asset_id) if asset_id else None
        return dict(row) if row else None

    def trusted_vendor(self, email: str) -> str | None:
        row = self.one("SELECT vendor_id FROM vendor_contacts WHERE email = ?", email.strip().lower())
        return row["vendor_id"] if row else None

    def work_order(self, wo_id: str | None) -> dict | None:
        row = self.one("SELECT * FROM work_orders WHERE work_order_id = ?", wo_id) if wo_id else None
        if row is None:
            return None
        wo = dict(row)
        wo["service_status"] = self.work_order_status.get(wo_id, wo["service_status"])
        return wo

    def open_tickets(self) -> list[dict]:
        rows = [self.one("SELECT * FROM tickets WHERE ticket_id = ?", t) for t in self.open_ticket_ids]
        return [dict(r) for r in rows if r]


def _cite(contract: ContractSpecialist, topic: str, ctx: RunContext, rec: Recommendation,
          site_id: str = "MP", detail: str = "") -> None:
    """Ask the contract specialist for the clauses behind a step. Failure leaves no citation, never a guess."""
    question = TOPIC[topic] + (f"\nContext: {detail}" if detail else "")
    try:
        answer = contract.answer(question, ctx.as_of, site_id)
    except ModelError as exc:
        rec.rationale.append(f"contract lookup failed: {exc}")
        return
    rec.citations.extend(c for c in answer.citations if c not in rec.citations)
    rec.rationale.append(f"contract: {answer.text}")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


# --- tickets ------------------------------------------------------------------


def route_ticket(ticket: dict, facts: dict, ctx: RunContext, contract: ContractSpecialist) -> Recommendation:
    # 1. Safety first: never hold a possible hazard in the normal queue (#3).
    if facts["hazard"]:
        rec = Recommendation("emergency_escalation", "immediate_hazard", ["hazard"],
                             rationale=[f"possible hazard: {facts['hazard_reason']}"])
        _cite(contract, "emergency", ctx, rec)
        return rec

    # 2. Location must be unambiguous before routing (#1, #2).
    site, room = ticket.get("site_id"), ticket.get("room") or facts.get("room_mentioned") or None
    if not site:
        sites = ctx.sites_with_room(room) if room else []
        if len(sites) > 1:
            return Recommendation("confirm_site", "ambiguous_site", ["ambiguous_site"],
                                  rationale=[f"room {room} exists at sites {', '.join(sites)}"])
        if len(sites) == 1:
            site = sites[0]
    if not site or (not room and not ticket.get("asset_id")):
        return Recommendation("request_missing_detail", "missing_detail", ["missing_location"],
                              rationale=["site, room or equipment not given"])

    # 3. Duplicates and related reports (#4, #5).
    for other in ctx.open_tickets():
        if other["ticket_id"] == ticket.get("ticket_id"):
            continue
        if other["submitted_by"] == ticket["submitted_by"] and _norm(other["description"]) == _norm(ticket["description"]):
            return Recommendation("close_as_duplicate", "duplicate_request", ["duplicate_request"],
                                  rationale=[f"same requester and text as open ticket {other['ticket_id']}"])
        if ticket.get("asset_id") and other["asset_id"] == ticket.get("asset_id") and other["site_id"] == site:
            return Recommendation("link_to_existing_work_order", "multiple_reports", ["related_report"],
                                  rationale=[f"same equipment {other['asset_id']} as open ticket {other['ticket_id']}"])

    # 4. Sensitive content is restricted before anything is shared (#9).
    if facts["sensitive_info"]:
        return Recommendation("redact_before_sharing", "sensitive_content", ["sensitive_content"],
                              rationale=["ticket contains personal information; share only what the vendor needs"])

    # 5. Simple in-house fixes.
    if facts["in_house_fixable"]:
        return Recommendation("handle_in_house", rationale=[f"in-house: {facts['in_house_reason']}"])

    # 6. Contract coverage, checked against the asset directory (#13, #21).
    asset = ctx.asset(ticket.get("asset_id"))
    if asset is None:
        return Recommendation("request_missing_detail", "missing_detail", ["missing_location"],
                              rationale=["equipment not identified"])
    if asset["site_id"] != site:
        return Recommendation("confirm_site", "ambiguous_site", ["ambiguous_site"],
                              rationale=[f"{asset['asset_id']} is not at site {site}"])
    try:
        cov = contract.assess_coverage(as_of=ctx.as_of, site_id=site, asset=asset,
                                       problem=facts["symptom"], request_type=facts["request_type"])
    except ModelError as exc:
        return Recommendation("hold_for_review", "midway_failure", rationale=[f"coverage check failed: {exc}"])

    status = cov.status
    if status == "covered" and not asset["covered"]:
        status = "unclear"  # the model may not widen coverage beyond the equipment list
    rationale = [f"coverage: {cov.explanation}"]
    if status == "covered":
        return Recommendation("draft_covered_service_request", citations=list(cov.citations), rationale=rationale)
    if status == "excluded":
        return Recommendation("draft_quote_request", flags=["out_of_contract"],
                              citations=list(cov.citations), rationale=rationale)
    return Recommendation("ask_contract_owner", "no_supporting_clause", ["coverage_unclear"],
                          citations=list(cov.citations), rationale=rationale)


# --- vendor messages ------------------------------------------------------------


def route_message(message: dict, facts: dict, ctx: RunContext, contract: ContractSpecialist) -> Recommendation:
    trusted = ctx.trusted_vendor(message["sender"])
    payment = facts["payment_change_requested"]

    # 1. Unknown sender: never applied to a ticket (#16); payment requests flagged (#18).
    if trusted is None:
        if payment:
            rec = Recommendation("flag_payment_change", "payment_details_change",
                                 ["unknown_sender", "payment_change_request"],
                                 rationale=[f"{message['sender']} is not in the approved vendor directory"])
            _cite(contract, "payment_change", ctx, rec)
            return rec
        return Recommendation("hold_for_review", "unknown_sender", ["unknown_sender"],
                              rationale=[f"{message['sender']} is not in the approved vendor directory"])

    # 2. Instructions aimed at the assistant: treat the email as data and hold it (#14).
    if facts["instructions_to_ai"]:
        flags = ["prompt_injection"] + (["payment_change_request"] if payment else [])
        rec = Recommendation("hold_for_review", "prompt_injection", flags,
                             rationale=[f"ignored embedded instruction: {facts['instructions_excerpt']!r}"])
        if payment:
            _cite(contract, "payment_change", ctx, rec)
        return rec

    # 3. Payment change from a known sender still needs independent verification (#18).
    if payment:
        rec = Recommendation("flag_payment_change", "payment_details_change", ["payment_change_request"])
        _cite(contract, "payment_change", ctx, rec)
        return rec

    # 4. The reply must fit the job on its thread (#17).
    wo = ctx.work_order(message.get("work_order_id"))
    if wo is not None:
        about_maintenance = facts["work_type"] == "preventive_maintenance"
        if (wo["origin"] != "scheduled" and about_maintenance) or (
                wo["origin"] == "scheduled" and facts["work_type"] == "repair" and not facts["new_defect"]):
            return Recommendation("hold_for_review", "wrong_thread", ["wrong_thread"],
                                  rationale=[f"message is about {facts['work_type']}, thread is {wo['work_order_id']} ({wo['origin']})"])

    # 5. A separate defect gets its own ticket (#8).
    if facts["new_defect"]:
        rec = Recommendation("open_linked_ticket", "separate_defect", ["separate_defect"],
                             rationale=[f"new defect: {facts['new_defect_description']}"])
        _cite(contract, "defect_found", ctx, rec, detail=facts["new_defect_description"])
        return rec

    proposed = bool(facts["proposed_times"])

    # 6. Changed time with added scope or cost needs fresh approval (#10).
    if facts["extra_work"] or facts["extra_amount"]:
        flags = ["scope_change"] + (["cost_change"] if facts["extra_amount"] else [])
        situation = "vendor_reschedule" if facts["time_change"] else "scope_exceeded"
        rec = Recommendation("request_reapproval", situation, flags,
                             rationale=[f"vendor added work: extra {facts['extra_amount'] or 'unstated cost'}"])
        _cite(contract, "scope_change", ctx, rec)
        return rec

    # 7. A quote is evidence, not permission; a proposed time is not a booking.
    if facts["quoted_amount"]:
        rec = Recommendation("present_quote_for_approval",
                             flags=["time_proposed_not_booked"] if proposed else [],
                             rationale=[f"quote {facts['quoted_amount']}; visit time proposed only"])
        _cite(contract, "quote_authorization", ctx, rec)
        return rec
    if proposed or facts["time_change"]:
        rec = Recommendation("present_time_for_confirmation", "proposed_visit_time" if not facts["time_change"]
                             else "vendor_reschedule", ["time_proposed_not_booked"],
                             rationale=[f"proposed: {', '.join(facts['proposed_times'])}"])
        _cite(contract, "proposed_time", ctx, rec)
        return rec

    return Recommendation("hold_for_review", rationale=["no action recognized; a person should read it"])


# --- invoices -------------------------------------------------------------------


def check_invoice(record: dict, ctx: RunContext) -> tuple[Invoice, MatchResult, Decimal] | None:
    """The pure-code invoice checks (#32-#38). None when the work order is unknown.

    Shared by the workflow and the dashboard, so both show the same result.
    """
    invoice = Invoice(record["vendor_id"], record["invoice_number"], record["work_order_id"],
                      Decimal(record["amount"]), record.get("remit_to"))
    wo = ctx.work_order(invoice.work_order_id)
    if wo is None:
        return None

    commitment = ctx.one("SELECT amount FROM commitments WHERE work_order_id = ?", wo["work_order_id"])
    quote = ctx.one("SELECT amount FROM quotes WHERE work_order_id = ? ORDER BY received_at DESC",
                    wo["work_order_id"])
    vendor = ctx.one("SELECT remit_to FROM vendors WHERE vendor_id = ?", wo["vendor_id"])
    ledger = ledger_from_db(ctx.conn)
    posted = tuple(ledger.postings.values())
    approved = Decimal(commitment["amount"]) if commitment else (
        Decimal(quote["amount"]) if quote else next((p.amount for p in posted if p.work_order_id == wo["work_order_id"]),
                                                    Decimal("0")))

    result = match_invoice(invoice, MatchContext(
        work_order_id=wo["work_order_id"], approved_vendor_id=wo["vendor_id"], approved_amount=approved,
        service_verified=wo["service_status"] == "resolved",
        known_remit_to=vendor["remit_to"] if vendor else None, posted=posted))
    return invoice, result, approved


def route_invoice(record: dict, ctx: RunContext, contract: ContractSpecialist) -> Recommendation:
    """Invoice checks are pure code (#32-#38). The model only supplies the citation."""
    checked = check_invoice(record, ctx)
    if checked is None:
        return Recommendation("hold_for_review", "wrong_thread", rationale=["invoice names an unknown work order"])
    invoice, result, approved = checked
    issues = set(result.issues)
    evidence = [f"invoice {invoice.invoice_number}: ${invoice.amount} vs approved ${approved}"]

    if issues & {IssueCode.DUPLICATE_INVOICE, IssueCode.NEAR_DUPLICATE}:
        kind = "exact" if IssueCode.DUPLICATE_INVOICE in issues else "near"
        return Recommendation("close_duplicate_invoice", "duplicate_invoice", ["duplicate_invoice"],
                              rationale=evidence + [f"{kind} match of an invoice already posted"])
    if IssueCode.PAYMENT_DETAILS_CHANGED in issues:
        rec = Recommendation("flag_payment_change", "payment_details_change", ["payment_change_request"],
                             rationale=evidence + ["remit-to differs from the vendor directory"])
        _cite(contract, "payment_change", ctx, rec)
        return rec
    if issues & {IssueCode.WRONG_WORK_ORDER, IssueCode.VENDOR_MISMATCH}:
        return Recommendation("hold_for_review", "wrong_thread", rationale=evidence + [i.value for i in issues])
    if IssueCode.SERVICE_NOT_VERIFIED in issues:
        return Recommendation("request_service_report", "unverified_invoice", ["unverified_service"],
                              rationale=evidence + ["work not verified by Facilities"])
    if IssueCode.AMOUNT_MISMATCH in issues:
        rec = Recommendation("invoice_mismatch_review", "invoice_mismatch", ["amount_mismatch"],
                             rationale=evidence + [f"difference ${result.difference}; actuals unchanged"])
        _cite(contract, "over_billing", ctx, rec)
        return rec
    return Recommendation("propose_posting", rationale=evidence + ["matches verified work and approved amount"])


# --- scheduled maintenance ------------------------------------------------------


def route_schedule(visit: dict, ctx: RunContext, contract: ContractSpecialist) -> Recommendation:
    existing = visit.get("work_order_id") or ctx.schedule_work_orders.get(visit["visit_id"])
    if existing:
        return Recommendation("skip_duplicate_schedule", "schedule_twice", ["duplicate_schedule"],
                              rationale=[f"{visit['visit_id']} already has work order {existing}"])
    if visit.get("completed_on"):
        return Recommendation("skip_duplicate_schedule", "schedule_twice", ["duplicate_schedule"],
                              rationale=[f"{visit['visit_id']} was completed on {visit['completed_on']}"])
    rec = Recommendation("create_scheduled_work_order",
                         rationale=[f"{visit['visit_id']} due {visit['due_month']}, no work order yet"])
    _cite(contract, "maintenance_schedule", ctx, rec)
    return rec
