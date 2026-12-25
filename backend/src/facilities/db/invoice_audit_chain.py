"""Append-only local invoice audit chain.
A trusted independently retained checkpoint is mandatory to detect missing tails.
A hash chain by itself is not a tamper-proof production audit service.
"""
from hashlib import sha256
import json
from datetime import datetime, timezone
from fastapi import HTTPException

GENESIS="0"*64

def _hash(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def create(db):
    db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_audit_chain(
        seq INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL,
        at_utc TEXT NOT NULL, data_json TEXT NOT NULL, previous_hash TEXT NOT NULL, event_hash TEXT NOT NULL UNIQUE)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS vi_invoice_audit_no_update
        BEFORE UPDATE ON vi_invoice_audit_chain BEGIN SELECT RAISE(ABORT,'Invoice audit history is append-only'); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS vi_invoice_audit_no_delete
        BEFORE DELETE ON vi_invoice_audit_chain BEGIN SELECT RAISE(ABORT,'Invoice audit history is append-only'); END""")

def verify(db, anchor=None):
    """Without anchor only internal continuity can be checked, not completeness.
    anchor=(sequence,hash) must come from previously retained separate evidence.
    """
    expected=1;previous=GENESIS;seen_anchor=anchor is None or anchor==(0,GENESIS)
    if anchor is not None:
        if (type(anchor[0]) is not int or anchor[0]<0 or not isinstance(anchor[1],str)
                or len(anchor[1])!=64 or any(c not in "0123456789abcdef" for c in anchor[1])):
            raise HTTPException(422,"Invalid retained audit checkpoint.")
    try:
        for seq,actor,action,target,at,data,prior,digest in db.execute(
            "SELECT seq,actor,action,target,at_utc,data_json,previous_hash,event_hash FROM vi_invoice_audit_chain ORDER BY seq"):
            # Canonical encoding prevents alternative encodings from representing a different history.
            obj=json.loads(data)
            if json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False)!=data:
                return {"status":"integrity_failure","reason":"Noncanonical audit evidence.","sequence":seq}
            if seq!=expected or prior!=previous or digest!=_hash([seq,actor,action,target,at,obj,prior]):
                return {"status":"integrity_failure","reason":"Audit event changed or missing.","sequence":seq}
            if anchor is not None and seq==anchor[0]:
                if digest!=anchor[1]:
                    return {"status":"integrity_failure","reason":"Retained checkpoint disagrees with audit history.","sequence":seq}
                seen_anchor=True
            previous=digest;expected+=1
    except (ValueError,TypeError):
        return {"status":"integrity_failure","reason":"Invalid audit evidence.","sequence":expected}
    if not seen_anchor:
        return {"status":"integrity_failure","reason":"Previously retained audit tail is missing.","sequence":expected-1}
    return {"status":"verified_against_checkpoint" if anchor is not None else "internal_chain_only",
            "sequence":expected-1,"tail_hash":previous,"checkpoint_verified":anchor is not None,
            "latest_checkpoint_matches":anchor==(expected-1,previous) if anchor is not None else False}

def append(db,actor,action,target,data):
    state=verify(db)
    if state["status"]=="integrity_failure":
        raise HTTPException(409,"Invoice audit chain failed integrity validation; hold posting.")
    seq=state["sequence"]+1;previous=state["tail_hash"]
    now=datetime.now(timezone.utc).isoformat()
    encoded=json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False)
    digest=_hash([seq,actor,action,target,now,data,previous])
    db.execute("INSERT INTO vi_invoice_audit_chain VALUES(?,?,?,?,?,?,?,?)",
               (seq,actor,action,target,now,encoded,previous,digest))
    return {"sequence":seq,"tail_hash":digest}
