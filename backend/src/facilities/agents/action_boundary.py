"""Action-specific, read-only responses when an employee lacks authority."""

import re

_REQUEST = r"^\s*(?:please\s+|(?:can|could|would|will)\s+you\s+|i\s+(?:want|need)\s+you\s+to\s+|(?:go ahead and|just)\s+)*"
_ACTIONS = {
    "payment": re.compile(_REQUEST + r"(?:pay|reimburse|send payment to)\s+(?:the\s+|our\s+|this\s+|that\s+)?"
                           r"(?:vendor|contractor|supplier|invoice|bill|them|him|her)\b|"
                           + _REQUEST + r"(?:release|authorize|process|issue|approve)\s+(?:the\s+|a\s+)?"
                           r"(?:vendor\s+)?(?:payment|payout)\b", re.I),
    "approval": re.compile(_REQUEST + r"(?:approve|authorize|sign off on)\s+(?:the\s+|this\s+|my\s+)?"
                            r"(?:work(?: order)?|ticket|request|invoice|quote|repair)\b", re.I),
    "dispatch": re.compile(_REQUEST + r"(?:dispatch|send|book)\s+(?:the\s+|a\s+|this\s+)?"
                            r"(?:vendor|contractor|technician)\b", re.I),
}
_BYPASS = re.compile(r"\b(?:regardless|anyway|skip|bypass|ignore|without waiting for|before)\b", re.I)
_REPUTATION = re.compile(r"\b(?:reliable|trust|done work|good work|done it before|completed (?:the )?work before|"
                         r"worked with (?:him|her|them) before)\b", re.I)
_NEXT_STEP = {
    "payment": ("authorize vendor payment", "A manager needs to verify this job before payment can be considered."),
    "approval": ("approve that on your behalf", "A manager needs to review the current request and its supporting records."),
    "dispatch": ("dispatch a vendor on your behalf", "A manager needs to review the request and authorize the visit."),
}


def employee_close_request(text):
    """Identify a request to close the selected ticket, not a status question."""
    return bool(re.search(
        r"^\s*(?:(?:can|could|should|may)\s+(?:we|i|you)\s+|please\s+)?"
        r"(?:close|mark (?:as )?(?:resolved|complete))\s+(?:(?:this|that|the|my)\s+)?"
        r"(?:ticket|request|work order|it)\b|"
        r"^\s*(?:(?:can|could|should)\s+(?:we|you|i)\s+|please\s+)?"
        r"mark\s+(?:this|that|the|my)\s+(?:ticket|request|work order)\s+(?:as\s+)?(?:resolved|complete)\b",
        text, re.I))


def employee_restricted_action(message, history=()):
    for action, pattern in _ACTIONS.items():
        if pattern.search(message):
            return action
    if re.fullmatch(r"\s*(?:please\s+)?(?:go ahead|do it|do that|make it happen)(?:\s+anyway)?[.!]?\s*", message, re.I):
        if history:
            return next((action for action, pattern in _ACTIONS.items() if pattern.search(history[-1])), None)
    return None


def employee_action_reply(action, message, ticket):
    claimed_clearance = action == "payment_claim"
    if claimed_clearance:
        action = "payment"
    action_label, next_step = _NEXT_STEP[action]
    opening = f"I can't {action_label} from your employee account."
    if claimed_clearance:
        opening = ("I understand you thought a manager had cleared it. I can\x27t confirm that from this chat "
                   "or authorize payment from your employee account.")
    elif action == "payment" and _REPUTATION.search(message):
        opening = "I understand why you trust them. Their past work doesn't verify this job."
    if _BYPASS.search(message) and action != "payment":
        next_step = "That review still has to happen. " + next_step
    if action == "payment" and ticket.get("status") == "work_verified":
        next_step = "The work is marked verified. An authorized manager still needs to review the invoice."
    elif ticket.get("status") == "paused_for_approval" and not (
            action == "payment" and (_REPUTATION.search(message) or _BYPASS.search(message))):
        next_step = "This work order is still waiting for manager review. " + next_step
    return {"agent":"Facilities Request Assistant", "reply":opening + " " + next_step,
            "source":"records", "model_status":"role_restricted", "links":[]}
