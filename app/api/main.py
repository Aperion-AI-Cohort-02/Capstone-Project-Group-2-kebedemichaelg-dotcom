"""FastAPI application runner: starts or resumes a work order's workflow.

POST /work-orders/{id}/start   run until the manager gate; returns the recommendation,
                               the manager's options and the exact proposed actions
POST /work-orders/{id}/resume  the manager's decision: approver, option and the
                               fingerprint of the action they reviewed
GET  /work-orders/{id}         current state and trace
GET  /dashboard                the dashboard page (/dashboard/data is its JSON)
"""

from __future__ import annotations

import sqlite3
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from app.api import dashboard

from app.config import settings
from app.contracts import load_contracts
from app.graph.engine import LangGraphEngine, SimpleEngine, WorkflowConflict, initial_state
from app.graph.nodes import Deps, redact
from app.graph.workflow import langgraph_available
from app.llm import default_model

ROOT = Path(__file__).resolve().parents[2]

app = FastAPI(title="Facilities Maintenance & Spend Assistant", version="0.3.0")
DASHBOARD_PAGE = Path(__file__).resolve().parent / "static" / "dashboard.html"


class StartRequest(BaseModel):
    input_type: Literal["ticket", "message", "invoice", "schedule"]
    ref: str  # T-001, M-002, V-COOLAIR/INV-2026-1207, PM-2026-Q4
    as_of: date | None = None


class ResumeRequest(BaseModel):
    approver_id: str
    option: str
    action_fingerprint: str | None = None  # the exact action the manager reviewed


@lru_cache
def get_engine():
    db = ROOT / settings.database_path
    if not db.exists():
        raise RuntimeError(f"{db} not found; run: python -m app.data_loader")
    conn = sqlite3.connect(db, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    deps = Deps(conn, default_model(), load_contracts(ROOT / "data" / "contracts", relative_to=ROOT))
    if langgraph_available():
        from langgraph.checkpoint.sqlite import SqliteSaver

        saver = SqliteSaver(sqlite3.connect(ROOT / settings.checkpoint_path, check_same_thread=False))
        return LangGraphEngine(deps, saver)
    return SimpleEngine(deps)


def load_record(conn: sqlite3.Connection, input_type: str, ref: str) -> dict[str, Any]:
    if input_type == "ticket":
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ref,)).fetchone()
    elif input_type == "message":
        row = conn.execute("SELECT * FROM messages WHERE message_id = ? AND direction = 'inbound'", (ref,)).fetchone()
    elif input_type == "invoice":
        vendor, _, number = ref.partition("/")
        row = conn.execute("SELECT vendor_id, invoice_number, work_order_id, amount, remit_to FROM invoices"
                           " WHERE vendor_id = ? AND invoice_number = ?", (vendor, number)).fetchone()
    else:
        row = conn.execute("SELECT * FROM maintenance_schedule WHERE visit_id = ?", (ref,)).fetchone()
    if row is None:
        raise HTTPException(404, f"{input_type} {ref} not found")
    return dict(row)


def _public(state: dict[str, Any]) -> dict[str, Any]:
    """What the API returns: no raw input text, sensitive excerpts redacted."""
    excerpts = (state.get("facts") or {}).get("sensitive_excerpts", [])
    keep = ("work_order_id", "status", "as_of", "recommendation", "proposals", "decision", "outcome", "trace")
    return redact({k: state[k] for k in keep if k in state}, excerpts)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "engine": "langgraph" if langgraph_available() else "simple"}


@app.post("/work-orders/{work_order_id}/start")
def start_work_order(work_order_id: str, body: StartRequest, engine=Depends(get_engine)) -> dict[str, Any]:
    record = load_record(engine.deps.conn, body.input_type, body.ref)
    as_of = (body.as_of or date.today()).isoformat()
    try:
        state = engine.start(initial_state(work_order_id, body.input_type, record, as_of))
    except WorkflowConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return _public(state)


@app.post("/work-orders/{work_order_id}/resume")
def resume_work_order(work_order_id: str, body: ResumeRequest, engine=Depends(get_engine)) -> dict[str, Any]:
    try:
        state = engine.resume(work_order_id, body.model_dump())
    except WorkflowConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return _public(state)


@app.get("/work-orders/{work_order_id}")
def get_work_order(work_order_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    state = engine.get(work_order_id)
    if state is None:
        raise HTTPException(404, f"no run for {work_order_id}")
    return _public(state)


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/dashboard")


@app.get("/dashboard", include_in_schema=False)
def dashboard_page() -> FileResponse:
    return FileResponse(DASHBOARD_PAGE, media_type="text/html")


@app.get("/dashboard/data")
def dashboard_data(as_of: date | None = None, engine=Depends(get_engine)) -> dict[str, Any]:
    """Read-only summary for the dashboard: work orders, runs, invoices, budget, outbox, audit, evaluation."""
    return dashboard.summary(engine.deps.conn, engine, _public, as_of)
