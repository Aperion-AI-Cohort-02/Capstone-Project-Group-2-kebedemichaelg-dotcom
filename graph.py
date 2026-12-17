import re
import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from nodes import doc_lens, maint_watch, maintenance_followup, model_demo_enabled, spend_guard
from state import FacilityState


def assign_specialist(state: FacilityState) -> dict:
    """Use simple local rules. Send unclear or urgent requests to a person."""
    text = state.get("employee_request", "").casefold()
    invoice = re.search(r"\b(invoice|invoices|budget|billing|itemi[sz]ed bill|service bill|vendor bill)\b", text)
    contract = re.search(r"\b(contract|agreement|clause|warranty|coverage|service arrangement|term ends?|expiration|expires?)\b", text)
    upkeep = re.search(
        r"\b(hvac|air handler|filter|repair|maintenance|inspection|sprinkler|elevator|generator|pest|EL-01|GEN-01|PEST-A|leak|too hot|too cold|warm air|entrance opener|door opener|vent blowing)\b",
        text,
    )
    hazard = re.search(r"\b(fire|smoke|gas leak|sparking|urgent safety|immediate danger)\b", text)
    sites = set(re.findall(r"\b(?:building|site)\s+([a-z0-9-]+)\b", text))
    rooms = set(re.findall(r"\broom\s+([0-9]+[a-z]?)\b", text))
    named_asset_or_location = bool(state.get("facility_location") or rooms or sites or re.search(
        r"\b(ahu[-\s]?\d+|el-\d+|gen-\d+|pest-a|entrance|staff area|lobby|roof|basement|floor|loading dock)\b",text
    ))
    if state.get("portal_scope_review"):
        category, owner, reason = "review", "Human review", "The Facilities scope needs confirmation."
    elif hazard:
        category, owner, reason = "review", "Human review", "Possible safety issue; follow site emergency procedures."
    elif invoice and contract:
        category, owner, reason = "review", "Human review", "Both invoice and contract signals were found."
    elif invoice:
        category, owner, reason = "invoice", "Invoice & Budget Specialist", "Invoice or budget request."
    elif contract:
        category, owner, reason = "contract", "Contract Specialist", "Contract terms or coverage request."
    elif upkeep or state.get("facility_category"):
        if len(sites) > 1 or len(rooms) > 1:
            category, owner, reason = "review", "Human review", "More than one location was named; confirm the intended asset."
        elif not named_asset_or_location:
            category, owner, reason = "review", "Human review", "Confirm the building, room, or equipment before drafting work."
        else:
            category, owner, reason = "maintenance", "Maintenance & Inspections Specialist", "Maintenance or inspection request."
    else:
        category, owner, reason = "review", "Human review", "No clear specialist match."
    return {"ticket_category": category, "assigned_specialist": owner, "routing_reason": reason}


def approval_gate(state: FacilityState) -> dict:
    """The pause button: stop here and ask the manager.

    interrupt() freezes the graph and saves the ticket's exact place.
    Nothing after this runs until a human answers. That answer comes
    back as the return value when the run is resumed.
    """
    category = state.get("ticket_category")
    question = {
        "contract": "Accept the contract finding for this demo? No email will be sent.",
        "invoice": "Accept the invoice review for this demo? No payment will be made.",
        "review": "Hold for human review. This ticket cannot be approved as-is.",
    }.get(category, "Approve the vendor draft for this demo? No email will be sent.")
    answer = interrupt(
        {
            "question": question,
            "work_order_id": state.get("work_order_id"),
            "vendor_draft": state.get("vendor_draft"),
        }
    )
    if isinstance(answer, dict):
        return {
            "manager_approved": answer["approved"] is True,
            "manager_reviewed_by": answer["reviewer"],
            "manager_review_reason": answer["reason"],
            "manager_review_scope": answer.get("review_scope", "review_only"),
            "approved_revision": answer["approved_revision"],
            "review_action_reference": answer["action_reference"],
        }
    return {"manager_approved": answer is True}


def route_after_approval(state: FacilityState) -> str:
    """Router: approved -> SpendGuard checks the money; not approved -> stop."""
    if not state.get("manager_approved", False):
        return END
    if (state.get("portal_owner") and state.get("ticket_category") == "maintenance"
            and model_demo_enabled(state)):
        return "maintenance_followup"
    if state.get("portal_owner") or state.get("ticket_category") in {"contract", "invoice", "review"}:
        # Approving a portal work review is not completion or invoice intake.
        return END
    return "spend_guard"


def build_graph():
    graph = StateGraph(FacilityState)
    graph.add_node("assign_specialist", assign_specialist)
    graph.add_node("invoice_review", spend_guard)
    graph.add_node("contract_only", doc_lens)
    graph.add_node("doc_lens", doc_lens)
    graph.add_node("maint_watch", maint_watch)
    graph.add_node("maintenance_followup", maintenance_followup)
    graph.add_node("approval_gate", approval_gate)
    graph.add_node("spend_guard", spend_guard)

    graph.add_edge(START, "assign_specialist")
    graph.add_conditional_edges(
        "assign_specialist", lambda state: state["ticket_category"],
        {"maintenance": "doc_lens", "contract": "contract_only",
         "invoice": "invoice_review", "review": "approval_gate"},
    )
    graph.add_edge("doc_lens", "maint_watch")
    graph.add_edge("contract_only", "approval_gate")
    graph.add_edge("invoice_review", "approval_gate")
    graph.add_edge("maint_watch", "approval_gate")
    graph.add_conditional_edges("approval_gate", route_after_approval)
    graph.add_edge("spend_guard", END)
    graph.add_edge("maintenance_followup", END)

    # SqliteSaver writes each work order's checkpoint to a real file,
    # so a ticket survives a restart and resumes by its ID.
    conn = sqlite3.connect("checkpoints.sqlite", check_same_thread=False)
    return graph.compile(checkpointer=SqliteSaver(conn))