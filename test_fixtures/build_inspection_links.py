"""Isolated scheduled-inspection, corrective repair, and reinspection checks."""
import calendar
from contextlib import closing
from datetime import date, timedelta
import sqlite3

from build_quote_approvals import check, rejects, new_revision, review, write_transaction
from build_verified_work import DB as WORK_DB, HERE
from build_verified_work import manager_can_act, open_copy, record_report, schedule_demo_visit, verify_report

DB = WORK_DB.with_name("inspection_links.sqlite")
SCHED = "EL-A01-MONTHLY"


def queue_due(db, schedule, as_of):
    today=date.fromisoformat(as_of)
    with write_transaction(db):
        row=db.execute("""SELECT s.first_due,s.lead_days,s.asset_id,a.location_id
            FROM inspection_schedules s JOIN assets a ON a.id=s.asset_id
            WHERE s.id=? AND s.active=1""",(schedule,)).fetchone()
        if not row:
            return []
        first=date.fromisoformat(row[0])
        limit=today+timedelta(days=row[1])
        year,month=first.year,first.month
        created=[]
        while (year,month)<=(limit.year,limit.month):
            due=date(year,month,min(first.day,calendar.monthrange(year,month)[1]))
            if due>limit:
                break
            ident=f"WO-{schedule}-{due.isoformat()}"
            cursor=db.execute("""INSERT INTO work_orders
                (id,location_id,asset_id,description,inspection_schedule_id,inspection_due,job_kind)
                VALUES (?,?,?,'Fictional scheduled inspection',?,?,'inspection')
                ON CONFLICT(inspection_schedule_id,inspection_due) WHERE job_kind='inspection' DO NOTHING""",
                (ident,row[3],row[2],schedule,due.isoformat()))
            if cursor.rowcount:
                created.append(ident)
            year,month=(year+1,1) if month==12 else (year,month+1)
        return created


def log_outcome(db, job, actor, as_of, outcome, note):
    today=date.fromisoformat(as_of)
    if outcome not in ("pass","fail") or not note.strip():
        raise ValueError("An inspection result and note are required")
    with write_transaction(db):
        row=db.execute("""SELECT job_kind,inspection_due,inspection_outcome,inspection_schedule_id,
                        location_id,asset_id FROM work_orders WHERE id=?""",(job,)).fetchone()
        if not row or not manager_can_act(db,job,actor):
            raise PermissionError("Building manager required")
        kind,due,prior,schedule,location,asset=row
        if kind not in ("inspection","reinspection") or due is None or today<date.fromisoformat(due):
            raise ValueError("The inspection is not open on this date")
        if prior is not None:
            raise ValueError("An inspection outcome is already on record")
        if kind=="reinspection" and outcome=="fail":
            # Record the failure; repeating the repair sequence needs a new manual plan.
            note="Escalate recurring failure: "+note
        db.execute("""UPDATE work_orders SET inspection_outcome=?,outcome_by=?,outcome_on=?,outcome_note=?
            WHERE id=?""",(outcome,actor,today.isoformat(),note,job))
        if kind=="inspection" and outcome=="fail":
            repair,recheck=job+"-REPAIR",job+"-RECHECK"
            db.executemany("""INSERT INTO work_orders
                (id,location_id,asset_id,description,inspection_schedule_id,job_kind) VALUES (?,?,?,?,?,?)""",
                [(repair,location,asset,"Repair from failed inspection",schedule,"repair"),
                 (recheck,location,asset,"Reinspection held pending verified repair",schedule,"reinspection")])
            db.executemany("INSERT INTO work_order_links VALUES (?,?,?)",
                           [(job,repair,"corrective_repair"),(repair,recheck,"reinspection_after_repair")])
            return repair,recheck
        return None


def release_recheck(db, repair, actor, as_of):
    today=date.fromisoformat(as_of)
    with write_transaction(db):
        if not manager_can_act(db,repair,actor):
            raise PermissionError("Building manager required")
        proof=db.execute("""SELECT max(substr(s.verified_at,1,10)) FROM visits v
           JOIN service_reports s ON s.visit_id=v.id WHERE v.work_order_id=? AND s.verified_at IS NOT NULL
           AND v.revision=(SELECT max(revision) FROM work_order_revisions WHERE work_order_id=?)""",
           (repair,repair)).fetchone()[0]
        if not proof or today<date.fromisoformat(proof):
            raise ValueError("Current repair must be verified before releasing the reinspection")
        row=db.execute("""SELECT w.id,w.inspection_due FROM work_order_links l JOIN work_orders w ON w.id=l.child_id
             WHERE l.parent_id=? AND l.link_kind='reinspection_after_repair'""",(repair,)).fetchone()
        if not row:
            raise ValueError("Repair has no linked reinspection")
        if row[1] is not None:
            return row
        due=(today+timedelta(days=1)).isoformat()
        db.execute("UPDATE work_orders SET inspection_due=? WHERE id=?",(due,row[0]))
        return row[0],due


def verify(db):
    check(queue_due(db,SCHED,"2027-01-07")==[],"Inspection opened before the lead window")
    (job,)=queue_due(db,SCHED,"2027-01-08")
    check(queue_due(db,SCHED,"2027-01-08")==[],"Same due date created duplicate work")
    repair,recheck=log_outcome(db,job,"manager-a","2027-01-15","fail","Fictional inspection failed")
    rejects(ValueError,log_outcome,db,job,"manager-a","2027-01-15","pass","Repeated result")
    rejects(ValueError,log_outcome,db,recheck,"manager-a","2027-01-16","pass","Too early")
    rejects(ValueError,release_recheck,db,repair,"manager-a","2027-01-16")
    with db:
        db.execute("INSERT INTO work_order_vendor_assignments VALUES (?,'V-A','manager-a','Corrective repair')",(repair,))
    rev=new_revision(db,repair,"V-A",60_000,"Correct fictional inspection defect.")
    review(db,repair,rev,"manager-a","approve")
    schedule_demo_visit(db,"VISIT-INSPECT-REPAIR",repair,rev,"manager-a","2027-01-16T09:00:00")
    record_report(db,"REPORT-INSPECT-REPAIR","VISIT-INSPECT-REPAIR","vendor-a-contact",
                  "2027-01-16T10:00:00","Fictional defect corrected.")
    rejects(ValueError,release_recheck,db,repair,"manager-a","2027-01-16")
    verify_report(db,"REPORT-INSPECT-REPAIR","manager-a","2027-01-16T11:00:00")
    check(release_recheck(db,repair,"manager-a","2027-01-16")== (recheck,"2027-01-17"),"Wrong reinspection due date")
    check(release_recheck(db,repair,"manager-a","2027-01-18")== (recheck,"2027-01-17"),"Replay rescheduled reinspection")
    log_outcome(db,recheck,"manager-a","2027-01-17","pass","Reinspection passed.")
    check(dict(db.execute("SELECT id,inspection_outcome FROM work_orders WHERE id IN (?,?)",(job,recheck)))
          =={job:"fail",recheck:"pass"},"Original failure was overwritten")
    check(queue_due(db,SCHED,"2027-02-08")==["WO-EL-A01-MONTHLY-2027-02-15"],"Next month did not queue separately")
    check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken record links")
    print("PASS: one work order per due date; next month's inspection is separate.")
    print("PASS: failed inspection opened a linked repair and held the reinspection.")
    print("PASS: verified repair released reinspection once, and the original failed result stayed in history.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        if DB.exists():
            open_copy(DB,db)
            verify(db)
            print("Existing fixture checked on a copy; no data changed.")
        else:
            open_copy(WORK_DB,db)
            db.executescript((HERE/"inspection_links.sql").read_text(encoding="utf-8"))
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
