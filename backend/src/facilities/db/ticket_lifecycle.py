"""Explicit, ticket-only lifecycle events; no vendor authorization or payment."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
from fastapi import HTTPException


class TicketLifecycle:
    def __init__(self, path):
        self.path = path
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS portal_ticket_lifecycle_events (
                ticket TEXT NOT NULL, revision INTEGER NOT NULL, actor TEXT NOT NULL,
                event TEXT NOT NULL, at_utc TEXT NOT NULL, details TEXT NOT NULL,
                PRIMARY KEY (ticket, revision))""")
            for verb in ("UPDATE","DELETE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS portal_lifecycle_no_{verb.lower()}
                               BEFORE {verb} ON portal_ticket_lifecycle_events
                               BEGIN SELECT RAISE(ABORT,'Ticket lifecycle history is append-only'); END""")

    @contextmanager
    def _transaction(self):
        with closing(connect_sqlite(self.path, timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _read(db, ticket):
        state = {"status": "open", "revision": 0, "completion": None}
        for revision, actor, event, at, details in db.execute(
            "SELECT revision,actor,event,at_utc,details FROM portal_ticket_lifecycle_events "
            "WHERE ticket=? ORDER BY revision", (ticket,)):
            values = json.loads(details)
            state["revision"] = revision
            if event == "start":
                state.update(status="in_progress", started_by=actor, started_at=at)
            elif event == "report":
                state["completion"] = {**values, "report_revision": revision,
                                       "submitted_by": actor, "submitted_at": at,
                                       "verified_by": None, "verified_at": None}
            elif event == "verify":
                state["completion"].update(verified_by=actor, verified_at=at,
                                           verification_reason=values["reason"])
            elif event == "close":
                state.update(status="closed", closed_by=actor, closed_at=at,
                             close_reason=values["reason"])
        return state

    def read(self, ticket):
        with closing(connect_sqlite(self.path, timeout=10)) as db:
            return self._read(db, ticket)

    def apply(self, ticket, owner, actor, role, command):
        """One revision per deliberate action. Diagnostic evidence alone cannot close a ticket."""
        event = command.action
        if command.confirmed is not True:
            raise HTTPException(422, "Explicit confirmation is required.")
        if event == "report":
            if role != "employee" or actor != owner:
                raise HTTPException(403, "Only the ticket owner can report the issue's actual resolution.")
        elif role != "manager" or actor == owner:
            raise HTTPException(403, "A separate authorized manager is required.")
        with self._transaction() as db:
            state = self._read(db, ticket)
            if command.revision != state["revision"]:
                raise HTTPException(409, "The ticket changed. Reopen it before confirming.")
            status, report = state["status"], state["completion"]
            if status == "closed":
                raise HTTPException(409, "This ticket is already closed.")
            details = {"reason": command.reason}
            if event == "start":
                if status != "open":
                    raise HTTPException(409, "Work is already in progress.")
            elif event == "report":
                if status != "in_progress":
                    raise HTTPException(409, "Start the approved follow-up before reporting resolution.")
                if command.resolved is None or not command.evidence_ref or not command.summary:
                    raise HTTPException(422, "Record whether the issue is resolved and provide evidence and a summary.")
                details = {"resolved": command.resolved, "evidence_ref": command.evidence_ref,
                           "summary": command.summary}
            elif event == "verify":
                if status != "in_progress" or not report or not report["resolved"] or report["verified_by"]:
                    raise HTTPException(409, "An unverified report confirming the actual issue is resolved is required.")
                if report["submitted_by"] == actor:
                    raise HTTPException(403, "The reporter cannot verify their own report.")
                details["report_revision"] = report["report_revision"]
            elif event == "close":
                if status != "in_progress" or not report or not report["resolved"] or not report["verified_by"]:
                    raise HTTPException(409, "A separate manager must verify actual resolution before closing.")
                details["report_revision"] = report["report_revision"]
            else:
                raise HTTPException(422, "Unknown lifecycle action.")
            if event != "report" and len(command.reason.strip()) < 3:
                raise HTTPException(422, "Enter a reason for this decision.")
            db.execute("INSERT INTO portal_ticket_lifecycle_events VALUES (?,?,?,?,?,?)",
                       (ticket, state["revision"] + 1, actor, event,
                        datetime.now(timezone.utc).isoformat(), json.dumps(details, ensure_ascii=False)))
            return self._read(db, ticket)
