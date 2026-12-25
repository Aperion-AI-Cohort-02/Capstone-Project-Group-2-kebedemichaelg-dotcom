"""Fictional contract-linked maintenance occurrences and internal reminder drafts.
No calendar booking, live messages, or claim of inspection completion from a timer.
"""
from contextlib import closing, contextmanager
from datetime import date, timedelta
from hashlib import sha256
import sqlite3
from fastapi import HTTPException
from .offline_vendor_intake import OfflineVendorIntake, _digest, _text, _now

class OfflineSchedule:
    def __init__(self, access_path):
        from ..api.split_app import require_demo_mode
        require_demo_mode()
        self.path = access_path
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS vi_schedule_jobs(
                id TEXT PRIMARY KEY, family TEXT NOT NULL, document_id TEXT NOT NULL,
                document_sha TEXT NOT NULL, site TEXT NOT NULL, asset TEXT NOT NULL,
                due TEXT NOT NULL, notice_days INTEGER NOT NULL,
                status TEXT NOT NULL, revision INTEGER NOT NULL,
                appointment TEXT, proposer TEXT, evidence TEXT,
                UNIQUE(family,site,asset,due))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_schedule_events(
                job_id TEXT NOT NULL REFERENCES vi_schedule_jobs(id), revision INTEGER NOT NULL,
                action TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
                appointment TEXT, evidence TEXT, at_utc TEXT NOT NULL,
                PRIMARY KEY(job_id,revision))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_schedule_reminders(
                job_id TEXT NOT NULL REFERENCES vi_schedule_jobs(id), revision INTEGER NOT NULL,
                prepared_on TEXT NOT NULL, status TEXT NOT NULL,
                actor TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(job_id,revision))""")

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    @staticmethod
    def _staff(db,actor,duty=None):
        OfflineVendorIntake._staff(db,actor,"manager",duty)

    @staticmethod
    def _source(doc_id):
        from planned_contracts import list_planned_contracts, read_planned_contract_pdf, find_planned_clauses
        rows=list_planned_contracts()
        row=next((r for r in rows if r["document_id"]==doc_id),None)
        if not row or not row["document_id"].startswith("DEMO-") or any(
            r["family"]==row["family"] and r["revision"]>row["revision"] for r in rows):
            raise HTTPException(409,"Select the current fictional agreement version.")
        try:
            raw=read_planned_contract_pdf(doc_id)
            clauses=find_planned_clauses(doc_id,["PM-01"])
            if not raw or sha256(raw).hexdigest()!=row["pdf_sha256"] or not any(
                code=="PM-01" and body==row["schedule"] for _,code,body in clauses):
                raise ValueError
        except Exception:
            raise HTTPException(409,"The schedule clause could not be verified against the original PDF.") from None
        return row

    @classmethod
    def _current(cls,row):
        try:
            source=cls._source(row["document_id"])
            return (source["pdf_sha256"],source["family"],source["site"],source["asset_id"])==(
                row["document_sha"],row["family"],row["site"],row["asset"])
        except HTTPException:
            return False

    @staticmethod
    def _event(db,row,action,actor,reason,appointment=None,evidence=None):
        db.execute("INSERT INTO vi_schedule_events VALUES(?,?,?,?,?,?,?,?)",
            (row["id"],row["revision"],action,actor,reason,appointment,evidence,_now()))

    @staticmethod
    def _load(db,job_id):
        row=db.execute("SELECT * FROM vi_schedule_jobs WHERE id=?",(job_id,)).fetchone()
        if not row:raise HTTPException(404,"Scheduled maintenance record not found.")
        return dict(row)

    @staticmethod
    def _window(row,today):
        return today >= date.fromisoformat(row["due"])-timedelta(days=row["notice_days"])

    @staticmethod
    def _hold(db,row):
        db.execute("UPDATE vi_schedule_reminders SET status='held_stale' WHERE job_id=? AND status='prepared'",
                   (row["id"],))

    def register(self,actor,*,document_id,document_sha,due,today,notice_days,confirmed,reason):
        reason=_text(reason,minlen=3,maxlen=500)
        if confirmed is not True or type(notice_days) is not int or not 1<=notice_days<=90:
            raise HTTPException(422,"Confirm the exact fictional due date and reminder window.")
        with self.tx() as db:
            self._staff(db,actor,"approve")
            src=self._source(document_id)
            # The original EL-01 2027 classroom scheduler still owns that family.
            # Do not create a second record in this parallel offline prototype.
            if src["family"]=="DEMO-ELEV" and src["asset_id"].upper()=="EL-01":
                raise HTTPException(409,"Use the existing EL-01 classroom inspection schedule.")
            if src["pdf_sha256"]!=document_sha or not src["effective_date"]<=due.isoformat()<=src["expires_on"]:
                raise HTTPException(409,"The contract version or covered due date does not match.")
            if today < due-timedelta(days=notice_days):
                raise HTTPException(409,"The reminder window has not opened.")
            key="PM-"+_digest([src["family"],src["site"],src["asset_id"],due.isoformat()])[:32]
            prior=db.execute("SELECT * FROM vi_schedule_jobs WHERE id=?",(key,)).fetchone()
            if prior:
                if (prior["document_sha"],prior["notice_days"])!=(document_sha,notice_days):
                    raise HTTPException(409,"An occurrence is already recorded; review it rather than duplicating it.")
                return dict(prior)|{"already_exists":True}
            db.execute("INSERT INTO vi_schedule_jobs VALUES(?,?,?,?,?,?,?,?,'pending',1,NULL,NULL,NULL)",
                       (key,src["family"],document_id,document_sha,src["site"],src["asset_id"],due.isoformat(),notice_days))
            row=self._load(db,key)
            self._event(db,row,"registered",actor,reason)
            return row|{"already_exists":False}

    def update(self,actor,job_id,*,revision,action,today,appointment,evidence,confirmed,reason):
        reason=_text(reason,minlen=3,maxlen=500)
        if confirmed is not True:raise HTTPException(422,"Explicit review required.")
        with self.tx() as db:
            self._staff(db,actor,"recommend" if action=="propose" else "approve")
            old=self._load(db,job_id)
            if old["revision"]!=revision or old["status"] in ("completed","canceled"):
                raise HTTPException(409,"This occurrence changed or is already closed.")
            if not self._current(old) and action!="cancel":
                raise HTTPException(409,"The contract was superseded; hold or cancel this occurrence.")
            if action=="propose":
                if appointment is None or appointment<today:
                    raise HTTPException(422,"Enter a current or future fictional appointment.")
                src=self._source(old["document_id"])
                if not src["effective_date"]<=appointment.isoformat()<=src["expires_on"]:
                    raise HTTPException(409,"The visit must be within the agreement dates.")
                evidence=_text(evidence,minlen=3,maxlen=150)
                status,proposer,at="proposed",actor,appointment.isoformat()
            elif action=="confirm":
                if old["status"]!="proposed" or old["proposer"]==actor or appointment is None or appointment.isoformat()!=old["appointment"] or appointment<today:
                    raise HTTPException(409,"Confirm the latest proposed appointment exactly.")
                self._staff(db,old["proposer"],"recommend")
                evidence=_text(evidence,minlen=3,maxlen=150)
                status,proposer,at="confirmed",old["proposer"],old["appointment"]
            elif action=="complete":
                if old["status"]!="confirmed" or today<date.fromisoformat(old["appointment"]):
                    raise HTTPException(409,"The confirmed visit has not taken place.")
                evidence=_text(evidence,minlen=3,maxlen=150)
                status,proposer,at="completed",old["proposer"],old["appointment"]
            elif action=="cancel":
                status,proposer,at="canceled",old["proposer"],old["appointment"]
                evidence=None
            else:raise HTTPException(422,"Unsupported decision.")
            self._hold(db,old)
            db.execute("UPDATE vi_schedule_jobs SET status=?,revision=revision+1,appointment=?,proposer=?,evidence=? WHERE id=?",
                       (status,at,proposer,evidence,job_id))
            new=self._load(db,job_id)
            self._event(db,new,action,actor,reason,at,evidence)
            return new

    def prepare(self,actor,job_id,*,revision,today,confirmed,reason):
        reason=_text(reason,minlen=3,maxlen=500)
        if confirmed is not True:raise HTTPException(422,"Confirm internal reminder review.")
        with self.tx() as db:
            self._staff(db,actor,"approve")
            row=self._load(db,job_id)
            if row["revision"]!=revision or row["status"] not in ("pending","proposed") or not self._window(row,today):
                raise HTTPException(409,"Reminder is stale or not due; no new reminder prepared.")
            if not self._current(row):
                self._hold(db,row)
                # Commit the hold rather than raise inside the transaction.
                return {"status":"held_stale","external_actions":False}
            db.execute("INSERT OR IGNORE INTO vi_schedule_reminders VALUES(?,?,?,'prepared',?,?)",
                       (job_id,revision,today.isoformat(),actor,reason))
            reminder=dict(db.execute("SELECT * FROM vi_schedule_reminders WHERE job_id=? AND revision=?",(job_id,revision)).fetchone())
            return reminder|{"external_actions":False}

    def view(self,actor):
        with self.tx() as db:
            self._staff(db,actor)
            rows=[]
            for raw in db.execute("SELECT * FROM vi_schedule_jobs ORDER BY due,id").fetchall():
                row=dict(raw)
                row["source_current"]=self._current(row)
                # Read-only effective status; no external delivery exists.
                row["reminders"]=[dict(r)|{"status":"held_stale" if r["status"]=="prepared" and (
                    not row["source_current"] or r["revision"]!=row["revision"] or row["status"] not in ("pending","proposed")) else r["status"]}
                    for r in db.execute("SELECT * FROM vi_schedule_reminders WHERE job_id=? ORDER BY revision",(row["id"],))]
                row["history"]=[dict(r) for r in db.execute("SELECT * FROM vi_schedule_events WHERE job_id=? ORDER BY revision",(row["id"],))]
                rows.append(row)
            return {"jobs":rows,"external_actions":False}
