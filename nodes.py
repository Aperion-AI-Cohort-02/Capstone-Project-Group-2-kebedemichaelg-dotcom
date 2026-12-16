from decimal import Decimal

from state import FacilityState
from tools import match_invoice, read_ticket, search_contract


def doc_lens(state: FacilityState) -> dict:
    """DocLens: check the contract, keep the citation with the answer."""
    result = search_contract(state["employee_request"])
    return {
        "contract_answer": result["answer"],
        "contract_citation": result["citation"],
    }


def maint_watch(state: FacilityState) -> dict:
    """MaintWatch: read the ticket, draft the vendor email for approval."""
    ticket = read_ticket(state["work_order_id"])
    return {
        "ticket_status": ticket["ticket_status"],
        "is_maintenance": "maintenance" in state["contract_answer"].lower(),
        # Draft only — nothing is sent here. A manager must approve it first.
        "vendor_draft": "Vendor: please schedule the work in ticket "
        + state["work_order_id"],
        "manager_approved": False,
    }


def spend_guard(state: FacilityState) -> dict:
    """SpendGuard: match invoice to approved amount, flag any mismatch."""
    approved = state.get("approved_amount", Decimal("0"))
    invoice = state.get("invoice_amount", Decimal("0"))
    result = match_invoice(approved, invoice)
    return {"budget_status": result["budget_status"]}

