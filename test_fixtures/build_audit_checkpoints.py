"""Verify the invoice-audit fixture against a checkpoint stored in a separate file."""
from contextlib import closing
import json
import sqlite3

from show_invoice_audit import DB as EVENTS_DB, CHECKPOINT as ORIGINAL_CHECKPOINT, HERE, verify_chain
from build_quote_approvals import check, rejects

DB=EVENTS_DB.with_name("audit_checkpoints.sqlite")
STREAM="fixture-invoice-audit"


def persist_checkpoint():
    established=json.loads(ORIGINAL_CHECKPOINT.read_text(encoding="utf-8"))
    with closing(sqlite3.connect(EVENTS_DB.as_uri()+"?mode=ro",uri=True)) as events:
        verify_chain(events,established)
    with closing(sqlite3.connect(":memory:")) as checkpoint:
        checkpoint.executescript((HERE/"audit_checkpoints.sql").read_text(encoding="utf-8"))
        checkpoint.execute("INSERT INTO audit_checkpoints(stream_id,event_count,tail_digest,source) VALUES (?,?,?,?)",
                           (STREAM,*established,ORIGINAL_CHECKPOINT.name))
        checkpoint.commit()
        DB.touch(exist_ok=False)
        with closing(sqlite3.connect(DB)) as saved:
            checkpoint.backup(saved)


def verify_saved():
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as checkpoint:
        expected=checkpoint.execute("SELECT event_count,tail_digest FROM audit_checkpoints WHERE stream_id=?",
                                    (STREAM,)).fetchone()
        check(expected is not None,"No separate audit checkpoint; cannot verify")
        with closing(sqlite3.connect(EVENTS_DB.as_uri()+"?mode=ro",uri=True)) as events:
            verify_chain(events,expected)
            # Construct a separate in-memory older snapshot. Never edit the saved log.
            fields=events.execute("PRAGMA table_info(audit_events)").fetchall()
            columns=[row[1] for row in fields]
            check(columns==["seq","event_type","actor_id","work_order_id","record_id","amount_cents",
                            "occurred_at","previous_digest","digest"],"Unexpected event shape")
            prior=events.execute("SELECT * FROM audit_events WHERE seq<? ORDER BY seq",(expected[0],)).fetchall()
        with closing(sqlite3.connect(":memory:")) as older:
            older.execute("CREATE TABLE audit_events (seq,event_type,actor_id,work_order_id,record_id,"
                          "amount_cents,occurred_at,previous_digest,digest)")
            older.executemany("INSERT INTO audit_events VALUES (?,?,?,?,?,?,?,?,?)",prior)
            rejects(ValueError,verify_chain,older,expected)
        with closing(sqlite3.connect(":memory:")) as candidate:
            checkpoint.backup(candidate)
            rejects(sqlite3.IntegrityError,candidate.execute,
                    "UPDATE audit_checkpoints SET source=? WHERE stream_id=?",("different",STREAM))
        print(f"PASS: saved audit log matches its separate checkpoint ({expected[0]} events).")
        print("PASS: an older snapshot was refused, and the checkpoint could not be overwritten through SQL.")
        print(DB.relative_to(HERE.parent))


if __name__=="__main__":
    if not DB.exists():
        persist_checkpoint()
    verify_saved()
