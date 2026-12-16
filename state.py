from decimal import Decimal
from typing import Annotated, TypedDict

from langgraph.graph.message import add_messages


class FacilityState(TypedDict, total=False):
    # One ticket, one work order
    work_order_id: str
    employee_request: str

    # What MaintWatch learns
    is_maintenance: bool
    ticket_status: str  # open, in progress, waiting for manager, closed

    # What DocLens finds, with its source
    contract_answer: str
    contract_citation: str

    # Vendor step — manager must approve before it is sent
    vendor_draft: str
    manager_approved: bool
    vendor_reply: str

    # What SpendGuard checks — Decimal, never float, for money
    approved_amount: Decimal
    invoice_amount: Decimal
    budget_status: str  # matches, mismatch, awaiting invoice

    # Finance has its own track, separate from the employee track
    finance_status: str  # awaiting invoice, committed, actual

    # The running conversation, kept in order
    messages: Annotated[list, add_messages]
