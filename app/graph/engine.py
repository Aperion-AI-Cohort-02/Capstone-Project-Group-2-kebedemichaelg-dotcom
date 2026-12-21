"""Start, pause and resume a work order's workflow.

LangGraphEngine is the real runner (proposal §5). SimpleEngine runs the same
step functions in the same order and saves the paused state in SQLite; it
exists for machines where LangGraph can't be imported, and for fast tests.
Both expose start / resume / get / run_ids.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.graph import nodes

PAUSED, DONE = "awaiting_manager", "done"


class WorkflowConflict(RuntimeError):
    pass


def initial_state(work_order_id: str, input_type: str, record: dict[str, Any], as_of: str,
                  context: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"work_order_id": work_order_id, "input": {"type": input_type, "record": record},
            "as_of": as_of, "context": context or {}, "trace": []}


class SimpleEngine:
    def __init__(self, deps: nodes.Deps):
        self.deps = deps
        deps.conn.execute(
            "CREATE TABLE IF NOT EXISTS workflow_runs (work_order_id TEXT PRIMARY KEY, status TEXT NOT NULL,"
            " state_json TEXT NOT NULL, updated_at TEXT NOT NULL)")
        deps.conn.commit()

    def _save(self, state: dict[str, Any], status: str) -> None:
        with self.deps.conn:
            self.deps.conn.execute(
                "INSERT INTO workflow_runs VALUES (?, ?, ?, ?) ON CONFLICT(work_order_id) DO UPDATE SET"
                " status = excluded.status, state_json = excluded.state_json, updated_at = excluded.updated_at",
                (state["work_order_id"], status, json.dumps(state, default=str),
                 datetime.now(UTC).isoformat(timespec="seconds")))

    def get(self, work_order_id: str) -> dict[str, Any] | None:
        row = self.deps.conn.execute("SELECT status, state_json FROM workflow_runs WHERE work_order_id = ?",
                                     (work_order_id,)).fetchone()
        if row is None:
            return None
        return {**json.loads(row["state_json"]), "status": row["status"]}

    def run_ids(self) -> list[str]:
        return [r["work_order_id"] for r in
                self.deps.conn.execute("SELECT work_order_id FROM workflow_runs ORDER BY updated_at DESC")]

    def start(self, state: dict[str, Any]) -> dict[str, Any]:
        if self.get(state["work_order_id"]) is not None:
            raise WorkflowConflict(f"{state['work_order_id']} already has a run")
        for step in nodes.PIPELINE:
            update = step(state, self.deps)
            trace = update.pop("trace", [])
            state = {**state, **update, "trace": state["trace"] + trace}
        self._save(state, PAUSED)
        return {**state, "status": PAUSED, "approval_request": nodes.approval_request(state)}

    def resume(self, work_order_id: str, decision: dict[str, Any]) -> dict[str, Any]:
        state = self.get(work_order_id)
        if state is None:
            raise WorkflowConflict(f"{work_order_id} has no run")
        if state.pop("status") != PAUSED:
            # A repeated resume after completion: return the saved result, do nothing again (#29).
            return {**state, "status": DONE}
        state["decision"] = decision
        update = nodes.execute(state, self.deps)
        state = {**state, "outcome": update["outcome"], "trace": state["trace"] + update["trace"]}
        self._save(state, DONE)
        return {**state, "status": DONE}


class LangGraphEngine:
    def __init__(self, deps: nodes.Deps, checkpointer: Any):
        from app.graph.workflow import build_graph

        self.deps = deps
        self.checkpointer = checkpointer
        self.graph = build_graph(deps, checkpointer)

    def run_ids(self) -> list[str]:
        seen: dict[str, None] = {}  # newest first, each thread once
        for checkpoint in self.checkpointer.list(None):
            seen.setdefault(checkpoint.config["configurable"]["thread_id"], None)
        return list(seen)

    @staticmethod
    def _config(work_order_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": work_order_id}}

    def get(self, work_order_id: str) -> dict[str, Any] | None:
        snapshot = self.graph.get_state(self._config(work_order_id))
        if not snapshot.values:
            return None
        status = PAUSED if snapshot.next else DONE
        return {**snapshot.values, "status": status}

    def start(self, state: dict[str, Any]) -> dict[str, Any]:
        if self.get(state["work_order_id"]) is not None:
            raise WorkflowConflict(f"{state['work_order_id']} already has a run")
        self.graph.invoke(state, self._config(state["work_order_id"]))
        current = self.get(state["work_order_id"])
        return {**current, "approval_request": nodes.approval_request(current)}

    def resume(self, work_order_id: str, decision: dict[str, Any]) -> dict[str, Any]:
        from langgraph.types import Command

        current = self.get(work_order_id)
        if current is None:
            raise WorkflowConflict(f"{work_order_id} has no run")
        if current["status"] != PAUSED:
            return current  # already finished: nothing runs twice (#29)
        self.graph.invoke(Command(resume=decision), self._config(work_order_id))
        return self.get(work_order_id)
