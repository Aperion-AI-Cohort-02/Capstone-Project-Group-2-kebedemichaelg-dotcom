"""Persist only an employee's resumable report, not their chat transcript."""
from contextlib import closing, contextmanager
import json
import os
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
from time import time


def positive_seconds(name, default):
    try:
        seconds = int(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be a positive number of seconds.") from None
    if seconds <= 0:
        raise ValueError(f"{name} must be a positive number of seconds.")
    return seconds


class ChatMemory:
    def __init__(self, path, *, clock=time, idle_seconds=None):
        self.path = path
        self.clock = clock
        self.idle_seconds = (positive_seconds("FACILITIES_DRAFT_IDLE_SECONDS", 8 * 60 * 60)
                             if idle_seconds is None else idle_seconds)
        with self._write() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS employee_chat_memory (
                owner TEXT PRIMARY KEY, revision INTEGER NOT NULL, snapshot TEXT NOT NULL
            )""")

    @contextmanager
    def _write(self):
        with closing(connect_sqlite(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _read_current(self, db, owner, now):
        row = db.execute("SELECT revision,snapshot FROM employee_chat_memory WHERE owner=?",
                         (owner,)).fetchone()
        if not row:
            return 0, {}
        revision, raw = row
        snapshot = json.loads(raw)
        if snapshot.get("draft"):
            touched = snapshot.get("draft_touched_at")
            if touched is None:
                # Give a legacy draft one normal window on its first access.
                snapshot = {"draft":snapshot["draft"], "draft_touched_at":now}
                db.execute("UPDATE employee_chat_memory SET snapshot=? WHERE owner=?",
                           (json.dumps(snapshot, ensure_ascii=False), owner))
            elif now >= touched + self.idle_seconds:
                revision += 1
                snapshot = {"draft_expired":True}
                db.execute("UPDATE employee_chat_memory SET revision=?,snapshot=? WHERE owner=?",
                           (revision, json.dumps(snapshot), owner))
        return revision, snapshot

    def read(self, owner):
        with self._write() as db:
            revision, snapshot = self._read_current(db, owner, self.clock())
        return {"revision":revision, "messages":[], "draft":snapshot.get("draft"),
                "waiting":False, "draft_expired":bool(snapshot.get("draft_expired"))}

    def save(self, owner, revision, snapshot):
        now = self.clock()
        with self._write() as db:
            current, _ = self._read_current(db, owner, now)
            if current != revision:
                return None
            draft = snapshot.get("draft")
            data = json.dumps({"draft":draft, "draft_touched_at":now} if draft else {},
                              ensure_ascii=False)
            db.execute("""INSERT INTO employee_chat_memory VALUES (?,?,?)
                          ON CONFLICT(owner) DO UPDATE SET revision=excluded.revision,
                          snapshot=excluded.snapshot""", (owner,revision + 1,data))
        return revision + 1
