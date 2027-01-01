"""Bounded fictional audit-evidence export and immutable ticket corrections.

The checkpoint proves retention of selected historical rows only against a
separately retained manifest and digest. It is not trusted production storage.
"""
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json, re, sqlite3, uuid
from backend.src.facilities.db.classroom_sqlite import connect_sqlite, derived_path
from fastapi import HTTPException
from . import invoice_audit_chain
from ..privacy_boundary import contains_private_text

MAX_ROWS = 5000
HEX = re.compile(r"^[0-9a-f]{64}$")
SCOPE = {
    "reviews": ("portal_ticket_lifecycle_events", "audit_ticket_corrections", "audit_ticket_correction_decisions"),
    "relationships": ("portal_relationship_candidates", "portal_relationship_decisions"),
    "access": ("user_access_audit", "staff_invite_audit", "vi_audit", "vi_drafts", "vi_decisions",
               "vi_receipts", "vi_simulated_provider_receipts", "vi_revocations", "vi_invoice_audit_chain",
               "vi_invoice_versions", "vi_invoice_reviews", "vi_invoice_commitments",
               "vi_invoice_postings", "vi_invoice_allocated_postings", "vi_invoice_finance_decisions",
               "vi_invoice_finance_postings", "vi_schedule_events"),
}
TABLES = {group+"."+name for group,names in SCOPE.items() for name in names}

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)

def hash_text(value):
    return sha256(value.encode("utf-8")).hexdigest()

def digest(value):
    return hash_text(canonical(value))

def now():
    return datetime.now(timezone.utc).isoformat()

def clean(value):
    if not isinstance(value,str) or not 3<=len(value.strip())<=500 or contains_private_text(value,external=True):
        raise HTTPException(422,"Use a bounded fictional explanation without private information.")
    return value.strip()

class AuditCheckpoint:
    def __init__(self, approval_path, access_path):
        self.reviews=Path(approval_path)
        access = Path(access_path)
        relationships = (self.reviews if self.reviews.resolve() == access.resolve()
                         else derived_path(self.reviews.parent, "ticket-reliability.sqlite"))
        self.paths={"reviews":self.reviews,"relationships":relationships,"access":access}
        with self.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS audit_checkpoint_instance (id INTEGER PRIMARY KEY CHECK(id=1), token TEXT NOT NULL)")
            db.execute("INSERT OR IGNORE INTO audit_checkpoint_instance VALUES(1,?)",(uuid.uuid4().hex,))
            db.execute("""CREATE TABLE IF NOT EXISTS audit_ticket_corrections(
                id TEXT PRIMARY KEY, ticket TEXT NOT NULL, original_revision INTEGER NOT NULL,
                original_hash TEXT NOT NULL, proposer TEXT NOT NULL, proposed_at TEXT NOT NULL,
                correction TEXT NOT NULL, evidence_ref TEXT NOT NULL, reason TEXT NOT NULL,
                FOREIGN KEY(ticket,original_revision) REFERENCES portal_ticket_lifecycle_events(ticket,revision))""")
            db.execute("""CREATE TABLE IF NOT EXISTS audit_ticket_correction_decisions(
                correction_id TEXT PRIMARY KEY REFERENCES audit_ticket_corrections(id),
                approval_hash TEXT NOT NULL, actor TEXT NOT NULL, decided_at TEXT NOT NULL,
                reason TEXT NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN ('annotation_only','rejected')))""")
            for table in ("audit_checkpoint_instance","audit_ticket_corrections","audit_ticket_correction_decisions"):
                for verb in ("UPDATE","DELETE"):
                    db.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{verb.lower()} BEFORE {verb} ON {table}
                                    BEGIN SELECT RAISE(ABORT,'Audit history is append-only'); END""")

    @contextmanager
    def tx(self):
        with closing(connect_sqlite(self.reviews,timeout=10)) as db:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            with db:yield db

    def _snapshot(self):
        # One consistent snapshot per physical file; split mode has multiple snapshots.
        result={};instance=None;remaining=MAX_ROWS
        try:
            by_path = {}
            for group, names in SCOPE.items():
                by_path.setdefault(self.paths[group].resolve(), []).append((group, names))
            for path, groups in by_path.items():
                with closing(connect_sqlite(path.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
                    db.execute("PRAGMA query_only=ON")
                    db.execute("BEGIN")
                    for group, names in groups:
                        if group=="reviews":
                            instance=db.execute("SELECT token FROM audit_checkpoint_instance WHERE id=1").fetchone()[0]
                        if group=="access" and invoice_audit_chain.verify(db)["status"]=="integrity_failure":
                            raise ValueError("invoice chain")
                        for name in names:
                            schema=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone()
                            if not schema or not schema[0]:raise ValueError("missing table")
                            rows=db.execute(f'SELECT * FROM "{name}" LIMIT ?', (remaining+1,)).fetchall()
                            if len(rows)>remaining:
                                raise HTTPException(409,"Audit checkpoint exceeds the fictional size limit; use a reviewed retention process.")
                            remaining-=len(rows)
                            result[group+"."+name]={"schema":digest(schema[0]),"rows":sorted(digest(list(row)) for row in rows)}
        except (sqlite3.Error,ValueError,TypeError,IndexError,OverflowError):
            raise HTTPException(409,"Audit evidence is missing, changed internally, or unavailable; do not treat it as verified.") from None
        return instance,result

    def checkpoint(self):
        instance,tables=self._snapshot()
        manifest=canonical({"format":"facilities-audit-v1","instance":instance,"created_at":now(),"tables":tables})
        return {"status":"unanchored_snapshot","manifest":manifest,"sha256":hash_text(manifest),
                "table_count":len(tables),"row_count":sum(len(t["rows"]) for t in tables.values()),
                "external_actions":False}

    def verify(self,manifest,expected_sha):
        if not isinstance(manifest,str) or len(manifest)>400000 or not HEX.fullmatch(expected_sha) or hash_text(manifest)!=expected_sha:
            raise HTTPException(422,"The supplied manifest does not match the separately retained digest.")
        try:
            saved=json.loads(manifest)
            if (canonical(saved)!=manifest or set(saved)!={"format","instance","created_at","tables"}
                    or saved["format"]!="facilities-audit-v1" or set(saved["tables"])!=TABLES):
                raise ValueError
            total=0
            for row in saved["tables"].values():
                if set(row)!={"schema","rows"} or not HEX.fullmatch(row["schema"]) or not isinstance(row["rows"],list):
                    raise ValueError
                if any(not isinstance(h,str) or not HEX.fullmatch(h) for h in row["rows"]):raise ValueError
                total+=len(row["rows"])
            if total>MAX_ROWS:raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError):
            raise HTTPException(422,"The retained checkpoint format is invalid.") from None
        try:instance,current=self._snapshot()
        except HTTPException:
            return {"status":"integrity_failure","reason":"Current audit evidence is unavailable or internally inconsistent.","external_actions":False}
        if instance!=saved["instance"]:
            return {"status":"integrity_failure","reason":"Checkpoint belongs to a different evidence store.","external_actions":False}
        discrepancies=[]
        for name,prior in saved["tables"].items():
            candidate=current[name]
            missing=sum((Counter(prior["rows"])-Counter(candidate["rows"])).values())
            if missing or prior["schema"]!=candidate["schema"]:
                discrepancies.append({"table":name,"missing_or_changed_rows":missing,"schema_changed":prior["schema"]!=candidate["schema"]})
        return {"status":"integrity_failure" if discrepancies else "retained_rows_verified",
                "discrepancies":discrepancies,"checkpoint_rows":total,
                "current_rows":sum(len(row["rows"]) for row in current.values()),
                "scope":"selected historical audit tables; not all business records or later event completeness",
                "external_actions":False}

    @staticmethod
    def _original(db,ticket,revision):
        row=db.execute("SELECT * FROM portal_ticket_lifecycle_events WHERE ticket=? AND revision=?",(ticket,revision)).fetchone()
        if not row:raise HTTPException(404,"Original lifecycle event not found.")
        return dict(row)

    def history(self,ticket):
        with self.tx() as db:
            events=[dict(row) for row in db.execute("SELECT * FROM portal_ticket_lifecycle_events WHERE ticket=? ORDER BY revision",(ticket,))]
            corrections=[]
            for row in db.execute("""SELECT c.*,d.actor AS approved_by,d.decided_at,d.reason AS approval_reason,d.outcome
                    FROM audit_ticket_corrections c LEFT JOIN audit_ticket_correction_decisions d ON c.id=d.correction_id
                    WHERE c.ticket=? ORDER BY c.proposed_at,c.id""",(ticket,)):
                entry=dict(row)
                entry["proposal_hash"]=digest([entry[k] for k in ("id","ticket","original_revision","original_hash","proposer",
                    "proposed_at","correction","evidence_ref","reason")])
                try:entry["original_current"]=digest(self._original(db,ticket,entry["original_revision"]))==entry["original_hash"]
                except HTTPException:entry["original_current"]=False
                corrections.append(entry)
            return {"events":[dict(row,original_hash=digest(row)) for row in events],"corrections":corrections,
                    "external_actions":False}

    def propose(self,ticket,revision,original_hash,actor,correction,evidence_ref,reason,confirmed):
        if confirmed is not True:raise HTTPException(422,"Confirm the exact original event.")
        correction,evidence_ref,reason=map(clean,(correction,evidence_ref,reason))
        with self.tx() as db:
            if digest(self._original(db,ticket,revision))!=original_hash:
                raise HTTPException(409,"Original evidence changed; refresh before recording a correction.")
            ident=digest([ticket,revision,original_hash,actor,correction,evidence_ref,reason])
            existing=db.execute("SELECT id FROM audit_ticket_corrections WHERE id=?",(ident,)).fetchone()
            if not existing:
                db.execute("INSERT INTO audit_ticket_corrections VALUES(?,?,?,?,?,?,?,?,?)",
                           (ident,ticket,revision,original_hash,actor,now(),correction,evidence_ref,reason))
            return {"id":ident,"status":"pending_review" if not db.execute("SELECT 1 FROM audit_ticket_correction_decisions WHERE correction_id=?",(ident,)).fetchone() else "decision_recorded",
                    "external_actions":False}

    def decide(self,ticket,ident,proposal_hash,actor,reason,outcome,confirmed,check_duty):
        if confirmed is not True or outcome not in ("annotation_only","rejected"):
            raise HTTPException(422,"Confirm the exact proposed annotation.")
        reason=clean(reason)
        with self.tx() as db:
            proposal=db.execute("SELECT * FROM audit_ticket_corrections WHERE id=? AND ticket=?",(ident,ticket)).fetchone()
            if not proposal:raise HTTPException(404,"Correction not found.")
            if digest(list(proposal))!=proposal_hash or digest(self._original(db,ticket,proposal["original_revision"]))!=proposal["original_hash"]:
                raise HTTPException(409,"Original event or proposed correction changed; hold review.")
            if proposal["proposer"]==actor or check_duty(proposal["proposer"])!="recommend" or check_duty(actor)!="approve":
                raise HTTPException(403,"A distinct active Facilities Manager and Assistant Manager are required.")
            prior=db.execute("SELECT * FROM audit_ticket_correction_decisions WHERE correction_id=?",(ident,)).fetchone()
            if prior:
                if (prior["approval_hash"],prior["actor"],prior["reason"],prior["outcome"])!=(proposal_hash,actor,reason,outcome):
                    raise HTTPException(409,"The recorded decision cannot be overwritten.")
            else:
                db.execute("INSERT INTO audit_ticket_correction_decisions VALUES(?,?,?,?,?,?)",
                           (ident,proposal_hash,actor,now(),reason,outcome))
            return {"id":ident,"outcome":outcome,"business_record_changed":False,"external_actions":False}
