"""Explicit simulated notice outbox, using the same authorization DB transaction.
No provider, SMTP, calendar, work dispatch, invoice or payment integration.
A simulated receipt is test-only evidence, never a real delivery.
"""
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from fastapi import HTTPException

from .offline_vendor_intake import OfflineVendorIntake, _digest, _id, _private_review_text, _now, SUSPECT
from ..privacy_boundary import contains_private_text

APPROVAL_TTL = timedelta(hours=24)
SENDABLE = {"queued", "confirmed_not_delivered"}
TERMINAL = {"simulated_delivered", "revoked"}


class OfflineVendorOutbox(OfflineVendorIntake):
    def __init__(self, access_path, *, clock=None):
        super().__init__(access_path)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS vi_revocations(
                revision TEXT PRIMARY KEY REFERENCES vi_drafts(revision), actor TEXT NOT NULL,
                reason TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_outbox(
                action_id TEXT PRIMARY KEY, revision TEXT NOT NULL UNIQUE REFERENCES vi_drafts(revision),
                message_id TEXT NOT NULL, ticket_id TEXT NOT NULL, recipient TEXT NOT NULL,
                scope TEXT NOT NULL, amount_cents INTEGER NOT NULL, document_sha TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('queued','delivery_unknown','simulated_delivered','confirmed_not_delivered','revoked')),
                attempt INTEGER NOT NULL DEFAULT 0, actor TEXT NOT NULL, reason TEXT NOT NULL,
                queued_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_simulated_provider_receipts(
                action_id TEXT NOT NULL REFERENCES vi_outbox(action_id), attempt INTEGER NOT NULL,
                outcome TEXT NOT NULL CHECK(outcome IN ('delivered','not_delivered')),
                at_utc TEXT NOT NULL, PRIMARY KEY(action_id,attempt))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS vi_one_simulated_delivery
                ON vi_simulated_provider_receipts(action_id) WHERE outcome='delivered'""")

    def _time(self):
        now=self.clock()
        if now.tzinfo is None:
            raise RuntimeError("Clock must be timezone-aware.")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _confirm(confirmed,reason):
        if confirmed is not True:
            raise HTTPException(422,"Explicit separate confirmation is required for this simulated action.")
        return _private_review_text(reason)

    def _eligible(self,db,message_id,revision):
        msg=self._inbox(db,message_id);contact=self._current_contact(db,msg)
        head=self._head(db,message_id)
        if not head or head["revision"]!=revision or head["contact_revision"]!=contact["revision"] or head["recipient"]!=contact["email"]:
            raise HTTPException(409,"Review version or verified contact changed. No simulated delivery is allowed.")
        if not msg["document"] or sha256(msg["document"]).hexdigest()!=head["document_sha"]:
            raise HTTPException(409,"The exact document failed integrity verification.")
        if contains_private_text(head["scope"], external=True) or SUSPECT.search(head["scope"]):
            raise HTTPException(409,"Private information requires a newly reviewed scope. No simulated delivery is allowed.")
        computed=_digest([message_id,head["version"],head["document_sha"],head["ticket_id"],head["vendor_id"],
                          head["recipient"],head["contact_revision"],head["scope"],head["amount_cents"]])
        if computed!=revision or msg["document_sha"]!=head["document_sha"] or msg["ticket_id"]!=head["ticket_id"]:
            raise HTTPException(409,"Approved review fields failed integrity verification.")
        thread=db.execute("SELECT * FROM vi_threads WHERE thread_id=?",(msg["thread_id"],)).fetchone()
        if not thread or (thread["ticket_id"],thread["vendor_id"],thread["email"],thread["contact_revision"]) != (
            head["ticket_id"],head["vendor_id"],head["recipient"],head["contact_revision"]):
            raise HTTPException(409,"Verified thread mapping changed.")
        votes={r["action"]:r for r in db.execute("SELECT action,actor,at_utc FROM vi_decisions WHERE revision=?",(revision,))}
        if set(votes)!={"recommend","approve"} or votes["recommend"]["actor"]==votes["approve"]["actor"]:
            raise HTTPException(409,"An exact-version recommendation and separate approval are required.")
        self._staff(db,votes["recommend"]["actor"],"manager","recommend")
        self._staff(db,votes["approve"]["actor"],"manager","approve")
        if db.execute("SELECT 1 FROM vi_revocations WHERE revision=?",(revision,)).fetchone():
            raise HTTPException(409,"Approval was revoked.")
        try:
            approved=datetime.fromisoformat(votes["approve"]["at_utc"])
            recommended=datetime.fromisoformat(votes["recommend"]["at_utc"])
            now=self._time()
            if recommended.tzinfo is None or approved.tzinfo is None or not recommended<=approved<=now<approved+APPROVAL_TTL:
                raise HTTPException(409,"Approval expired or is not valid at the current time.")
        except (TypeError,ValueError):
            raise HTTPException(409,"Approval timestamp cannot be verified.") from None
        return head

    @staticmethod
    def _action_row(db, action_id, revision):
        row=db.execute("SELECT * FROM vi_outbox WHERE action_id=?",(action_id,)).fetchone()
        if not row:
            raise HTTPException(404,"Simulated action not found.")
        if row["revision"]!=revision:
            raise HTTPException(409,"Action revision does not match.")
        return row

    @staticmethod
    def _response(row):
        return {**dict(row),"delivery":"simulated","external_actions":False}

    def queue_action(self,actor,*,message_id,revision,confirmed,reason):
        message_id,revision=_id(message_id),_id(revision)
        reason=self._confirm(confirmed,reason)
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            head=self._eligible(db,message_id,revision)
            present=db.execute("SELECT * FROM vi_outbox WHERE revision=?",(revision,)).fetchone()
            if present:return self._response(present)|{"already_queued":True}
            action_id="VI-ACTION-"+_digest([message_id,revision,"fictional_vendor_notice"])[:32]
            now=self._time().isoformat()
            db.execute("INSERT INTO vi_outbox VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (action_id,revision,message_id,head["ticket_id"],head["recipient"],head["scope"],head["amount_cents"],
                        head["document_sha"],"queued",0,actor,reason,now,now))
            self._audit(db,actor,"simulated_action_queued",action_id,reason)
            return self._response(db.execute("SELECT * FROM vi_outbox WHERE action_id=?",(action_id,)).fetchone())

    def revoke(self,actor,*,message_id,revision,confirmed,reason):
        message_id,revision=_id(message_id),_id(revision);reason=self._confirm(confirmed,reason)
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            head=db.execute("SELECT * FROM vi_drafts WHERE message_id=? AND revision=?",(message_id,revision)).fetchone()
            if not head or not db.execute("SELECT 1 FROM vi_decisions WHERE revision=? AND action='approve'",(revision,)).fetchone():
                raise HTTPException(409,"No matching approval to revoke.")
            prior=db.execute("SELECT actor,reason FROM vi_revocations WHERE revision=?",(revision,)).fetchone()
            if prior:
                return {"revision":revision,"revoked":True,"already_revoked":True,"external_actions":False}
            now=self._time().isoformat()
            db.execute("INSERT INTO vi_revocations VALUES(?,?,?,?)",(revision,actor,reason,now))
            # The simulated result, if already delivered or unknown, is history; revocation cannot erase it.
            db.execute("UPDATE vi_outbox SET status='revoked',updated_at=? WHERE revision=? AND status IN ('queued','confirmed_not_delivered')",(now,revision))
            self._audit(db,actor,"approval_revoked",revision,reason)
            return {"revision":revision,"revoked":True,"external_actions":False}

    def simulate(self,actor,*,action_id,revision,expected_attempt,outcome,confirmed,reason):
        action_id,revision=_id(action_id),_id(revision);reason=self._confirm(confirmed,reason)
        if type(expected_attempt) is not int or expected_attempt<0 or outcome not in {"success","timeout_delivered","timeout_not_delivered"}:
            raise HTTPException(422,"Invalid simulated attempt.")
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            row=self._action_row(db,action_id,revision)
            if row["status"] not in SENDABLE or row["attempt"]!=expected_attempt:
                raise HTTPException(409,"Attempt is stale, already delivered, or awaiting delivery reconciliation.")
            head=self._eligible(db,row["message_id"],revision)
            if any(row[k]!=head[k] for k in ("ticket_id","recipient","scope","amount_cents","document_sha")):
                raise HTTPException(409,"Queued action does not match the exact approved version.")
            if db.execute("SELECT 1 FROM vi_simulated_provider_receipts WHERE action_id=? AND outcome='delivered'",(action_id,)).fetchone():
                raise HTTPException(409,"Simulated delivery already recorded; reconcile, do not retry.")
            attempt=row["attempt"]+1;now=self._time().isoformat()
            provider="not_delivered" if outcome=="timeout_not_delivered" else "delivered"
            # Local provider outcome and queue status commit together. This is NOT a live provider.
            db.execute("INSERT INTO vi_simulated_provider_receipts VALUES(?,?,?,?)",(action_id,attempt,provider,now))
            state="simulated_delivered" if outcome=="success" else "delivery_unknown"
            db.execute("UPDATE vi_outbox SET status=?,attempt=?,updated_at=? WHERE action_id=?",(state,attempt,now,action_id))
            self._audit(db,actor,"simulated_attempt_"+state,action_id,reason)
            return self._response(db.execute("SELECT * FROM vi_outbox WHERE action_id=?",(action_id,)).fetchone())

    def reconcile(self,actor,*,action_id,revision,expected_attempt,confirmed,reason):
        action_id,revision=_id(action_id),_id(revision);reason=self._confirm(confirmed,reason)
        if type(expected_attempt) is not int or expected_attempt<1:
            raise HTTPException(422,"Invalid attempt.")
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            row=self._action_row(db,action_id,revision)
            if row["status"]!="delivery_unknown" or row["attempt"]!=expected_attempt:
                raise HTTPException(409,"No matching unknown simulated delivery to reconcile.")
            # Reconciliation reads the simulator's independent receipt; staff cannot assert delivery.
            receipt=db.execute("SELECT outcome FROM vi_simulated_provider_receipts WHERE action_id=? AND attempt=?",(action_id,expected_attempt)).fetchone()
            if not receipt:
                raise HTTPException(409,"Delivery remains unknown; no retry allowed.")
            state="simulated_delivered" if receipt["outcome"]=="delivered" else "confirmed_not_delivered"
            now=self._time().isoformat()
            db.execute("UPDATE vi_outbox SET status=?,updated_at=? WHERE action_id=?",(state,now,action_id))
            self._audit(db,actor,"simulated_reconciled_"+state,action_id,reason)
            return self._response(db.execute("SELECT * FROM vi_outbox WHERE action_id=?",(action_id,)).fetchone())

    def outbox(self,actor):
        with self.tx() as db:
            self._staff(db,actor,"manager")
            rows=[]
            for row in db.execute("SELECT * FROM vi_outbox ORDER BY queued_at,action_id"):
                result=self._response(row)
                result["can_simulate"]=False;result["hold_reason"]=None
                if row["status"] in SENDABLE:
                    try:
                        head=self._eligible(db,row["message_id"],row["revision"])
                        if any(row[k]!=head[k] for k in ("ticket_id","recipient","scope","amount_cents","document_sha")):
                            raise HTTPException(409,"Queued action does not match approved version.")
                        self._staff(db,actor,"manager","approve")
                    except HTTPException as exc:
                        result["hold_reason"]=str(exc.detail)
                    else:result["can_simulate"]=True
                rows.append(result)
            return rows


    def bind_options(self,actor):
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            return [dict(r) for r in db.execute("SELECT vendor_id,email,revision FROM vi_contacts WHERE active=1 ORDER BY vendor_id,email")]

    def queue(self,actor):
        rows=super().queue(actor)
        with self.tx() as db:
            self._staff(db,actor,"manager")
            for row in rows:
                if row["decision_status"]!="approved_record_only" or not row["draft"]:
                    continue
                revision=row["draft"]["revision"]
                vote=db.execute("SELECT at_utc FROM vi_decisions WHERE revision=? AND action='approve'",(revision,)).fetchone()
                if vote:
                    try:row["approval_expires_at"]=(datetime.fromisoformat(vote["at_utc"])+APPROVAL_TTL).isoformat()
                    except (TypeError,ValueError):pass
                try:self._eligible(db,row["message_id"],revision)
                except HTTPException as exc:
                    row["decision_status"]="held_stale";row["hold_reason"]=str(exc.detail)
            return rows
