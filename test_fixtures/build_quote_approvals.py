"""Verify exact-revision approvals in a fictional SQLite fixture. No external actions."""
from contextlib import closing, contextmanager
import sqlite3

from build_access_and_reports import add_report, has_role
from build_contract_evidence import HERE, ROOT, seed_evidence, record_contract_finding

DB = ROOT / ".facilities-data/test-foundation/quote_approvals.sqlite"
JOB = "WO-TEST-204"
TWO_MANAGER_LIMIT_CENTS = 100_000


@contextmanager
def write_transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    else:
        db.commit()


def current_quote(db, job):
    return db.execute("""SELECT r.revision,q.amount_cents,q.vendor_id,q.scope,q.currency
        FROM work_order_revisions r JOIN quotes q
        ON q.id=r.quote_id AND q.work_order_id=r.work_order_id
        WHERE r.work_order_id=? ORDER BY r.revision DESC LIMIT 1""", (job,)).fetchone()


def new_revision(db, job, vendor, amount_cents, scope):
    with write_transaction(db):
        old = current_quote(db,job)
        rev = old[0]+1 if old else 1
        quote = f"{job}-QUOTE-{rev}"
        db.execute("INSERT INTO quotes VALUES (?,?,?,?,'USD',?)",(quote,job,vendor,amount_cents,scope))
        db.execute("INSERT INTO work_order_revisions VALUES (?,?,?)",(job,rev,quote))
        return rev


def revision_status(db, job, revision, amount):
    decisions = db.execute("SELECT decision FROM approval_decisions WHERE work_order_id=? AND revision=?",
                           (job,revision)).fetchall()
    if ("reject",) in decisions:
        return "rejected"
    needed = 2 if amount is None or amount > TWO_MANAGER_LIMIT_CENTS else 1
    count = decisions.count(("approve",))
    if count < needed:
        return "awaiting_second_manager" if count else "pending"
    return "fee_unconfirmed" if amount is None else "approved"


def review(db, job, revision, actor, decision, reason=None):
    with write_transaction(db):
        if not has_role(db,actor,"manager") or not db.execute("""SELECT 1 FROM work_orders w
            JOIN locations l ON l.id=w.location_id JOIN manager_buildings s ON s.building_id=l.building_id
            WHERE s.user_id=? AND w.id=?""",(actor,job)).fetchone():
            raise PermissionError("An active manager for this building must review")
        if db.execute("SELECT 1 FROM ticket_reports WHERE work_order_id=? AND requester_id=?",
                      (job,actor)).fetchone():
            raise PermissionError("Requesters cannot decide their own work orders")
        terms = current_quote(db,job)
        if terms is None or terms[0] != revision:
            raise ValueError("This version is no longer current")
        state = revision_status(db,job,revision,terms[1])
        previous = db.execute("""SELECT decision,reason FROM approval_decisions
            WHERE work_order_id=? AND revision=? AND manager_id=?""",(job,revision,actor)).fetchone()
        if previous:
            if previous != (decision,reason):
                raise ValueError("This manager already made a different decision")
            return state
        if state not in {"pending","awaiting_second_manager"}:
            raise ValueError("The review is already decided")
        db.execute("""INSERT INTO approval_decisions(work_order_id,revision,manager_id,decision,reason)
            VALUES (?,?,?,?,?)""",(job,revision,actor,decision,reason))
        return revision_status(db,job,revision,terms[1])


def check(ok,message):
    if not ok:
        raise RuntimeError(message)


def rejects(error_type, fn, *args):
    try:
        fn(*args)
    except error_type:
        return
    raise RuntimeError(f"Expected {error_type.__name__}")


def verify(db):
    r1 = 1
    rejects(PermissionError,review,db,JOB,r1,"demo-admin","approve")
    rejects(PermissionError,review,db,JOB,r1,"former-manager","approve")
    rejects(PermissionError,review,db,JOB,r1,"employee-a","approve")
    check(review(db,JOB,r1,"manager-a","approve") == "approved", "First review did not approve")
    check(review(db,JOB,r1,"manager-a","approve") == "approved", "Repeat should return same outcome")
    rejects(ValueError,review,db,JOB,r1,"manager-a","reject","Conflicting decision")
    check(db.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()==(1,),"Repeated decision wrote a row")
    r2 = new_revision(db,JOB,"V-A",120_000,"Repair only; verify airflow after the visit.")
    rejects(ValueError,review,db,JOB,r1,"manager-a","approve")
    check(review(db,JOB,r2,"manager-a","approve") == "awaiting_second_manager","High quote needs two managers")
    check(review(db,JOB,r2,"manager-a","approve") == "awaiting_second_manager","Same manager counted twice")
    check(review(db,JOB,r2,"manager-b","approve") == "approved","Second manager did not complete review")
    add_report(db,"manager-b",JOB,"manager-report","Fictional follow-up report.")
    r3 = new_revision(db,JOB,"V-A",None,"New diagnostic visit; fee not yet quoted.")
    check(review(db,JOB,r3,"manager-a","approve") == "awaiting_second_manager","Unknown fee was treated as zero")
    rejects(PermissionError,review,db,JOB,r3,"manager-b","approve")
    check(review(db,JOB,r3,"manager-c","approve") == "fee_unconfirmed","Unknown fee became authorized")
    check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken links")
    print("PASS: an authorized manager approved the exact $600 quote once.")
    print("PASS: revised $1,200 quote needs a fresh review and two different managers.")
    print("PASS: admin, inactive manager, employee, and requester cannot approve this job.")
    print("PASS: an unknown fee does not become authorized, even after two reviews.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if DB.exists():
            with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as saved:
                saved.backup(db)
            verify(db)
            print("Saved fixture unchanged.")
        else:
            for name in ("foundation.sql","access_and_reports.sql","contract_evidence.sql","quote_approvals.sql"):
                db.executescript((HERE/name).read_text(encoding="utf-8"))
            seed_evidence(db)
            record_contract_finding(db,JOB,"F-02","2026-12-16")
            with db:
                db.executemany("INSERT INTO users(id) VALUES (?)",[("manager-b",),("manager-c",)])
                db.executemany("INSERT INTO user_roles VALUES ('manager-b',?,'demo-admin')",[("manager",),("employee",)])
                db.execute("INSERT INTO user_roles VALUES ('manager-c','manager','demo-admin')")
                db.executemany("INSERT INTO manager_buildings VALUES (?,'A')",[("manager-b",),("manager-c",)])
            new_revision(db,JOB,"V-A",60_000,"Business-hours diagnostic visit only.")
            with closing(sqlite3.connect(":memory:")) as test:
                db.backup(test)
                test.execute("PRAGMA foreign_keys=ON")
                verify(test)
            DB.parent.mkdir(parents=True,exist_ok=True)
            DB.touch(exist_ok=False)
            with closing(sqlite3.connect(DB)) as saved:
                db.backup(saved)
        print(DB.relative_to(ROOT))


if __name__=="__main__":
    main()
