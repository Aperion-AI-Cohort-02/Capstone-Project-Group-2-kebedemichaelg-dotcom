import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from nodes import doc_lens, maint_watch, spend_guard
from state import FacilityState


def approval_gate(state: FacilityState) -> dict:
    """The pause button: stop here and ask the manager.

    interrupt() freezes the graph and saves the ticket's exact place.
    Nothing after this runs until a human answers. That answer comes
    back as the return value when the run is resumed.
    """
    answer = interrupt(
        {
            "question": "Approve sending the vendor email?",
            "work_order_id": state.get("work_order_id"),
            "vendor_draft": state.get("vendor_draft"),
        }
    )
    return {"manager_approved": bool(answer)}


def route_after_approval(state: FacilityState) -> str:
    """Router: approved -> SpendGuard checks the money; not approved -> stop."""
    if not state.get("manager_approved", False):
        return END
    return "spend_guard"


def build_graph():
    graph = StateGraph(FacilityState)
    graph.add_node("doc_lens", doc_lens)
    graph.add_node("maint_watch", maint_watch)
    graph.add_node("approval_gate", approval_gate)
    graph.add_node("spend_guard", spend_guard)

    graph.add_edge(START, "doc_lens")
    graph.add_edge("doc_lens", "maint_watch")
    graph.add_edge("maint_watch", "approval_gate")
    graph.add_conditional_edges("approval_gate", route_after_approval)
    graph.add_edge("spend_guard", END)

    # SqliteSaver writes each work order's checkpoint to a real file,
    # so a ticket survives a restart and resumes by its ID.
    conn = sqlite3.connect("checkpoints.sqlite", check_same_thread=False)
    return graph.compile(checkpointer=SqliteSaver(conn))