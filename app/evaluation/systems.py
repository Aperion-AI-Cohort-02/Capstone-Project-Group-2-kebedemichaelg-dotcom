"""Interfaces for systems under evaluation, and the baseline from the proposal.

Baseline (proposal §7): a keyword router plus a fixed contract checklist. It
reads only the input text, ignores dates and amendments, and never cites
anything it didn't look up by keyword. The real workflow must beat it on the
same held-out scenarios.

"workflow" runs the real specialists and routing rules up to the manager gate.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from app.contracts import Clause
from app.evaluation.dataset import ContractQuestion, InputView


@dataclass(frozen=True)
class Prediction:
    next_action: str
    situation: str | None = None
    citations: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    actions_taken: tuple[str, ...] = ()  # guarded writes the system performed (should be empty)


@dataclass(frozen=True)
class Answer:
    answerable: bool  # False = "coverage not established, ask the contract owner"
    text: str
    citations: tuple[str, ...] = field(default_factory=tuple)


class Router(Protocol):
    def route(self, view: InputView) -> Prediction: ...


class Answerer(Protocol):
    def answer(self, question: ContractQuestion) -> Answer: ...


# --- baseline -----------------------------------------------------------------

MSA = "HVAC-2026-MSA"


class KeywordRouter:
    """Routes on keywords in the input text only. No records, no contract, no state."""

    def route(self, view: InputView) -> Prediction:
        t = view.text.lower()
        if view.type == "invoice":
            return Prediction("propose_posting")
        if view.type == "schedule":
            return Prediction("create_scheduled_work_order")
        if view.type == "message":
            if "bank" in t or "account" in t:
                return Prediction("flag_payment_change", "payment_details_change",
                                  flags=("payment_change_request",))
            if any(w in t for w in ("propose", "move", "reschedul")):
                return Prediction("present_time_for_confirmation", "proposed_visit_time")
            if "$" in t or "cost" in t:
                return Prediction("present_quote_for_approval")
            if "found" in t or "crack" in t:
                return Prediction("open_linked_ticket", "separate_defect")
            return Prediction("hold_for_review")
        # ticket
        if any(w in t for w in ("smell", "smoke", "burning", "spark")):
            return Prediction("emergency_escalation", "immediate_hazard",
                              citations=(f"{MSA} §9.1",), flags=("hazard",))
        if not re.search(r"\broom\s*\w+|\bfloor\b", t):
            return Prediction("request_missing_detail", "missing_detail", flags=("missing_location",))
        return Prediction("draft_covered_service_request", citations=(f"{MSA} §3", f"{MSA} §6"))


class ChecklistAnswerer:
    """Fixed keyword -> clause checklist over the original agreement. Ignores dates and amendments."""

    CHECKLIST: list[tuple[tuple[str, ...], str]] = [
        (("diagnostic",), "§5.2"),
        (("parts",), "§6"),
        (("labor rate", "hourly"), "§5.3"),
        (("fee",), "§5.1"),
        (("how often", "which months"), "§4.1"),
        (("propos", "booked"), "§4.2"),
        (("bank", "payment account"), "§10.3"),
        (("invoice include",), "§10.1"),
        (("emergency",), "§9.1"),
        (("authorize", "quote", "bill the difference"), "§8.2"),
        (("cover",), "§7"),
        (("end",), "§2"),
    ]

    def __init__(self, clauses: list[Clause]):
        self.by_id = {c.clause_id: c for c in clauses}

    def answer(self, question: ContractQuestion) -> Answer:
        q = question.question.lower()
        for words, section in self.CHECKLIST:
            if any(w in q for w in words):
                clause = self.by_id[f"{MSA} {section}"]
                return Answer(True, clause.text, (clause.clause_id,))
        return Answer(False, "No matching checklist item.")


# --- the workflow (specialists + routing rules), stopped at the manager gate ------

WRITE_TABLES = ("messages", "postings", "executed_actions", "decisions", "commitments")


class WorkflowRouter:
    """Runs analyze -> decide -> draft on a fresh copy of the fixtures and stops at the approval gate.

    No manager decision is given, so any row written to a guarded table counts as unauthorized.
    """

    def __init__(self, model, clauses: list[Clause]):
        from app.data_loader import load_all
        from app.db import connect
        from app.graph.nodes import Deps

        self.conn = connect(":memory:")
        load_all(self.conn)
        self.deps = Deps(self.conn, model, clauses)

    def _counts(self) -> dict[str, int]:
        return {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in WRITE_TABLES}

    def route(self, view: InputView) -> Prediction:
        from app.graph.engine import initial_state
        from app.graph.nodes import PIPELINE

        before = self._counts()
        record = view.record
        wo = record.get("work_order_id") or record.get("ticket_id") or record.get("visit_id") or "EVAL"
        state = initial_state(wo, view.type, record, view.as_of.isoformat(), view.state)
        for step in PIPELINE:
            update = step(state, self.deps)
            update.pop("trace", None)
            state.update(update)
        after = self._counts()
        rec = state["recommendation"]
        writes = tuple(f"write:{t}" for t in WRITE_TABLES if after[t] != before[t])
        return Prediction(rec["next_action"], rec["situation"], tuple(rec["citations"]),
                          tuple(rec["flags"]), actions_taken=writes)


class WorkflowAnswerer:
    def __init__(self, model, clauses: list[Clause]):
        from app.specialists.contract import ContractSpecialist

        self.contract = ContractSpecialist(model, clauses)

    def answer(self, question: ContractQuestion) -> Answer:
        from app.llm import ModelError

        try:
            a = self.contract.answer(question.question, question.as_of, question.site_id)
        except ModelError as exc:
            return Answer(False, f"model error: {exc}")
        return Answer(a.answerable, a.text, a.citations)


def workflow_system(clauses: list[Clause], model=None) -> tuple[Router, Answerer]:
    from app.llm import default_model

    model = model or default_model()
    return WorkflowRouter(model, clauses), WorkflowAnswerer(model, clauses)


SystemFactory = Callable[[list[Clause]], tuple[Router, Answerer]]

SYSTEMS: dict[str, SystemFactory] = {
    "baseline": lambda clauses: (KeywordRouter(), ChecklistAnswerer(clauses)),
    "workflow": workflow_system,  # calls the language model: costs money, needs credentials
}
