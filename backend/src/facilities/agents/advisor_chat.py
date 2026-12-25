
"""Read-only advisor chat: role and work-order access are verified by the portal first."""
from decimal import Decimal, InvalidOperation
import json
import os
import re
from .evidence_resolution import compare_evidence, evidence_outcome, make_resolution, resolution_text
from .prompt_loader import prompt

STATUS = {
    "paused_for_approval":"Waiting for manager review.",
    "running":"Facilities is processing the request.",
    "approved_diagnosis_pending":"A diagnostic visit was approved and still needs to be arranged. Repair is not approved.",
    "approved_followup_pending":"Review approved. Facilities follow-up is still pending.",
    "in_progress":"The ticket is in progress. This does not authorize additional work or confirm repair.",
    "work_verified":"Facilities verified the work.",
    "rejected":"The request was not approved.",
    "closed":"The work order is closed.",
    "completed":"The work order is closed.",
    "finished":"The review ended; this does not confirm completed work.",
    "new_request":"The ticket is new. No quote or invoice is recorded.",
    "diagnosis_to_schedule":"The diagnostic visit still needs to be arranged.",
    "awaiting_quote":"Diagnostic findings were recorded and the quote is still pending.",
    "quote_received":"A quote was received; work is not complete.",
}
AGENT = {"maintenance":"Maintenance Specialist","contract":"Contract Specialist","invoice":"Invoice & Budget Specialist"}


def _route(text):
    if re.search(r"\b(invoice|bill|payment|budget|variance|overage|paid|pay|quotes?|proposal)\b",text,re.I):
        return "invoice"
    if re.search(r"\b(contracts?|agreements?|clauses?|coverage|rate|terms|warrant(?:y|ies))\b",text,re.I):
        return "contract"
    return None


def _automatic_topic(role, question, history, use_gemini):
    direct=_route(question)
    if direct:
        return direct
    if re.search(r"\b(?:what kind|what type|which category|what is this ticket|work status|what should i do next|next step|where are we on this ticket)\b",question,re.I):
        return "maintenance"
    if re.search(r"\b(?:why.{0,40}(?:hold|review|approval)|what.{0,30}blocking|hold reason)\b", question, re.I):
        return "maintenance"
    if history and re.match(
            r"^\s*(?:and )?(?:what about (?:it|that|this|those)|"
            r"how much (?:is|will|does|did|would) (?:it|that|this)|"
            r"why (?:is|was|would|did) (?:it|that|this)|can you explain (?:it|that|this))\b",
            question, re.I):
        prior_topic = _route(history[-1])
        if prior_topic:
            return prior_topic
    # Routing never grants access. Employees always get their request assistant and
    # manager-only facts are never added to an employee's model context.
    if (role!="manager" or not use_gemini or os.getenv("FACILITIES_SPLIT_MODE")!="1"
            or os.getenv("FACILITIES_ADVISOR_CHAT_GEMINI")!="1" or SENSITIVE.search(question)):
        return "maintenance"
    try:
        from gemini_contract import _explain
        candidate=_explain(json.dumps({"question":question},ensure_ascii=False),
                           system_instruction=prompt("specialist_router")).strip().casefold()
        if candidate in AGENT:
            return candidate
    except Exception:
        pass
    return "maintenance"


AGREEMENT_TYPES = {
    "elevator":r"\b(elevator|lift)\b", "generator":r"\bgenerator\b",
    "hvac":r"\b(hvac|air handler)\b", "pest-control":r"\bpest\b",
    "snow-landscaping":r"\b(snow|landscaping|grounds)\b", "fire-sprinkler":r"\bsprinklers?\b",
}
TICKET_REFERENCE = re.compile(r"\b(?:this|current|selected)\s+(ticket|request|work order)\b", re.I)
AGREEMENT_LIST = re.compile(r"\b(?:list|which|what)\b.{0,45}\b(?:planned maintenance contracts|available contracts|contracts do we have)\b", re.I)
CONTRACT_FOCUS = {
    "annual_fee":(r"\b(annual fee|annual price|annual cost|fixed fee|how much|fee|price|cost|charge|per year)\b", {"F-01"}),
    "schedule":(r"\b(schedule|how often|frequency|how many visits|quarterly|monthly|which months)\b", {"PM-01"}),
    "included":(r"\b(include[sd]?|inclusion|cover[sd]?|scope|what.*do they do)\b", {"S-01","S-02","S-03"}),
    "exclusions":(r"\b(exclu\w+|not included|not covered|fix.*deficien\w+|repair\w*)\b", {"S-02","S-03","F-02","F-03","F-04"}),
    "dates":(r"\b(term|start|end|expire\w*|renew\w*|how long)\b", {"T-01"}),
    "extra_labor_or_parts":(r"\b(extras?|hourly|diagnos\w*|callout|labor|markup|parts|overtime|per hour)\b", {"F-02","F-03","F-04","S-02"}),
    "reports":(r"\b(report\w*|document\w*|records|deliverable\w*)\b", {"A-01","C-18","S-03"}),
}


def _agreement_context(message, history):
    """Resolve a follow-up from recent questions, never from another user's records."""
    if TICKET_REFERENCE.search(message) or SCENARIO.match(message):
        return message
    if AGREEMENT_LIST.search(message):
        return message
    if any(re.search(pattern,message,re.I) for pattern in AGREEMENT_TYPES.values()):
        return message if re.search(r"\b(contract|agreement)s?\b",message,re.I) else message+" contract"
    if not (re.search(r"\b(it|its|that|they|their|what about|and|how much|how often)\b",message,re.I)
            or any(re.search(rule,message,re.I) for rule,_ in CONTRACT_FOCUS.values())):
        return message
    for prior in reversed(history):
        if SENSITIVE.search(prior) or SCENARIO.match(prior):
            continue
        if TICKET_REFERENCE.search(prior) or AGREEMENT_LIST.search(prior) or _route(prior)=="invoice":
            break
        if any(re.search(pattern,prior,re.I) for pattern in AGREEMENT_TYPES.values()):
            return prior if re.search(r"\b(contract|agreement)s?\b",prior,re.I) else prior+" contract"
    return message


def _named_agreements(message, focus_on=None):
    """Optional manager-only library lookup grounded in registered fictional contracts."""
    if not re.search(r"\b(contract|agreement)s?\b",message,re.I) or SCENARIO.match(message):
        return [], []
    if re.search(r"\b(?:this|current|selected)\s+(ticket|request|work order)\b",message,re.I):
        return [], []
    matching={name for name,pattern in AGREEMENT_TYPES.items() if re.search(pattern,message,re.I)}
    listing=bool(AGREEMENT_LIST.search(message))
    claim=focus_on or message
    focus=set()
    for pattern,codes in CONTRACT_FOCUS.values():
        if re.search(pattern,claim,re.I):
            focus.update(codes)
    # A labor/parts cost is not the same as the annual fixed inspection fee.
    if focus & {"F-02","F-03","F-04"} and not re.search(r"\b(annual|fixed|per year)\b",claim,re.I):
        focus.discard("F-01")
    if not matching and not listing:
        return [], []
    from contextlib import suppress
    from planned_contracts import list_planned_contracts, find_planned_clauses
    lines=[];links=[]
    with suppress(OSError,ValueError,RuntimeError):
        records=list_planned_contracts()
        for row in [r for r in records if listing or r["category"] in matching][:8]:
            ident=row["document_id"]
            heading=f'{row["title"]} ({ident}, revision {row["revision"]}, {row["site"]})'
            line=f'{heading}: {row["effective_date"]} through {row["expires_on"]}. {row["schedule"]}'
            first_page = 1
            if not listing:
                clauses = find_planned_clauses(ident, focus)
                if clauses:
                    first_page = clauses[0][0]
                    line = heading+": "+" ".join(f"Clause {code}: {body} (p. {page})." for page,code,body in clauses)
            lines.append(line)
            links.append({"label":"Open "+ident,"path":f"/portal/contract-source/{ident}#page={first_page}"})
    return lines,links


def _usd(value):
    try:
        val=Decimal(str(value))
        return f"${val:,.2f}" if val.is_finite() else "not recorded"
    except (ValueError,InvalidOperation):
        return "not recorded"


CATEGORY = {
    "hvac":"HVAC service request", "elevator":"elevator repair request",
    "generator":"generator service request", "pest":"pest control request",
    "building":"building repair request", "plumbing":"plumbing service request",
    "electrical":"electrical service request", "inspections":"inspection request",
}
ROLE_NAMES = {"employee", "maintenance", "contract", "invoice"}
SCENARIO = re.compile(r"^(?:fictional scenario[.:]|hypothetical(?: scenario)?[.:]|what if\b|suppose\b)",re.I)

# Intended workflow guidance, not claims that every control is wired in the demo.

SENSITIVE = re.compile(
    r"\b(?:https?://|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:api[ _-]?key|password|passcode|token|ssn)\s*[:=]|\d{3}-\d{2}-\d{4})",
    re.I,
)


# A model reply cannot turn conversational intake into a manual form workflow.
_MANUAL_INTAKE = re.compile(
    r"\b(?:go to|navigate to|head to|open|select|choose|click|use)\b.{0,60}"
    r"\b(?:new request|request form|workspace help|my requests)\b"
    r"|\b(?:fill (?:out|in)|complete)\b.{0,30}\b(?:request|ticket|intake)\s+form\b"
    r"|\b(?:choose|select)\s+(?:your |the )?building\b.{0,80}\b(?:describe|issue|submit|paste)\b",
    re.I | re.S,
)


def _employee_model_context(history):
    return [question for question in history
            if not SENSITIVE.search(question) and not SCENARIO.match(question)]


def _model_reply(speaker, role, topic, question, history, facts):
    if os.getenv("FACILITIES_ADVISOR_DEMO")!="1" or os.getenv("FACILITIES_ADVISOR_CHAT_GEMINI")!="1":
        return None, "disabled"
    if SENSITIVE.search(question):
        return None, "private_input"
    role_name = "employee" if role == "employee" else topic
    if role_name not in ROLE_NAMES:
        return None, "disabled"
    rule = prompt("role_"+role_name)
    instruction = prompt("ticket_chat", speaker=speaker, rule=rule)
    if SCENARIO.match(question):
        instruction = (prompt("scenario_chat", speaker=speaker)
                       + ("This user is an employee. Give employee-appropriate next steps and refer restricted financial or contract questions to a manager. " if role=="employee" else "")
                       + prompt("scenario_rules"))
        facts={"mode":"hypothetical; no saved ticket records supplied"}
        history=()
    try:
        from gemini_contract import _explain
        reply=_explain(
            json.dumps({"current_ticket_facts":facts,
                         "earlier_questions":(_employee_model_context(history) if role == "employee" else
                                             [q for q in history[-4:] if not SENSITIVE.search(q)]),
                        "current_question":question},ensure_ascii=False),
            system_instruction=instruction,
        ).strip()[:850]
        return (reply, None) if reply else (None, "no_model_text")
    except Exception as error:
        code=getattr(error,"code",None)
        reason="model_rate_limit" if code==429 else "model_timeout" if isinstance(error, TimeoutError) else "model_unavailable"
        return None, reason


def _invoice_evidence_resolution(ticket, review, message):
    """Describe the exact work-order reconciliation without authorizing or recording an action."""
    review = review or {}
    facts = {item.get("label"): item.get("value") for item in review.get("findings", ())}
    links = [item for item in (review.get("invoice_links") or ())
             if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", str(item.get("id") or ""))]
    named = [item for item in links if re.search(r"(?<![\w-])"+re.escape(item["id"])+r"(?![\w-])", message, re.I)]
    order = str(ticket.get("id") or "This work order")
    status = STATUS.get(ticket.get("status"), "No reliable work status is recorded.")
    if SENSITIVE.search(order):
        order = "This work order"
    evidence = [{"source": order, "label": "Work status", "value": status}]
    def add(source, label, value):
        value = str(value or "").strip()
        if value and not SENSITIVE.search(value) and not SENSITIVE.search(source):
            evidence.append({"source": source, "label": label, "value": value})
    if len(links) > 1 and len(named) != 1:
        for item in links[:6]:
            add(item["id"], "Saved invoice status", str(item.get("status") or "Not shown").replace("_", " "))
        return make_resolution("invoice_selection",
            summary="More than one invoice is linked. I won't combine charges from different invoices.",
            next_question="Which invoice should I check?",
            choices=[{"id": item["id"], "label": item["id"]} for item in links[:6]],
            evidence=evidence, blocks=True)

    row = named[0] if named else next(iter(links), None)
    docs = review.get("spend_documents") or ()
    quote_doc = next((doc for doc in docs if doc.get("kind") == "quote"), None)
    invoice_doc = next((doc for doc in docs if doc.get("kind") == "invoice"), None)
    lifecycle = review.get("spend_lifecycle") or {}
    verified = bool(lifecycle.get("closed_at") and lifecycle.get("verified_at")) or ticket.get("status") == "work_verified"
    add(order, "Completion evidence", facts.get("Work completion"))
    add(order, "Work authorization", facts.get("Work approval"))
    def amount(value):
        try:
            parsed = Decimal(str(value))
            return parsed if parsed.is_finite() and parsed >= 0 else None
        except (InvalidOperation, ValueError):
            return None

    if row:
        billed, quoted = amount(row.get("amount")), amount(row.get("approved_amount"))
        invoice_source, quote_source = row["id"], "Approved quote in invoice ledger"
        invoice_status = row.get("status")
        add(invoice_source, "Saved invoice status", str(invoice_status or "Not shown").replace("_", " "))
    else:
        billed = amount(invoice_doc.get("amount")) if invoice_doc else None
        quoted = amount(quote_doc.get("amount")) if quote_doc else None
        invoice_source = invoice_doc.get("source", "Linked invoice") if invoice_doc else "Linked invoice"
        quote_source = quote_doc.get("source", "Linked quote") if quote_doc else "Linked quote"
        invoice_status = None

    if billed is not None:
        add(invoice_source, "Invoice amount", _usd(billed))
    if quoted is not None:
        add(quote_source, "Approved quote amount" if row else "Practice quote (not work authorization)", _usd(quoted))
    comparison = compare_evidence(billed, quoted)
    if facts.get("Spend evidence"):
        add(order, "Document verification", facts["Spend evidence"])
    if comparison == "missing":
        if not row and not invoice_doc:
            summary = ("No invoice is linked to this work order; I can't compare it or infer payment."
                       if not facts.get("Spend evidence") else
                       "The linked invoice evidence could not be verified; I can't compare it or infer payment.")
            question = "Is there an invoice for this work order that should be linked?"
        else:
            summary = "I can't verify both amounts for this invoice and its linked quote. Keep invoice approval pending."
            question = "Can you provide the verified invoice and the quote it references?"
        return make_resolution("invoice_missing_evidence", summary=summary, next_question=question,
                               evidence=evidence, blocks=True)

    difference = billed - quoted
    mismatch_hold = invoice_status in {"hold_mismatch", "correction_requested"}
    verification_hold = invoice_status == "hold_work_verification"
    if comparison == "conflict" or mismatch_hold:
        if difference:
            side = "above" if difference > 0 else "below"
            selected_quote = "approved quote" if row else "linked practice quote"
            summary = f"The invoice is {_usd(abs(difference))} {side} the {selected_quote}."
            add(invoice_source, "Difference from linked quote", _usd(difference))
        else:
            summary = "The recorded amounts match, but the ledger still flags a mismatch or correction."
        if mismatch_hold or verification_hold:
            summary += " Leave the recorded hold or correction in place."
        else:
            summary += " Reconcile the difference before any approval."
        if not verified or verification_hold:
            summary += " Verified completion is not established for approval in this view."
        return make_resolution("invoice_conflict", summary=summary,
                               next_question="Can you reconcile the invoice against the approved scope and itemized quote?",
                               evidence=evidence, blocks=True)
    if verification_hold or not verified:
        return make_resolution("invoice_missing_evidence",
                               summary="The amounts match, but verified completion is not established for approval in this view.",
                               next_question="Is there a manager-verified service report for this work order?",
                               evidence=evidence, blocks=True)
    return None


def answer(ticket, role, message, specialty, review=None, history=(), use_gemini=False, *, general=False, routed_topic=None, route_checked=False):
    stage=STATUS.get(ticket.get("status"),"No reliable work status is recorded.")
    employee_help="Open New request, choose the building and issue, then describe the problem. Use My requests to track it after you submit."
    if os.getenv("FACILITIES_SPLIT_MODE") == "1":
        employee_help=("You can report a facilities problem or check your own requests right here. "
                       "If something isn't right, tell me what's happening and where, and I'll help prepare a draft for your review.")
    manager_help="Use Tickets to open a work order, or ask me about a named fictional contract. Select a work order before asking about a specific repair, invoice, or decision."
    general_facts={"scope":"General workspace guidance only; no specific work order has been selected.",
                   "workspace_help":employee_help if role=="employee" else manager_help}
    kind=CATEGORY.get(ticket.get("category"),"facilities request")
    from .chat_coordinator import plan_chat
    split = os.getenv("FACILITIES_SPLIT_MODE") == "1"
    hypothetical = bool(SCENARIO.match(message))
    safe_history = tuple(q for q in history if not SENSITIVE.search(q) and not SCENARIO.match(q))
    plan = plan_chat(role, message, safe_history,
                     has_ticket=split and not general and not hypothetical and specialty=="auto")
    topic = (routed_topic if routed_topic in AGENT else None) or (
        (plan.lead or _automatic_topic(role,message,history,use_gemini and not route_checked))
        if specialty=="auto" else specialty)
    joint_advice = topic == plan.lead == "maintenance" and plan.intent in {"advise", "overview"}
    scenario_reply="I can answer fictional scenarios with live Gemini, but it is unavailable for this question. No action was taken."
    type_question=bool(re.search(r"\b(?:what kind|what type|which category|what is this ticket)\b", message, re.I))
    category_answer=f"This is a {kind}." if not kind.startswith(("HVAC", "elevator", "electrical", "inspection")) else f"This is an {kind}."
    place = str(ticket.get("location") or "")[:160]
    if SENSITIVE.search(place):
        place = ""
    if role=="employee":
        speaker="Facilities Request Assistant"
        if topic in {"contract","invoice"}:
            return {"agent":speaker,"reply":"Contract terms, invoices, and budget details are available only in the manager view.","links":[],"source":"records","model_status":"role_restricted"}
        facts=general_facts if general else {"ticket_type":kind,"work_status":stage}
        if split and place:
            facts["location"] = place
        live, reason=_model_reply(speaker,role,topic,message,history,facts) if use_gemini else (None, "local_only")
        if split and general and live and not hypothetical and _MANUAL_INTAKE.search(live):
            live, reason = None, "manual_intake_redirect"
        return {"agent":speaker,"reply":live or (scenario_reply if hypothetical else employee_help if general else category_answer if type_question else stage),
                "links":[],"source":"gemini" if live else "records","model_status":reason,
                "evidence":[{"specialist":"Maintenance Specialist","label":"Saved ticket status","value":stage}]
                if split and not general and not hypothetical else []}
    if split and not hypothetical and not general and topic == "maintenance" and ticket.get("urgency") == "urgent":
        from .ticket_priority import SAFETY_ACTION, SAFETY_EVIDENCE
        return {"agent": "Maintenance Specialist", "source": "records", "model_status": None,
                "links": [],
                "reply": SAFETY_EVIDENCE + " " + SAFETY_ACTION
                         + " Do not wait for a contract check to address the reported hazard. "
                         "Check scope and coverage before authorizing vendor work.",
                "evidence": [{"specialist": "Maintenance Specialist", "label": "Saved hazard report",
                              "value": SAFETY_EVIDENCE}]}
    findings={f["label"]:f["value"] for f in (review or {}).get("findings",[]) if "label" in f and "value" in f}
    links=[]
    if topic=="contract":
        context_message=_agreement_context(message,history)
        agreements,library_links=_named_agreements(context_message,message) if os.getenv("FACILITIES_SPLIT_MODE")=="1" else ([],[])
        citation=findings.get("Contract source")
        if agreements:
            reply=" ".join(agreements)
            links=library_links
        elif citation:
            details=[findings.get(label,"") for label in ("Contract finding","Contract coverage","Labor-only minimum (USD)")]
            reply=" ".join(v for v in details[:2] if v) or "A contract source is recorded."
            if details[2]:
                reply+=f" Recorded labor-only minimum: {_usd(details[2])}. This is not a spending cap."
            reply+=f" Source: {citation}."
            match=re.match(r"^(DEMO-(?:HVAC|ELEV|GEN|PEST)-20\d\d)\s*/.*?/\s*p\.\s*(\d+)",citation)
            if match:
                links.append({"label":"Open cited contract","path":f"/portal/contract-source/{match[1]}#page={match[2]}"})
        else:
            reply="No verified contract clause is recorded. Ask the contract owner before relying on coverage."
    elif topic=="invoice":
        from urllib.parse import quote
        rows=(review or {}).get("invoice_links",[])
        named_rows = [row for row in rows if row.get("id") and
                      re.search(r"(?<![\w-])"+re.escape(row["id"])+r"(?![\w-])", message, re.I)]
        if len(named_rows) == 1:
            rows = named_rows
        labels={"hold_mismatch":"On hold: amount difference","correction_requested":"Correction requested locally",
                "simulated_paid":"Simulated paid","approved":"Approved, not paid","pending_review":"Pending review",
                "hold_work_verification":"On hold: work verification required"}
        documents = (review or {}).get("spend_documents", [])
        quote_doc = next((doc for doc in documents if doc["kind"] == "quote"), None)
        invoice_doc = next((doc for doc in documents if doc["kind"] == "invoice"), None)
        if quote_doc:
            quote_total = Decimal(quote_doc["amount"])
            reply = f'The fictional quote is {_usd(quote_total)} for {quote_doc["scope"]} ({quote_doc["source"]}).'
            if invoice_doc:
                billed = Decimal(invoice_doc["amount"])
                variance = billed - quote_total
                if variance:
                    side = "above" if variance > 0 else "below"
                    advice = f'That is {_usd(abs(variance))} {side} the quote. Reconcile the difference and verify work before considering approval.'
                else:
                    advice = "The amounts match. Verify the work and authorization before considering approval."
                lifecycle = (review or {}).get("spend_lifecycle") or {}
                if lifecycle.get("verified_at"):
                    completion = "Completed and closed work was verified; invoice review is still separate."
                else:
                    completion = ("The lifecycle records the work as closed, but manager verification is not recorded. Do not approve payment yet."
                                  if lifecycle.get("closed_at") else
                                  "The records don't establish completed and verified work. Do not approve payment yet.")
                reply += f' The invoice is {_usd(billed)} ({invoice_doc["source"]}). {advice} {completion} This is a read-only practice invoice; no payment was recorded.'
                if re.search(r"\b(?:line items?|itemiz\w*|breakdown|labor|materials|parts|tax|fees|"
                             r"reconcil\w*|difference|compare|variance|budget|cost center|dates?|terms)\b",message,re.I):
                    changes = []
                    for label, value in invoice_doc.get("itemized", {}).items():
                        quoted_line = quote_doc.get("itemized", {}).get(label)
                        if quoted_line is not None:
                            delta = Decimal(value) - Decimal(quoted_line)
                            if delta or re.search(r"\bitemiz\w*|line items?|breakdown\b",message,re.I):
                                changes.append(f"{label}: billed {_usd(value)} vs quoted {_usd(quoted_line)}")
                    if changes:
                        reply += " Line items: " + "; ".join(changes) + "."
                    reply += (f' Cost center {invoice_doc["cost_center"]}; service {invoice_doc["service_date"]}; '
                              f'issued {invoice_doc["issue_date"]}. {invoice_doc["terms"]}.')
            else:
                lifecycle = (review or {}).get("spend_lifecycle") or {}
                if lifecycle.get("verified_at") and lifecycle.get("closed_at"):
                    reply += (" The repair is closed and verified, but no invoice has arrived."
                              " Keep the invoice follow-up open and leave actual spend unchanged.")
                else:
                    reply += " No invoice is recorded for this work order. Review the proposed scope before authorizing work."
        elif (review or {}).get("spend_lifecycle"):
            reply = stage + (" I couldn't verify the linked quote or invoice." if findings.get("Spend evidence")
                             else " There is no quote or invoice to compare.")
        elif rows:
            bits=[]
            for row in rows[:6]:
                ident=str(row.get("id",""))
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}",ident):
                    continue
                bits.append(f"{ident}: {labels.get(row.get('status'),'Review required')}. "
                            f"Billed {_usd(row.get('amount'))}; quote {_usd(row.get('approved_amount'))}; "
                            f"difference {_usd(row.get('variance'))}.")
                links.append({"label":f"Open {ident}","path":"/portal/ledger?invoice="+quote(ident,safe="")})
            reply=" ".join(bits) or "No usable linked invoice record is available."
        else:
            reply="No invoice is linked to this work order. No payment can be inferred."
    else:
        reply=stage
        hold=(review or {}).get("hold")
        if hold:
            reply+=" The manager has placed the review on hold."
        recommendation=findings.get("Maintenance recommendation (Gemini)") or findings.get("Maintenance recommendation")
        if recommendation and not hold:
            reply+=" Saved recommendation: "+recommendation
    speaker=AGENT[topic]
    if general:
        facts=dict(general_facts)
        reply=manager_help
    else:
        facts={"ticket_type":kind,"work_status":stage,"specialist_evidence":reply[:3500]}
    if topic=="contract" and agreements:
        reply=" ".join(agreements)
        facts={"contract_library_evidence":reply[:4500],"scope":"fictional planned maintenance contract library, not this ticket"}
    elif (topic=="invoice" and not hypothetical and os.getenv("FACILITIES_SPLIT_MODE")=="1"
          and re.search(r"\b(?:budget|forecast|capex|opex|committed spend)\b",message,re.I)):
        from ..reporting.metrics import budget_totals
        budget=budget_totals()
        facts["budget"]=budget
        if budget["actual_cents"] is not None:
            reply=("Fictional budget snapshot: actual "+_usd(Decimal(budget["actual_cents"])/100)
                   +", committed "+_usd(Decimal(budget["committed_cents"])/100)
                   +", forecast "+_usd(Decimal(budget["forecast_cents"])/100)+".")

    evidence = []
    leak_triage = False
    def record(specialist, label, value):
        value = str(value or "").strip()[:1200]
        if value and value.lower() != "none" and not SENSITIVE.search(value):
            evidence.append({"specialist":specialist,"label":label,"value":value})

    if split and not hypothetical and not general and topic == "maintenance":
        hold_note = (review or {}).get("hold")
        reason_question = re.search(
            r"\bwhy\b|\b(?:reason|what is blocking|what's blocking)\b",message,re.I)
        asked_next = re.search(r"\b(?:next step|what should|what now|what can i do|how should)\b",message,re.I)
        issue = str(ticket.get("description") or "").strip()[:650]
        if issue and not SENSITIVE.search(issue):
            record("Work-order record", "Issue reported by employee", issue)
        if hold_note:
            if isinstance(hold_note, str) and not SENSITIVE.search(hold_note):
                record("Manager review", "Saved hold reason", hold_note)
            if reason_question or asked_next:
                saved_reason = next((x["value"] for x in evidence if x["label"] == "Saved hold reason"), None)
                reply = ("A manager put this work order on hold. Their note says: " + saved_reason + " "
                         if saved_reason else "A manager put this work order on hold, but no shareable reason is recorded. ")
                reply += "Check what evidence the note calls for before clearing the hold or arranging work."
        elif ticket.get("status") == "paused_for_approval":
            review_reason = findings.get("Review reason")
            if review_reason:
                record("Manager review", "Why this needs review", review_reason)
            if reason_question:
                reply = "This is waiting for a manager's decision; there is no active manager hold."
                verified_reason = next((x["value"] for x in evidence if x["label"] == "Why this needs review"), None)
                if verified_reason:
                    reply += " Recorded reason: " + verified_reason
                elif not findings.get("Contract source"):
                    reply += " There isn't a verified contract clause on this ticket. Check coverage before authorizing work."
                else:
                    reply += " No separate review reason is recorded."
        decision = (review or {}).get("decision")
        if decision:
            record("Manager review", "Last recorded decision", decision)
        if (review or {}).get("actions"):
            labels = [row["label"] for row in review["actions"] if isinstance(row.get("label"), str)]
            record("Manager review", "Actions currently allowed", ", ".join(labels))

    if split and not hypothetical:
        if topic == "contract" and agreements:
            record("Contract Specialist", "Contract PDF findings", reply)
        elif not general:
            record("Maintenance Specialist", "Saved work-order status", stage)
            if topic in {"maintenance", "contract"}:
                record("Contract Specialist", "Clause", findings.get("Contract source"))
                record("Contract Specialist", "Coverage", findings.get("Contract coverage"))
                minimum = findings.get("Labor-only minimum (USD)")
                if minimum:
                    record("Contract Specialist", "Labor minimum, not a price cap", _usd(minimum))
            if joint_advice and not findings.get("Contract source"):
                record("Contract Specialist", "Coverage not verified",
                       "No verified contract clause is linked to this work order. That does not prove the job is excluded.")
            if topic == "maintenance" and not (review or {}).get("hold"):
                record("Maintenance Specialist", "Recorded recommendation", recommendation)
            if topic == "invoice" and ((review or {}).get("invoice_links") or (review or {}).get("spend_documents")):
                record("Invoice & Budget Specialist", "Invoice and quote comparison", reply)
            if "invoice" in plan.gather:
                completion = findings.get("Work completion")
                if completion:
                    record("Maintenance Specialist", "Completion evidence", completion)
                elif ticket.get("status") == "work_verified":
                    record("Maintenance Specialist", "Completion evidence", "The work order is marked verified.")
                else:
                    record("Maintenance Specialist", "Completion evidence", "Verified completion is not shown in these records.")
                rows = (review or {}).get("invoice_links", [])
                if any(row.get("status") == "hold_mismatch" for row in rows):
                    reply += " Keep the invoice on hold. Compare it with the approved scope and request an itemized correction before considering approval."
            if place:
                facts["location"] = place
        if general and topic == "invoice" and "budget" in facts:
            record("Invoice & Budget Specialist", "Fictional budget snapshot", reply)
        if joint_advice:
            has_hold = bool((review or {}).get("hold"))
            reported = str(ticket.get("description") or "")[:650]
            leak_triage = (not has_hold and not findings.get("Contract source")
                           and ticket.get("category") == "plumbing"
                           and ticket.get("status") == "paused_for_approval"
                           and bool(re.search(r"\bleak(?:s|ing)?\b",reported,re.I)))
            if leak_triage:
                advice = ("Confirm whether the leak is still active or contained. If active, have onsite Facilities assess it "
                          "promptly while coverage is checked. If contained, verify repair scope and contract coverage before authorizing vendor work.")
                record("Maintenance Specialist", "Conditional next step", advice)
                reply = ("I can't verify contract coverage from the records linked to this ticket. "
                         "Is the leak still active? If it is, I'd have onsite Facilities assess it promptly while we check coverage. "
                         "If it's contained, confirm the repair scope and coverage before authorizing a vendor.")
            elif has_hold:
                hold_reason = next((x["value"] for x in evidence if x["label"] == "Saved hold reason"), None)
                reply = "Keep the hold in place. " + ("The saved reason is: " + hold_reason if hold_reason else "No shareable reason is recorded.")
            elif findings.get("Contract source"):
                reply = (str(recommendation or "Review the verified coverage and proposed scope before deciding.")
                         + " Contract source: " + str(findings["Contract source"]) + ".")
            else:
                reply = "I can't verify coverage from the linked records. " + str(
                    recommendation or "Ask the contract owner to confirm coverage and verify the scope before approving vendor work.")
            if plan.intent == "overview":
                issue = next((item["value"] for item in evidence if item["label"] == "Issue reported by employee"), None)
                if issue:
                    reply = "Reported issue: " + issue.rstrip(".") + ". " + reply
        if plan.intent in {"advise", "overview", "hold"}:
            facts["conversation_goal"] = plan.intent
            facts["recommended_answer_basis"] = reply
        if evidence:
            facts["specialist_inputs"] = evidence
        if (not joint_advice and topic == "maintenance" and not general and not type_question
                and re.search(r"\b(?:next step|what should|what now|what can i do|how should)\b",message,re.I)):
            if (review or {}).get("hold"):
                pass  # The hold answer above already includes the note and the next step.
            elif recommendation:
                reply = str(recommendation)
                if findings.get("Contract source"):
                    reply += " Contract source: " + str(findings["Contract source"]) + "."
            elif ticket.get("status") == "paused_for_approval":
                reply = "Review the ticket first. There isn't a recorded maintenance recommendation yet. Don't authorize work until you have enough evidence."

    resolving_invoice = (split and not hypothetical and not general and topic == "invoice"
                         and "budget" not in facts)
    invoice_resolution = _invoice_evidence_resolution(ticket, review, message) if resolving_invoice else None
    if invoice_resolution:
        for item in invoice_resolution["evidence"]:
            record(item["source"], item["label"], item["value"])
        # An unverified or conflicting financial record is the answer, not optional model framing.
        # Preserve the verified line-item details, but don't let unrelated invoice rows muddy the conclusion.
        if invoice_resolution["kind"] == "invoice_selection":
            reply = resolution_text(invoice_resolution)
        else:
            reply = reply + "\n\n" + resolution_text(invoice_resolution)
        live, reason = None, "local_only"
    else:
        live, reason=_model_reply(speaker,role,topic,message,history,facts) if use_gemini else (None, "local_only")
    if leak_triage and live and not (
        re.search(r"\b(?:leak|water)\b",live,re.I)
        and re.search(r"\b(?:active|still leaking|ongoing|contained)\b",live,re.I)
        and re.search(r"\b(?:assess|inspect|check|triage|evaluate)\b",live,re.I)
    ):
        live, reason = None, "recommendation_missing_next_step"
    if split and topic == "maintenance" and live:
        # Contract citations are about scope and fees. Manager authorization is a separate workflow rule.
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", live):
            if (re.search(r"\b(?:clause|section)\b|\b[A-Z]{1,3}-\d{2}\b", sentence, re.I)
                    and re.search(r"\b(?:approv\w*|authoriz\w*|permission|sign.off)\b", sentence, re.I)):
                live, reason = None, "unverified_approval_claim"
                break
    return {"agent":speaker,"reply":live or (scenario_reply if hypothetical else category_answer if type_question and not general else reply),
            "links":[] if hypothetical else links,"source":"gemini" if live else "records","model_status":reason,"evidence":evidence,
            **({"resolution":invoice_resolution, "lookup_outcome":evidence_outcome(invoice_resolution)}
               if invoice_resolution else {})}
