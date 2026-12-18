"""Verify the fictional approval -> visit -> completion -> invoice handoff."""
from contextlib import closing
from datetime import datetime
import sqlite3

from build_access_and_reports import has_role, vendor_jobs
from build_quote_approvals import DB as APPROVAL_DB
from build_quote_approvals import HERE, JOB, check, current_quote, new_revision, rejects, review
from build_quote_approvals import revision_status, write_transaction

DB = APPROVAL_DB.with_name("verified_work.sqlite")


def manager_can_act(db, job, actor):
    return has_role(db,actor,"manager") and db.execute("""SELECT 1 FROM work_orders w
        JOIN locations l ON l.id=w.location_id JOIN manager_buildings b ON b.building_id=l.building_id
        WHERE w.id=? AND b.user_id=? AND NOT EXISTS (
          SELECT 1 FROM ticket_reports r WHERE r.work_order_id=w.id AND r.requester_id=b.user_id
        )""",(job,actor)).fetchone() is not None


def schedule_demo_visit(db, visit, job, revision, actor, when):
    stamp = datetime.fromisoformat(when).isoformat()
    with write_transaction(db):
        if not manager_can_act(db,job,actor):
            raise PermissionError("Requires an authorized manager for this building")
        terms = current_quote(db,job)
        if not terms or terms[0]!=revision or revision_status(db,job,revision,terms[1])!="approved":
            raise ValueError("The current exact revision needs approval before scheduling")
        db.execute("INSERT INTO visits VALUES (?,?,?,?,?,?)",(visit,job,revision,terms[2],stamp,actor))


def record_report(db, report, visit, actor, completed, summary):
    stamp = datetime.fromisoformat(completed).isoformat()
    with write_transaction(db):
        row = db.execute("SELECT work_order_id,vendor_id,scheduled_for FROM visits WHERE id=?",
                         (visit,)).fetchone()
        allowed = {job for job,_ in vendor_jobs(db,actor)}
        if not row or row[0] not in allowed or db.execute(
            "SELECT 1 FROM vendor_memberships WHERE user_id=? AND vendor_id=?",(actor,row[1])
        ).fetchone() is None:
            raise PermissionError("Only the assigned vendor contact can submit this report")
        if stamp < row[2]:
            raise ValueError("Completion cannot precede the scheduled visit")
        db.execute("""INSERT INTO service_reports
            (id,visit_id,vendor_id,submitted_by,completed_at,work_summary) VALUES (?,?,?,?,?,?)""",
            (report,visit,row[1],actor,stamp,summary))


def verify_report(db, report, actor, when):
    stamp = datetime.fromisoformat(when).isoformat()
    with write_transaction(db):
        row = db.execute("""SELECT v.work_order_id,v.revision,s.completed_at
            FROM service_reports s JOIN visits v ON v.id=s.visit_id WHERE s.id=?""",(report,)).fetchone()
        if not row or not manager_can_act(db,row[0],actor):
            raise PermissionError("Requires an authorized manager for the report's building")
        terms = current_quote(db,row[0])
        if not terms or terms[0]!=row[1] or revision_status(db,row[0],row[1],terms[1])!="approved":
            raise ValueError("The visit is not tied to the approved current scope")
        if stamp < row[2]:
            raise ValueError("Verification cannot precede completion")
        result = db.execute("""UPDATE service_reports SET verified_by=?,verified_at=?
            WHERE id=? AND verified_at IS NULL""",(actor,stamp,report))
        if result.rowcount != 1:
            raise ValueError("This report was already verified")


def assess_bill(db, job, revision, vendor, currency, amount_cents):
    """Read-only recommendation; never approves an invoice or posts money."""
    if type(amount_cents) is not int or amount_cents < 0:
        raise ValueError("Invoice amount must be nonnegative integer cents")
    terms = current_quote(db,job)
    if not terms or terms[0]!=revision or revision_status(db,job,revision,terms[1])!="approved":
        return ("hold_no_current_approval",None)
    if terms[2]!=vendor or terms[4]!=currency:
        return ("hold_vendor_or_currency",None)
    if not db.execute("""SELECT 1 FROM service_reports s JOIN visits v ON v.id=s.visit_id
        WHERE v.work_order_id=? AND v.revision=? AND s.vendor_id=? AND s.verified_at IS NOT NULL""",
        (job,revision,vendor)).fetchone():
        return ("hold_work_not_verified",None)
    delta = amount_cents-terms[1]
    return ("ready_for_invoice_review" if delta==0 else "hold_amount_difference", delta)


def verify(db):
    rev = new_revision(db,JOB,"V-A",120_000,"Repair and verify air-handler operation.")
    args = ("VISIT-204",JOB,rev,"manager-a","2026-12-17T09:00:00")
    rejects(ValueError,schedule_demo_visit,db,*args)
    review(db,JOB,rev,"manager-a","approve")
    rejects(ValueError,schedule_demo_visit,db,*args)
    review(db,JOB,rev,"manager-b","approve")
    schedule_demo_visit(db,*args)
    bill = (JOB,rev,"V-A","USD")
    check(assess_bill(db,*bill,120_000)==("hold_work_not_verified",None),"Scheduling is not completion")
    rejects(PermissionError,record_report,db,"WRONG","VISIT-204","vendor-b-contact",
            "2026-12-17T10:00:00","Fictional report.")
    record_report(db,"REPORT-204","VISIT-204","vendor-a-contact","2026-12-17T10:00:00",
                  "Fictional repair finished. Airflow checked.")
    check(assess_bill(db,*bill,120_000)==("hold_work_not_verified",None),"Vendor report is not verification")
    rejects(PermissionError,verify_report,db,"REPORT-204","vendor-a-contact","2026-12-17T11:00:00")
    verify_report(db,"REPORT-204","manager-a","2026-12-17T11:00:00")
    check(assess_bill(db,JOB,rev,"V-B","USD",120_000)==("hold_vendor_or_currency",None),"Wrong vendor matched")
    check(assess_bill(db,JOB,rev,"V-A","EUR",120_000)==("hold_vendor_or_currency",None),"Wrong currency matched")
    check(assess_bill(db,*bill,135_000)==("hold_amount_difference",15_000),"Overage not held")
    check(assess_bill(db,*bill,120_000)==("ready_for_invoice_review",0),"Matching bill not routed to review")
    changed = new_revision(db,JOB,"V-A",120_000,"Revised scope requires a separate sign-off.")
    check(assess_bill(db,*bill,120_000)==("hold_no_current_approval",None),"Old scope is no longer current")
    review(db,JOB,changed,"manager-a","approve")
    review(db,JOB,changed,"manager-b","approve")
    check(assess_bill(db,JOB,changed,"V-A","USD",120_000)==("hold_work_not_verified",None),
          "Old completion was incorrectly reused for revised scope")
    check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken foreign keys")
    print("PASS: visit needed the exact approved scope and both managers.")
    print("PASS: vendor report held until an authorized manager verified completion.")
    print("PASS: $1,350 held against $1,200; matching bill only became ready for separate review.")
    print("PASS: wrong vendor or currency held, and revised scope could not reuse old completion.")


def open_copy(path, db):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as saved:
        saved.backup(db)
    db.execute("PRAGMA foreign_keys=ON")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        if DB.exists():
            open_copy(DB,db)
            verify(db)
            print("Existing fixture checked on a copy; no data changed.")
        else:
            open_copy(APPROVAL_DB,db)
            db.executescript((HERE/"verified_work.sql").read_text(encoding="utf-8"))
            with closing(sqlite3.connect(":memory:")) as test:
                db.backup(test)
                test.execute("PRAGMA foreign_keys=ON")
                verify(test)
            DB.parent.mkdir(parents=True,exist_ok=True)
            DB.touch(exist_ok=False)
            with closing(sqlite3.connect(DB)) as saved:
                db.backup(saved)
    print(DB.relative_to(HERE.parent))


if __name__=="__main__":
    main()
