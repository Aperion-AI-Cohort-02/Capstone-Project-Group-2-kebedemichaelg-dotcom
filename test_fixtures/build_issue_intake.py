"""Check selected issue types and separate urgent review using fictional records."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from build_access_and_reports import has_role
from build_inspection_links import DB as BASE
from build_quote_approvals import HERE, check, rejects, write_transaction
from build_verified_work import open_copy

DB=BASE.with_name("issue_intake.sqlite")


def submit(db, requester, submission_key, issue, building, location, asset, description):
    """Store the request and its work order together, or leave both unchanged."""
    if not submission_key.strip() or not description.strip():
        raise ValueError("Submission key and description are required")
    with write_transaction(db):
        if not has_role(db,requester,"employee"):
            raise PermissionError("Active employee required")
        rule=db.execute("SELECT requires_asset,route FROM issue_types WHERE id=? AND active=1",
                        (issue,)).fetchone()
        if rule is None:
            raise ValueError("Select an active issue type")
        if not db.execute("SELECT 1 FROM locations WHERE id=? AND building_id=?",
                          (location,building)).fetchone():
            raise ValueError("Select the exact room in the selected building")
        if (rule[0] and asset is None) or (asset is not None and not db.execute(
            """SELECT 1 FROM assets WHERE id=? AND location_id=?
               AND (issue_type_id=? OR ?='urgent_human_review')""",(asset,location,issue,rule[1])
        ).fetchone()):
            raise ValueError("Select equipment that matches the room and issue type")
        key_json=json.dumps([requester,submission_key],separators=(",",":"))
        job="WO-INTAKE-"+sha256(key_json.encode("utf-8")).hexdigest()
        prior=db.execute("""SELECT r.work_order_id,w.issue_type_id,w.location_id,w.asset_id,
            r.description,w.intake_route FROM ticket_reports r JOIN work_orders w ON w.id=r.work_order_id
            WHERE r.requester_id=? AND r.submission_key=?""",(requester,submission_key)).fetchone()
        expected=(job,issue,location,asset,description,rule[1])
        if prior is not None:
            if prior!=expected:
                raise ValueError("Submission key belongs to a different report")
            return job,rule[1]
        db.execute("""INSERT INTO work_orders(id,location_id,asset_id,description,issue_type_id,intake_route)
            VALUES (?,?,?,?,?,?)""",(job,location,asset,description,issue,rule[1]))
        db.execute("""INSERT INTO ticket_reports(requester_id,work_order_id,submission_key,description)
            VALUES (?,?,?,?)""",(requester,job,submission_key,description))
        return job,rule[1]


def verify(db):
    starting=db.execute("SELECT COUNT(*) FROM work_orders").fetchone()
    for issue,building,location,asset in (
        ("hvac","A","A-204",None),("hvac","B","A-204","AHU-A-204"),
        ("hvac","B","B-204","AHU-A-204"),("elevator","A","A-204","AHU-A-204"),
        ("legacy","A","A-204",None),
    ):
        rejects(ValueError,submit,db,"employee-a","invalid",issue,building,location,asset,"Fictional issue")
    check(db.execute("SELECT COUNT(*) FROM work_orders").fetchone()==starting,"Invalid intake wrote an order")
    check(not db.execute("SELECT 1 FROM ticket_reports WHERE submission_key='invalid'").fetchone(),
          "Invalid intake wrote a report")
    args=("employee-a","heat-1","hvac","A","A-204","AHU-A-204","Fictional room is too warm.")
    job,route=submit(db,*args)
    check(route=="standard_review" and submit(db,*args)==(job,route),"Wrong routine route or duplicate")
    urgent,urgent_route=submit(db,"employee-a","safety-1","safety","A","A-204",None,"Fictional immediate hazard.")
    check(urgent_route=="urgent_human_review","Urgent report did not go to human review")
    check(not db.execute("SELECT 1 FROM visits WHERE work_order_id=?",(urgent,)).fetchone(),"Urgent intake booked a visit")
    check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken record links")
    print("PASS: wrong building, wrong equipment, missing required equipment, and retired issues were refused.")
    print("PASS: the HVAC request went to standard review, and replay returned the same work order.")
    print("PASS: the selected safety issue went to urgent human review, with no visit booked.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        if DB.exists():
            open_copy(DB,db)
            verify(db)
            print("Saved fixture checked on a copy; no data changed.")
        else:
            open_copy(BASE,db)
            db.executescript((HERE/"issue_intake.sql").read_text(encoding="utf-8"))
            with closing(sqlite3.connect(":memory:")) as copy:
                db.backup(copy)
                copy.execute("PRAGMA foreign_keys=ON")
                verify(copy)
            DB.touch(exist_ok=False)
            with closing(sqlite3.connect(DB)) as saved:
                db.backup(saved)
        print(DB.relative_to(HERE.parent))


if __name__=="__main__":
    main()
