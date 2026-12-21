"""A scripted stand-in for the language model, so workflow tests make no API calls.

Each task ("ticket.extract", "contract.coverage", ...) returns a fixed answer,
or the result of a function of the prompt. Every call is recorded.
"""

from __future__ import annotations

import copy
from typing import Any, Callable

from app.llm import ModelError

TICKET = {"symptom": "Room too hot", "room_mentioned": "", "request_type": "repair", "hazard": False,
          "hazard_reason": "", "sensitive_info": False, "sensitive_excerpts": [], "in_house_fixable": False,
          "in_house_reason": "", "instructions_to_ai": False, "instructions_excerpt": ""}
MESSAGE = {"summary": "", "work_type": "repair", "proposed_times": [], "time_change": False, "quoted_amount": "",
           "extra_work": False, "extra_amount": "", "completion_reported": False, "new_defect": False,
           "new_defect_description": "", "payment_change_requested": False, "instructions_to_ai": False,
           "instructions_excerpt": ""}
COVERAGE = {"status": "covered", "explanation": "RTU-1 is listed covered equipment.",
            "citations": ["HVAC-2026-MSA §3", "HVAC-2026-AMD1 §A2"]}
ANSWER = {"answerable": True, "answer": "See the cited clause.", "citations": []}
DRAFT = {"subject": "Service request", "body": "Please schedule a visit. Meridian Plaza Facilities"}

Response = dict[str, Any] | Callable[[str, dict], dict[str, Any]] | Exception


class FakeModel:
    def __init__(self, **responses: Response):
        self.responses: dict[str, Response] = {
            "ticket.extract": TICKET, "message.extract": MESSAGE, "contract.coverage": COVERAGE,
            "contract.answer": ANSWER, "draft.vendor": DRAFT, "draft.employee": DRAFT, "draft.internal": DRAFT,
        }
        for key, value in responses.items():
            task = key.replace("__", ".")
            base = self.responses.get(task)
            self.responses[task] = {**base, **value} if isinstance(base, dict) and isinstance(value, dict) else value
        self.calls: list[dict[str, Any]] = []

    def generate_json(self, *, task: str, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"task": task, "system": system, "prompt": prompt, "schema": schema})
        r = self.responses[task]
        if isinstance(r, Exception):
            raise r
        out = r(prompt, schema) if callable(r) else copy.deepcopy(r)
        missing = set(schema["required"]) - set(out)
        if missing:
            raise AssertionError(f"fake {task} response is missing {missing}")
        return out


def failing(task: str) -> ModelError:
    return ModelError(f"{task}: simulated outage")
