"""One read-only handoff for checking facts before chat proposes an action."""

from collections.abc import Mapping
from enum import StrEnum


class LookupOutcome(StrEnum):
    MATCH = "match"
    CLARIFY = "clarify"
    MISSING = "missing"
    CONFLICT = "conflict"


def evidence_outcome(resolution):
    kind = resolution["kind"]
    if kind.endswith("_selection"):
        return LookupOutcome.CLARIFY
    if kind.endswith("_conflict"):
        return LookupOutcome.CONFLICT
    return LookupOutcome.MISSING


def compare_evidence(reported, recorded):
    """Distinguish missing facts from contradictions; matching facts are not approval."""
    if reported is None or recorded is None:
        return "missing"
    return "match" if reported == recorded else "conflict"


def _rows(items, keys):
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, Mapping):
            continue
        row = {key: str(item[key]).strip() if item.get(key) is not None else "" for key in keys}
        identity = tuple(row.values())
        if all(identity) and identity not in seen:
            result.append(row)
            seen.add(identity)
    return result


def make_resolution(kind, *, summary, next_question, evidence, choices=(), blocks=False):
    """Package the coordinator's facts and one next question; never grant permissions."""
    if not isinstance(kind, str) or not kind.strip() or not isinstance(summary, str) or not summary.strip():
        raise ValueError("An evidence resolution requires a kind and a factual summary.")
    if next_question is not None and not isinstance(next_question, str):
        raise TypeError("The next question must be text or None.")
    question = (next_question or "").strip()
    return {
        "kind": kind.strip(),
        "summary": summary.strip(),
        "next_question": question,
        "evidence": _rows(evidence, ("source", "label", "value")),
        "choices": _rows(choices, ("id", "label")),
        "blocks": bool(blocks),
    }


def resolution_text(resolution):
    """Render the same resolved finding whether or not the model is available."""
    return " ".join(part for part in (resolution["summary"], resolution["next_question"]) if part)
