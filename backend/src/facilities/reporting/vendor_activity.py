
"""Read-only vendor analytics for manager chat; count evidence, not contract clauses."""
import calendar
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

from ..agents.advisor_chat import AGREEMENT_TYPES, SCENARIO, SENSITIVE
from ..agents.contract_payments import _matches, _ACTION
from ..agents.evidence_resolution import LookupOutcome
from ..db.vendor_directory import VENDOR_DIRECTORY
from .spending import _ALIASES, _LABELS, _dates, _read, report_category

_VENDOR = re.compile(r"\b(?:vendor|contractor|company|provider|supplier)\b", re.I)
_REFERENCE = re.compile(r"\b(?:they|them|their|the same (?:vendor|company|contractor)|(?:this|that) (?:company|vendor|contractor|provider))\b", re.I)
_VISITS = re.compile(r"\b(?:how many|number of|count|total)\b.{0,55}\b(?:services?|visits?|jobs?|repairs?|work orders?)\b|\b(?:service|work|visit) history\b|\bhow many times\b.{0,65}\b(?:servic\w*|visit\w*|repair\w*|called out)\b", re.I)
_PAYMENTS = re.compile(r"\b(?:how much|total|amount)\b.{0,60}\b(?:paid|pay|spent|spend|payments?)\b|\b(?:payment|spending) history\b", re.I)
_AGREEMENTS = re.compile(r"\b(?:how many|number of|count|total)\b.{0,45}\b(?:contracts?|agreements?)\b", re.I)
# Everyday follow-ups still need a vendor to resolve from the current thread.
_CASUAL_VISIT_COUNT = re.compile(
    r"\bhow many times\b.{0,55}\b(?:come (?:out|by|over)|came (?:out|by|over)|"
    r"stop(?:ped)? by|show(?:ed)? up)\b", re.I)
_CASUAL_PAID_TOTAL = re.compile(
    r"\bwhat did (?:we|i|our team)\s+(?:end up\s+)?(?:pay|spend)\b", re.I)
_CONTRACT_TERMS = re.compile(r"\b(?:covered|included|scheduled|required|per (?:contract|agreement)|under the terms)\b", re.I)
_HISTORICAL_AGREEMENTS = re.compile(r"\b(?:active|in effect|expired|valid|was|were)\b", re.I)
_HISTORY = re.compile(r"\bhistory\b", re.I)
_DATE_ONLY = re.compile(r"^(?:for |during |in |over )?(?:the )?(?:(?:this|last) (?:calendar )?(?:year|month)|(?:last|past) (?:[1-9]\d?|six|twelve|three) (?:months?|days?)|(?:all (?:recorded )?(?:time|dates))|year.to.date|(?:(?:calendar )?year )?20\d{2}|(?:from |between )?\d{4}-\d{2}-\d{2} (?:to|through|and) \d{4}-\d{2}-\d{2})[.!?]?$", re.I)
_CONTINUATION_PREFIX = re.compile(r"^\s*(?:(?:ok(?:ay)?|actually|sorry|rather)[, ]+)*(?:(?:use|make it|try)\s+)?",re.I)
_SCOPE_CORRECTION = re.compile(r"^\s*(?:i (?:told you|said|meant)|no[, ]+|actually[, ]+|i mean\b)",re.I)


def _date_reply(text):
    normalized = _CONTINUATION_PREFIX.sub("", text, count=1).strip()
    return normalized if _DATE_ONLY.fullmatch(normalized) else None


_RELATIVE = re.compile(r"\b(?:last|past) ([1-9]\d?|six|twelve|three) (months?|days?)\b", re.I)
_NEW_SCOPE = re.compile(r"\b(?:all (?:contracts|vendors|work orders)|overall|organization.wide|building [a-z0-9]+|room \d+|excluding|except)\b", re.I)


def _named(message):
    return any(re.search(r"(?<![\w-])" + re.escape(value) + r"(?![\w-])", message, re.I)
               for pair in VENDOR_DIRECTORY.items() for value in pair)


def _vendor_words(message):
    return bool(_named(message) or _VENDOR.search(message))


def _metric(message):
    return ("payments" if (_PAYMENTS.search(message) or _CASUAL_PAID_TOTAL.search(message)) else
            "agreements" if _AGREEMENTS.search(message) else
            "visits" if (_VISITS.search(message) or _CASUAL_VISIT_COUNT.search(message))
            and not _CONTRACT_TERMS.search(message)
            else "history" if _HISTORY.search(message) else None)


def _safe(text):
    return not (SCENARIO.match(text) or SENSITIVE.search(text) or _ACTION.search(text))


def _categories(text):
    return {category for category, pattern in _ALIASES.items() if re.search(pattern, text, re.I)}


def _scope(message, conversation, *, model_requested=False):
    """Resolve only the active thread; never apply older vendor context to a new topic."""
    if not _safe(message):
        return None
    metric = _metric(message)
    if _NEW_SCOPE.search(message) and metric != "agreements":
        return None
    users = [turn["text"] for turn in conversation if turn["speaker"] == "user"]
    if users and users[-1].strip() == message.strip():
        users.pop()
    if metric and _vendor_words(message) and not _REFERENCE.search(message):
        return metric, message, message
    categories = _categories(message)
    if categories and not _REFERENCE.search(message):
        # Ordinary spend by service category already has a shared spending route,
        # including budget-versus-paid disambiguation.
        return (metric, message, message) if metric in {"visits", "agreements"} else None
    if metric == "agreements" and not _REFERENCE.search(message):
        return metric, message, message
    if not metric and not _date_reply(message) and not model_requested:
        last = next((turn["text"] for turn in reversed(conversation) if turn["speaker"] == "assistant"), "")
        if _named(message) and users and "Which contractor or company should I check?" in last:
            metric = _metric(users[-1])
            if metric:
                return metric, message, users[-1]
        return None
    # A different service category (e.g. elevator) starts a new scope, not a vendor anaphor.
    if not _REFERENCE.search(message) and any(re.search(pattern, message, re.I)
                                              for pattern in AGREEMENT_TYPES.values()):
        return None
    prior_date = None
    prior_metric = None
    for previous in reversed(users[-8:]):
        if not _safe(previous) or _NEW_SCOPE.search(previous):
            break
        candidate = _metric(previous)
        if (_vendor_words(previous) or (_categories(previous) and candidate in {"visits","agreements"})) and not _REFERENCE.search(previous):
            if not candidate and not metric and not prior_metric:
                break
            if _date_reply(message):
                # A period alone can finish a pending metrics question, not a bare contract lookup.
                if (prior_metric or candidate) is None:
                    break
                return prior_metric or candidate, previous, _date_reply(message)
            return metric or prior_metric or candidate or "history", previous, (
                message if _period_mentioned(message) else prior_date or previous)
        if _date_reply(previous):
            prior_date = prior_date or _date_reply(previous)
        elif candidate and not _categories(previous):
            prior_metric = prior_metric or candidate
            if _period_mentioned(previous):
                prior_date = prior_date or previous
        else:
            break
    if metric and _REFERENCE.search(message):
        return metric, "", message
    if model_requested:
        return metric or "history", message, message
    return None


def _period_mentioned(text):
    try:
        return _window(text, date(2026, 12, 19)) is not None
    except ValueError:
        return bool(re.search(r"\b(?:fiscal|quarter|since|during|from)\b|\d{4}-\d{2}-\d{2}", text, re.I))


def _window(text, today):
    match = _RELATIVE.search(text)
    if not match:
        normalized = _date_reply(text) or text
        year = re.fullmatch(r"(?:year |calendar year )(20\d{2})[.!?]?", normalized, re.I)
        return _dates(year[1] if year else normalized, today)
    n = {"six": 6, "twelve": 12, "three": 3}.get(match[1].casefold(), match[1])
    n = int(n)
    if match[2].lower().startswith("day"):
        return today - timedelta(days=n - 1), today
    month = today.year * 12 + today.month - 1 - n
    year, zero_month = divmod(month, 12)
    month = zero_month + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1])), today


def vendor_query(message, conversation=(), *, model_requested=False, pending=None):
    if pending and _safe(message) and not _NEW_SCOPE.search(message):
        date_answer = _date_reply(message)
        if date_answer:
            return pending["metric"], pending["scope"], date_answer
        metric = _metric(message)
        if _SCOPE_CORRECTION.search(message) and (_categories(message) or _named(message)) and not metric:
            return pending["metric"], message, pending["period"] or ""
        if metric and (not _categories(message) and not _named(message)
                       and (_REFERENCE.search(message) or not _VENDOR.search(message))
                       and not _CONTRACT_TERMS.search(message)):
            period = message if _period_mentioned(message) else pending["period"] or ""
            return metric, pending["scope"], period
    return _scope(message, conversation, model_requested=model_requested)


def _response(text, outcome):
    return {"agent": "Facilities Analytics", "source": "records", "reply": text, "lookup_outcome": outcome}


def answer_vendor_query(query, contracts, work_to_contract, *, today=None, path=None):
    metric, vendor_text, period = query
    today = today or datetime.now(timezone.utc).date()
    categories = _categories(vendor_text)
    vendor_scope = _vendor_words(vendor_text) and not _REFERENCE.search(vendor_text)
    if vendor_scope:
        candidates = _matches(vendor_text, contracts)
        vendor_ids = {row["vendor_id"] for row in candidates if row["vendor_id"]}
        if len(vendor_ids) != 1:
            return _response("Which contractor or company should I check?",
                             LookupOutcome.CLARIFY)
        vendor_id = next(iter(vendor_ids))
        subject = (next((row.get("vendor_name") for row in candidates if row.get("vendor_name")), None)
                   or VENDOR_DIRECTORY.get(vendor_id) or vendor_id)
        scoped = [row for row in contracts if row["vendor_id"] == vendor_id]
    elif len(categories) == 1:
        category = next(iter(categories))
        subject = _LABELS.get(category, category)
        def contract_category(row):
            return {"fire-sprinkler":"sprinkler","pest-control":"pest","snow-landscaping":"grounds"}.get(
                row["category"], row["category"])
        scoped = [row for row in contracts if contract_category(row) == category]
    elif metric == "agreements" and vendor_text and not categories:
        subject, scoped = "all Facilities", contracts
    else:
        return _response("Which service category or vendor should I check?", LookupOutcome.CLARIFY)
    agreements = {row["document_id"] for row in scoped}
    carry_scope = vendor_id if vendor_scope else next(iter(categories)) if categories else "all Facilities"
    def respond(text, outcome, *, period=None, evidence=None):
        data = _response(text, outcome)
        data["analytics_context"] = {"metric":metric,"scope":carry_scope,"period":period}
        if evidence is not None:
            data.update(workspace_view="analytics_evidence", analytics_evidence=evidence)
        return data
    invalid_period = False
    try:
        window = _window(period, today)
    except (ValueError, OverflowError):
        window = None
        invalid_period = _period_mentioned(period)
    if metric == "agreements":
        if invalid_period:
            return respond("What start and end dates should I use?", LookupOutcome.CLARIFY)
        if window is None and _HISTORICAL_AGREEMENTS.search(period):
            window = (today, today)
        def in_period(row):
            if window is None:
                return True
            return (row.get("effective_date", "") and row.get("expires_on", "")
                    and row["effective_date"] <= window[1].isoformat()
                    and row["expires_on"] >= window[0].isoformat())
        # Multiple revisions of one agreement count once.
        active = {row.get("family") or row["document_id"]: row["document_id"]
                  for row in reversed(scoped) if in_period(row)}
        bounds = (f" in effect from {window[0].isoformat()} through {window[1].isoformat()}"
                  if window else " on file")
        noun = "agreement" if len(active) == 1 else "agreements"
        evidence = " Records: " + ", ".join(sorted(active.values())[:5]) + "." if active else ""
        return respond(f"I found {len(active)} {noun}{bounds} for {subject}." + evidence,
                       LookupOutcome.MATCH, period=" through ".join(d.isoformat() for d in window) if window else None,
                       evidence={"subject":subject,"metric":metric,"agreements":list(sorted(active.values()))[:24],
                                 "agreement_count":len(active)})
    if not window:
        question = "What start and end dates should I use?" if invalid_period else "What time frame should I check?"
        return respond(question, LookupOutcome.CLARIFY)
    first, last = window
    start, end = first.isoformat(), last.isoformat()
    if path is None:
        from invoice_ledger import _ledger_path
        path = _ledger_path()
    order_links = work_to_contract()
    known = {row["document_id"] for row in contracts}
    def matches_order(order):
        link = order_links.get(order)
        agreement, category = link if isinstance(link, tuple) else (link, None)
        return agreement in agreements if vendor_scope else (report_category(category, agreement) in categories or agreement in agreements)

    def unknown_order(order):
        link = order_links.get(order)
        agreement, category = link if isinstance(link, tuple) else (link, None)
        return agreement not in known if vendor_scope else not category and agreement not in known
    findings, unresolved = [], 0
    evidence = {"subject":subject, "metric":metric, "start":None if first == date.min else start,
                "end":end, "visits":[], "payments":[]}
    try:
        with _read(path) as db:
            if metric in {"history", "visits"}:
                rows = db.execute("SELECT work_order,report_id,completed_on,scope FROM portal_service_reports "
                                  "WHERE verified_at IS NOT NULL AND completed_on BETWEEN ? AND ? "
                                  "ORDER BY completed_on DESC, report_id", (start,end)).fetchall()
                match = [{"work_order":order,"id":report,"date":day,"scope":scope}
                         for order, report, day, scope in rows if matches_order(order)]
                unresolved += sum(unknown_order(order) for order, *_ in rows)
                evidence.update(visit_count=len(match), visits=match[:24])
                findings.append(f"{len(match)} verified service {'visit' if len(match)==1 else 'visits'}")
            if metric in {"history", "payments"}:
                rows = db.execute("SELECT work_order,id,cents,substr(paid_at,1,10) FROM invoices "
                                  "WHERE status='simulated_paid' AND substr(paid_at,1,10) BETWEEN ? AND ? "
                                  "ORDER BY paid_at DESC, id", (start,end)).fetchall()
                match = [{"work_order":order,"id":ident,"cents":cents,"date":day}
                         for order, ident, cents, day in rows if matches_order(order)]
                unresolved += sum(unknown_order(order) for order, *_ in rows)
                total = sum(row["cents"] for row in match)
                evidence.update(paid_cents=total, payment_count=len(match), payments=match[:24])
                findings.append(f"${total//100:,}.{total%100:02d} in recorded simulated payments")
    except (OSError, sqlite3.Error, TypeError):
        return _response(f"I found {subject}, but the records needed to verify that history aren't available right now.",
                         LookupOutcome.MISSING)
    bounds = f"From {start} through {end}" if first != date.min else f"Across recorded dates through {end}"
    note = (" Some records in this period have no verifiable vendor link, so this may be incomplete."
            if unresolved else " This reflects linked demo records only.")
    evidence["incomplete"] = bool(unresolved)
    return respond(f"{bounds}, {subject} had " + " and ".join(findings) + "." + note,
                   LookupOutcome.MATCH, period=f"{start} through {end}", evidence=evidence)
