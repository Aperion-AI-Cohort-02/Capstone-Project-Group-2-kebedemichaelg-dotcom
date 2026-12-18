"""Record a mock vendor follow-up only. There is no email or calendar client."""
from contextlib import closing
import sqlite3

from build_inbound_messages import DB as BASE
from build_quote_approvals import HERE, JOB, check, current_quote, new_revision, rejects, review
from build_quote_approvals import revision_status, write_transaction
from build_verified_work import manager_can_act, open_copy

DB=BASE.with_name("action_outbox.sqlite")
KIND="simulated_vendor_followup"


def verified_address(db,job,vendor,account):
    row=db.execute("""SELECT m.verified_email FROM vendor_memberships m
        JOIN users u ON u.id=m.user_id AND u.active=1
        JOIN user_roles r ON r.user_id=u.id AND r.role_id='vendor_guest'
        JOIN vendor_invitations i ON i.user_id=u.id AND i.vendor_id=m.vendor_id AND i.status='accepted'
        JOIN work_order_vendor_assignments a ON a.vendor_id=m.vendor_id AND a.work_order_id=?
        WHERE m.user_id=? AND m.vendor_id=?""",(job,account,vendor)).fetchone()
    return row[0] if row else None


def approved_terms(db,job,revision):
    terms=current_quote(db,job)
    if terms and terms[0]==revision and revision_status(db,job,revision,terms[1])=="approved":
        return terms
    return None


def authorize_demo_followup(db,job,rev,actor,recipient,address):
    with write_transaction(db):
        if not manager_can_act(db,job,actor):
            raise PermissionError("An authorized manager must confirm the exact recipient")
        terms=approved_terms(db,job,rev)
        if not terms:
            raise ValueError("Only the currently approved revision can be queued")
        vendor=terms[2]
        if not address or verified_address(db,job,vendor,recipient)!=address:
            raise ValueError("Recipient must match an active verified contact for the assigned vendor")
        prior=db.execute("""SELECT id,recipient_id,recipient_address FROM action_outbox
            WHERE work_order_id=? AND revision=? AND kind=?""",(job,rev,KIND)).fetchone()
        if prior:
            if prior[1:]!=(recipient,address):
                raise ValueError("Already authorized for a different recipient; fresh review required")
            return prior[0]
        return db.execute("""INSERT INTO action_outbox(work_order_id,revision,vendor_id,recipient_id,
            recipient_address,authorized_by,kind) VALUES (?,?,?,?,?,?,?)""",
            (job,rev,vendor,recipient,address,actor,KIND)).lastrowid


def record_simulated_result(db,ident,outcome):
    if outcome not in ("simulated_complete","outcome_unknown"):
        raise ValueError("Choose a simulated result")
    with write_transaction(db):
        row=db.execute("""SELECT work_order_id,revision,vendor_id,recipient_id,recipient_address,
            authorized_by,status FROM action_outbox WHERE id=?""",(ident,)).fetchone()
        if not row:
            raise ValueError("Unknown queue entry")
        job,rev,vendor,recipient,address,actor,status=row
        if status!="queued":
            return status
        terms=approved_terms(db,job,rev)
        changed=(not terms or terms[2]!=vendor or not manager_can_act(db,job,actor)
                 or verified_address(db,job,vendor,recipient)!=address)
        state="held_stale" if changed else outcome
        db.execute("UPDATE action_outbox SET status=? WHERE id=? AND status='queued'",(state,ident))
        return state


def verify(db):
    address="service-a@example.invalid"
    args=(JOB,1,"manager-a","vendor-a-contact",address)
    rejects(ValueError,authorize_demo_followup,db,*args)
    review(db,JOB,1,"manager-a","approve")
    rejects(PermissionError,authorize_demo_followup,db,JOB,1,"employee-a","vendor-a-contact",address)
    first=authorize_demo_followup(db,*args)
    check(authorize_demo_followup(db,*args)==first,"Double click duplicated the action")
    check(record_simulated_result(db,first,"simulated_complete")=="simulated_complete","Mock outcome failed")
    check(record_simulated_result(db,first,"outcome_unknown")=="simulated_complete","Replay changed outcome")
    rev=new_revision(db,JOB,"V-A",60_000,"Fictional follow-up.")
    review(db,JOB,rev,"manager-a","approve")
    uncertain=authorize_demo_followup(db,JOB,rev,"manager-a","vendor-a-contact",address)
    check(record_simulated_result(db,uncertain,"outcome_unknown")=="outcome_unknown","Uncertain outcome lost")
    check(record_simulated_result(db,uncertain,"simulated_complete")=="outcome_unknown","Uncertain outcome retried")
    rev=new_revision(db,JOB,"V-A",60_000,"Fictional follow-up with revised scope.")
    review(db,JOB,rev,"manager-a","approve")
    stale=authorize_demo_followup(db,JOB,rev,"manager-a","vendor-a-contact",address)
    new_revision(db,JOB,"V-A",60_000,"New scope after action queued.")
    check(record_simulated_result(db,stale,"simulated_complete")=="held_stale","Old scope was used")
    rev=current_quote(db,JOB)[0]
    review(db,JOB,rev,"manager-a","approve")
    changed=authorize_demo_followup(db,JOB,rev,"manager-a","vendor-a-contact",address)
    with db:
        db.execute("UPDATE vendor_memberships SET verified_email='updated@example.invalid' WHERE user_id='vendor-a-contact'")
    check(record_simulated_result(db,changed,"simulated_complete")=="held_stale","Changed recipient was used")
    check(db.execute("SELECT COUNT(*) FROM action_outbox").fetchone()==(4,),"Unexpected queue rows")
    check(not db.execute("SELECT 1 FROM visits").fetchone(),"Queue created a visit")
    check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken action links")
    print("PASS: current approval and manager-confirmed recipient required; repeated request kept one row.")
    print("PASS: simulated success stayed recorded; uncertain result did not retry.")
    print("PASS: changed work version or changed contact held the action. No actual messages or bookings.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        if DB.exists():
            open_copy(DB,db)
            verify(db)
            print("Saved fixture checked on a copy; no data changed.")
        else:
            open_copy(BASE,db)
            db.executescript((HERE/"action_outbox.sql").read_text(encoding="utf-8"))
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
