"""Build or check only the local fictional accounts-and-reports fixture."""
from contextlib import closing
from pathlib import Path
import sqlite3

HERE = Path(__file__).resolve().parent
DB = HERE.parent / ".facilities-data/test-foundation/access_and_reports.sqlite"


def has_role(db, user, role):
    return bool(db.execute("""SELECT 1 FROM users u JOIN user_roles r ON r.user_id=u.id
        WHERE u.id=? AND u.active=1 AND r.role_id=?""", (user, role)).fetchone())


def grant_role(db, actor, user, role):
    if actor == user or not has_role(db, actor, "admin"):
        raise PermissionError("A different active administrator must grant access")
    if role == "vendor_guest":
        raise ValueError("Vendor access uses onboarding, not employee role grants")
    with db:
        db.execute("INSERT INTO user_roles VALUES (?,?,?)", (user, role, actor))
        db.execute("INSERT INTO access_events(actor_id,event_type,subject_id) VALUES (?,'role_granted',?)",
                   (actor, user))


def add_report(db, user, work, key, description):
    if not has_role(db, user, "employee"):
        raise PermissionError("Only active employees can submit these reports")
    with db:
        db.execute("""INSERT INTO ticket_reports(requester_id,work_order_id,submission_key,description)
            VALUES (?,?,?,?) ON CONFLICT(requester_id,submission_key) DO NOTHING""", (user,work,key,description))
        row = db.execute("""SELECT id,work_order_id,description FROM ticket_reports
            WHERE requester_id=? AND submission_key=?""", (user,key)).fetchone()
        if row[1:] != (work,description):
            raise ValueError("The submission key was reused for a different report")
        return row[0]


def vendor_jobs(db, user):
    if not has_role(db, user, "vendor_guest"):
        return []
    return db.execute("""SELECT a.work_order_id,a.shared_scope FROM work_order_vendor_assignments a
        JOIN vendor_memberships m ON m.vendor_id=a.vendor_id
        JOIN vendor_invitations i ON i.user_id=m.user_id AND i.vendor_id=m.vendor_id
        WHERE m.user_id=? AND i.status='accepted' ORDER BY a.work_order_id""", (user,)).fetchall()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def verify(db):
    a = add_report(db,"employee-a","WO-TEST-204","report-204","Room is too warm.")
    require(a == add_report(db,"employee-a","WO-TEST-204","report-204","Room is too warm."),"Repeated report added")
    b = add_report(db,"employee-b","WO-TEST-204","report-204","Room is too warm.")
    require(a != b, "Different employees must have different reports")
    totals = db.execute("SELECT COUNT(*),COUNT(DISTINCT work_order_id) FROM ticket_reports").fetchone()
    require(totals == (2,1),"Expected two employee reports and one repair job")
    grant_role(db,"demo-admin","employee-b","manager")
    require(has_role(db,"employee-b","manager"),"Admin grant not saved")
    require(db.execute("SELECT COUNT(*) FROM access_events WHERE event_type='role_granted'").fetchone()==(1,),
            "Admin grant not recorded")
    require(not has_role(db,"demo-admin","manager") and not has_role(db,"former-manager","manager"),
            "Admin-only or inactive account got manager authority")
    require([r[0] for r in vendor_jobs(db,"vendor-a-contact")] == ["WO-TEST-204"],"Assigned job missing")
    require(not vendor_jobs(db,"vendor-b-contact"),"Unassigned vendor received a job")
    require(not vendor_jobs(db,"vendor-a-pending"),"Pending contact received a job")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken record links")
    print("PASS: one repeat kept one report; two employees kept two reports on one work order.")
    print("PASS: an administrator's role grant was recorded; admin alone and inactive managers have no manager role.")
    print("PASS: only the accepted contact for the assigned vendor received the job's shared scope.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if DB.exists():
            with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as saved:
                saved.backup(db)
            verify(db)
            print("Existing fixture checked on a copy; no data changed.")
        else:
            db.executescript((HERE/"foundation.sql").read_text(encoding="utf-8"))
            db.executescript((HERE/"access_and_reports.sql").read_text(encoding="utf-8"))
            DB.parent.mkdir(parents=True,exist_ok=True)
            DB.touch(exist_ok=False)
            with closing(sqlite3.connect(DB)) as saved:
                db.backup(saved)
            verify(db)
        print(DB.relative_to(HERE.parent))


if __name__ == "__main__":
    main()
