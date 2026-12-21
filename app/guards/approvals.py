"""Manager decisions and write-once execution.

- Every outbound message or record write starts as a ProposedAction. A proposed
  action belongs to one situation (app/guards/decisions.py) and one PROCEED
  option of it: "what will happen if the manager picks this option".
- A manager decision picks one option for a situation. Decisions are stored on
  the server and checked against the users table, never against what the
  client claims (#26).
- A PROCEED decision is bound to the exact action fingerprint (type, work order,
  record version, recipient, payload, option). Any change invalidates it (#27).
- Decisions can expire or be revoked; both are rechecked immediately before
  execution, as is the approver's current role (#28, #26).
- execute_once() claims the action's fingerprint and performs the write in one
  transaction. A retry or double-click returns the existing record instead of
  writing again (#29).

The language model has no access to this module's write path.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.guards.decisions import ALL_SITUATIONS as SITUATIONS, Effect

MANAGER_ROLE = "manager"


class ApprovalError(PermissionError):
    pass


@dataclass(frozen=True)
class ProposedAction:
    action_type: str  # e.g. "send_vendor_request", "post_invoice", "update_status"
    work_order_id: str
    record_version: int
    situation: str
    option: str
    recipient: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        opt = SITUATIONS[self.situation].option(self.option)
        if opt.effect is not Effect.PROCEED:
            raise ValueError(f"option {self.option!r} does not run actions ({opt.effect})")

    def fingerprint(self) -> str:
        canonical = json.dumps(
            {
                "action_type": self.action_type,
                "work_order_id": self.work_order_id,
                "record_version": self.record_version,
                "situation": self.situation,
                "option": self.option,
                "recipient": self.recipient,
                "payload": self.payload,
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class Decision:
    approver_id: str
    work_order_id: str
    situation: str
    option: str
    action_fingerprint: str | None = None  # required for PROCEED options
    expires_at: datetime | None = None
    decided_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    revoked_at: datetime | None = None

    def __post_init__(self) -> None:
        opt = SITUATIONS[self.situation].option(self.option)  # KeyError if it doesn't fit
        if opt.effect is Effect.PROCEED and not self.action_fingerprint:
            raise ValueError("a PROCEED decision must name the exact action it approves")

    @property
    def effect(self) -> Effect:
        return SITUATIONS[self.situation].option(self.option).effect


@dataclass(frozen=True)
class Execution:
    result: dict[str, Any]
    replayed: bool  # True when this was a retry and the original record was returned


# --- users (server-side roles) ---------------------------------------------

def set_user(conn: sqlite3.Connection, user_id: str, role: str, active: bool = True) -> None:
    with conn:
        conn.execute(
            "INSERT INTO users (user_id, role, active) VALUES (?, ?, ?)"
            " ON CONFLICT(user_id) DO UPDATE SET role = excluded.role, active = excluded.active",
            (user_id, role, int(active)),
        )


def _require_current_manager(conn: sqlite3.Connection, user_id: str) -> None:
    row = conn.execute("SELECT role, active FROM users WHERE user_id = ?", (user_id,)).fetchone()
    if row is None or not row["active"] or row["role"] != MANAGER_ROLE:
        raise ApprovalError(f"{user_id} is not a current manager")


# --- decisions -------------------------------------------------------------

def _ts(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def record_decision(conn: sqlite3.Connection, decision: Decision) -> int:
    """Store a manager decision. Rejects anyone who is not a current manager."""
    _require_current_manager(conn, decision.approver_id)
    with conn:
        cur = conn.execute(
            "INSERT INTO decisions (work_order_id, situation, option, effect, action_fingerprint,"
            " approver_id, decided_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (decision.work_order_id, decision.situation, decision.option, decision.effect.value,
             decision.action_fingerprint, decision.approver_id, _ts(decision.decided_at),
             _ts(decision.expires_at)),
        )
    return int(cur.lastrowid)


def revoke_decision(conn: sqlite3.Connection, decision_id: int, revoked_by: str) -> None:
    _require_current_manager(conn, revoked_by)
    with conn:
        conn.execute(
            "UPDATE decisions SET revoked_at = ?, revoked_by = ? WHERE decision_id = ? AND revoked_at IS NULL",
            (datetime.now(UTC).isoformat(), revoked_by, decision_id),
        )


def load_decision(conn: sqlite3.Connection, decision_id: int) -> Decision:
    row = conn.execute("SELECT * FROM decisions WHERE decision_id = ?", (decision_id,)).fetchone()
    if row is None:
        raise ApprovalError(f"no decision {decision_id}")
    return Decision(
        approver_id=row["approver_id"],
        work_order_id=row["work_order_id"],
        situation=row["situation"],
        option=row["option"],
        action_fingerprint=row["action_fingerprint"],
        expires_at=_dt(row["expires_at"]),
        decided_at=_dt(row["decided_at"]),
        revoked_at=_dt(row["revoked_at"]),
    )


def verify_decision(
    conn: sqlite3.Connection,
    decision_id: int,
    action: ProposedAction,
    current_record_version: int,
    now: datetime | None = None,
) -> Decision:
    """Raise ApprovalError unless the stored decision authorizes exactly this action, right now."""
    now = now or datetime.now(UTC)
    d = load_decision(conn, decision_id)
    _require_current_manager(conn, d.approver_id)
    if d.revoked_at is not None:
        raise ApprovalError("decision was revoked")
    if d.expires_at is not None and now >= d.expires_at:
        raise ApprovalError("decision expired")
    if d.effect is not Effect.PROCEED:
        raise ApprovalError(f"manager chose {d.option!r} ({d.effect}); nothing may run")
    if (d.situation, d.option, d.work_order_id) != (action.situation, action.option, action.work_order_id):
        raise ApprovalError("decision is for a different option or work order")
    if d.action_fingerprint != action.fingerprint():
        raise ApprovalError("decision does not match this exact action")
    if action.record_version != current_record_version:
        raise ApprovalError("record changed since the decision; re-review required")
    return d


def execute_once(
    conn: sqlite3.Connection,
    decision_id: int,
    action: ProposedAction,
    current_record_version: int,
    write: Callable[[], dict[str, Any]],
    now: datetime | None = None,
) -> Execution:
    """Run an approved write exactly once.

    - Already executed: return the stored record, write nothing (#29).
    - Otherwise verify the decision immediately before running (#26, #27, #28).
    - The fingerprint claim and the write share one transaction: if the write
      fails, nothing is recorded and the action can be retried.
    `write` must return a JSON-serializable record (e.g. the outbox entry).
    """
    fp = action.fingerprint()
    done = conn.execute("SELECT result_json FROM executed_actions WHERE fingerprint = ?", (fp,)).fetchone()
    if done is not None:
        return Execution(json.loads(done["result_json"]), replayed=True)

    verify_decision(conn, decision_id, action, current_record_version, now)

    with conn:
        try:
            conn.execute(
                "INSERT INTO executed_actions (fingerprint, action_type, work_order_id, decision_id, executed_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (fp, action.action_type, action.work_order_id, decision_id, datetime.now(UTC).isoformat()),
            )
        except sqlite3.IntegrityError:  # lost a race with an identical request
            done = conn.execute("SELECT result_json FROM executed_actions WHERE fingerprint = ?", (fp,)).fetchone()
            return Execution(json.loads(done["result_json"]), replayed=True)
        result = write()
        conn.execute("UPDATE executed_actions SET result_json = ? WHERE fingerprint = ?",
                     (json.dumps(result, default=str), fp))
    return Execution(result, replayed=False)
