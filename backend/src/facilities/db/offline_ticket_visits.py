"""Fictional work-order visit proposals and local calendar receipts only.
A confirmed visit never authorizes dispatch, scope, spending, repair, or payment.
"""
from datetime import datetime
from fastapi import HTTPException
from .offline_vendor_intake import _id, _private_review_text, _now
from .offline_vendor_outbox import OfflineVendorOutbox

class OfflineTicketVisits(OfflineVendorOutbox):
    def __init__(self, access_path):
        super().__init__(access_path)
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS vi_ticket_visit_proposals(
                ticket_id TEXT NOT NULL, revision INTEGER NOT NULL, message_id TEXT NOT NULL UNIQUE REFERENCES vi_inbox(message_id),
                start_at TEXT NOT NULL, scope TEXT, amount_cents INTEGER CHECK(amount_cents>=0),
                actor TEXT NOT NULL, reason TEXT NOT NULL, at_utc TEXT NOT NULL,
                CHECK((scope IS NULL)=(amount_cents IS NULL)),PRIMARY KEY(ticket_id,revision))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_ticket_visit_bookings(
                ticket_id TEXT NOT NULL, revision INTEGER NOT NULL, start_at TEXT NOT NULL,
                approval_revision TEXT REFERENCES vi_drafts(revision), actor TEXT NOT NULL,
                reason TEXT NOT NULL, at_utc TEXT NOT NULL,
                PRIMARY KEY(ticket_id,revision),
                FOREIGN KEY(ticket_id,revision) REFERENCES vi_ticket_visit_proposals(ticket_id,revision))""")
            for table in ("vi_ticket_visit_proposals","vi_ticket_visit_bookings"):
                for action in ("UPDATE","DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Visit history is immutable'); END")

    @staticmethod
    def _head_visit(db,ticket_id):
        return db.execute("SELECT * FROM vi_ticket_visit_proposals WHERE ticket_id=? ORDER BY revision DESC LIMIT 1",(ticket_id,)).fetchone()

    def _matched(self,db,message_id,ticket_id):
        msg=self._inbox(db,_id(message_id))
        self._current_contact(db,msg)
        thread=db.execute("SELECT * FROM vi_threads WHERE thread_id=?",(msg["thread_id"],)).fetchone()
        if not thread or msg["ticket_id"]!=ticket_id or (thread["ticket_id"],thread["vendor_id"],thread["email"],thread["contact_revision"])!=(ticket_id,msg["vendor_id"],msg["sender"],msg["contact_revision"]):
            raise HTTPException(409,"The vendor evidence is not matched to this ticket and verified contact.")
        return msg

    @staticmethod
    def _time_value(start_at):
        try:
            value=datetime.fromisoformat(start_at)
            if value.tzinfo is None or value.utcoffset() is None or len(start_at)>40 or "T" not in start_at:
                raise ValueError
        except (TypeError,ValueError):
            raise HTTPException(422,"Specify a fictional appointment timestamp with an explicit time zone.") from None
        return start_at

    def propose(self,actor,ticket_id,*,message_id,expected_revision,start_at,scope,amount_cents,confirmed,reason):
        reason=self._confirm(confirmed,reason)
        start_at=self._time_value(start_at)
        if (scope is None)!=(amount_cents is None) or (amount_cents is not None and (type(amount_cents) is not int or not 0<=amount_cents<=1_000_000_000)):
            raise HTTPException(422,"Supply both scope and price or neither.")
        if scope is not None: scope=_private_review_text(scope,maxlen=1000)
        with self.tx() as db:
            self._staff(db,actor,"manager","recommend")
            msg=self._matched(db,message_id,ticket_id)
            if start_at not in (msg["body"] or ""):
                raise HTTPException(409,"The proposed time must match the verified fictional message exactly.")
            if scope is not None and scope not in (msg["body"] or ""):
                raise HTTPException(409,"The quoted scope must be present in the verified fictional message.")
            old=self._head_visit(db,ticket_id)
            replay=db.execute("SELECT * FROM vi_ticket_visit_proposals WHERE message_id=?",(message_id,)).fetchone()
            if replay:
                if (replay["ticket_id"],replay["start_at"],replay["scope"],replay["amount_cents"],replay["actor"])!=(ticket_id,start_at,scope,amount_cents,actor):
                    raise HTTPException(409,"A previous proposal cannot be overwritten.")
                return {"revision":replay["revision"],"status":"recorded","external_actions":False,"already_recorded":True}
            if (old["revision"] if old else 0)!=expected_revision:
                raise HTTPException(409,"Visit changed; review the current revision.")
            if old:
                # Cannot erase an existing priced scope by relabeling as a time-only change.
                previous=self._matched(db,old["message_id"],ticket_id)
                if (previous["vendor_id"],previous["sender"],previous["thread_id"])!=(msg["vendor_id"],msg["sender"],msg["thread_id"]):
                    raise HTTPException(409,"Reschedule must use the same independently verified vendor thread.")
                if old["scope"] is not None and scope is None:
                    raise HTTPException(409,"A prior priced scope cannot be dropped from a reschedule.")
            rev=expected_revision+1
            db.execute("INSERT INTO vi_ticket_visit_proposals VALUES(?,?,?,?,?,?,?,?,?)",(ticket_id,rev,message_id,start_at,scope,amount_cents,actor,reason,_now()))
            return {"revision":rev,"status":"proposed","external_actions":False,"already_recorded":False}

    def confirm(self,actor,ticket_id,*,revision,start_at,approval_revision,confirmed,reason):
        reason=self._confirm(confirmed,reason)
        start_at=self._time_value(start_at)
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            head=self._head_visit(db,ticket_id)
            if not head or head["revision"]!=revision or head["start_at"]!=start_at or head["actor"]==actor:
                raise HTTPException(409,"Confirm the current exact proposal with a separate authorized manager.")
            self._staff(db,head["actor"],"manager","recommend")
            msg=self._matched(db,head["message_id"],ticket_id)
            if head["scope"] is not None:
                if not approval_revision:
                    raise HTTPException(409,"A matching, currently approved scope and amount is required.")
                draft=db.execute("SELECT message_id FROM vi_drafts WHERE revision=?",(approval_revision,)).fetchone()
                if not draft: raise HTTPException(409,"Approval record not found.")
                quote=self._eligible(db,draft["message_id"],approval_revision)
                if (quote["ticket_id"],quote["vendor_id"],quote["recipient"],quote["scope"],quote["amount_cents"])!=(ticket_id,msg["vendor_id"],msg["sender"],head["scope"],head["amount_cents"]):
                    raise HTTPException(409,"Old or different scope/amount approval cannot authorize this simulated booking.")
            elif approval_revision is not None:
                raise HTTPException(422,"Time-only confirmation must not imply approval of cost or scope.")
            old=db.execute("SELECT * FROM vi_ticket_visit_bookings WHERE ticket_id=? AND revision=?",(ticket_id,revision)).fetchone()
            if old:
                if (old["actor"],old["approval_revision"])!=(actor,approval_revision):
                    raise HTTPException(409,"Booking already confirmed by a different decision.")
                return {"revision":revision,"status":"confirmed","simulated":True,"already_booked":True,"external_actions":False}
            db.execute("INSERT INTO vi_ticket_visit_bookings VALUES(?,?,?,?,?,?,?)",(ticket_id,revision,start_at,approval_revision,actor,reason,_now()))
            return {"revision":revision,"status":"confirmed","simulated":True,"already_booked":False,"external_actions":False}

    def view(self,ticket_id,actor,role):
        with self.tx() as db:
            self._staff(db,actor,role)
            proposals=[dict(x) for x in db.execute("SELECT * FROM vi_ticket_visit_proposals WHERE ticket_id=? ORDER BY revision",(ticket_id,))]
            bookings=[dict(x) for x in db.execute("SELECT * FROM vi_ticket_visit_bookings WHERE ticket_id=? ORDER BY revision",(ticket_id,))]
            confirmed={b["revision"] for b in bookings}
            rows=[]
            for p in proposals:
                status="confirmed" if p["revision"] in confirmed else "proposed"
                if p is not proposals[-1]: status="historical_"+status
                row={"revision":p["revision"],"start_at":p["start_at"],"status":status}
                if role=="manager": row|={"scope":p["scope"],"amount_cents":p["amount_cents"],"message_id":p["message_id"]}
                rows.append(row)
            return {"visits":rows,"booking_count":len(bookings),"simulated":True,"external_actions":False}
