"""Durable, simulated ticket notices. No email transport exists in this module."""
from contextlib import contextmanager
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
from time import time


DUTY = "manager"
BACKUP = "manager-2"
VERIFIED_DEMO_RECIPIENTS = {
    DUTY: "manager",
    BACKUP: "assistant.manager",
    "employee-a": "employee.a",
}
CLOSED = {"closed", "finished", "rejected", "work_verified", "closed_verified",
          "completed", "cancelled", "canceled"}


class TicketNotifications:
    def __init__(self, path, account_active, *, clock=time, escalation_seconds=900):
        self.path = path
        self.account_active = account_active
        self.clock = clock
        self.escalation_seconds = escalation_seconds
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS ticket_watch (
                ticket TEXT PRIMARY KEY, owner TEXT NOT NULL, status TEXT NOT NULL,
                revision INTEGER NOT NULL, due REAL, acknowledged_by TEXT
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS simulated_outbox (
                ticket TEXT NOT NULL, event TEXT NOT NULL, recipient TEXT NOT NULL,
                status TEXT NOT NULL, queued_at REAL NOT NULL,
                PRIMARY KEY(ticket,event,recipient)
            )""")

    @contextmanager
    def transaction(self):
        db = connect_sqlite(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _put(self, db, ticket, event, recipient, status, now):
        db.execute("INSERT OR IGNORE INTO simulated_outbox VALUES (?,?,?,?,?)",
                   (ticket, event, recipient, status, now))

    def observe(self, ticket, owner, status, urgent, *, enroll=False, created_at=None):
        """Record a saved ticket state and queue new notices in one transaction."""
        now = self.clock()
        with self.transaction() as db:
            row = db.execute("SELECT * FROM ticket_watch WHERE ticket=?", (ticket,)).fetchone()
            if row is None:
                if not enroll:
                    return
                start = now if created_at is None else min(now, created_at)
                due = start + self.escalation_seconds if urgent and status not in CLOSED else None
                db.execute("INSERT INTO ticket_watch VALUES (?,?,?,?,?,NULL)",
                           (ticket, owner, status, 0, due))
                self._put(db, ticket, "status:0", owner, status, now)
                if due is not None:
                    self._put(db, ticket, "urgent", DUTY, status, now)
                    if due <= now:
                        self._put(db, ticket, "escalated", BACKUP, status, now)
                return
            if row["owner"] != owner:
                return  # Never shift the audience on an unexpected owner mismatch.
            if row["status"] != status:
                revision = row["revision"] + 1
                db.execute("UPDATE ticket_watch SET status=?,revision=? WHERE ticket=?",
                           (status, revision, ticket))
                self._put(db, ticket, f"status:{revision}", owner, status, now)
                if status in CLOSED:
                    db.execute("UPDATE ticket_watch SET due=NULL WHERE ticket=?", (ticket,))
            if (row["due"] is not None and row["due"] <= now and
                    not row["acknowledged_by"] and status not in CLOSED):
                self._put(db, ticket, "escalated", BACKUP, status, now)

    def suppress_duplicate_escalation(self,ticket,owner):
        """Keep the reporter's status subscription; retire only duplicate escalation timing."""
        with self.transaction() as db:
            db.execute("UPDATE ticket_watch SET due=NULL WHERE ticket=? AND owner=?",(ticket,owner))

    def watched(self):
        with self.transaction() as db:
            return [tuple(row) for row in db.execute("SELECT ticket,owner FROM ticket_watch")]

    def acknowledge(self, ticket, who):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM ticket_watch WHERE ticket=?", (ticket,)).fetchone()
            if row is None or row["due"] is None or row["status"] in CLOSED:
                return False
            if who not in (DUTY, BACKUP) or not self.account_active(who):
                return False
            if who == BACKUP and not db.execute(
                "SELECT 1 FROM simulated_outbox WHERE ticket=? AND event='escalated' AND recipient=?",
                (ticket, who),
            ).fetchone():
                return False
            if row["acknowledged_by"]:
                return row["acknowledged_by"] == who
            db.execute("UPDATE ticket_watch SET acknowledged_by=? WHERE ticket=?", (who, ticket))
            return True

    def view(self, who):
        """Return only this user's simulated inbox; never expose another audience."""
        with self.transaction() as db:
            rows = db.execute("""SELECT n.ticket,n.event,n.status,n.queued_at,w.acknowledged_by,w.status AS current_status,w.due
                FROM simulated_outbox n JOIN ticket_watch w USING(ticket)
                WHERE n.recipient=? ORDER BY n.queued_at DESC,n.rowid DESC LIMIT 100""", (who,)).fetchall()
        local = VERIFIED_DEMO_RECIPIENTS.get(who)
        address = local + "@facilities.example.invalid" if local and self.account_active(who) else None
        return [dict(row) | {"state": "simulated" if address else "held_unverified",
                              "recipient": address,
                              "can_acknowledge": row["event"] in {"urgent", "escalated"}
                              and row["due"] is not None and not row["acknowledged_by"]
                              and row["current_status"] not in CLOSED} for row in rows]
