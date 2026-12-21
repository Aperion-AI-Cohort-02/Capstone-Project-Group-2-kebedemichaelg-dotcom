"""Budget ledger: commitments, actuals and forecast, CapEx and OpEx kept separate.

Rules (from the proposal):
- An approved quote creates an open commitment; actuals do not change.
- An invoice is posted only when it matched and a manager approved the posting.
  Posting moves the amount from committed to actual, exactly once.
- A mismatched invoice leaves both committed and actual unchanged. The manager
  may then (#33) hold, approve the revised amount openly (revise_commitment, then
  post), or reject the excess and post only the approved amount (accept_amount).
- One posting per vendor + normalized invoice number (#34).
- Forecast = actuals + open commitments + planned work not yet counted,
  with recurring and one-time planned costs reported separately.

This is the in-memory reference implementation used by tests and the graph.
Persisting it to SQLite should keep the same rules (see app/db.py unique keys).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from app.finance.invoice_matching import IssueCode, MatchResult
from app.models import CostCategory, Invoice, normalize_invoice_number

ZERO = Decimal("0")


class LedgerError(ValueError):
    pass


class DuplicatePosting(LedgerError):
    pass


@dataclass(frozen=True)
class Commitment:
    work_order_id: str
    amount: Decimal
    category: CostCategory
    period: str  # e.g. "2026-12"


@dataclass(frozen=True)
class Posting:
    vendor_id: str
    invoice_number: str
    work_order_id: str
    amount: Decimal  # counted as actual
    category: CostCategory
    period: str
    disputed: Decimal = ZERO  # billed but rejected by the manager; never counted

    @property
    def key(self) -> tuple[str, str]:
        return (self.vendor_id, normalize_invoice_number(self.invoice_number))


@dataclass(frozen=True)
class PlannedItem:
    item_id: str
    amount: Decimal
    category: CostCategory
    period: str
    recurring: bool
    work_order_id: str | None = None  # set once a work order exists for it


@dataclass(frozen=True)
class Totals:
    committed: Decimal
    actual: Decimal


@dataclass
class Ledger:
    commitments: dict[str, Commitment] = field(default_factory=dict)  # open, by work order
    postings: dict[tuple[str, str], Posting] = field(default_factory=dict)  # by (vendor, invoice key)

    # --- writes (call only from guarded write functions) -------------------

    def commit(self, work_order_id: str, amount: Decimal, category: CostCategory, period: str) -> Commitment:
        if amount <= ZERO:
            raise LedgerError("commitment amount must be positive")
        existing = self.commitments.get(work_order_id)
        if existing is not None:
            if existing.amount == amount and existing.category == category:
                return existing  # replay of the same approval: no double count
            raise LedgerError(f"work order {work_order_id} already has a different open commitment")
        if any(p.work_order_id == work_order_id for p in self.postings.values()):
            raise LedgerError(f"work order {work_order_id} is already posted")
        c = Commitment(work_order_id, amount, category, period)
        self.commitments[work_order_id] = c
        return c

    def revise_commitment(self, work_order_id: str, new_amount: Decimal) -> Commitment:
        """Manager approved a revised amount openly (#33, #25). Replaces the open commitment."""
        old = self.commitments.get(work_order_id)
        if old is None:
            raise LedgerError(f"no open commitment for work order {work_order_id}")
        if new_amount <= ZERO:
            raise LedgerError("commitment amount must be positive")
        revised = Commitment(work_order_id, new_amount, old.category, old.period)
        self.commitments[work_order_id] = revised
        return revised

    def post(
        self,
        invoice: Invoice,
        match: MatchResult,
        *,
        manager_approved: bool,
        accept_amount: Decimal | None = None,
    ) -> Posting:
        """Move an invoice from committed to actual, exactly once.

        accept_amount: the manager rejected the excess and posts only the approved
        amount (#33). Allowed only when the sole issue is the amount, and only for
        the open commitment's amount; the remainder is recorded as disputed.
        """
        label = f"{invoice.vendor_id} {invoice.invoice_number}"
        if invoice.key in self.postings:
            raise DuplicatePosting(f"invoice {label} is already posted")
        if not manager_approved:
            raise LedgerError("posting requires manager approval")
        commitment = self.commitments.get(invoice.work_order_id)
        if commitment is None:
            raise LedgerError(f"no open commitment for work order {invoice.work_order_id}")

        if accept_amount is None:
            if not match.ok:
                raise LedgerError(f"invoice {label} did not match: {[i.value for i in match.issues]}")
            if invoice.amount != commitment.amount:
                raise LedgerError("invoice amount differs from the open commitment")
            amount, disputed = invoice.amount, ZERO
        else:
            if match.issues != (IssueCode.AMOUNT_MISMATCH,):
                raise LedgerError("partial acceptance is only for an amount-only mismatch")
            if accept_amount != commitment.amount or accept_amount >= invoice.amount:
                raise LedgerError("can only accept the approved amount when the invoice is higher")
            amount, disputed = accept_amount, invoice.amount - accept_amount

        posting = Posting(invoice.vendor_id, invoice.invoice_number, invoice.work_order_id, amount,
                          commitment.category, commitment.period, disputed)
        del self.commitments[invoice.work_order_id]
        self.postings[invoice.key] = posting
        return posting

    # --- reads -------------------------------------------------------------

    def totals(self, category: CostCategory | None = None, period: str | None = None) -> Totals:
        def keep(item: Commitment | Posting) -> bool:
            return (category is None or item.category == category) and (period is None or item.period == period)

        committed = sum((c.amount for c in self.commitments.values() if keep(c)), ZERO)
        actual = sum((p.amount for p in self.postings.values() if keep(p)), ZERO)
        return Totals(committed=committed, actual=actual)

    def counted_work_orders(self) -> set[str]:
        return set(self.commitments) | {p.work_order_id for p in self.postings.values()}


@dataclass(frozen=True)
class ForecastLine:
    actual: Decimal
    committed: Decimal
    planned_recurring: Decimal
    planned_one_time: Decimal

    @property
    def total(self) -> Decimal:
        return self.actual + self.committed + self.planned_recurring + self.planned_one_time


def forecast(ledger: Ledger, planned: Iterable[PlannedItem], period: str) -> dict[CostCategory, ForecastLine]:
    """Forecast one period per category. Planned items already committed or posted are skipped."""
    counted = ledger.counted_work_orders()
    planned = [p for p in planned if p.period == period and p.work_order_id not in counted]

    result: dict[CostCategory, ForecastLine] = {}
    for cat in CostCategory:
        t = ledger.totals(category=cat, period=period)
        result[cat] = ForecastLine(
            actual=t.actual,
            committed=t.committed,
            planned_recurring=sum((p.amount for p in planned if p.category == cat and p.recurring), ZERO),
            planned_one_time=sum((p.amount for p in planned if p.category == cat and not p.recurring), ZERO),
        )
    return result
