"""Cross-work-order spend reporting. Ledger facts stay on the server."""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import os
import re
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

from ..agents.evidence_resolution import LookupOutcome

_ACTUAL = re.compile(r"\b(?:spend(?:ing)?|spent|expenditures?|outlays?|actual expenses)\b|"
                     r"\b(?:how much|total|overall|across)\b.{0,60}\bpaid\b", re.I)
_SINGLE = re.compile(r"\b(?:this|that|the selected|the current)\s+(?:ticket|work order|invoice|contract|job|repair)\b|"
                     r"\b(?:invoice|work order|ticket)\s+(?:#\s*|no\.\s*)?[A-Z]*-?\d", re.I)
_NOT_SPENT = re.compile(r"\b(?:should (?:i|we) (?:spend|pay)|expected|forecast|projected|will (?:we|it) spend|"
                        r"going to spend|planned|plan to spend|committed|spending limit|spending cap)\b|"
                        r"^\s*(?:define|what does|how do (?:we|you) track|what if|suppose|hypothetically)\b", re.I)
_SNAPSHOT = re.compile(r"\b(?:(?:budget|demo|seeded|undated) snapshot|budget worksheet)\b", re.I)
_ALIASES = {
    "hvac": r"\bhvac\b|air conditioning|heating and cooling", "elevator": r"\belevators?\b",
    "generator": r"\bgenerators?\b", "controls": r"\b(?:building automation|controls|bas)\b",
    "electrical": r"\belectrical\b", "plumbing": r"\bplumbing\b", "pest": r"\bpest(?: control)?\b",
    "grounds": r"\b(?:grounds|landscaping|snow removal)\b", "sprinkler": r"\b(?:sprinklers?|fire suppression)\b",
}
_LABELS = {"hvac": "HVAC", "controls": "building controls", "pest": "pest control",
           "grounds": "grounds maintenance", "sprinkler": "fire sprinkler"}
_SCOPE = re.compile(r"\b(?:all (?:facilities|categories|services|work orders)|company.wide|"
                    r"organi[sz]ation.wide|overall|facilities spend(?:ing)?|total spending across|"
                    r"across (?:the )?(?:company|organization))\b", re.I)
_UNSUPPORTED = re.compile(r"\b(?:building\s+[a-z0-9]+|room\s+\d+|by (?:site|building|vendor|month|category)|"
                          r"vendor|contractor|excluding|except|breakdown|capex|opex|materials|labor|tax(?:es)?)\b", re.I)
_ISO = r"\d{4}-\d{2}-\d{2}"
_PERIOD = re.compile(
    rf"(?:from\s+|between\s+)?{_ISO}\s+(?:to|through|and)\s+{_ISO}[.!?]?|"
    r"(?:for\s+)?(?:this (?:calendar )?(?:year|month)|last (?:calendar )?(?:year|month)|"
    r"year.to.date|(?:calendar year )?20\d{2}|(?:the )?(?:(?:demo|budget|seeded|undated) )?snapshot|"
    r"all (?:recorded )?(?:dates|time))[.!?]?", re.I)
_PROMPT = "What date range should I use"


_FORECAST_MEASURE = re.compile(r"\b(?:spend(?:ing)?|costs?|budget|expenses?|payments?|expenditures?)\b", re.I)
_FORECAST_REQUEST = re.compile(
    r"\b(?:forecast\w*|project(?:ed|ion|ions|ing)?|predict\w*|estimate\w*)\b|"
    r"\b(?:how much|what)\b.{0,48}\b(?:will|expect|likely)\b",
    re.I,
)
_FORECAST_PERIOD = re.compile(
    r"\b(?:next|coming|upcoming|future)\s+(?:(?:fiscal|calendar|\d+)\s+)?(?:year|quarter|month|months|years)\b|"
    r"\b(?:history|historical|prior years?|future|forecast|projections?|projected)\b",
    re.I,
)


_COST_CLASS = re.compile(r"\b(?:cap[ -]?ex|op[ -]?ex|capital (?:expenditure|expense)|operating (?:expenditure|expense))\b", re.I)
_CLASSIFY = re.compile(
    r"\b(?:classif\w*|categori[sz]\w*|code this|charge this|which (?:cost|budget) category)\b|"
    r"\b(?:should|would|does|is)\b.{0,85}\b(?:this|that|it|invoice|cost|repair|replacement)\b", re.I)


def wants_cost_class_guidance(text):
    """Distinguish how to classify a cost from totals by class."""
    return bool(not _SNAPSHOT.search(text) and _COST_CLASS.search(text) and _CLASSIFY.search(text))


def answer_cost_class_guidance():
    return _answer("I wouldn’t choose a budget category from that description alone. "
                   "Ask Finance to review the itemized invoice and approved scope against your capitalization policy. "
                   "Hold off on posting until they confirm CapEx or OpEx. I haven’t changed any records.",
                   LookupOutcome.CLARIFY)


def wants_spending_forecast(text):
    """Keep runnable forecasts distinct from paid totals, worksheet views and job estimates."""
    return bool(not single_record(text) and not _SNAPSHOT.search(text)
                and _FORECAST_MEASURE.search(text) and _FORECAST_REQUEST.search(text)
                and _FORECAST_PERIOD.search(text))


def answer_spending_forecast():
    return _answer("I can't give a reliable spending forecast from the available records. The demo "
                   "doesn't calculate forecasts from payment history. A defensible estimate would need "
                   "dated spending and known future commitments. The budget snapshot contains sample figures, "
                   "not a forecast calculated from those payments.", LookupOutcome.MISSING)


def single_record(text):
    return bool(_SINGLE.search(text))


def wants_spending_report(text):
    return not single_record(text) and not _NOT_SPENT.search(text) and bool(_ACTUAL.search(text) or _SNAPSHOT.search(text))


def followup_scope(text, conversation):
    turns = list(conversation)
    if turns and turns[-1].get("speaker") == "user" and turns[-1].get("text", "").strip() == text.strip():
        turns.pop()
    if (_PERIOD.fullmatch(text.strip()) and len(turns) >= 2 and turns[-1].get("speaker") == "assistant"
            and _PROMPT in turns[-1].get("text", "") and turns[-2].get("speaker") == "user"):
        previous = turns[-2].get("text", "")
        if wants_spending_report(previous):
            return previous
    return None


def _answer(reply, outcome):
    return {"agent": "Invoice & Budget", "source": "records", "reply": reply, "lookup_outcome": outcome}


def _dates(text, today):
    iso = re.search(rf"\b({_ISO})\s+(?:to|through|and)\s+({_ISO})\b", text, re.I)
    if iso:
        start, end = (date.fromisoformat(x) for x in iso.groups())
        if start > end:
            raise ValueError
        return start, end
    if re.search(r"\bfiscal\b|\bFY\s*\d{2,4}\b|\bquarter\b|\bQ[1-4]\b", text, re.I):
        raise ValueError
    if re.search(r"\ball (?:recorded )?(?:time|dates)\b", text, re.I):
        return date.min, today
    if re.search(r"\b(?:this (?:calendar )?year|year.to.date)\b", text, re.I):
        return date(today.year, 1, 1), today
    if re.search(r"\blast (?:calendar )?year\b", text, re.I):
        return date(today.year-1, 1, 1), date(today.year-1, 12, 31)
    if re.search(r"\bthis month\b", text, re.I):
        return today.replace(day=1), today
    if re.search(r"\blast month\b", text, re.I):
        end = today.replace(day=1)-timedelta(days=1)
        return end.replace(day=1), end
    year = re.search(r"\b(?:in|during|for|calendar year)\s+(20\d{2})\b|^\s*(20\d{2})[.!?]?\s*$", text, re.I)
    if year:
        value = int(year[1] or year[2])
        return date(value, 1, 1), date(value, 12, 31)
    if re.search(_ISO, text) or re.search(r"\b(?:since|past|previous|last|this|from|january|february|march|april|june|july|august|september|october|november|december)\b", text, re.I):
        raise ValueError
    return None


def _money(cents):
    return "$" + f"{cents // 100:,}.{cents % 100:02d}"


def _read(path):
    return closing(connect_sqlite(Path(path).resolve().as_uri()+"?mode=ro", uri=True))


def answer_spending(question, *, period_text=None, ticket_categories, today=None):
    from invoice_ledger import _ledger_path

    today = today or datetime.now(timezone.utc).date()
    date_text = period_text or question
    scope_text = re.sub(r"\bheating and cooling\b", "HVAC", question, flags=re.I)
    scope_text = re.sub(rf"{_ISO}\s+(?:to|through|and)\s+{_ISO}", "", scope_text, flags=re.I)
    categories = [key for key, alias in _ALIASES.items() if re.search(alias, scope_text, re.I)]
    if (_UNSUPPORTED.search(scope_text) or len(categories) > 1
            or (categories and re.search(r"\b(?:and|or)\b", scope_text, re.I))):
        return _answer("I can total one service category or all Facilities spending across work orders. "
                       "The demo doesn't group totals by site or vendor. Which scope would you like?",
                       LookupOutcome.CLARIFY)
    if not categories and not _SCOPE.search(question) and not _SNAPSHOT.search(question):
        return _answer("Do you mean all Facilities, or a service category such as HVAC or elevator?",
                       LookupOutcome.CLARIFY)
    category = categories[0] if categories else None
    label = _LABELS.get(category, category) if category else "all Facilities"
    if _SNAPSHOT.search(date_text) or (period_text and re.search(r"\bsnapshot\b", period_text, re.I)):
        try:
            with _read(os.getenv("FACILITIES_BUDGET_DB")) as db:
                row = (db.execute("SELECT SUM(actual) FROM demo_budget WHERE id = ?",
                                  ("F-BUDGET-"+category.upper(),)).fetchone() if category
                       else db.execute("SELECT SUM(actual) FROM demo_budget").fetchone())
        except (sqlite3.Error, TypeError, OSError):
            row = None
        if not row or row[0] is None:
            return _answer(f"There is no recorded actual amount for {label} in the budget snapshot.",
                           LookupOutcome.MISSING)
        return _answer(f"The fictional budget snapshot lists {_money(row[0])} in actuals for {label}. "
                       "The snapshot has no recorded date range and is separate from the simulated payment ledger.",
                       LookupOutcome.MATCH)
    try:
        window = _dates(date_text, today)
    except ValueError:
        return _answer(f"{_PROMPT} for {label}? Give me a start and end date, "
                       "for example 2026-01-01 through 2026-12-31. The demo doesn't define a fiscal calendar.",
                       LookupOutcome.CLARIFY)
    if window is None:
        return _answer(f"{_PROMPT} for {label}? I can look up simulated payments for those dates, "
                       "or show the undated budget snapshot separately.", LookupOutcome.CLARIFY)
    start, end = window
    try:
        with _read(_ledger_path()) as db:
            payments = db.execute("SELECT work_order, cents FROM invoices WHERE status = 'simulated_paid' "
                                  "AND substr(paid_at,1,10) BETWEEN ? AND ?",
                                  (start.isoformat(), end.isoformat())).fetchall()
    except (OSError, sqlite3.Error):
        return _answer("The simulated payment ledger is unavailable. I can't verify a spending total right now.",
                       LookupOutcome.MISSING)
    categories_by_ticket = ticket_categories() if payments else {}
    if any(work not in categories_by_ticket or (category and not categories_by_ticket[work]) for work, _ in payments):
        return _answer(f"I can't verify a complete total for {label}: some simulated payments "
                       "couldn't be linked to a classified work order in the requested scope.", LookupOutcome.MISSING)
    matched = [cents for work, cents in payments if not category or categories_by_ticket[work] == category]
    label_range = (f"From {start.isoformat()} through {end.isoformat()} (UTC)" if start != date.min
                   else f"Across all recorded dates through {end.isoformat()} (UTC)")
    if not matched:
        return _answer(f"{label_range}, I found no simulated payments for {label} in the demo invoice ledger. "
                       "That doesn't include unpaid invoices or the separate budget snapshot.", LookupOutcome.MATCH)
    return _answer(f"{label_range}, the demo invoice ledger shows {_money(sum(matched))} in simulated payments "
                   f"for {label}. That excludes unpaid invoices, quotes, and forecasts.", LookupOutcome.MATCH)


def report_category(category, service_code):
    if category in _ALIASES:
        return category
    match = re.fullmatch(r"DEMO-(HVAC|ELEV|GEN|GROUNDS|PEST|SPRINKLER)-2026", service_code or "")
    return {"elev":"elevator", "gen":"generator"}.get(match[1].lower(), match[1].lower()) if match else category
