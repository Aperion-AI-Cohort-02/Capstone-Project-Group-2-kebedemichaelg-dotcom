"""Durable submission receipts and explicit report-relationship decisions.
This separate local ledger holds identifiers, hashes and decisions, not chats or photos.
"""
from contextlib import closing,contextmanager
from datetime import datetime,timezone
from difflib import SequenceMatcher
from hashlib import sha256
import json,re,sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
from fastapi import HTTPException

def fingerprint(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def similar(left,right):
    ignore={"the","this","that","there","here","our","my","with","and","please","report","issue","request","facilities","ticket","for","has","have","been","from","was","were"}
    def words(text):
        text=re.sub(r"\b(?:building|room|suite|office)\s+(?:[a-z]|\d+[a-z]?)\b","",text,flags=re.I)
        return [w for w in re.findall(r"[a-z]{2,}",text.casefold()) if w not in ignore]
    a,b=words(left),words(right)
    if len(set(a))<2 or len(set(b))<2:return False
    same=set(a)&set(b)
    # Called only after exact building, asset and category match. A review
    # candidate is not an automatic merge: short leak/drip paraphrases and
    # an expanded version of a short report should be considered by a manager.
    water_symptom = re.compile(r"\b(?:leak(?:s|ing)?|drip(?:s|ping)?|water\s+(?:seep(?:s|ing)?|damage))\b", re.I)
    hazard = re.compile(r"\b(?:gas|fuel|smoke|fire|sparking)\b", re.I)
    related_water = (water_symptom.search(left) and water_symptom.search(right)
                     and not hazard.search(left) and not hazard.search(right))
    contained = len(same)>=2 and min(len(set(a)),len(set(b)))==len(same)
    return bool(a==b or contained or related_water or
                (len(same)>=3 and len(same)/len(set(a)|set(b))>=.70 and SequenceMatcher(None," ".join(a)," ".join(b)).ratio()>=.78))

class TicketReliability:
    def __init__(self,path):
        self.path=path
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS portal_submission_receipts(
              owner TEXT NOT NULL, request_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
              ticket TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('reserved','saved')),
              PRIMARY KEY(owner,request_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS portal_relationship_candidates(
              secondary TEXT NOT NULL, primary_ticket TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('similar','recurrence')),
              PRIMARY KEY(secondary,primary_ticket), CHECK(secondary<>primary_ticket))""")
            db.execute("""CREATE TABLE IF NOT EXISTS portal_relationship_decisions(
              secondary TEXT PRIMARY KEY, primary_ticket TEXT, action TEXT NOT NULL CHECK(action IN ('link_duplicate','link_recurrence','keep_separate')),
              review_hash TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            for name in ("portal_relationship_candidates","portal_relationship_decisions"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_no_update BEFORE UPDATE ON {name} BEGIN SELECT RAISE(ABORT,'Relationship history is append-only'); END")
                db.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_no_delete BEFORE DELETE ON {name} BEGIN SELECT RAISE(ABORT,'Relationship history is append-only'); END")

    @contextmanager
    def tx(self):
        with closing(connect_sqlite(self.path,timeout=10)) as db:
            db.row_factory=sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            with db:yield db

    def receipt(self,owner,key,payload_hash):
        if not key:return None
        with self.tx() as db:
            row=db.execute("SELECT * FROM portal_submission_receipts WHERE owner=? AND request_key=?",(owner,key)).fetchone()
            if row and row["payload_hash"]!=payload_hash:raise HTTPException(409,"This submission identifier was already used with different details. No second ticket was created.")
            return dict(row) if row else None

    def reserve(self,owner,key,payload_hash,ticket):
        if not key:return
        with self.tx() as db:
            db.execute("INSERT OR IGNORE INTO portal_submission_receipts VALUES(?,?,?,?,'reserved')",(owner,key,payload_hash,ticket))
            row=db.execute("SELECT * FROM portal_submission_receipts WHERE owner=? AND request_key=?",(owner,key)).fetchone()
            if (row["ticket"],row["payload_hash"])!=(ticket,payload_hash):
                raise HTTPException(409,"Submission reservation differs.")

    def saved(self,owner,key,ticket):
        if not key:return
        with self.tx() as db:
            if db.execute("UPDATE portal_submission_receipts SET status='saved' WHERE owner=? AND request_key=? AND ticket=?",(owner,key,ticket)).rowcount!=1:
                raise HTTPException(409,"Submission reservation missing.")

    def candidates(self,secondary,choices):
        with self.tx() as db:
            for primary,kind in choices:
                db.execute("INSERT OR IGNORE INTO portal_relationship_candidates VALUES(?,?,?)",(secondary,primary,kind))

    def relation(self,ticket):
        with self.tx() as db:
            r=db.execute("SELECT * FROM portal_relationship_decisions WHERE secondary=?",(ticket,)).fetchone()
            pending=bool(db.execute("SELECT 1 FROM portal_relationship_candidates WHERE secondary=?",(ticket,)).fetchone()) and not r
            return dict(r) if r else {"action":"review_pending"} if pending else None

    def reviews(self):
        with self.tx() as db:
            groups={}
            for r in db.execute("""SELECT c.* FROM portal_relationship_candidates c
                WHERE NOT EXISTS(SELECT 1 FROM portal_relationship_decisions d WHERE d.secondary=c.secondary)
                ORDER BY c.secondary,c.primary_ticket"""):
                groups.setdefault(r["secondary"],[]).append(dict(r))
            return groups

    def decide(self,secondary,primary,action,review_hash,actor,reason):
        with self.tx() as db:
            existing=db.execute("SELECT * FROM portal_relationship_decisions WHERE secondary=?",(secondary,)).fetchone()
            if existing:raise HTTPException(409,"A relationship decision is already recorded.")
            candidates=db.execute("SELECT * FROM portal_relationship_candidates WHERE secondary=?",(secondary,)).fetchall()
            if not candidates or (action!="keep_separate" and primary not in {r["primary_ticket"] for r in candidates}):
                raise HTTPException(409,"Select a recorded related-report candidate.")
            if action=="link_duplicate":
                if db.execute("SELECT 1 FROM portal_relationship_decisions WHERE secondary=? AND action='link_duplicate'",(primary,)).fetchone() or db.execute(
                    "SELECT 1 FROM portal_relationship_decisions WHERE primary_ticket=? AND action='link_duplicate'",(secondary,)).fetchone():
                    raise HTTPException(409,"Nested duplicate links are not supported; review the original work order.")
            now=datetime.now(timezone.utc).isoformat()
            db.execute("INSERT INTO portal_relationship_decisions VALUES(?,?,?,?,?,?,?)",(secondary,primary,action,review_hash,actor,reason,now))
            return {"ticket":secondary,"action":action,"external_actions":False}
