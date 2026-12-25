from decimal import Decimal
from typing import Annotated, TypedDict

from langgraph.graph.message import add_messages


class FacilityState(TypedDict, total=False):
    # One ticket, one work order
    work_order_id: str
    employee_request: str
    ticket_category: str
    assigned_specialist: str
    routing_reason: str
    portal_owner: str
    facility_category: str
    facility_location: str
    facility_building: str
    facility_asset_id: str
    portal_scope_review: bool
    portal_notification_enrolled: bool
    portal_notification_created_at: float

    # What MaintWatch learns
    is_maintenance: bool
    maintenance_explanation: str
    maintenance_recommendation: str
    work_verified: bool
    maintenance_model_status: str
    ticket_status: str  # open, in progress, waiting for manager, closed

    # What DocLens finds, with its source
    contract_answer: str
    contract_citation: str
    contract_terms: str
    contract_coverage: str
    contract_pricing: str
    contract_labor_estimate: str
    contract_material_markup: str
    contract_terms_source: str
    contract_service_id: str
    contract_explanation: str
    contract_model_status: str
    # Vendor step — manager must approve before it is sent
    vendor_draft: str
    manager_approved: bool
    manager_reviewed_by: str
    manager_review_reason: str
    manager_review_scope: str
    approved_revision: str
    review_action_reference: str
    vendor_reply: str

    # What SpendGuard checks — Decimal, never float, for money
    approved_amount: Decimal
    invoice_amount: Decimal
    invoice_work_order_ref: str
    invoice_source: str
    invoice_explanation: str
    invoice_model_status: str
    invoice_variance: str
    budget_status: str  # matches, mismatch, awaiting invoice

    # Finance has its own track, separate from the employee track
    finance_status: str  # awaiting invoice, committed, actual

    # The running conversation, kept in order
    messages: Annotated[list, add_messages]
