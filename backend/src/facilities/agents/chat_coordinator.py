"""Read-only planning for every Layout B specialist chat. Plans never authorize actions."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ChatPlan:
    lead: str | None
    intent: str
    gather: frozenset[str]


_OVERVIEW = re.compile(r"\b(?:what can you tell me|summari[sz]\w*|overview|walk me through|what do we know|what happened)\b", re.I)
_ADVICE = re.compile(
    r"\b(?:recommend\w*|advi[cs]e|risks?|next (?:step|action|move)|what now|"
    r"(?:what|how) (?:should|would|do|can) (?:i|we|you)|"
    r"(?:check|do|scope|investigate|look at|confirm|review)\b.{0,32}\bfirst|"
    r"what\b.{0,25}\bfirst|where (?:do|should) (?:i|we) start)\b", re.I)
_EVIDENCE = re.compile(r"\b(?:verify|confirm|validate|check|prove|compare)\b", re.I)
_CONTRACT = re.compile(r"\b(?:contract|coverage|covered|agreement|clause|warranty)\b", re.I)
_INVOICE = re.compile(r"\b(?:invoice|bill|payment|budget|variance|overage|paid|pay|quotes?|proposal)\b", re.I)
_WORK = re.compile(r"\b(?:work scope|repair|diagnos\w*|assessment|onsite|on-site|site visit|"
                   r"leak|repair scope|what work|work order|work performed)\b", re.I)
_HOLD = re.compile(r"\b(?:why\b.{0,45}(?:hold|review|approval)|hold reason|what.{0,12}blocking)\b", re.I)
_FOLLOW = re.compile(r"\b(?:it|that|then|first|next|same|why|how so)\b", re.I)


def plan_chat(role: str, message: str, history: tuple[str, ...], *, has_ticket: bool) -> ChatPlan:
    """Choose lead, goal, and read-only sources separately; the portal already scopes records."""
    if role != "manager" or not has_ticket:
        return ChatPlan(None, "lookup", frozenset())
    words = message.strip()
    wants_advice = bool(_ADVICE.search(words))
    wants_overview = bool(_OVERVIEW.search(words))
    mentions_invoice = bool(_INVOICE.search(words))
    mentions_contract = bool(_CONTRACT.search(words))
    mentions_work = bool(_WORK.search(words))
    if mentions_invoice and (wants_advice or wants_overview or _EVIDENCE.search(words)):
        return ChatPlan("invoice", "advise", frozenset({"invoice", "maintenance"}))
    if not (mentions_invoice or mentions_contract or mentions_work) and history and _FOLLOW.search(words):
        previous = history[-1]
        if wants_advice and _INVOICE.search(previous):
            return ChatPlan("invoice", "advise", frozenset({"invoice", "maintenance"}))
    if wants_advice or wants_overview or (mentions_contract and mentions_work and _EVIDENCE.search(words)):
        return ChatPlan("maintenance", "advise" if not wants_overview else "overview",
                        frozenset({"maintenance", "contract"}))
    if _HOLD.search(words) and not mentions_invoice:
        return ChatPlan("maintenance", "hold", frozenset({"maintenance"}))
    return ChatPlan(None, "lookup", frozenset())


_TICKET_REFERENCE = re.compile(r"(?<![A-Za-z0-9-])WO-PORTAL-[A-Z0-9]+(?:-[A-Z0-9]+)*(?![A-Za-z0-9-])", re.I)
_OPEN_REQUEST = re.compile(
    r"^(?:please\s+|(?:could|can|would) you\s+|(?:i need to|i'd like to|i want to)\s+)?"
    r"(?:open|create|start|file|submit)\s+(?:a\s+|an\s+|new\s+)*(?:facilities\s+)?"
    r"(?:ticket|request|work order)\b|^(?:i (?:need|want|would like) to\s+)?report\s+(?:a|an|the|that)\b",
    re.I,
)
_PROBLEM = re.compile(
    r"\b(?:leak(?:s|ing)?|not\s+(?:working|cooling|heating|starting|closing)|broken|"
    r"(?:blowing|blows) warm air|too hot|too cold|clogged|sparking|flood(?:ed|ing)|pests?|won.t\s+(?:start|close))\b",
    re.I,
)
_TEMPERATURE = re.compile(
    r"\b(?:(?:too|very|really|unusually|extremely)\s+(?:hot|cold)(?!\s+water)"
    r"|(?:office|room|workspace|building|area|it)\s+(?:(?:is|feels?|gets?)\s+|['’]s\s+)"
    r"(?:getting\s+)?(?:freezing|boiling|stuffy|uncomfortably\s+(?:hot|cold))"
    r"|(?:can't|cannot)\s+(?:warm up|cool down)\s+(?:in (?:here|the (?:room|office))|here)"
    r"|(?:freezing|boiling|cold|hot)\s+(?:in here|here|at my desk))\b", re.I)
_PHYSICAL_SYMPTOM = re.compile(
    r"\b(?:lights?\s+(?:(?:is|are|keep)\s+)?(?:flicker\w*|out)"
    r"|(?:sink|faucet|tap|pipe)\s+(?:(?:is|are|keeps?)\s+)?drip\w*"
    r"|(?:door|window)\s+(?:is\s+stuck|won['’]?t\s+(?:open|lock|close)))\b", re.I)
_NOT_A_REPORT = re.compile(
    r"^\s*(?:for example\b|example\b|in a hypothetical\b|hypothetically\b|what if\b|suppose\b|fictional scenario\b)"
    r"|\b(?:weather (?:forecast|outside)|cold outside|hot outside|fever|sore throat)\b", re.I)


def reports_temperature_issue(message: str) -> bool:
    return bool(_TEMPERATURE.search(message))


_QUESTION = re.compile(r"^\s*(?:what|why|who|when|where|how|is there|has |did |will |status)\b",re.I)


def ticket_references(message: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(key.upper() for key in _TICKET_REFERENCE.findall(message)))


_INTAKE_HELP = re.compile(
    r"\b(?:open(?:ing)?|creat(?:e|ing)|start(?:ing)?|fil(?:e|ing)|submit(?:ting)?|put(?:ting)? in|log(?:ging)?)"
    r"\s+(?:(?:a|an|the|new|another|my|facilities|facility|maintenance|service|repair)\s+)*"
    r"(?:ticket|request|work order)\b", re.I)
_INTAKE_NEGATED = re.compile(r"\b(?:don't|do not|not|never|without)\s+(?:want to\s+)?$", re.I)


_REPORT_INTENT = re.compile(
    r"\b(?:(?:report|submit|file)(?:ting|ing)?\s+(?:an?\s+|the\s+)?(?:facilities\s+|maintenance\s+)?(?:issue|problem)"
    r"|(?:issue|problem)\s+to\s+(?:report|submit|file))\b", re.I)


def wants_ticket_intake(message: str) -> bool:
    if ticket_references(message):
        return False
    return any(not _INTAKE_NEGATED.search(message[:match.start()])
               for pattern in (_INTAKE_HELP, _REPORT_INTENT) for match in pattern.finditer(message))


_PHYSICAL_ACCESS = re.compile(
    r"\b(?:locked out|lockout|lost (?:my |the |an? )?(?:(?:office|door|building) )?keys?"
    r"|(?:lost|missing) (?:my |the )?(?:access card|badge|keycard)|(?:door|office|building) keys? (?:is |are )?missing)\b",
    re.I,
)
_DIGITAL_ACCESS = re.compile(r"\b(?:account|email|computer|laptop|password|login|sign-in|software|api key|security key)\b", re.I)


def reports_physical_access_issue(message: str) -> bool:
    return bool(_PHYSICAL_ACCESS.search(message) and not _DIGITAL_ACCESS.search(message))


def looks_like_employee_report(message: str) -> bool:
    """A report can only prepare a draft. The employee still confirms all fields."""
    if ticket_references(message) or _NOT_A_REPORT.search(message):
        return False
    from .ticket_priority import urgency
    if reports_physical_access_issue(message) or (
            not _QUESTION.search(message) and not message.rstrip().endswith("?")
            and urgency("new_request", message) == "urgent"):
        return True
    symptom = bool(_PROBLEM.search(message) or _PHYSICAL_SYMPTOM.search(message) or reports_temperature_issue(message))
    if wants_ticket_intake(message):
        return symptom
    if _OPEN_REQUEST.search(message.strip()):
        return True
    return symptom and not (
        _QUESTION.search(message) or message.rstrip().endswith("?"))


# The model proposes an intent; only the coordinator chooses an allowed handler.
_EMPLOYEE_ACTION_INTENTS = {"payment", "payment_claim", "approval", "dispatch"}
_EMPLOYEE_INTENTS = {"status", "intake", "report", "other", "recap", "other_employee_record", "ticket_privacy", "safety_advice", "verify_resolution"} | _EMPLOYEE_ACTION_INTENTS


MANAGER_REVIEW_VIEWS = {
    "review_dashboard": "Operations summary",
    "review_queue": "Ticket queue",
    "review_service_reports": "Service reports",
    "review_approvals": "Approvals",
    "review_contracts": "Contract library",
    "review_invoice_ledger": "Invoice ledger",
    "review_inspections": "Scheduled inspections",
}
_EXPLICIT_REVIEW = re.compile(
    r"^\s*(?:please\s+)?(?:open|show(?: me)?|bring up)\s+(?:the |my )?"
    r"(dashboard|operations summary|ticket queue|service reports|approvals|"
    r"contract library|invoice ledger|scheduled inspections)[.!?]?\s*$", re.I)
_REVIEW_BY_NAME = {title.casefold(): key for key, title in MANAGER_REVIEW_VIEWS.items()}
_REVIEW_BY_NAME["dashboard"] = "review_dashboard"


_SCOPE_CHANGE = re.compile(
    r"\b(?:extra|additional|expanded|changed|revised|new)\s+(?:(?:repair|service|vendor)\s+)?(?:work|scope|quote|costs?|charges?|services?|repairs?)\b|"
    r"\b(?:outside|beyond|exceed(?:s|ing|ed)?)\s+(?:(?:the|an?|our|current|already)\s+){0,3}(?:approved|authori[sz]ed)\b",
    re.I,
)
_SCOPE_APPROVAL = re.compile(r"\b(?:approv\w*|authori[sz]\w*|sign\s*off|signoff|permission|clearance)\b", re.I)
_SCOPE_ACTION = re.compile(r"\b(?:start|begin|proceed|continue|perform|carry out|go ahead|take on|before|without|until|need)\b", re.I)
_REPORTED_ROOM = re.compile(r"\b(?:room|suite)\s+[0-9]+[a-z]?\b", re.I)


def wants_work_scope_guidance(message):
    """Recognize a question about approval for a changed scope, not an action request."""
    return bool(_SCOPE_CHANGE.search(message) and _SCOPE_APPROVAL.search(message)
                and _SCOPE_ACTION.search(message))


def has_reported_room(message):
    return bool(_REPORTED_ROOM.search(message))


_DASHBOARD_REQUEST = re.compile(
    r"^\s*(?:please\s+)?(?:(?:can|could|would) you\s+)?"
    r"(?:open|show(?: me)?|bring up|pull up|display|give me|provide(?: me)?(?: with)?)\s+"
    r"(?:(?:the|my|our)\s+)?(?:(?:manager(?:['’]s)?|facilities|operations)\s+)?"
    r"(?:dashboard|operations summary)(?:\s+please)?[.!?]?\s*$", re.I)


def explicit_review_view(message):
    if _DASHBOARD_REQUEST.fullmatch(message):
        return "review_dashboard"
    match = _EXPLICIT_REVIEW.fullmatch(message)
    return _REVIEW_BY_NAME[match.group(1).casefold()] if match else None


_CONTRACT_INVENTORY = re.compile(
    r"\b(?:all|every|list|inventory)\b.{0,48}\b(?:contracts|agreements)\b|"
    r"\b(?:what|which)\s+(?:maintenance\s+)?(?:contracts|agreements)\s+(?:do we have|are on file|are available)\b",
    re.I)


def wants_contract_inventory(message):
    return bool(_CONTRACT_INVENTORY.search(message))


_MANAGER_INTENTS = {"vendor_activity", "contract_payments", "ticket_status_board", "spending_report", "maintenance", "contract", "invoice", "worklist", "vendor", "safety_advice", "contract_inventory"} | set(MANAGER_REVIEW_VIEWS)


def _interpret_intent(prompt_name, allowed, message, history=(), *, on_reply=None, conversation=()):
    """Return a validated intent label; never send records or execute an action."""
    import json
    import os

    if os.getenv("FACILITIES_ADVISOR_DEMO") != "1" or os.getenv("FACILITIES_ADVISOR_CHAT_GEMINI") != "1":
        return None
    from .advisor_chat import SENSITIVE, SCENARIO
    if SENSITIVE.search(message) or SCENARIO.match(message) or _NOT_A_REPORT.search(message):
        return None
    from .context_budget import bounded_questions, bounded_turns
    relevant_history = bounded_questions([turn for turn in history[-4:]
                                          if not SENSITIVE.search(turn) and not SCENARIO.match(turn)])
    from .gemini_contract import _explain
    from .prompt_loader import prompt
    try:
        args = {"message": message, "earlier_questions": relevant_history}
        if conversation:
            args["visible_conversation"] = bounded_turns([turn for turn in conversation[-6:]
                if not SENSITIVE.search(turn["text"]) and not SCENARIO.match(turn["text"])])
        instruction = prompt(prompt_name)
        if on_reply is not None:
            instruction += "\n" + prompt("conversation_proposal")
        raw = _explain(json.dumps(args, ensure_ascii=False), system_instruction=instruction).strip()
        label = raw.casefold()
        if label in allowed:
            return label
        fenced = re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.I | re.S)
        if fenced:
            raw = fenced.group(1)
        if on_reply is not None and raw.startswith("{"):
            proposed = json.loads(raw)
            if not isinstance(proposed, dict):
                return None
            mode, reply = proposed.get("mode"), proposed.get("reply")
            if (prompt_name == "specialist_router" and mode == "ticket_lookup"
                    and set(proposed) == {"mode", "order", "limit", "status"}
                    and proposed["order"] == "created_desc" and type(proposed["limit"]) is int
                    and proposed["limit"] == 1 and proposed["status"] in ("any", "open", "closed")):
                return proposed
            if (set(proposed) == {"mode", "reply"} and mode in {"reply", "clarify"}
                    and safe_direct_reply(reply)):
                on_reply(mode, reply.strip())
                return "conversation"
        return None
    except Exception:
        return None


def safe_direct_reply(reply):
    from .advisor_chat import SENSITIVE, _MANUAL_INTAKE
    return (isinstance(reply, str) and 0 < len(reply.strip()) <= 650
            and not SENSITIVE.search(reply) and not _MANUAL_INTAKE.search(reply)
            and not ticket_references(reply)
            and not re.search(r"\b(?:i|we) (?:just |already )?(?:approved|paid|processed|authorized|dispatched|filed|closed)\b", reply, re.I))


_EMPLOYEE_WORK = re.compile(
    r"\b(?:tickets?|work orders?|requests?|issues?|problems?|vendor|supplier|contractor|payments?|"
    r"pay|paid|invoices?|approv\w*|clearance|report\w*|repair\w*|fix\w*|broken|faulty|"
    r"here|at my desk|my office|our building|i keep|i feel|i hear|i see|"
    r"there is|there are|something (?:is|seems))\b", re.I,
)


def interpret_employee_intent(message, history=(), *, on_reply=None, conversation=()):
    # General advice goes straight to the reply model; don't make two provider calls.
    from .advisor_chat import SENSITIVE, SCENARIO
    recap_context = re.search(r"\b(?:recap|catch (?:me|us) up|conversation|chat|discussed|talked about)\b", message, re.I)
    if not (conversation or recap_context or _EMPLOYEE_WORK.search(message) or any(
            _EMPLOYEE_WORK.search(turn) and not SENSITIVE.search(turn) and not SCENARIO.match(turn)
            for turn in history)):
        return None
    return _interpret_intent("employee_intent", _EMPLOYEE_INTENTS, message, history, on_reply=on_reply, conversation=conversation)


def interpret_manager_intent(message, history=(), *, on_reply=None, conversation=()):
    return _interpret_intent("specialist_router", _MANAGER_INTENTS, message, history, on_reply=on_reply, conversation=conversation)


_CONVERSATION_RECAP = re.compile(
    r"\b(?:what (?:was|is) (?:our|this) (?:conversation|chat|discussion)(?: about)?|"
    r"what (?:did|have|were) we (?:discuss(?:ed|ing)?|talk(?:ed|ing)? about)|"
    r"(?:summari[sz]e|recap|remind me about) (?:our|this|the) (?:conversation|chat|discussion)|"
    r"(?:summari[sz]e|recap) what we (?:talked about|discussed))\b", re.I)


# Fail closed for clear ownership language even if the model is unavailable.
_OTHER_OWNER = re.compile(
    r"\b(?:another|other) (?:employee|coworker|colleague)(?:['’]s)?\b|"
    r"\b(?:employee[- ]+[a-z0-9][a-z0-9_-]*|my (?:coworker|colleague|teammate))"
    r"(?:(?:['’]s)? (?:ticket|work order|request|report|issue)\b)", re.I)
_TICKET_PRIVACY_QUESTION = re.compile(
    r"\b(?:who|what (?:people|roles?)|can (?:others|my (?:coworkers|colleagues)))\b.{0,45}"
    r"\b(?:see|access|read|view)\b.{0,45}\b(?:tickets?|requests?|work orders?)\b", re.I)


def employee_chat_intent(message, history=(), *, use_model=False, selected=False, explicit=False, on_reply=None, conversation=()):
    from .employee_status import wants_status
    from .ticket_priority import urgency

    intake = wants_ticket_intake(message)
    status = wants_status(message, history, selected=selected, explicit=explicit, intake=intake)
    report = looks_like_employee_report(message)
    from .safety_advice import risky_self_service
    safety_floor = risky_self_service(message)
    if urgency("new_request", message) == "urgent":
        if safety_floor:
            return "safety_advice"
        if report and not status:
            return "report"
    intent = interpret_employee_intent(message, history, on_reply=on_reply, conversation=conversation) if use_model else None
    if intent == "safety_advice" or safety_floor:
        return "safety_advice"
    if intent == "recap" or (not explicit and _CONVERSATION_RECAP.search(message)):
        return "recap"
    if intent in {"other_employee_record", "ticket_privacy"}:
        return intent
    if _TICKET_PRIVACY_QUESTION.search(message):
        return "ticket_privacy"
    if _OTHER_OWNER.search(message):
        return "other_employee_record"
    if intent == "verify_resolution" or (
            status and re.search(r"\b(?:resolv\w*|fixed|complet\w*)\b", message, re.I)
            and re.search(r"\b(?:not sure|doesn.t (?:seem|sound)|still (?:happening|not|broken)|"
                          r"actually (?:fixed|resolved)|(?:is|was) that accurate)\b", message, re.I)):
        return "verify_resolution"
    if intent in _EMPLOYEE_ACTION_INTENTS:
        return intent  # Advisory label only; this path cannot change a record.
    if explicit:
        return "status" if status else "other"
    if status and intent in {"intake", "report"}:
        return "status"  # A known lookup must never start or change an intake draft.
    if intent:
        return intent
    return "status" if status else "report" if report else "intake" if intake else "other"


# Identify queue intent from independent signals rather than matching a full sentence.
_TIME_OR_ORDER = re.compile(r"\b(?:today(?:[’']?s)?|this (?:morning|afternoon|shift)|right now|first|next)\b", re.I)
_WORK_INTENT = re.compile(
    r"\b(?:do(?:ing)?|handl\w*|tackl\w*|prioriti[sz]\w*|focus|work(?:ing)? on|"
    r"attention|triage|rank|priorit\w*|plan(?:ned|ning|s)?|work|urgent|agenda|worklist|queue|to-do list)\b", re.I
)
_REQUEST = re.compile(r"\b(?:what|which|where|should|needs?|anything|show|give|rank|triage|"
                      r"prioriti[sz]\w*|brief\w*|overdue)\b|\?$", re.I)
_EXPLICIT_QUEUE = re.compile(
    r"\b(?:(?:my|today.s)\s+(?:priorities|priority list|worklist|agenda)|"
    r"(?:daily|shift)\s+(?:briefing|brief|priorities)|(?:open|pending|active)\s+(?:tickets|work orders)|"
    r"what\s+(?:needs|requires)\s+(?:my\s+)?attention)\b", re.I
)
_QUEUE_RANK_REQUEST = re.compile(r"\b(?:list|show|rank|sort|order|triage|prioriti[sz]\w*|which|what)\b", re.I)
_QUEUE_RANK_SUBJECT = re.compile(r"\b(?:tickets|work orders|worklist|queue)\b", re.I)
_QUEUE_RANK_AXIS = re.compile(r"\b(?:severity|priorit\w*|risk|urgent|urgency)\b", re.I)
_SCOPE = re.compile(r"\b(?:this|the selected|the current)\s+(?:ticket|work order|invoice|visit)\b|"
                    r"\b(?:room|suite)\s+\d+\b", re.I)
_DOMAIN_LOOKUP = re.compile(r"\b(?:contract|agreement|policy|vendor|contractor|invoice|quote|proposal|"
                            r"repair|diagnos\w*|budget|inspection|leak)\b", re.I)
_HYPOTHETICAL = re.compile(r"^(?:what if\b|suppose\b|hypothetical|fictional scenario)", re.I)


_ALL_TICKETS = re.compile(
    r"\b(?:all|every)\s+(?:(?:the|our|saved|facilities)\s+)*(?:tickets?|work orders?)\b|"
    r"\b(?:tickets|work orders)\s+status(?:es)?\b|"
    r"\bstatus(?:es)?\s+(?:of|for|on)\s+(?:the\s+)?(?:tickets|work orders)\b", re.I)


def wants_all_ticket_status(message):
    return (not _SCOPE.search(message) and not _HYPOTHETICAL.search(message)
            and not re.search(r"\b(?:open|pending|active|closed|resolved)\s+(?:tickets|work orders)\b", message, re.I)
            and bool(_ALL_TICKETS.search(message)))


def wants_worklist(message, refs, *, selected=False):
    """Recognize time/prioritization requests without swallowing scoped record questions."""
    text = " ".join(message.strip().split())
    if refs or _SCOPE.search(text) or _HYPOTHETICAL.search(text):
        return False
    if _EXPLICIT_QUEUE.search(text) and _REQUEST.search(text):
        return True
    if _QUEUE_RANK_REQUEST.search(text) and _QUEUE_RANK_SUBJECT.search(text) and _QUEUE_RANK_AXIS.search(text):
        return True
    if selected and not re.search(r"\b(?:today(?:[’']?s)?|this (?:morning|afternoon|shift)|my priorities)\b", text, re.I):
        return False
    return (not _DOMAIN_LOOKUP.search(text) and bool(_TIME_OR_ORDER.search(text)
            and _WORK_INTENT.search(text) and _REQUEST.search(text)))
