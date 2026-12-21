"""Contract specialist (read-only): answers from approved contract clauses, with citations.

Retrieval: code selects the clauses in effect for the site, vendor and date
(app.contracts.clauses_in_effect), so a superseded or expired clause is never
offered (#12) and another site's contract is never mixed in (#21). The whole
in-effect set is small enough to give to the model, which picks what applies.

Grounding: the citation field is an enum of the offered clause IDs, so the
model cannot cite a clause it wasn't given. If the clauses don't settle the
question, it must say so (#13).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.contracts import Clause, clauses_in_effect
from app.llm import LanguageModel, strict_object

SYSTEM = """You answer questions about a facilities HVAC service agreement, using only the clauses below.

Rules:
- Rely only on the clause text below. Do not use outside knowledge about HVAC contracts.
- Cite the ID of every clause your answer relies on, and no others.
- If the clauses do not settle the question, set "answerable" to false and say that coverage is not established. Silence in the contract is not coverage.
- Keep amounts, dates and conditions exactly as written.
- Answer in one to three sentences.

Clauses in effect on {as_of} for site {site_id}:

{clauses}"""


@dataclass(frozen=True)
class ContractAnswer:
    answerable: bool
    text: str
    citations: tuple[str, ...]


@dataclass(frozen=True)
class Coverage:
    status: Literal["covered", "excluded", "unclear"]
    explanation: str
    citations: tuple[str, ...]


def _render(clauses: list[Clause]) -> str:
    return "\n\n".join(f"[{c.clause_id}] {c.title}\n{c.text}" for c in clauses)


class ContractSpecialist:
    def __init__(self, model: LanguageModel, clauses: list[Clause]):
        self.model = model
        self.clauses = clauses

    def _in_effect(self, as_of: date, site_id: str, vendor_id: str | None) -> list[Clause]:
        return clauses_in_effect(self.clauses, as_of, site_id=site_id, vendor_id=vendor_id)

    def _system(self, clauses: list[Clause], as_of: date, site_id: str) -> str:
        return SYSTEM.format(as_of=as_of.isoformat(), site_id=site_id, clauses=_render(clauses))

    def answer(self, question: str, as_of: date, site_id: str = "MP",
               vendor_id: str | None = None) -> ContractAnswer:
        clauses = self._in_effect(as_of, site_id, vendor_id)
        if not clauses:
            return ContractAnswer(False, f"No contract is in effect for site {site_id} on {as_of}.", ())
        ids = [c.clause_id for c in clauses]
        schema = strict_object({
            "answerable": {"type": "boolean"},
            "answer": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "string", "enum": ids}},
        })
        out = self.model.generate_json(
            task="contract.answer",
            system=self._system(clauses, as_of, site_id),
            prompt=f"Question: {question}",
            schema=schema,
        )
        citations = tuple(c for c in out["citations"] if c in ids)
        return ContractAnswer(bool(out["answerable"]), out["answer"], citations)

    def assess_coverage(self, *, as_of: date, site_id: str, asset: dict, problem: str,
                        request_type: str) -> Coverage:
        """Is this work covered, excluded, or unclear? The caller checks the result against records."""
        clauses = self._in_effect(as_of, site_id, None)
        if not clauses:
            return Coverage("unclear", f"No contract is in effect for site {site_id} on {as_of}.", ())
        ids = [c.clause_id for c in clauses]
        schema = strict_object({
            "status": {"type": "string", "enum": ["covered", "excluded", "unclear"]},
            "explanation": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "string", "enum": ids}},
        })
        prompt = (
            "Decide whether the agreement covers this work.\n\n"
            f"Equipment: {asset['asset_id']} ({asset['type']}, serves {asset.get('serves') or 'n/a'})\n"
            f"Request type: {request_type}\n"
            f"Problem as reported (summarized from the ticket): {problem}\n\n"
            "Answer \"covered\" only if a clause clearly covers this work on this equipment, "
            "\"excluded\" if a clause clearly excludes it, and \"unclear\" otherwise. "
            "Cite the clause that establishes coverage or exclusion. For covered repairs, also cite "
            "the clause that sets the repair and parts terms. For excluded work, also cite the clause "
            "that says what is required before out-of-contract work starts."
        )
        out = self.model.generate_json(task="contract.coverage",
                                       system=self._system(clauses, as_of, site_id),
                                       prompt=prompt, schema=schema)
        citations = tuple(c for c in out["citations"] if c in ids)
        return Coverage(out["status"], out["explanation"], citations)
