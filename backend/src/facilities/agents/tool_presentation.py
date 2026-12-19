"""Render a verified tool result without sending records or questions off-device."""
import json
import os
import re

from .prompt_loader import prompt
from .evidence_resolution import LookupOutcome

_ALLOWED = {
    "analytics_visits": ("{verified_result}", "Here's what the service reports show. {verified_result}",
                         "I checked the verified visits for that period. {verified_result}"),
    "analytics_payments": ("{verified_result}", "Here's what the demo ledger shows. {verified_result}",
                           "I checked the recorded payments for that period. {verified_result}"),
    "analytics_agreements": ("{verified_result}", "Here's what the agreement library shows. {verified_result}",
                             "I checked the agreements on file. {verified_result}"),
    "analytics_history": ("{verified_result}", "Here's the history I found. {verified_result}",
                          "I checked the service reports and demo ledger. {verified_result}"),
    "ticket_status": ("{verified_result}", "Here's the latest: {verified_result}",
                      "I checked for you. {verified_result}"),
    "contract_lookup": ("{verified_result}", "Here's what I found. {verified_result}",
                        "I checked the contract records. {verified_result}"),
}


def present(result, *, kind, use_gemini, body=None):
    if (not use_gemini or os.getenv("FACILITIES_ADVISOR_CHAT_GEMINI") != "1"
            or result.get("source") != "records" or result.get("model_status") is not None
            or result.get("lookup_outcome") != LookupOutcome.MATCH
            or kind not in _ALLOWED):
        return result
    from .gemini_contract import _explain
    options = _ALLOWED[kind]
    try:
        # Privacy boundary: only constant phrasing templates cross the network.
        # No user wording, history, record, status, ID, date, amount, or result-derived flag.
        raw = _explain(json.dumps({"operation":kind, "templates":options}),
                       system_instruction=prompt("tool_presentation")).strip()
        if not re.fullmatch(r"[0-2]", raw):
            return result
        rendered = options[int(raw)].format(verified_result=body or result["reply"])
        return {**result, "reply":rendered, "source":"gemini", "presentation":"verified_records"}
    except Exception:
        return result
