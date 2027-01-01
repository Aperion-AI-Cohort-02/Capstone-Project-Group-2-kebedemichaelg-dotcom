"""Manager-only, read-only status of invoices explicitly linked to a contract."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

from .advisor_chat import AGREEMENT_TYPES, SCENARIO, SENSITIVE, TICKET_REFERENCE
from .evidence_resolution import LookupOutcome
from ..db.vendor_directory import VENDOR_DIRECTORY

_PAYMENT = re.compile(r"\b(?:payments?|paid|unpaid|invoices?)\b", re.I)
_QUERY = re.compile(r"\b(?:status|overview|summary|update|where|which|what|has|have|was|were|show|list|tell|provide|check|outstanding|unpaid|on hold)\b", re.I)
_CONTRACT = re.compile(r"\b(?:contracts?|agreements?|vendors?|contractors?|DEMO-[A-Z-]+-2026)\b", re.I)
_TERMS = re.compile(r"\b(?:payment terms|payment schedule|net terms|clause|annual fee|what does .{0,40} say)\b", re.I)
_ACTION = re.compile(r"^\s*(?:please\s+)?(?:approve|pay|release|send|mark|schedule)\b|\b(?:can|could|would|should|will)\s+(?:you|we)\s+(?:pay|approve|release|send)\b", re.I)
_ALL = re.compile(r"\b(?:across (?:all|our) (?:contracts|agreements|vendors)|all (?:our |the )?(?:contracts|agreements|vendors)|all of them|(?:portfolio|company)[- ]wide)\b", re.I)
_CLARIFY = "Which contract or vendor should I check"
_SHORT = re.compile(r"^\s*(?:the\s+)?[A-Za-z0-9][A-Za-z0-9 .'-]{0,76}[.!?]?\s*$")
_LABELS = {"approved": "Approved but unpaid", "simulated_paid": "Simulated paid",
           "hold_mismatch": "On hold: invoice and approved amount differ",
           "hold_work_verification": "On hold: work verification is missing",
           "correction_requested": "On hold: correction requested", "pending_review": "Awaiting review; not paid"}


def wants_contract_payments(message):
    return bool(_PAYMENT.search(message) and _QUERY.search(message) and (
        _CONTRACT.search(message) or any(re.search(p, message, re.I) for p in AGREEMENT_TYPES.values())
        or any(name.casefold() in message.casefold() for name in VENDOR_DIRECTORY.values()))
        and not (_TERMS.search(message) or _ACTION.search(message) or TICKET_REFERENCE.search(message)))


def payment_followup(message, conversation):
    turns = list(conversation)
    if turns and turns[-1]["speaker"] == "user" and turns[-1]["text"].strip() == message.strip():
        turns.pop()
    return bool(_SHORT.fullmatch(message) and not re.search(r"\b(?:show|tell|what|why|how|open|approve|pay|list|status)\b", message, re.I)
                and turns and turns[-1]["speaker"] == "assistant" and _CLARIFY in turns[-1]["text"])


def _result(reply, outcome, rows=None):
    result = {"agent":"Invoice & Budget", "reply":reply, "source":"records", "lookup_outcome":outcome}
    if rows is not None:
        result.update(workspace_view="contract_payments", payment_contracts=rows)
    return result


def _matches(text, contracts, *, include_category=True):
    low = text.casefold()
    matches = [row for row in contracts if any(value and re.search(
        r"(?<![\w-])" + re.escape(value.casefold()) + r"(?![\w-])", low) for value in (
            row["document_id"], row["vendor_id"], VENDOR_DIRECTORY.get(row["vendor_id"]), row["title"]))]
    if not matches and include_category:
        groups = {kind for kind, pattern in AGREEMENT_TYPES.items() if re.search(pattern,text,re.I)}
        matches = [row for row in contracts if row["category"] in groups]
    site = re.search(r"\bbuilding\s+([a-z]|\d{1,6})\b", text, re.I)
    if site:
        matches = [row for row in matches if row["site"].casefold() == "building " + site[1].casefold()]
    return matches


def _dollars(cents):
    return "$" + f"{cents // 100:,}.{cents % 100:02d}"


def answer_contract_payments(message, contracts, linked_work, conversation=()):
    from invoice_ledger import _ledger_path

    all_contracts = bool(_ALL.search(message))
    selected = list(contracts) if all_contracts else _matches(message, contracts)
    # Only use the most recent prior user turn, and never substitute it for a new named scope.
    if not selected and not all_contracts and re.search(r"\b(?:this|that|our|the)\s+(?:contract|agreement)(?:\s+payments?)?\s*[.!?]?$", message, re.I):
        prior = next((turn["text"] for turn in reversed(conversation)
                      if turn["speaker"] == "user" and turn["text"].strip() != message.strip()), "")
        if prior and not (SCENARIO.match(prior) or SENSITIVE.search(prior)):
            selected = _matches(prior, contracts) if _CONTRACT.search(prior) else []
    if (not selected or len(selected) != 1) and not all_contracts:
        return _result(_CLARIFY + "? You can also ask for a summary across all contracts.", LookupOutcome.CLARIFY)
    if not selected:
        return _result("I couldn't find any saved contracts to check.", LookupOutcome.MISSING)
    selected_ids = {row["document_id"] for row in selected}
    by_contract = {ident: [] for ident in selected_ids}
    ticket_contract = linked_work()
    try:
        with closing(connect_sqlite(Path(_ledger_path()).resolve().as_uri()+"?mode=ro", uri=True)) as db:
            invoices = db.execute("SELECT id,work_order,status,cents,paid_at FROM invoices ORDER BY id").fetchall()
    except (sqlite3.Error, OSError):
        return _result("The demo invoice ledger is unavailable, so I can't verify payment status right now.",
                       LookupOutcome.MISSING)
    unlinked = False
    for ident, order, status, cents, paid_at in invoices:
        agreement = ticket_contract.get(order)
        if not agreement:
            unlinked = True
        if agreement not in selected_ids:
            continue
        by_contract[agreement].append({"id":ident, "work_order":order, "label":_LABELS.get(status, "Status not verified"),
                                       "amount":_dollars(cents),
                                       "paid_date":paid_at[:10] if status == "simulated_paid" and paid_at else None})
    cards = [{"contract_id": row["document_id"], "title":row["title"],
              "vendor":VENDOR_DIRECTORY.get(row["vendor_id"]) or "Vendor name not on file",
              "invoices":by_contract[row["document_id"]]} for row in selected]
    if all_contracts:
        count = sum(len(card["invoices"]) for card in cards)
        reply = f"I checked {len(cards)} contracts and found {count} linked ledger {'entry' if count == 1 else 'entries'}. The status breakdown is beside our chat."
    else:
        items = cards[0]["invoices"]
        title = cards[0]["title"]
        if not items:
            reply = f"I found no ledger invoice linked to {title}. That doesn't establish whether the vendor was paid elsewhere."
        elif len(items) == 1:
            reply = f"For {title}, the linked invoice is {items[0]['label'].lower()}. The invoice details are beside our chat."
        else:
            reply = f"I found {len(items)} linked invoices for {title}. I put their payment and review statuses beside our chat."
    if unlinked:
        reply += " Invoices without a saved contract link are excluded."
    return _result(reply, LookupOutcome.MATCH if any(by_contract.values()) else LookupOutcome.MISSING, cards)
