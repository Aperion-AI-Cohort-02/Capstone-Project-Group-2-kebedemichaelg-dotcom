"""Fictional audit fixture. A separate checkpoint checks for a missing tail."""
from contextlib import closing
from hashlib import sha256
from show_completed_room204 import money
import json
import sqlite3

from build_invoice_budget import DB as BASE
from build_invoice_budget import approve_invoice, import_invoice, post_simulated, totals
from build_quote_approvals import HERE, JOB, check, current_quote, rejects
from build_verified_work import open_copy

DB = BASE.with_name("invoice_audit.sqlite")
CHECKPOINT = BASE.with_name("invoice_audit_checkpoint.json")
GENESIS = "0"*64


def digest(*fields):
    return sha256(json.dumps(fields,ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest()


def tail_of(db):
    return db.execute("SELECT seq,digest FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone() or (0,GENESIS)


def verify_chain(db, checkpoint):
    previous = GENESIS
    number = 0
    for row in db.execute("SELECT * FROM audit_events ORDER BY seq"):
        number += 1
        if row[0]!=number or row[-2]!=previous or digest(*row[:-1])!=row[-1]:
            raise ValueError("Audit chain verification failed")
        previous = row[-1]
    if (number,previous)!=tuple(checkpoint):
        raise ValueError("Audit history differs from the separately saved checkpoint")


def create():
    with closing(sqlite3.connect(":memory:")) as db:
        open_copy(BASE,db)
        state = {"fail_post":False}

        def digest_or_fail(*fields):
            if state["fail_post"] and fields[1]=="simulated_spend":
                raise ValueError("Fictional audit write failure")
            return digest(*fields)

        db.create_function("fixture_digest",8,digest_or_fail)
        db.create_function("fixture_actor",0,lambda:"manager-a")
        db.executescript((HERE/"invoice_audit.sql").read_text(encoding="utf-8"))
        revision=current_quote(db,JOB)[0]
        import_invoice(db,"BILL-CORRECTED",JOB,revision,"V-A","HV-204-R1","USD",120_000,
                       [("Repair",2,60_000)],"BILL-ORIGINAL")
        approve_invoice(db,"BILL-CORRECTED","manager-a")
        before=tail_of(db)
        with closing(sqlite3.connect(":memory:")) as older_snapshot:
            db.backup(older_snapshot)
            state["fail_post"]=True
            rejects(sqlite3.OperationalError,post_simulated,db,"BILL-CORRECTED","manager-a")
            check(totals(db)==(120_000,0) and tail_of(db)==before,
                  "Audit failure did not roll back budget changes")
            state["fail_post"]=False
            check(post_simulated(db,"BILL-CORRECTED","manager-a")=="posted_simulated","Mock posting failed")
            end = tail_of(db)
            check(post_simulated(db,"BILL-CORRECTED","manager-a")=="already_posted" and tail_of(db)==end,
                  "Retry added an audit event")
            verify_chain(db,end)
            rejects(ValueError,verify_chain,older_snapshot,end)
        check(totals(db)==(0,120_000),"Simulated budget did not balance")
        check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken foreign keys")
        DB.touch(exist_ok=False)
        with closing(sqlite3.connect(DB)) as saved:
            db.backup(saved)
        with CHECKPOINT.open("x",encoding="utf-8") as f:
            json.dump(end,f)
        print("PASS: if an audit write fails, the budget changes roll back too.")
        print("PASS: retries do not add an event; an older snapshot fails the saved-checkpoint check.")


def show():
    checkpoint=json.loads(CHECKPOINT.read_text(encoding="utf-8"))
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
        verify_chain(db,checkpoint)
        print("Verified saved audit history (fictional, no real payments):")
        for event,actor,record,cents in db.execute(
            "SELECT event_type,actor_id,record_id,amount_cents FROM audit_events ORDER BY seq"
        ):
            print(f"  {event} | {actor} | {record} | {money(cents)}")
        print(DB.relative_to(HERE.parent))


if __name__=="__main__":
    if DB.exists()!=CHECKPOINT.exists():
        raise RuntimeError("Audit database and checkpoint are incomplete; neither was overwritten.")
    if not DB.exists():
        create()
    show()
