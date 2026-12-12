"""Step 6 runner: FastAPI front door for the Facility Management Assistance graph.

- POST /tickets -> start a ticket by work-order ID. The graph runs until it
  pauses at the manager's desk (or finishes).
- GET /tickets/{work_order_id} -> show the ticket's current state, including the
  pending approval question if it is waiting.
- POST /tickets/{work_order_id}/approve -> the manager answers yes/no; the graph
  resumes from its checkpoint.

Run it from the repo folder:
    python -m uvicorn app:app --reload --port 8000
Then open http://127.0.0.1:8000/docs to try it in the browser.
"""

from decimal import Decimal

from fastapi import FastAPI, HTTPException
from langgraph.types import Command
from pydantic import BaseModel

from graph import build_graph

app = FastAPI(title="Facility Management Assistance - runner")
graph = build_graph()


class StartTicket(BaseModel):
    work_order_id: str
    employee_request: str


class ApproveTicket(BaseModel):
    approved: bool


def _jsonable(value):
    """Make state safe for JSON: Decimals -> numbers, chat messages -> text."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "content"):  # LangChain message objects
        return {"type": type(value).__name__, "content": value.content}
    return value


def _state_out(result):
    """State dict for the response: drop the raw interrupt objects."""
    return {key: _jsonable(item) for key, item in result.items() if key != "__interrupt__"}


def _config(work_order_id: str) -> dict:
    return {"configurable": {"thread_id": work_order_id}}


def _status_of(work_order_id: str) -> str:
    """paused_for_approval | finished | not_found"""
    snapshot = graph.get_state(_config(work_order_id))
    if not snapshot.values:
        return "not_found"
    tasks = getattr(snapshot, "tasks", []) or []
    if any(getattr(task, "interrupts", None) for task in tasks):
        return "paused_for_approval"
    if not snapshot.next:
        return "finished"
    return "running"


@app.get("/")
def home():
    return {"message": "Facility Management Assistance runner. Open /docs to try it."}


@app.post("/tickets")
def start_ticket(ticket: StartTicket):
    """Start a ticket. Runs the graph until the manager pause (or the end)."""
    if _status_of(ticket.work_order_id) != "not_found":
        raise HTTPException(
            status_code=409,
            detail=f"Ticket {ticket.work_order_id} already exists - use a new work-order ID.",
        )
    result = graph.invoke(
        {
            "work_order_id": ticket.work_order_id,
            "employee_request": ticket.employee_request,
        },
        _config(ticket.work_order_id),
    )
    if "__interrupt__" in result:
        question = result["__interrupt__"][0].value
        return {
            "work_order_id": ticket.work_order_id,
            "status": "paused_for_approval",
            "approval_question": _jsonable(question),
            "state": _state_out(result),
        }
    return {
        "work_order_id": ticket.work_order_id,
        "status": "finished",
        "state": _state_out(result),
    }


@app.get("/tickets/{work_order_id}")
def get_ticket(work_order_id: str):
    """Show a ticket's current state and whether it is waiting on the manager."""
    snapshot = graph.get_state(_config(work_order_id))
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"No ticket {work_order_id}.")
    question = None
    for task in getattr(snapshot, "tasks", []) or []:
        for interrupt in getattr(task, "interrupts", []) or []:
            question = interrupt.value
    return {
        "work_order_id": work_order_id,
        "status": _status_of(work_order_id),
        "next_step": list(snapshot.next),
        "approval_question": _jsonable(question),
        "state": _jsonable(snapshot.values),
    }


@app.post("/tickets/{work_order_id}/approve")
def approve_ticket(work_order_id: str, answer: ApproveTicket):
    """The manager's answer. True = approved, False = rejected. Resumes the graph."""
    if _status_of(work_order_id) != "paused_for_approval":
        raise HTTPException(
            status_code=409,
            detail=f"Ticket {work_order_id} is not waiting for approval.",
        )
    result = graph.invoke(Command(resume=answer.approved), _config(work_order_id))
    if "__interrupt__" in result:
        return {
            "work_order_id": work_order_id,
            "status": "paused_for_approval",
            "approval_question": _jsonable(result["__interrupt__"][0].value),
            "state": _state_out(result),
        }
    return {
        "work_order_id": work_order_id,
        "status": "finished",
        "state": _state_out(result),
    }
