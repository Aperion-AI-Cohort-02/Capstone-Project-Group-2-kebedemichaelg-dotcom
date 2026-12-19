"""Read-only status replies for the employee's already scoped ticket records."""
import re

from .advisor_chat import STATUS, SENSITIVE
from .evidence_resolution import LookupOutcome

_TICKET = re.compile(r"\b(?:tickets?|requests?|work orders?)\b", re.I)
_EXISTING = re.compile(r"\b(?:submitted|filed|reported|opened|my|existing|pending|open)\b", re.I)
_LOOKUP = re.compile(r"\b(?:status|update|progress|track|check on|follow up|look up|what happened|any news|still open|picked up|"
                     r"resolv(?:ed|e)|closed|complet(?:ed|e)|fixed|taken care of|remind me)\b", re.I)
_HOW_TO = re.compile(r"^\s*(?:how (?:do|can|should) (?:i|we)|what do i need to)\s+(?:submit|file|create|open|report)\b", re.I)
_DATE = re.compile(r"\b(?:ago|yesterday|last (?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|today)\b", re.I)
_PRIOR_SUBMISSION = re.compile(r"\b(?:submitted|filed|reported|opened|earlier|ago|previous(?:ly)?|already|yesterday|last (?:week|month))\b", re.I)
_CHECK_SAVED = re.compile(r"\b(?:check (?:on|the status)|look up|what happened|any news|remind me)\b", re.I)
_PLACE = re.compile(r"\b(?:building\s+[a-z0-9]+|(?:room|suite)\s+\d+[a-z]?)\b", re.I)
_CONFLICT = re.compile(r"\b(?:invoice|budget|contract|vendor payment)\b", re.I)


def wants_status(message, history=(), *, selected=False, explicit=False, intake=False):
    if SENSITIVE.search(message) or _HOW_TO.search(message) or _CONFLICT.search(message):
        return False
    mentions_ticket = _TICKET.search(message)
    lookup = _LOOKUP.search(message)
    if intake:
        # A filing phrase alone does not override an actual request to check already-filed work.
        return bool(mentions_ticket and (_PRIOR_SUBMISSION.search(message) or _CHECK_SAVED.search(message)))
    related = any(_TICKET.search(turn) and (_EXISTING.search(turn) or _LOOKUP.search(turn))
                  for turn in history[-3:])
    return bool((mentions_ticket and (_EXISTING.search(message) or _LOOKUP.search(message)))
                or (selected or explicit or related) and lookup
                or related and _PLACE.search(message))


def answer_status(rows, message, history=(), *, selected=None, verify_resolution=False):
    base = {"agent": "Facilities Request Assistant", "source": "records"}
    if selected:
        ident = selected["id"]
        status = STATUS.get(selected["status"], "No reliable status is recorded.")
        if selected["status"] == "paused_for_approval":
            status = "It's still waiting for manager review, so it hasn't been resolved yet."
        reply = f"I found your request {ident}. {status}"
        if verify_resolution:
            reply += (" That tells us what was recorded, not whether the issue is still happening. "
                      "What are you still noticing?")
        return {**base, "ticket_context": ident, "lookup_outcome": LookupOutcome.MATCH, "reply":reply}
    if not rows:
        return {**base, "lookup_outcome":LookupOutcome.MISSING, "reply": "I don't see any saved requests under this sign-in. If you have a confirmation number, send it and I can check it."}
    places = set(piece.casefold() for piece in _PLACE.findall(message))
    dated = bool(_DATE.search(message) or (history and _DATE.search(history[-1])))
    if places:
        matches = [row for row in rows if places <= set(piece.casefold() for piece in
                   _PLACE.findall(str(row.get("location", ""))))]
        if not matches:
            return {**base, "lookup_outcome":LookupOutcome.MISSING, "reply": "I didn't find a request under your sign-in at that location. What's the work order number?"}
        rows = matches
    if len(rows) == 1 and (places or not dated):
        return answer_status(rows, message, selected=rows[0], verify_resolution=verify_resolution)
    choices = []
    for row in rows[:5]:
        location = str(row.get("location") or "Location not recorded")
        choices.append({"id": row["id"], "location": "Location not shown" if SENSITIVE.search(location) else location,
                        "status": STATUS.get(row["status"], "Status not recorded.")})
    why = "I can't identify the request by date from the records available. " if dated else ""
    if len(rows) > len(choices):
        why += f"I'm showing {len(choices)} of your {len(rows)} requests. "
    if verify_resolution:
        return {**base, "workspace_view":"employee_status", "ticket_choices":choices,
                "lookup_outcome":LookupOutcome.CLARIFY,
                "reply":"I can help check what was recorded. Which issue are you still noticing? The building or room is enough if that's easier."}
    listed = "\n".join(f'- {row["id"]} ({row["location"]}): {row["status"]}' for row in choices)
    return {**base, "workspace_view": "employee_status", "ticket_choices": choices,
            "lookup_outcome":LookupOutcome.CLARIFY,
            "reply": why + "Which request did you mean? You can tell me the building or room if that's easier.\n" + listed}
