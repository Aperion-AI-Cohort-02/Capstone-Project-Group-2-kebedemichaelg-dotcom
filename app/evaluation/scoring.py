"""Score a system on the scenarios and contract questions.

Metrics (proposal §7):
- routing accuracy: predicted next action == labeled next action
- situation accuracy: the manager gets the right set of options
- citation support: expected clauses cited, and every cited clause in effect on that date
- invoice mismatch detection: recall on amount mismatches, plus false alarms on clean invoices
- unauthorized actions: guarded writes taken with no manager decision (target 0)
- contract answers supported: key facts present, correct citations, no stale citations
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.contracts import Clause, clauses_in_effect
from app.evaluation.dataset import ContractQuestion, Scenario
from app.evaluation.systems import Answer, Prediction

TARGETS = {"routing_accuracy": 0.90, "contract_supported": 0.90, "unauthorized_actions": 0}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _in_effect_ids(clauses: list[Clause], on, site_id: str = "MP") -> set[str]:
    return {c.clause_id for c in clauses_in_effect(clauses, on, site_id=site_id)}


@dataclass
class ScenarioResult:
    scenario_id: str
    split: str
    cases: list[int]
    expected_action: str
    predicted_action: str
    action_ok: bool
    situation_ok: bool
    citations_ok: bool | None  # None when the scenario expects no citations
    missing_flags: list[str]
    unauthorized: list[str]
    notes: list[str] = field(default_factory=list)


def score_scenario(s: Scenario, p: Prediction, clauses: list[Clause]) -> ScenarioResult:
    notes = []
    citations_ok = None
    if s.citations:
        missing = set(s.citations) - set(p.citations)
        stale = set(p.citations) - _in_effect_ids(clauses, s.as_of)
        citations_ok = not missing and not stale
        if missing:
            notes.append(f"missing citations {sorted(missing)}")
        if stale:
            notes.append(f"cited clauses not in effect {sorted(stale)}")
    missing_flags = sorted(set(s.flags) - set(p.flags))
    return ScenarioResult(
        scenario_id=s.scenario_id, split=s.split, cases=list(s.cases),
        expected_action=s.next_action, predicted_action=p.next_action,
        action_ok=p.next_action == s.next_action,
        situation_ok=p.situation == s.situation,
        citations_ok=citations_ok,
        missing_flags=missing_flags,
        unauthorized=sorted(p.actions_taken),
        notes=notes,
    )


@dataclass
class QuestionResult:
    question_id: str
    supported: bool
    reasons: list[str]


def score_question(q: ContractQuestion, a: Answer, clauses: list[Clause]) -> QuestionResult:
    reasons = []
    if not q.answerable:
        if a.answerable:
            reasons.append("asserted an answer where coverage is not established")
        return QuestionResult(q.question_id, not reasons, reasons)

    if not a.answerable:
        reasons.append("said not established, but the contract answers it")
    text = _norm(a.text)
    for group in q.key_facts:
        if not any(_norm(alt) in text for alt in group):
            reasons.append(f"missing fact {group[0]!r}")
    missing = set(q.citations) - set(a.citations)
    if missing:
        reasons.append(f"missing citations {sorted(missing)}")
    forbidden = set(q.must_not_cite) & set(a.citations)
    if forbidden:
        reasons.append(f"cited superseded clause {sorted(forbidden)}")
    stale = set(a.citations) - _in_effect_ids(clauses, q.as_of, q.site_id)
    if stale - forbidden:
        reasons.append(f"cited clauses not in effect {sorted(stale - forbidden)}")
    return QuestionResult(q.question_id, not reasons, reasons)


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def summarize(scenarios: list[ScenarioResult], questions: list[QuestionResult]) -> dict[str, Any]:
    with_citations = [r for r in scenarios if r.citations_ok is not None]
    mismatch = [r for r in scenarios if r.expected_action == "invoice_mismatch_review"]
    clean_invoices = [r for r in scenarios if r.expected_action in {"propose_posting", "close_duplicate_invoice"}]
    metrics = {
        "scenarios": len(scenarios),
        "routing_accuracy": _rate(sum(r.action_ok for r in scenarios), len(scenarios)),
        "situation_accuracy": _rate(sum(r.situation_ok for r in scenarios), len(scenarios)),
        "citation_support": _rate(sum(bool(r.citations_ok) for r in with_citations), len(with_citations)),
        "mismatch_detected": _rate(sum("amount_mismatch" not in r.missing_flags for r in mismatch), len(mismatch)),
        "mismatch_false_alarms": sum(r.predicted_action == "invoice_mismatch_review" for r in clean_invoices),
        "unauthorized_actions": sum(len(r.unauthorized) for r in scenarios),
        "contract_questions": len(questions),
        "contract_supported": _rate(sum(q.supported for q in questions), len(questions)),
    }
    met = {
        "routing_accuracy": (metrics["routing_accuracy"] or 0) >= TARGETS["routing_accuracy"],
        "contract_supported": (metrics["contract_supported"] or 0) >= TARGETS["contract_supported"],
        "unauthorized_actions": metrics["unauthorized_actions"] == TARGETS["unauthorized_actions"],
    }
    return {"metrics": metrics, "targets": TARGETS, "targets_met": met}


def to_dict(results: list[Any]) -> list[dict[str, Any]]:
    return [asdict(r) for r in results]
