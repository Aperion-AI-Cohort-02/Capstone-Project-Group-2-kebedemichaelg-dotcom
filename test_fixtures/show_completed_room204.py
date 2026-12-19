"""Save and reopen a finished Room 204 demo, without modifying its starting fixture."""
from contextlib import closing
from decimal import Decimal
import sqlite3

from build_invoice_budget import DB as BASE, approve_invoice, import_invoice, post_simulated, totals
from build_quote_approvals import HERE, JOB, check, current_quote
from build_verified_work import open_copy

WALKTHROUGH = BASE.with_name("room204_completed.sqlite")


def money(cents):
    return f"${Decimal(cents) / 100:,.2f}"


def create_completed_copy():
    with closing(sqlite3.connect(":memory:")) as db:
        open_copy(BASE,db)
        revision = current_quote(db,JOB)[0]
        import_invoice(db,"BILL-CORRECTED",JOB,revision,"V-A","HV-204-R1","USD",120_000,
                       [("Repair",2,60_000)],"BILL-ORIGINAL")
        approve_invoice(db,"BILL-CORRECTED","manager-a")
        check(post_simulated(db,"BILL-CORRECTED","manager-a")=="posted_simulated",
              "Expected one simulated budget posting")
        check(post_simulated(db,"BILL-CORRECTED","manager-a")=="already_posted",
              "A repeated attempt was not recognized")
        check(totals(db)==(0,120_000),"Simulated budget did not balance")
        check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken record links")
        WALKTHROUGH.touch(exist_ok=False)
        with closing(sqlite3.connect(WALKTHROUGH)) as saved:
            db.backup(saved)


def show_completed_copy():
    with closing(sqlite3.connect(WALKTHROUGH.as_uri()+"?mode=ro",uri=True)) as db:
        job = db.execute("""SELECT w.id,b.name,l.room_number,a.label
            FROM work_orders w JOIN locations l ON l.id=w.location_id
            JOIN buildings b ON b.id=l.building_id JOIN assets a ON a.id=w.asset_id
            WHERE w.id=?""",(JOB,)).fetchone()
        check(job is not None,"Room 204 work order is missing")
        print(" | ".join(job))
        print("SIMULATED ONLY - no money moved")
        report = db.execute("""SELECT s.id,s.verified_by FROM service_reports s JOIN visits v ON v.id=s.visit_id
            WHERE v.work_order_id=? AND s.verified_at IS NOT NULL""",(JOB,)).fetchone()
        check(report is not None,"Verified service report missing")
        print(f"Service report {report[0]} was verified by {report[1]}.")
        print("Invoices:")
        invoices = db.execute("""SELECT i.invoice_number,i.total_cents,original.invoice_number,
            CASE WHEN b.invoice_id IS NOT NULL THEN 'Simulated spend recorded'
                 WHEN EXISTS (SELECT 1 FROM invoices x WHERE x.corrects_id=i.id) THEN 'Replaced by correction'
                 ELSE 'Not posted' END
            FROM invoices i LEFT JOIN invoices original ON original.id=i.corrects_id
            LEFT JOIN budget_entries b ON b.invoice_id=i.id AND b.kind='simulated_spend'
            WHERE i.work_order_id=? ORDER BY i.corrects_id IS NOT NULL,i.id""",(JOB,)).fetchall()
        check(len(invoices)==2 and invoices[0][1]==135_000 and invoices[1][1]==120_000 and
              invoices[1][2]==invoices[0][0],"Expected the original bill and its linked correction")
        for invoice,cents,original,status in invoices:
            link = f" (corrects {original})" if original else ""
            print(f"  {invoice}: {money(cents)} | {status}{link}")
        print("Budget entries:")
        labels={"commitment":"Commitment recorded","release":"Commitment released","simulated_spend":"Simulated spend"}
        for kind,cents in db.execute("""SELECT kind,amount_cents FROM budget_entries WHERE work_order_id=?
                ORDER BY CASE kind WHEN 'commitment' THEN 1 WHEN 'release' THEN 2 ELSE 3 END""",(JOB,)):
            print(f"  {labels[kind]}: {money(cents)}")
        commitment,spent=totals(db)
        check((commitment,spent)==(0,120_000),"Unexpected saved totals")
        print(f"Open commitment: {money(commitment)} | Simulated spend: {money(spent)}")
        print(f"Saved walkthrough: {WALKTHROUGH.relative_to(HERE.parent)}")


if __name__=="__main__":
    if not WALKTHROUGH.exists():
        create_completed_copy()
    else:
        print("Existing walkthrough retained; displaying saved records.")
    show_completed_copy()
