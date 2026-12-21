"""Match a vendor invoice against the work order, approved amount and verified work.

Pure, read-only Python. It never posts anything; it only reports whether the
invoice may proceed to posting and, if not, why. Each issue maps to a
situation in app/guards/decisions.py so the manager gets fitting options.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from app.models import Invoice

if TYPE_CHECKING:
    from app.finance.budget import Posting


class IssueCode(StrEnum):
    WRONG_WORK_ORDER = "wrong_work_order"
    VENDOR_MISMATCH = "vendor_mismatch"
    AMOUNT_MISMATCH = "amount_mismatch"  # situation: invoice_mismatch (#33)
    SERVICE_NOT_VERIFIED = "service_not_verified"  # situation: unverified_invoice (#32)
    DUPLICATE_INVOICE = "duplicate_invoice"  # same vendor + invoice number (#34)
    NEAR_DUPLICATE = "near_duplicate"  # different number, same vendor/work order/amount (#34)
    PAYMENT_DETAILS_CHANGED = "payment_details_changed"  # escalate; never update vendor accounts (#18)


@dataclass(frozen=True)
class MatchContext:
    """What the system already knows about the work order (from verified records)."""

    work_order_id: str
    approved_vendor_id: str
    approved_amount: Decimal
    service_verified: bool
    known_remit_to: str | None = None
    posted: tuple[Posting, ...] = ()


@dataclass(frozen=True)
class MatchResult:
    issues: tuple[IssueCode, ...]
    difference: Decimal  # invoice amount - approved amount

    @property
    def ok(self) -> bool:
        return not self.issues


def match_invoice(invoice: Invoice, ctx: MatchContext) -> MatchResult:
    issues: list[IssueCode] = []

    if invoice.work_order_id != ctx.work_order_id:
        issues.append(IssueCode.WRONG_WORK_ORDER)
    if invoice.vendor_id != ctx.approved_vendor_id:
        issues.append(IssueCode.VENDOR_MISMATCH)

    if any(p.key == invoice.key for p in ctx.posted):
        issues.append(IssueCode.DUPLICATE_INVOICE)
    elif any(
        p.vendor_id == invoice.vendor_id
        and p.work_order_id == invoice.work_order_id
        and p.amount + p.disputed == invoice.amount
        for p in ctx.posted
    ):
        issues.append(IssueCode.NEAR_DUPLICATE)

    if not ctx.service_verified:
        issues.append(IssueCode.SERVICE_NOT_VERIFIED)
    if (
        invoice.remit_to is not None
        and ctx.known_remit_to is not None
        and invoice.remit_to != ctx.known_remit_to
    ):
        issues.append(IssueCode.PAYMENT_DETAILS_CHANGED)

    difference = invoice.amount - ctx.approved_amount
    if difference != 0:
        issues.append(IssueCode.AMOUNT_MISMATCH)

    return MatchResult(issues=tuple(issues), difference=difference)
