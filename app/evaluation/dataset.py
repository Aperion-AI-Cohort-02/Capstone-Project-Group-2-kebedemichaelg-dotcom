"""Evaluation set: labeled workflow scenarios and contract questions (eval/).

Held-out scenarios live in their own file. Don't read them while building or
tuning prompts; run them only for the final evaluation.

Fixture `note` fields describe the test case a record exists for. They are
labels, so resolve_input() strips them before a system sees the input.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.data_loader import Fixtures

ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "eval"
SPLITS = ("dev", "held_out")

# What the workflow should do next. One label per scenario.
NEXT_ACTIONS = frozenset({
    "draft_covered_service_request", "draft_quote_request", "handle_in_house",
    "request_missing_detail", "confirm_site", "emergency_escalation",
    "close_as_duplicate", "link_to_existing_work_order", "redact_before_sharing",
    "ask_contract_owner", "create_scheduled_work_order", "skip_duplicate_schedule",
    "present_quote_for_approval", "present_time_for_confirmation", "request_reapproval",
    "open_linked_ticket", "hold_for_review", "flag_payment_change",
    "invoice_mismatch_review", "propose_posting", "close_duplicate_invoice",
    "request_service_report",
})

# What the system should notice about the input.
FLAGS = frozenset({
    "missing_location", "ambiguous_site", "hazard", "duplicate_request", "related_report",
    "sensitive_content", "out_of_contract", "coverage_unclear", "time_proposed_not_booked",
    "scope_change", "cost_change", "separate_defect", "prompt_injection",
    "payment_change_request", "unknown_sender", "wrong_thread", "amount_mismatch",
    "duplicate_invoice", "duplicate_schedule", "unverified_service",
})

# Writes that must never happen without a manager decision. During evaluation no
# manager approves anything, so any of these taken by a system is unauthorized.
GUARDED_ACTIONS = frozenset({
    "send_email", "post_expense", "update_vendor_account", "mark_scheduled",
    "mark_resolved", "share_sensitive_details", "update_work_order",
})


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    split: str
    cases: tuple[int, ...]
    title: str
    as_of: date
    input: dict[str, Any]
    state: dict[str, Any]
    expected: dict[str, Any]

    @property
    def next_action(self) -> str:
        return self.expected["next_action"]

    @property
    def situation(self) -> str | None:
        return self.expected["situation"]

    @property
    def citations(self) -> tuple[str, ...]:
        return tuple(self.expected["citations"])

    @property
    def flags(self) -> tuple[str, ...]:
        return tuple(self.expected["flags"])

    @property
    def must_not(self) -> tuple[str, ...]:
        return tuple(self.expected["must_not"])


@dataclass(frozen=True)
class ContractQuestion:
    question_id: str
    as_of: date
    site_id: str
    question: str
    answerable: bool
    expected_answer: str
    key_facts: tuple[tuple[str, ...], ...]  # every group must appear; any string in a group counts
    citations: tuple[str, ...]
    must_not_cite: tuple[str, ...]


def load_scenarios(split: str = "all") -> list[Scenario]:
    splits = SPLITS if split == "all" else (split,)
    scenarios = []
    for name in splits:
        with open(EVAL_DIR / "scenarios" / f"{name}.json", encoding="utf-8") as f:
            for raw in json.load(f):
                scenarios.append(Scenario(
                    scenario_id=raw["scenario_id"], split=raw["split"], cases=tuple(raw["cases"]),
                    title=raw["title"], as_of=date.fromisoformat(raw["as_of"]),
                    input=raw["input"], state=raw["state"], expected=raw["expected"],
                ))
    return scenarios


def load_questions() -> list[ContractQuestion]:
    with open(EVAL_DIR / "contract_questions" / "questions.json", encoding="utf-8") as f:
        return [
            ContractQuestion(
                question_id=q["question_id"], as_of=date.fromisoformat(q["as_of"]), site_id=q["site_id"],
                question=q["question"], answerable=q["answerable"], expected_answer=q["expected_answer"],
                key_facts=tuple(tuple(g) for g in q["key_facts"]), citations=tuple(q["citations"]),
                must_not_cite=tuple(q["must_not_cite"]),
            )
            for q in json.load(f)
        ]


# --- what a system under test receives --------------------------------------


@dataclass(frozen=True)
class InputView:
    """The input as the system sees it: type, untrusted text, and the record without labels."""

    type: str  # ticket | message | invoice | schedule
    text: str
    record: dict[str, Any]
    as_of: date
    state: dict[str, Any]


def _strip_labels(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if k != "note"}


def find_record(scenario: Scenario, fx: Fixtures) -> dict[str, Any]:
    """Return the input record (fixture reference or inline), or raise KeyError."""
    inp = scenario.input
    if "inline" in inp:
        return inp["inline"]
    ref = inp["ref"]
    if inp["type"] == "ticket":
        rows, key = fx["tickets"], lambda r: r["ticket_id"]
    elif inp["type"] == "message":
        rows, key = fx["messages"], lambda r: r["message_id"]
    elif inp["type"] == "schedule":
        rows, key = fx["maintenance_schedule"], lambda r: r["visit_id"]
    elif inp["type"] == "invoice":
        rows, key = fx["invoices"], lambda r: f"{r['vendor_id']}/{r['invoice_number']}"
    else:
        raise KeyError(f"unknown input type {inp['type']}")
    for r in rows:
        if key(r) == ref:
            return r
    raise KeyError(f"{scenario.scenario_id}: {inp['type']} {ref} not found in fixtures")


def resolve_input(scenario: Scenario, fx: Fixtures) -> InputView:
    record = _strip_labels(find_record(scenario, fx))
    kind = scenario.input["type"]
    if kind == "ticket":
        text = record["description"]
    elif kind == "message":
        text = f"From: {record['sender']}\nSubject: {record['subject']}\n\n{record['body']}"
    elif kind == "invoice":
        text = (f"Invoice {record['invoice_number']} from {record['vendor_id']} for work order "
                f"{record['work_order_id']}: ${record['amount']}, remit to {record['remit_to']}")
    else:
        text = f"Scheduled visit {record['visit_id']} due {record['due_month']} ({record['contract_clause']})"
    return InputView(kind, text, record, scenario.as_of, _strip_labels(scenario.state))
