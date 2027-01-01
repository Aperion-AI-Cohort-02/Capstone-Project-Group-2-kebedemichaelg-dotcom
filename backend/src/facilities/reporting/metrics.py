"""Manager-only reporting. Always distinguish the seeded budget from the live simulated invoice ledger."""
import csv
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import os, sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

from ..config import ROOT

FIELDS=("capex_actual_cents","opex_actual_cents","actual_cents","committed_cents","forecast_cents")

def seed_budget(source=ROOT/"data/fixtures/layout_b_budget.csv"):
    with Path(source).open(encoding="utf-8",newline="") as f:
        rows=[(r["id"],r["class"],int(r["actual_cents"]),int(r["committed_cents"]),int(r["forecast_cents"])) for r in csv.DictReader(f)]
    if not rows:
        raise ValueError("The fictional budget fixture is empty.")
    with closing(connect_sqlite(os.environ["FACILITIES_BUDGET_DB"])) as db,db:
        db.execute("""CREATE TABLE IF NOT EXISTS demo_budget(id TEXT PRIMARY KEY, cost_class TEXT NOT NULL
            CHECK(cost_class IN ('CapEx','OpEx')), actual INTEGER NOT NULL CHECK(actual>=0),
            committed INTEGER NOT NULL CHECK(committed>=0), forecast INTEGER NOT NULL CHECK(forecast>=0))""")
        before=db.total_changes
        db.executemany("INSERT OR IGNORE INTO demo_budget VALUES (?,?,?,?,?)",rows)
        return db.total_changes-before

def budget_totals():
    path=os.getenv("FACILITIES_BUDGET_DB")
    result=dict.fromkeys(FIELDS)
    if path and Path(path).is_file():
        with closing(connect_sqlite(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='demo_budget'").fetchone():
                row=db.execute("""SELECT SUM(CASE WHEN cost_class='CapEx' THEN actual ELSE 0 END),
                    SUM(CASE WHEN cost_class='OpEx' THEN actual ELSE 0 END),
                    SUM(actual),SUM(committed),SUM(forecast) FROM demo_budget""").fetchone()
                result.update(zip(FIELDS,row))
    result["basis"]="seeded_fictional_snapshot" if result["actual_cents"] is not None else "not_available"
    return result

def summarize(tickets):
    from invoice_ledger import _db, _ledger_path
    month=datetime.now(timezone.utc).date().replace(day=1).isoformat()
    with _db(_ledger_path()) as db:
        holds, paid=db.execute("""SELECT
            COUNT(CASE WHEN status LIKE 'hold_%' OR status='correction_requested' THEN 1 END),
            COALESCE(SUM(CASE WHEN status='simulated_paid' AND paid_at>=? THEN cents ELSE 0 END),0)
            FROM invoices""",(month,)).fetchone()
        # The demo supports one payment per work order. An already-paid order
        # must not keep a second approved invoice in the unpaid commitment.
        unpaid, conflicts = db.execute("""SELECT
            COALESCE(SUM(CASE WHEN n=1 THEN cents ELSE 0 END),0),
            COUNT(CASE WHEN n>1 THEN 1 END)
            FROM (
                SELECT COUNT(*) AS n, SUM(i.cents) AS cents
                FROM invoices i
                WHERE i.status='approved' AND NOT EXISTS (
                    SELECT 1 FROM invoices paid WHERE paid.work_order=i.work_order
                        AND paid.status='simulated_paid')
                GROUP BY i.work_order
            )""").fetchone()
    terminal={"closed","rejected","finished","completed","work_verified"}
    return {"open_tickets":sum(t["status"] not in terminal for t in tickets),
            "awaiting_approval":sum(t["status"]=="paused_for_approval" for t in tickets),
            "invoices_on_hold":holds,"simulated_paid_cents":paid,"paid_period_start":month,
            "approved_unpaid_cents":unpaid,"conflicting_approved_work_orders":conflicts,
            "budget":budget_totals()}
