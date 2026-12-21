"""Shared domain types and the two status tracks (service and finance).

A work order carries two separate statuses so that, for example, the employee
can see "resolved" while finance still sees "awaiting invoice".

State changes must go through `transition_service` / `transition_finance`.
The language model never sets a status directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class CostCategory(StrEnum):
    CAPEX = "capex"
    OPEX = "opex"


class ServiceStatus(StrEnum):
    NEW = "new"
    NEEDS_INFO = "needs_info"
    CONTRACT_REVIEW = "contract_review"
    AWAITING_APPROVAL = "awaiting_approval"
    VENDOR_REQUESTED = "vendor_requested"
    QUOTE_RECEIVED = "quote_received"
    SCHEDULED = "scheduled"  # only once a date is agreed
    IN_PROGRESS = "in_progress"
    AWAITING_VERIFICATION = "awaiting_verification"
    RESOLVED = "resolved"  # only after staff verify completion
    REOPENED = "reopened"  # issue returned after being resolved (#7)
    ESCALATED = "escalated"  # a person must decide (unclear, conflicting, unknown sender)
    CANCELLED = "cancelled"


class FinanceStatus(StrEnum):
    NONE = "none"  # no extra cost (e.g. covered by contract fee)
    QUOTE_PENDING = "quote_pending"
    COMMITTED = "committed"  # quote approved, money reserved, nothing spent
    AWAITING_INVOICE = "awaiting_invoice"
    INVOICE_MISMATCH = "invoice_mismatch"  # posting blocked
    INVOICE_MATCHED = "invoice_matched"
    POSTED = "posted"  # moved from committed to actual


SERVICE_TRANSITIONS: dict[ServiceStatus, frozenset[ServiceStatus]] = {
    ServiceStatus.NEW: frozenset({ServiceStatus.NEEDS_INFO, ServiceStatus.CONTRACT_REVIEW, ServiceStatus.CANCELLED}),
    ServiceStatus.NEEDS_INFO: frozenset({ServiceStatus.CONTRACT_REVIEW, ServiceStatus.CANCELLED}),
    ServiceStatus.CONTRACT_REVIEW: frozenset({ServiceStatus.AWAITING_APPROVAL, ServiceStatus.ESCALATED}),
    ServiceStatus.AWAITING_APPROVAL: frozenset({
        ServiceStatus.VENDOR_REQUESTED,  # approved outbound vendor request
        ServiceStatus.SCHEDULED,  # approved quote with an agreed date
        ServiceStatus.IN_PROGRESS,  # approved in-house work
        ServiceStatus.CONTRACT_REVIEW,  # denied or changed -> re-review
        ServiceStatus.CANCELLED,
    }),
    ServiceStatus.VENDOR_REQUESTED: frozenset({
        ServiceStatus.QUOTE_RECEIVED, ServiceStatus.SCHEDULED, ServiceStatus.ESCALATED,
    }),
    ServiceStatus.QUOTE_RECEIVED: frozenset({
        ServiceStatus.AWAITING_APPROVAL, ServiceStatus.ESCALATED, ServiceStatus.CANCELLED,
    }),
    ServiceStatus.SCHEDULED: frozenset({
        ServiceStatus.IN_PROGRESS, ServiceStatus.AWAITING_VERIFICATION, ServiceStatus.CANCELLED,
    }),
    ServiceStatus.IN_PROGRESS: frozenset({ServiceStatus.AWAITING_VERIFICATION}),
    ServiceStatus.AWAITING_VERIFICATION: frozenset({ServiceStatus.RESOLVED, ServiceStatus.IN_PROGRESS}),
    ServiceStatus.ESCALATED: frozenset({ServiceStatus.CONTRACT_REVIEW, ServiceStatus.CANCELLED}),
    ServiceStatus.RESOLVED: frozenset({ServiceStatus.REOPENED}),
    ServiceStatus.REOPENED: frozenset({ServiceStatus.CONTRACT_REVIEW, ServiceStatus.CANCELLED}),
    ServiceStatus.CANCELLED: frozenset(),
}

FINANCE_TRANSITIONS: dict[FinanceStatus, frozenset[FinanceStatus]] = {
    FinanceStatus.NONE: frozenset({FinanceStatus.QUOTE_PENDING, FinanceStatus.COMMITTED}),
    FinanceStatus.QUOTE_PENDING: frozenset({FinanceStatus.COMMITTED, FinanceStatus.NONE}),
    FinanceStatus.COMMITTED: frozenset({FinanceStatus.AWAITING_INVOICE, FinanceStatus.INVOICE_MISMATCH}),
    FinanceStatus.AWAITING_INVOICE: frozenset({FinanceStatus.INVOICE_MATCHED, FinanceStatus.INVOICE_MISMATCH}),
    FinanceStatus.INVOICE_MISMATCH: frozenset({FinanceStatus.INVOICE_MATCHED}),
    FinanceStatus.INVOICE_MATCHED: frozenset({FinanceStatus.POSTED}),
    FinanceStatus.POSTED: frozenset(),
}


class InvalidTransition(ValueError):
    pass


def transition_service(current: ServiceStatus, new: ServiceStatus) -> ServiceStatus:
    if new not in SERVICE_TRANSITIONS[current]:
        raise InvalidTransition(f"service: {current} -> {new} is not allowed")
    return new


def transition_finance(current: FinanceStatus, new: FinanceStatus) -> FinanceStatus:
    if new not in FINANCE_TRANSITIONS[current]:
        raise InvalidTransition(f"finance: {current} -> {new} is not allowed")
    return new


def normalize_invoice_number(number: str) -> str:
    """Normalize so format differences don't hide a duplicate (#34).

    "inv-0042", "INV 42" and "INV0042" all become "INV42".
    """
    key = re.sub(r"[^A-Z0-9]", "", number.upper())
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", key)


@dataclass(frozen=True)
class Invoice:
    vendor_id: str
    invoice_number: str  # as printed by the vendor
    work_order_id: str
    amount: Decimal
    remit_to: str | None = None  # bank / payment details as printed on the invoice

    @property
    def key(self) -> tuple[str, str]:
        """Unique posting key: vendor + normalized invoice number."""
        return (self.vendor_id, normalize_invoice_number(self.invoice_number))
