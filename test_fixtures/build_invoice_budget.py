"""Exercise invoice corrections and mock budget entries. No payment or accounting integration."""
from contextlib import closing
import sqlite3

from build_quote_approvals import JOB, check, current_quote, new_revision, rejects, review
from build_quote_approvals import revision_status, write_transaction
from build_verified_work import DB as WORK_DB, HERE, assess_bill, manager_can_act, open_copy
from build_verified_work import record_report, schedule_demo_visit, verify_report

DB = WORK_DB.with_name("invoice_budget.sqlite")


def import_invoice(db, ident, job, revision, vendor, number, currency, cents, lines, corrects=None):
    """Only full bills and linked replacements are represented in this fixture."""
    if type(cents) is not int or cents < 0 or not lines:
        raise ValueError("Invoice needs a nonnegative integer amount and at least one line")
    with write_transaction(db):
        if corrects:
            original = db.execute("SELECT work_order_id,revision,vendor_id,currency,sealed FROM invoices WHERE id=?",
                                  (corrects,)).fetchone()
            if original != (job,revision,vendor,currency,1) or db.execute(
                "SELECT 1 FROM budget_entries WHERE invoice_id=? AND kind='simulated_spend'",(corrects,)
            ).fetchone():
                raise ValueError("Correction must link to a matching unposted original")
        db.execute("""INSERT INTO invoices(id,work_order_id,revision,vendor_id,invoice_number,currency,total_cents,corrects_id)
                   VALUES (?,?,?,?,?,?,?,?)""",(ident,job,revision,vendor,number.strip(),currency,cents,corrects))
        db.executemany("INSERT INTO invoice_lines VALUES (?,?,?,?,?)",
                       ((ident,i,description,quantity,unit) for i,(description,quantity,unit) in enumerate(lines,1)))
        db.execute("UPDATE invoices SET sealed=1 WHERE id=?",(ident,))


def row_for(db, invoice):
    row = db.execute("""SELECT work_order_id,revision,vendor_id,currency,total_cents,approved_by
                       FROM invoices WHERE id=? AND sealed=1""",(invoice,)).fetchone()
    if not row:
        raise ValueError("Invoice not found")
    return row


def assess_invoice(db, invoice):
    job,rev,vendor,currency,cents,_ = row_for(db,invoice)
    if db.execute("SELECT 1 FROM invoices WHERE corrects_id=? AND sealed=1",(invoice,)).fetchone():
        return ("superseded_by_correction",None)
    line_total = db.execute("SELECT SUM(quantity*unit_cents) FROM invoice_lines WHERE invoice_id=?",
                           (invoice,)).fetchone()[0]
    return assess_bill(db,job,rev,vendor,currency,cents) if line_total==cents else ("hold_line_totals",None)


def add_commitment(db, job, rev, actor):
    with write_transaction(db):
        terms = current_quote(db,job)
        if (not manager_can_act(db,job,actor) or not terms or terms[0]!=rev
                or revision_status(db,job,rev,terms[1])!="approved"):
            raise PermissionError("A manager and approved current quote are required")
        db.execute("INSERT INTO budget_entries VALUES (?,?,'commitment',?,NULL,?)",(job,rev,terms[1],actor))


def approve_invoice(db, invoice, actor):
    with write_transaction(db):
        job,*_,approved_by = row_for(db,invoice)
        if not manager_can_act(db,job,actor):
            raise PermissionError("An authorized manager must review the bill")
        if assess_invoice(db,invoice)[0]!="ready_for_invoice_review" or approved_by is not None:
            raise ValueError("The invoice is held or already approved")
        db.execute("UPDATE invoices SET approved_by=?,approved_at=CURRENT_TIMESTAMP WHERE id=?",(actor,invoice))


def post_simulated(db, invoice, actor):
    with write_transaction(db):
        job,rev,_,_,cents,approved_by = row_for(db,invoice)
        if not manager_can_act(db,job,actor):
            raise PermissionError("An authorized manager must record simulated spend")
        if db.execute("SELECT 1 FROM budget_entries WHERE invoice_id=? AND kind='simulated_spend'",
                      (invoice,)).fetchone():
            return "already_posted"
        if not approved_by or assess_invoice(db,invoice)[0]!="ready_for_invoice_review":
            raise ValueError("Separate invoice approval and verified matching evidence are required")
        commitment = db.execute("""SELECT amount_cents FROM budget_entries
            WHERE work_order_id=? AND revision=? AND kind='commitment'""",(job,rev)).fetchone()
        if commitment != (cents,):
            raise ValueError("The corresponding commitment is missing or does not match")
        for kind in ("release","simulated_spend"):
            db.execute("INSERT INTO budget_entries VALUES (?,?,?,?,?,?)",(job,rev,kind,cents,invoice,actor))
        return "posted_simulated"


def totals(db):
    return db.execute("""SELECT
      COALESCE(SUM(CASE kind WHEN 'commitment' THEN amount_cents WHEN 'release' THEN -amount_cents ELSE 0 END),0),
      COALESCE(SUM(CASE WHEN kind='simulated_spend' THEN amount_cents ELSE 0 END),0) FROM budget_entries""").fetchone()


def seed(db):
    rev = new_revision(db,JOB,"V-A",120_000,"Repair and verify airflow.")
    review(db,JOB,rev,"manager-a","approve")
    review(db,JOB,rev,"manager-b","approve")
    add_commitment(db,JOB,rev,"manager-a")
    schedule_demo_visit(db,"VISIT-BILL",JOB,rev,"manager-a","2026-12-17T09:00:00")
    record_report(db,"REPORT-BILL","VISIT-BILL","vendor-a-contact","2026-12-17T10:00:00","Repair completed; airflow checked.")
    verify_report(db,"REPORT-BILL","manager-a","2026-12-17T11:00:00")
    import_invoice(db,"BILL-ORIGINAL",JOB,rev,"V-A","HV-204","USD",135_000,[("Repair",1,135_000)])


def verify(db):
    rev = current_quote(db,JOB)[0]
    check(assess_invoice(db,"BILL-ORIGINAL")==("hold_amount_difference",15_000),"Overage not held")
    check(totals(db)==(120_000,0),"Held bill changed simulated spend")
    rejects(ValueError,approve_invoice,db,"BILL-ORIGINAL","manager-a")
    rejects(sqlite3.IntegrityError,import_invoice,db,"BILL-REPLAY",JOB,rev,"V-A"," hv-204 ","USD",
            135_000,[("Repair",1,135_000)])
    import_invoice(db,"BILL-BAD-TOTAL",JOB,rev,"V-A","HV-204-BAD","USD",120_000,[("Repair",2,59_000)])
    check(assess_invoice(db,"BILL-BAD-TOTAL")==("hold_line_totals",None),"Invalid line total accepted")
    import_invoice(db,"BILL-CORRECTED",JOB,rev,"V-A","HV-204-R1","USD",120_000,
                   [("Repair",2,60_000)],"BILL-ORIGINAL")
    check(assess_invoice(db,"BILL-ORIGINAL")==("superseded_by_correction",None),"Original still actionable")
    check(row_for(db,"BILL-ORIGINAL")[4]==135_000,"Original was overwritten")
    check(assess_invoice(db,"BILL-CORRECTED")==("ready_for_invoice_review",0),"Correction did not match")
    rejects(ValueError,post_simulated,db,"BILL-CORRECTED","manager-a")
    approve_invoice(db,"BILL-CORRECTED","manager-a")
    check(totals(db)==(120_000,0),"Approval changed spend")
    check(post_simulated(db,"BILL-CORRECTED","manager-a")=="posted_simulated","Posting failed")
    check(post_simulated(db,"BILL-CORRECTED","manager-a")=="already_posted","Retry posted twice")
    check(totals(db)==(0,120_000),"Budget double-counted the cost")
    check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken links")
    print("PASS: overage, duplicate invoice number, and incorrect line totals were blocked.")
    print("PASS: the $1,200 correction kept the $1,350 original in history.")
    print("PASS: separate approval did not move the budget; simulated posting released the commitment once.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        if DB.exists():
            open_copy(DB,db)
            verify(db)
            print("Saved fixture checked on a copy; no records changed.")
        else:
            open_copy(WORK_DB,db)
            db.executescript((HERE/"invoice_budget.sql").read_text(encoding="utf-8"))
            seed(db)
            with closing(sqlite3.connect(":memory:")) as test:
                db.backup(test)
                test.execute("PRAGMA foreign_keys=ON")
                verify(test)
            DB.touch(exist_ok=False)
            with closing(sqlite3.connect(DB)) as saved:
                db.backup(saved)
        print(DB.relative_to(HERE.parent))


if __name__=="__main__":
    main()
