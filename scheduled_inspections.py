"""Local-only, fictional scheduled-inspection review."""
import os
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
import tempfile
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

FIRST_DUE = date(2027, 1, 15)
NOTICE_DAYS = 7
SCHEDULE_ID = 'DEMO-EL01'


def ledger_path():
    from backend.src.facilities.db.storage import store_path
    return store_path("FACILITIES_INSPECTIONS_DB", "scheduled-inspections.sqlite")

@contextmanager
def records(write=False):
    with closing(connect_sqlite(ledger_path(), timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
          id TEXT PRIMARY KEY, kind TEXT NOT NULL, due TEXT, state TEXT NOT NULL,
          origin TEXT, note TEXT, outcome_on TEXT
        );
        """)
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

def schedule(today):
    """Calendar-month demo schedule; create one work order per occurrence."""
    if not FIRST_DUE - timedelta(days=NOTICE_DAYS) <= today <= date(2027,12,31):
        raise ValueError("Use the 2027 fictional demonstration calendar.")
    with records(True) as db:
        created = []
        for month in range(1,13):
            due = FIRST_DUE.replace(month=month)
            if today < due - timedelta(days=NOTICE_DAYS):
                break
            key = f"DEMO-EL01-INSPECT-{due:%Y%m%d}"
            if db.execute("INSERT OR IGNORE INTO jobs(id,kind,due,state) VALUES (?,'inspection',?,'pending')",
                          (key, due.isoformat())).rowcount:
                created.append(key)
    return created

class Action(BaseModel):
    today: date
    decision: Literal["pass", "fail", "verify_repair"]
    note: str = Field(min_length=3, max_length=400)

def decide(key, action):
    note = action.note.strip()
    if len(note) < 3:
        raise ValueError("A brief fictional inspection note is required.")
    with records(True) as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        if not row or row["state"] != "pending":
            raise ValueError("Only a pending work order can be updated.")
        if action.today < date.fromisoformat(row["due"]) or action.today.year != 2027:
            raise ValueError("Use a fictional date on or after the work order is due.")
        if (row["kind"] == "repair") != (action.decision == "verify_repair"):
            raise ValueError("Select the action that matches this work order.")
        if row["kind"] == "reinspection" and action.decision == "fail":
            raise ValueError("Repeated failure requires manual escalation in this demo.")
        state = {"pass":"passed","fail":"failed","verify_repair":"corrected"}[action.decision]
        db.execute("UPDATE jobs SET state=?,note=?,outcome_on=? WHERE id=?",
                   (state,note,action.today.isoformat(),key))
        if state == "failed":
            db.execute("INSERT INTO jobs(id,kind,due,state,origin) VALUES (?,'repair',?,'pending',?)",
                       (key+"-REPAIR",action.today.isoformat(),key))
            db.execute("INSERT INTO jobs(id,kind,state,origin) VALUES (?,'reinspection','held',?)",
                       (key+"-RECHECK",key))
        elif state == "corrected":
            db.execute("UPDATE jobs SET state='pending',due=? WHERE id=? AND state='held'",
                       ((action.today+timedelta(days=1)).isoformat(),row["origin"]+"-RECHECK"))
        return state

class Today(BaseModel):
    today: date
    schedule_id: Literal['DEMO-EL01'] = SCHEDULE_ID

def register_scheduled_inspections(router, identity):
    def manager(user=Depends(identity)):
        if os.getenv("FACILITIES_INSPECTION_DEMO") != "1":
            raise HTTPException(404, "Scheduled inspection demo disabled.")
        if user[1] != "manager":
            raise HTTPException(403, "Manager access required.")
    def write_guard(request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Open the page directly.")
        if request.headers.get("content-type","").split(";")[0] != "application/json":
            raise HTTPException(415, "JSON required.")
    @router.get("/inspections",include_in_schema=False)
    def page(user=Depends(manager)):
        return FileResponse(Path(__file__).with_name("scheduled_inspections.html"),
                            headers={"Cache-Control":"no-store"})
    @router.get("/api/inspections/schedules")
    def schedules(today: date | None = None, user=Depends(manager)):
        selected_date = today or FIRST_DUE - timedelta(days=NOTICE_DAYS + 1)
        next_due = next((FIRST_DUE.replace(month=m) for m in range(1,13)
                         if FIRST_DUE.replace(month=m) >= selected_date), None)
        opens = next_due - timedelta(days=NOTICE_DAYS) if next_due else None
        return {"schedules": [{
            "id": SCHEDULE_ID, "site": "Building A", "asset": "EL-01",
            "service": "Elevator contract inspection", "frequency": "Monthly, on the 15th",
            "contract": "DEMO-ELEV-2026 / PM-01 / p. 1", "notice_days": NOTICE_DAYS,
            "next_due": next_due.isoformat() if next_due else None,
            "opens_on": opens.isoformat() if opens else None,
            "before_first_trigger": (FIRST_DUE-timedelta(days=NOTICE_DAYS+1)).isoformat(),
            "first_trigger": (FIRST_DUE-timedelta(days=NOTICE_DAYS)).isoformat(),
            "first_due": FIRST_DUE.isoformat(),
        }]}

    @router.get("/api/inspections")
    def get(user=Depends(manager)):
        with records() as db:
            jobs=[dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY id")]
        labels={"pass":"Pass inspection", "fail":"Record failure", "verify_repair":"Verify repair"}
        for job in jobs:
            choices=()
            if job["state"]=="pending":
                choices=("verify_repair",) if job["kind"]=="repair" else ("pass",) if job["kind"]=="reinspection" else ("pass","fail")
            job["actions"]=[{"id":key,"label":labels[key],"reason_required":True} for key in choices]
        return jobs
    @router.post("/api/inspections/run")
    def run(data:Today, request:Request, user=Depends(manager)):
        write_guard(request)
        try:
            if data.today < FIRST_DUE - timedelta(days=NOTICE_DAYS) and data.today.year == 2027:
                return {"created":[]}
            return {"created":schedule(data.today)}
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
    @router.post("/api/inspections/{key}")
    def record(key:str, data:Action, request:Request, user=Depends(manager)):
        write_guard(request)
        try:
            return {"state":decide(key,data)}
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None
