"""Fictional inbox metadata only; never connects to mail or executes message instructions."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from build_issue_intake import DB as BASE
from build_quote_approvals import HERE, JOB, check, rejects, write_transaction
from build_verified_work import open_copy

DB=BASE.with_name("inbound_messages.sqlite")
MAILBOX="fixture-inbox"


def receive(db, *, message_id, sender, thread, claimed_job, authenticated, body, attachment=False):
    # In production the connector must provide trustworthy identity verification.
    # A From header alone is not proof. These inputs are synthetic for this fixture.
    sender=sender.strip().casefold()
    fingerprint=sha256(json.dumps([sender,thread,claimed_job,authenticated,body,attachment],
                                  separators=(",",":")).encode("utf-8")).hexdigest()
    with write_transaction(db):
        prior=db.execute("""SELECT envelope_digest,status,work_order_id FROM inbound_messages
            WHERE mailbox_id=? AND provider_message_id=?""",(MAILBOX,message_id)).fetchone()
        if prior:
            if prior[0]!=fingerprint:
                raise ValueError("A message ID already exists with different content; retain the original")
            return prior[1],prior[2]
        person=db.execute("""SELECT m.user_id,m.vendor_id FROM vendor_memberships m
            JOIN users u ON u.id=m.user_id AND u.active=1
            JOIN user_roles r ON r.user_id=m.user_id AND r.role_id='vendor_guest'
            JOIN vendor_invitations i ON i.user_id=m.user_id AND i.vendor_id=m.vendor_id
            WHERE m.verified_email=? AND i.status='accepted'""",(sender,)).fetchone() if authenticated is True else None
        assignment=db.execute("""SELECT work_order_id,vendor_id FROM work_order_vendor_assignments
            WHERE inbound_thread_id=?""",(thread,)).fetchone()
        user=vendor=job=None
        if person is None:
            status="hold_sender"
        elif assignment is None or person[1]!=assignment[1] or (claimed_job is not None and claimed_job!=assignment[0]):
            status="hold_thread"
        else:
            user,vendor=person
            job=assignment[0]
            status="hold_attachment" if attachment else "matched_for_review"
        # Store only metadata and the digest; never pass message text or attachments to an agent.
        db.execute("""INSERT INTO inbound_messages(mailbox_id,provider_message_id,thread_id,envelope_digest,
            status,work_order_id,vendor_id,sender_user_id,has_attachment) VALUES (?,?,?,?,?,?,?,?,?)""",
            (MAILBOX,message_id,thread,fingerprint,status,job,vendor,user,int(attachment)))
        return status,job


def verify(db):
    raw=dict(message_id="DEMO-EMAIL-1",sender="service-a@example.invalid",thread="demo-thread-204",
             claimed_job=JOB,authenticated=True,body="Fictional reply: available Tuesday.")
    before={name:db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()
            for name in ("work_orders","approval_decisions","visits")}
    correct=receive(db,**raw)
    check(correct==("matched_for_review",JOB) and receive(db,**raw)==correct,"Replay did not return existing match")
    rejects(ValueError,lambda:receive(db,**(raw|{"body":"Different fictional message"})))
    for num,mutations,expected in (
        (2,{"sender":"unknown@example.invalid"},("hold_sender",None)),
        (3,{"authenticated":False},("hold_sender",None)),
        (4,{"thread":"unassigned-thread"},("hold_thread",None)),
        (5,{"sender":"service-b@example.invalid"},("hold_thread",None)),
        (6,{"claimed_job":"WO-OTHER"},("hold_thread",None)),
        (7,{"attachment":True},("hold_attachment",JOB)),
    ):
        options=raw|{"message_id":f"DEMO-EMAIL-{num}"}|mutations
        check(receive(db,**options)==expected,"Incorrect vendor-message handling")
    check(db.execute("SELECT COUNT(*) FROM inbound_messages").fetchone()==(7,),"Unexpected message count")
    check(all(db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()==count for name,count in before.items()),
          "Intake changed unrelated workflow records")
    check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken incoming-message links")
    print("PASS: matched known sender and same job thread; exact replay retained one record.")
    print("PASS: unknown or unverified sender, wrong thread or vendor, and attachments held for review.")
    print("PASS: no new work order, approval, or visit was created by a reply.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        if DB.exists():
            open_copy(DB,db)
            verify(db)
            print("Existing fixture checked on a copy; no data changed.")
        else:
            open_copy(BASE,db)
            db.executescript((HERE/"inbound_messages.sql").read_text(encoding="utf-8"))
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
