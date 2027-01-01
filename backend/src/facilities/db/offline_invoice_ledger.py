"""Fictional full, partial and credit invoice reconciliation. Isolated ledger; no payment action.
Amounts come from a bounded synthetic document format, not model output or user guesses.
Legacy demo invoice records and actual budget summaries are not modified.
"""
from contextlib import closing
from datetime import datetime
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
import os, re, sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
from fastapi import HTTPException

from .offline_vendor_outbox import OfflineVendorOutbox
from .offline_vendor_intake import _pdf, _digest, _id, _text, _now
from . import invoice_audit_chain as audit

FIELD=re.compile(r"^([A-Za-z ]+):\s*(.+)$")
ITEM=re.compile(r"^Line: qty=([0-9]{1,6}); unit_cents=([0-9]{1,9})$")
NUMBER=re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$")
MAX_CENTS=1_000_000_000

def _number(value):
    if not isinstance(value,str) or not NUMBER.fullmatch(value):
        raise HTTPException(422,"Invalid fictional invoice number.")
    canonical=re.sub(r"[^A-Z0-9]","",value.upper())
    if not canonical:raise HTTPException(422,"Invalid fictional invoice number.")
    return canonical

def _int(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,10}",value) or int(value)>MAX_CENTS:
        raise HTTPException(422,"Document contains an invalid exact cents value.")
    return int(value)

def _fields(blob,kind):
    text=_pdf(blob,"evidence.pdf","application/pdf")
    if text is None:
        raise HTTPException(409,"The matched source is not a readable fictional PDF.")
    required={"Document type","Work order","Vendor ID","Scope code"}
    required|={"Quote total cents"} if kind=="quote" else {"Invoice number","Quote revision","Tax cents","Claimed total cents"}
    optional={"Billing type","Credit for invoice","Credit for revision","Cost classification"} if kind=="invoice" else set()
    fields={};items=[]
    for line in text.splitlines():
        line=line.strip()
        if line.startswith("Line:"):
            m=ITEM.fullmatch(line)
            if kind!="invoice" or not m:raise HTTPException(422,"Invalid invoice item.")
            qty,unit=map(int,m.groups())
            if qty<=0 or qty*unit>MAX_CENTS or len(items)>=100:
                raise HTTPException(422,"Item exceeds the fictional arithmetic limit.")
            items.append((qty,unit));continue
        m=FIELD.fullmatch(line)
        if m and m.group(1) in required|optional:
            name,val=m.groups()
            if name in fields:raise HTTPException(422,"Duplicate document field.")
            fields[name]=val.strip()
    if not required<=set(fields) or fields["Document type"]!=kind or fields["Scope code"] not in {"diagnostic_only","review_only"}:
        raise HTTPException(422,"Document does not contain the complete supported fictional source format.")
    _id(fields["Work order"]);_id(fields["Vendor ID"])
    if kind=="quote":
        fields["cents"]=_int(fields["Quote total cents"])
        if fields["cents"]<=0:raise HTTPException(422,"Quote must have a positive amount.")
    else:
        if not items:raise HTTPException(422,"At least one exact invoice line is required.")
        fields["number"]=_number(fields["Invoice number"])
        rev=fields["Quote revision"]
        if not re.fullmatch(r"[0-9a-f]{64}",rev):raise HTTPException(422,"Exact quote revision is required.")
        fields["tax"]=_int(fields["Tax cents"]);fields["claimed"]=_int(fields["Claimed total cents"])
        fields["computed"]=sum(q*u for q,u in items)+fields["tax"]
        if fields["computed"]>MAX_CENTS or fields["claimed"]<=0:raise HTTPException(422,"Invalid invoice total.")
        fields["items"]=items
        billing=fields.get("Billing type","full")
        credit_fields={"Credit for invoice","Credit for revision"} & set(fields)
        if billing not in {"full","partial","credit"} or (billing=="credit" and credit_fields!={"Credit for invoice","Credit for revision"}) or (billing!="credit" and credit_fields):
            raise HTTPException(422,"Use a supported billing type and exact credit reference only for credits.")
        classification=fields.get("Cost classification")
        if classification not in {None,"review_required"} or (billing=="credit" and classification is not None):
            raise HTTPException(422,"Unsupported cost classification; credits inherit the original posted category.")
        fields["finance_required"]=classification=="review_required"
        fields["billing"]=billing
        fields["credit_key"]=None
        fields["credit_revision"]=None
        if billing=="credit":
            fields["credit_key"]=_digest([fields["Vendor ID"],_number(fields["Credit for invoice"])])
            fields["credit_revision"]=fields["Credit for revision"]
            if not re.fullmatch(r"[0-9a-f]{64}",fields["credit_revision"]):
                raise HTTPException(422,"The exact posted invoice revision is required for a credit.")
    return fields


class OfflineInvoiceLedger(OfflineVendorOutbox):
    def __init__(self,access_path,graph,*,clock=None):
        super().__init__(access_path,clock=clock)
        self.graph=graph
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_versions(
                invoice_key TEXT NOT NULL, version INTEGER NOT NULL, revision TEXT NOT NULL UNIQUE,
                message_id TEXT NOT NULL UNIQUE REFERENCES vi_inbox(message_id), number TEXT NOT NULL, vendor_id TEXT NOT NULL,
                ticket_id TEXT NOT NULL, quote_message_id TEXT NOT NULL REFERENCES vi_inbox(message_id),
                quote_revision TEXT NOT NULL REFERENCES vi_drafts(revision), document_sha TEXT NOT NULL,
                scope_code TEXT NOT NULL, claimed_cents INTEGER NOT NULL, computed_cents INTEGER NOT NULL,
                quote_cents INTEGER NOT NULL, hold_reason TEXT, actor TEXT NOT NULL, at_utc TEXT NOT NULL,
                PRIMARY KEY(invoice_key,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_reviews(
                revision TEXT NOT NULL REFERENCES vi_invoice_versions(revision), action TEXT NOT NULL CHECK(action IN ('recommend','approve','request_correction')),
                actor TEXT NOT NULL, reason TEXT NOT NULL, report_id TEXT, report_digest TEXT, at_utc TEXT NOT NULL,
                PRIMARY KEY(revision,action))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_commitments(
                quote_revision TEXT PRIMARY KEY REFERENCES vi_drafts(revision), ticket_id TEXT NOT NULL UNIQUE, cents INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_postings(
                invoice_key TEXT PRIMARY KEY, revision TEXT NOT NULL UNIQUE REFERENCES vi_invoice_versions(revision),
                quote_revision TEXT NOT NULL UNIQUE REFERENCES vi_drafts(revision), ticket_id TEXT NOT NULL UNIQUE,
                cents INTEGER NOT NULL, report_id TEXT NOT NULL, report_digest TEXT NOT NULL, actor TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_allocation_metadata(
                revision TEXT PRIMARY KEY REFERENCES vi_invoice_versions(revision),
                billing TEXT NOT NULL CHECK(billing IN ('partial','credit')),
                credit_key TEXT, credit_revision TEXT,
                CHECK((billing='partial' AND credit_key IS NULL AND credit_revision IS NULL)
                   OR (billing='credit' AND credit_key IS NOT NULL AND credit_revision IS NOT NULL)))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_allocated_postings(
                invoice_key TEXT PRIMARY KEY, revision TEXT NOT NULL UNIQUE REFERENCES vi_invoice_versions(revision),
                quote_revision TEXT NOT NULL REFERENCES vi_drafts(revision), ticket_id TEXT NOT NULL,
                billing TEXT NOT NULL CHECK(billing IN ('partial','credit')),
                cents INTEGER NOT NULL CHECK(cents>0), credit_key TEXT, credit_revision TEXT,
                report_id TEXT NOT NULL, report_digest TEXT NOT NULL, actor TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_finance_requests(
                revision TEXT PRIMARY KEY REFERENCES vi_invoice_versions(revision), actor TEXT NOT NULL,
                reason TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_finance_decisions(
                revision TEXT PRIMARY KEY REFERENCES vi_invoice_versions(revision), category TEXT NOT NULL CHECK(category IN ('CapEx','OpEx')),
                actor TEXT NOT NULL, reason TEXT NOT NULL, report_digest TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_finance_postings(
                revision TEXT PRIMARY KEY REFERENCES vi_invoice_versions(revision), category TEXT NOT NULL CHECK(category IN ('CapEx','OpEx')),
                cents INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_invoice_followups(
                quote_revision TEXT PRIMARY KEY REFERENCES vi_drafts(revision), ticket_id TEXT NOT NULL UNIQUE,
                vendor_id TEXT NOT NULL, report_id TEXT NOT NULL, report_digest TEXT NOT NULL,
                quote_cents INTEGER NOT NULL, actor TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            # Preserve original rows and decisions; correction must add a new exact version.
            for name in ("vi_invoice_versions","vi_invoice_reviews","vi_invoice_commitments","vi_invoice_postings",
                         "vi_invoice_allocation_metadata","vi_invoice_allocated_postings","vi_invoice_finance_requests",
                         "vi_invoice_finance_decisions","vi_invoice_finance_postings","vi_invoice_followups"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_no_update BEFORE UPDATE ON {name} BEGIN SELECT RAISE(ABORT,'Invoice evidence is append-only'); END")
                db.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_no_delete BEFORE DELETE ON {name} BEGIN SELECT RAISE(ABORT,'Invoice evidence is append-only'); END")
            audit.create(db)

    @staticmethod
    def _head_invoice(db,key):
        return db.execute("SELECT * FROM vi_invoice_versions WHERE invoice_key=? ORDER BY version DESC LIMIT 1",(key,)).fetchone()

    @staticmethod
    def _invoice_decisions(db,revision):
        return {r["action"]:r for r in db.execute("SELECT * FROM vi_invoice_reviews WHERE revision=?",(revision,))}

    @staticmethod
    def _source(db,message_id):
        m=OfflineVendorOutbox._inbox(db,message_id)
        if not m["document"] or sha256(m["document"]).hexdigest()!=m["document_sha"]:
            raise HTTPException(409,"A verified matching source PDF is required.")
        return m

    @staticmethod
    def _billing(db,revision):
        meta=db.execute("SELECT billing,credit_key,credit_revision FROM vi_invoice_allocation_metadata WHERE revision=?",(revision,)).fetchone()
        return tuple(meta) if meta else ("full",None,None)

    @staticmethod
    def _revision(key,version,message_id,document_sha,quote_revision,claimed,computed,quote_cents,scope,meta):
        payload=[key,version,message_id,document_sha,quote_revision,claimed,computed,quote_cents,scope]
        # Preserve the historic digest of full-invoice records.
        if meta[0]!="full":payload+=list(meta)
        return _digest(payload)

    @staticmethod
    def _posting(db,key):
        row=db.execute("SELECT *, 'full' AS billing FROM vi_invoice_postings WHERE invoice_key=?",(key,)).fetchone()
        return row or db.execute("SELECT * FROM vi_invoice_allocated_postings WHERE invoice_key=?",(key,)).fetchone()

    @staticmethod
    def _gross(db,quote_revision):
        return sum(db.execute(query,(quote_revision,)).fetchone()[0] for query in (
            "SELECT COALESCE(SUM(cents),0) FROM vi_invoice_postings WHERE quote_revision=?",
            "SELECT COALESCE(SUM(cents),0) FROM vi_invoice_allocated_postings WHERE quote_revision=? AND billing='partial'"))

    def _allocation_hold(self,db,*,quote_revision,ticket_id,quote_cents,claimed,meta):
        billing,credit_key,credit_revision=meta
        full=db.execute("SELECT 1 FROM vi_invoice_postings WHERE ticket_id=?",(ticket_id,)).fetchone()
        gross=self._gross(db,quote_revision)
        if billing=="full":
            return "work_order_already_posted" if gross or full else None
        if billing=="partial":
            if full:return "work_order_already_posted"
            return "allocation_exceeds_quote" if gross+claimed>quote_cents else None
        original=self._posting(db,credit_key)
        if (not original or original["billing"] not in {"full","partial"} or original["revision"]!=credit_revision
                or original["quote_revision"]!=quote_revision or original["ticket_id"]!=ticket_id):
            return "credit_target_missing"
        credited=db.execute("SELECT COALESCE(SUM(cents),0) FROM vi_invoice_allocated_postings WHERE billing='credit' AND credit_key=? AND credit_revision=?",
                            (credit_key,credit_revision)).fetchone()[0]
        if credited+claimed>original["cents"]:return "credit_exceeds_original"
        return None

    def _quote(self,db,revision):
        draft=db.execute("SELECT * FROM vi_drafts WHERE revision=?",(revision,)).fetchone()
        if not draft:raise HTTPException(409,"No exact approved quote is linked.")
        # Current reviewed quote and vendor contact are checked at every later gate.
        head=self._eligible(db,draft["message_id"],revision)
        quote=self._source(db,head["message_id"]);q=_fields(quote["document"],"quote")
        if (q["cents"]!=head["amount_cents"] or q["Work order"]!=head["ticket_id"]
            or q["Vendor ID"]!=head["vendor_id"] or quote["document_sha"]!=head["document_sha"]):
            raise HTTPException(409,"Approved quote fields do not match the source document.")
        return head,q

    def _legacy_conflict(self,ticket):
        # Legacy demo invoices must never be double-counted in this parallel fictional ledger.
        path=Path(os.environ["FACILITIES_INVOICE_DB"])
        if not path.is_file():return False
        with closing(connect_sqlite(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='invoices'").fetchone():return False
            return bool(db.execute("SELECT 1 FROM invoices WHERE work_order=?",(ticket,)).fetchone())

    def _report(self,row):
        """Read the actual immutable verified report from existing Layout B record storage."""
        import invoice_ledger
        path=Path(os.environ["FACILITIES_INVOICE_DB"])
        if not path.is_file():return None
        try:
            with closing(connect_sqlite(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
                db.row_factory=sqlite3.Row
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='portal_service_reports'").fetchone():return None
                report=invoice_ledger._verified_report(db,self.graph,row["ticket_id"])
        except sqlite3.Error:
            raise HTTPException(409,"Verified work evidence is unavailable.") from None
        if not report or report["scope"]!=row["scope_code"] or not report["verified_by"] or report["verified_by"]==report["submitted_by"]:
            return None
        # The digest locks the report identifier, exact approved work revision and verification evidence.
        return {"report_id":report["report_id"],"digest":_digest(report),"submitted_at":report["submitted_at"],
                "verified_by":report["verified_by"],"approved_revision":report["approved_revision"]}

    def register(self,actor,*,message_id,expected_revision,confirmed,reason):
        message_id=_id(message_id);reason=self._confirm(confirmed,reason)
        with self.tx() as db:
            self._staff(db,actor,"manager","recommend")
            msg=self._source(db,message_id);self._current_contact(db,msg);inv=_fields(msg["document"],"invoice")
            head,q=self._quote(db,inv["Quote revision"])
            if (msg["ticket_id"]!=head["ticket_id"] or msg["vendor_id"]!=head["vendor_id"]
                    or inv["Work order"]!=head["ticket_id"] or inv["Vendor ID"]!=head["vendor_id"]
                    or inv["Scope code"]!=q["Scope code"]):
                raise HTTPException(409,"Invoice, source vendor, work order, scope and approved quote must match.")
            if self._legacy_conflict(head["ticket_id"]):
                raise HTTPException(409,"This ticket already has a legacy ledger entry; reconcile it before any separate posting.")
            key=_digest([head["vendor_id"],inv["number"]])
            prior=self._head_invoice(db,key)
            if prior and prior["message_id"]==message_id:
                return {"invoice_key":key,"revision":prior["revision"],"already_registered":True,"external_actions":False}
            meta=(inv["billing"],inv["credit_key"],inv["credit_revision"])
            if prior and (prior["revision"]!=expected_revision or prior["quote_revision"]!=head["revision"] or
                          self._billing(db,prior["revision"])!=meta or
                          "request_correction" not in self._invoice_decisions(db,prior["revision"]) or
                          self._posting(db,key)):
                raise HTTPException(409,"Invoice number already exists. Preserve the original; request correction with the exact revision.")
            if not prior and expected_revision is not None:raise HTTPException(409,"Invoice revision does not exist.")
            reason_hold=None
            if inv["computed"]!=inv["claimed"]:reason_hold="arithmetic_mismatch"
            elif meta[0]=="full" and inv["claimed"]!=head["amount_cents"]:reason_hold="quote_mismatch"
            # Different but near invoice numbers on the same work order require human reconciliation.
            near=any(SequenceMatcher(None,inv["number"],r["number"]).ratio()>=.86 for r in db.execute(
                "SELECT DISTINCT number FROM vi_invoice_versions WHERE vendor_id=? AND ticket_id=? AND invoice_key<>?",
                (head["vendor_id"],head["ticket_id"],key)))
            if near:reason_hold="near_duplicate"
            allocation_hold=self._allocation_hold(db,quote_revision=head["revision"],ticket_id=head["ticket_id"],
                                                  quote_cents=head["amount_cents"],claimed=inv["claimed"],meta=meta)
            if allocation_hold:reason_hold=allocation_hold
            commitment=db.execute("SELECT * FROM vi_invoice_commitments WHERE ticket_id=?",(head["ticket_id"],)).fetchone()
            if commitment and commitment["quote_revision"]!=head["revision"]:
                raise HTTPException(409,"A different fictional commitment already exists. Manual reconciliation is required.")
            if not commitment:
                db.execute("INSERT INTO vi_invoice_commitments VALUES(?,?,?)",(head["revision"],head["ticket_id"],head["amount_cents"]))
            version=prior["version"]+1 if prior else 1
            revision=self._revision(key,version,message_id,msg["document_sha"],head["revision"],inv["claimed"],inv["computed"],head["amount_cents"],inv["Scope code"],meta)
            db.execute("INSERT INTO vi_invoice_versions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (key,version,revision,message_id,inv["number"],head["vendor_id"],head["ticket_id"],head["message_id"],
                        head["revision"],msg["document_sha"],inv["Scope code"],inv["claimed"],inv["computed"],head["amount_cents"],
                        reason_hold,actor,_now()))
            if meta[0]!="full":
                db.execute("INSERT INTO vi_invoice_allocation_metadata VALUES(?,?,?,?)",(revision,*meta))
            if inv["finance_required"] or (prior and db.execute("SELECT 1 FROM vi_invoice_finance_requests WHERE revision=?",(prior["revision"],)).fetchone()):
                self._finance_request(db,revision,actor,"Classification review is required for this exact source version.")
            audit.append(db,actor,"register_invoice",revision,{"invoice_key":key,"message_id":message_id,"document_sha":msg["document_sha"],
                         "quote_revision":head["revision"],"claimed_cents":inv["claimed"],"computed_cents":inv["computed"],"hold_reason":reason_hold,
                         "billing":meta[0],"credit_key":meta[1],"credit_revision":meta[2]})
            return {"invoice_key":key,"revision":revision,"version":version,"hold_reason":reason_hold,"external_actions":False}

    def _current(self,db,key,revision):
        row=self._head_invoice(db,key)
        if not row or row["revision"]!=revision:raise HTTPException(409,"Invoice changed; reopen the latest exact version.")
        msg=self._source(db,row["message_id"]);self._current_contact(db,msg)
        inv=_fields(msg["document"],"invoice");head,q=self._quote(db,row["quote_revision"])
        meta=(inv["billing"],inv["credit_key"],inv["credit_revision"])
        expected=self._revision(key,row["version"],row["message_id"],msg["document_sha"],head["revision"],inv["claimed"],inv["computed"],head["amount_cents"],inv["Scope code"],meta)
        if (meta!=self._billing(db,revision) or expected!=revision or row["document_sha"]!=msg["document_sha"] or row["ticket_id"]!=head["ticket_id"]
                or row["vendor_id"]!=head["vendor_id"] or row["claimed_cents"]!=inv["claimed"]
                or row["computed_cents"]!=inv["computed"] or row["scope_code"]!=q["Scope code"]
                or row["scope_code"]!=inv["Scope code"] or row["quote_cents"]!=head["amount_cents"]
                or row["number"]!=inv["number"] or row["quote_message_id"]!=head["message_id"]
                or msg["ticket_id"]!=row["ticket_id"] or msg["vendor_id"]!=row["vendor_id"]):
            raise HTTPException(409,"Invoice evidence or approved amount failed integrity verification.")
        if self._legacy_conflict(row["ticket_id"]):
            raise HTTPException(409,"A legacy ledger record exists; reconcile before posting.")
        return row

    def _verified_work(self,db,row):
        meta=self._billing(db,row["revision"])
        if row["hold_reason"] or row["claimed_cents"]!=row["computed_cents"] or (meta[0]=="full" and row["claimed_cents"]!=row["quote_cents"]):
            raise HTTPException(409,"Only a valid, reconciled invoice can proceed.")
        hold=self._allocation_hold(db,quote_revision=row["quote_revision"],ticket_id=row["ticket_id"],
                                   quote_cents=row["quote_cents"],claimed=row["claimed_cents"],meta=meta)
        if hold:raise HTTPException(409,"Current allocation or credit limit blocks posting: "+hold)
        report=self._report(row)
        if not report:raise HTTPException(409,"Verified service report for the exact approved scope is required.")
        approval=db.execute("SELECT at_utc FROM vi_decisions WHERE revision=? AND action='approve'",(row["quote_revision"],)).fetchone()
        if not approval or datetime.fromisoformat(report["submitted_at"])<datetime.fromisoformat(approval["at_utc"]).replace(microsecond=0):
            raise HTTPException(409,"Work evidence must follow recorded quote approval.")
        return report

    def review(self,actor,*,invoice_key,revision,action,confirmed,reason):
        key,revision=_id(invoice_key),_id(revision);reason=self._confirm(confirmed,reason)
        if action not in {"recommend","approve","request_correction"}:raise HTTPException(422,"Invalid invoice decision.")
        with self.tx() as db:
            self._staff(db,actor,"manager","recommend" if action=="recommend" else "approve")
            row=self._current(db,key,revision);votes=self._invoice_decisions(db,revision)
            if self._posting(db,key):
                raise HTTPException(409,"Posted fictional invoice is immutable.")
            if action=="request_correction":
                current_hold=self._allocation_hold(db,quote_revision=row["quote_revision"],ticket_id=row["ticket_id"],
                       quote_cents=row["quote_cents"],claimed=row["claimed_cents"],meta=self._billing(db,revision))
                if (row["hold_reason"] not in {"arithmetic_mismatch","quote_mismatch","allocation_exceeds_quote","credit_exceeds_original"} and
                    current_hold not in {"allocation_exceeds_quote","credit_exceeds_original"}):
                    raise HTTPException(409,"Only a mismatch can request correction here.")
                report=None
            else:
                report=self._verified_work(db,row)
                if "request_correction" in votes:raise HTTPException(409,"A corrected invoice version is required.")
                if action=="approve":
                    rec=votes.get("recommend")
                    if not rec or rec["actor"]==actor or rec["report_id"]!=report["report_id"] or rec["report_digest"]!=report["digest"]:
                        raise HTTPException(409,"A separate current recommendation on the exact invoice and verified service report is required.")
                    self._staff(db,rec["actor"],"manager","recommend")
            earlier=votes.get(action)
            if earlier:
                if earlier["actor"]!=actor or earlier["reason"]!=reason:raise HTTPException(409,"A prior exact decision cannot be overwritten.")
                return {"revision":revision,"action":action,"already_recorded":True,"external_actions":False}
            db.execute("INSERT INTO vi_invoice_reviews VALUES(?,?,?,?,?,?,?)",
                       (revision,action,actor,reason,report["report_id"] if report else None,report["digest"] if report else None,_now()))
            audit.append(db,actor,action,revision,{"invoice_key":key,"report_id":report["report_id"] if report else None,"reason":reason})
            return {"invoice_key":key,"revision":revision,"action":action,"external_actions":False}

    def post(self,actor,*,invoice_key,revision,confirmed,reason):
        key,revision=_id(invoice_key),_id(revision);reason=self._confirm(confirmed,reason)
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            if audit.verify(db)["status"]=="integrity_failure":
                raise HTTPException(409,"Invoice audit chain failed integrity validation.")
            existing=self._posting(db,key)
            if existing:
                if existing["revision"]!=revision:raise HTTPException(409,"Original simulated posting retained.")
                return {"invoice_key":key,"revision":revision,"already_posted":True,"simulated_posted_cents":-existing["cents"] if existing["billing"]=="credit" else existing["cents"],"external_actions":False}
            row=self._current(db,key,revision);report=self._verified_work(db,row);votes=self._invoice_decisions(db,revision)
            if set(votes)!={"approve","recommend"} or votes["approve"]["actor"]==votes["recommend"]["actor"]:
                raise HTTPException(409,"Separate invoice recommendation and approval must precede posting.")
            for action,vote in votes.items():
                self._staff(db,vote["actor"],"manager",action)
                if (vote["report_id"],vote["report_digest"])!=(report["report_id"],report["digest"]):
                    raise HTTPException(409,"Verified report changed; fresh invoice review required.")
            meta=self._billing(db,revision)
            billing,credit_key,credit_revision=meta
            category=self._posting_category(db,row,report)
            # All allocation limits are checked again inside this same immediate transaction.
            signed=-row["claimed_cents"] if billing=="credit" else row["claimed_cents"]
            if billing=="full":
                db.execute("INSERT INTO vi_invoice_postings VALUES(?,?,?,?,?,?,?,?,?)",
                           (key,revision,row["quote_revision"],row["ticket_id"],row["claimed_cents"],report["report_id"],report["digest"],actor,_now()))
            else:
                db.execute("INSERT INTO vi_invoice_allocated_postings VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (key,revision,row["quote_revision"],row["ticket_id"],billing,row["claimed_cents"],credit_key,credit_revision,
                            report["report_id"],report["digest"],actor,_now()))
            if category:
                db.execute("INSERT INTO vi_invoice_finance_postings VALUES(?,?,?)",(revision,category,signed))
            checkpoint=audit.append(db,actor,"simulated_post",revision,{"invoice_key":key,"quote_revision":row["quote_revision"],
                                    "report_id":report["report_id"],"cents":signed,"billing":billing,"credit_key":credit_key,"credit_revision":credit_revision,"category":category,"reason":reason})
            return {"invoice_key":key,"revision":revision,"simulated_posted_cents":signed,"commitment_released_cents":max(0,signed),
                    "checkpoint":checkpoint,"external_actions":False}

    def list_invoices(self,actor):
        with self.tx() as db:
            self._staff(db,actor,"manager")
            rows=[]
            for key, in db.execute("SELECT DISTINCT invoice_key FROM vi_invoice_versions ORDER BY invoice_key"):
                row=self._head_invoice(db,key);data=dict(row);votes=self._invoice_decisions(db,row["revision"])
                posted=self._posting(db,key)
                billing,credit_key,credit_revision=self._billing(db,row["revision"])
                data.update(billing=billing,credit_key=credit_key,credit_revision=credit_revision,
                            gross_allocated_cents=self._gross(db,row["quote_revision"]),
                            remaining_authorized_cents=max(0,row["quote_cents"]-self._gross(db,row["quote_revision"])))
                status="simulated_posted" if posted else ("correction_requested" if "request_correction" in votes else
                  row["hold_reason"] or ("approved_unposted" if "approve" in votes else "recommended" if "recommend" in votes else "pending_review"))
                if not posted and status in {"pending_review","recommended","approved_unposted"}:
                    hold=self._allocation_hold(db,quote_revision=row["quote_revision"],ticket_id=row["ticket_id"],
                        quote_cents=row["quote_cents"],claimed=row["claimed_cents"],meta=(billing,credit_key,credit_revision))
                    if hold:status=hold
                    else:
                        try:self._verified_work(db,self._current(db,key,row["revision"]))
                        except HTTPException as exc:
                            status="hold_evidence";data["evidence_reason"]=str(exc.detail)
                data["finance"]=self._finance_status(db,row,posted=posted)
                data["status"]=status;data["external_actions"]=False;rows.append(data)
            gross=db.execute("SELECT COALESCE(SUM(cents),0) FROM vi_invoice_postings").fetchone()[0]+db.execute(
                "SELECT COALESCE(SUM(cents),0) FROM vi_invoice_allocated_postings WHERE billing='partial'").fetchone()[0]
            credits=db.execute("SELECT COALESCE(SUM(cents),0) FROM vi_invoice_allocated_postings WHERE billing='credit'").fetchone()[0]
            committed=sum(max(0,c["cents"]-self._gross(db,c["quote_revision"])) for c in db.execute("SELECT * FROM vi_invoice_commitments"))
            state=audit.verify(db)
            categories={r["category"]:r["cents"] for r in db.execute("SELECT category,SUM(cents) AS cents FROM vi_invoice_finance_postings GROUP BY category")}
            return {"invoices":rows,"classified_net_cents":categories,"unclassified_net_cents":gross-credits-sum(categories.values()),"simulated_committed_cents":committed,"simulated_posted_cents":gross-credits,
                    "simulated_gross_cents":gross,"simulated_credit_cents":credits,
                    "audit":state,"delivery":"offline_fictional_accounting","external_actions":False}

    @staticmethod
    def _finance_staff(db,actor):
        if not db.execute("""SELECT 1 FROM finance_reviewers JOIN user_access USING(username)
                            WHERE username=? AND role='employee' AND active=1""",(actor,)).fetchone():
            raise HTTPException(403,"Independent active Finance review permission is required.")

    def _finance_request(self,db,revision,actor,reason):
        if db.execute("INSERT OR IGNORE INTO vi_invoice_finance_requests VALUES(?,?,?,?)",
                      (revision,actor,reason,_now())).rowcount:
            audit.append(db,actor,"request_finance_classification",revision,{"reason":reason})

    def request_finance(self,actor,*,invoice_key,revision,confirmed,reason):
        reason=self._confirm(confirmed,reason)
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            row=self._current(db,invoice_key,revision)
            if self._posting(db,invoice_key) or self._billing(db,revision)[0]=="credit":
                raise HTTPException(409,"Posted records are immutable; credits inherit the original category.")
            self._finance_request(db,revision,actor,reason)
            return {"revision":revision,"finance_status":"review_required","external_actions":False}

    def _finance_status(self,db,row,posted=None):
        revision=row["revision"]
        if posted:
            c=db.execute("SELECT category FROM vi_invoice_finance_postings WHERE revision=?",(revision,)).fetchone()
            return {"status":"classified" if c else "unclassified","category":c[0] if c else None}
        billing,_,credit_revision=self._billing(db,revision)
        if billing=="credit":
            c=db.execute("SELECT category FROM vi_invoice_finance_postings WHERE revision=?",(credit_revision,)).fetchone()
            return {"status":"inherited" if c else "unclassified","category":c[0] if c else None}
        request=db.execute("SELECT 1 FROM vi_invoice_finance_requests WHERE revision=?",(revision,)).fetchone()
        decision=db.execute("SELECT * FROM vi_invoice_finance_decisions WHERE revision=?",(revision,)).fetchone()
        if not request:
            return {"status":"unclassified","category":None}
        if not decision:return {"status":"review_required","category":None}
        try:
            self._finance_staff(db,decision["actor"])
            report=self._report(row)
            if not report or report["digest"]!=decision["report_digest"]:
                return {"status":"review_stale","category":None}
        except HTTPException:return {"status":"review_stale","category":None}
        return {"status":"confirmed","category":decision["category"],"reviewed_by":decision["actor"]}

    def _posting_category(self,db,row,report):
        source=self._source(db,row["message_id"])
        inv=_fields(source["document"],"invoice")
        result=self._finance_status(db,row)
        if inv["finance_required"] and result["status"]=="unclassified":
            raise HTTPException(409,"Source requires Finance classification.")
        if result["status"] in {"review_required","review_stale"}:
            raise HTTPException(409,"Finance must independently confirm this exact invoice category before posting.")
        return result["category"]

    def _finance_row(self,db,key,revision):
        row=self._current(db,key,revision)
        if not db.execute("SELECT 1 FROM vi_invoice_finance_requests WHERE revision=?",(revision,)).fetchone() or self._posting(db,key):
            raise HTTPException(409,"No pending classification request for this exact invoice.")
        return row

    def finance_queue(self,actor):
        with self.tx() as db:
            self._finance_staff(db,actor)
            result=[]
            for key,rev in db.execute("""SELECT v.invoice_key,v.revision FROM vi_invoice_versions v
                JOIN vi_invoice_finance_requests f USING(revision) ORDER BY v.at_utc"""):
                try:
                    row=self._finance_row(db,key,rev)
                    self._verified_work(db,row)
                except HTTPException:continue
                if self._finance_status(db,row)["status"]!="review_required":continue
                result.append({k:row[k] for k in ("invoice_key","revision","number","ticket_id","vendor_id","claimed_cents","quote_cents","scope_code","document_sha")})
            return {"requests":result,"external_actions":False}

    def finance_source(self,actor,*,invoice_key,revision,source_kind):
        with self.tx() as db:
            self._finance_staff(db,actor)
            row=self._finance_row(db,invoice_key,revision)
            self._verified_work(db,row)
            source=row["message_id"] if source_kind=="invoice" else row["quote_message_id"]
            return self._source(db,source)["document"]

    def classify_finance(self,actor,*,invoice_key,revision,category,confirmed,reason):
        reason=self._confirm(confirmed,reason)
        if category not in {"CapEx","OpEx"}:raise HTTPException(422,"Choose CapEx or OpEx.")
        with self.tx() as db:
            self._finance_staff(db,actor)
            row=self._finance_row(db,invoice_key,revision)
            report=self._verified_work(db,row)
            earlier=db.execute("SELECT * FROM vi_invoice_finance_decisions WHERE revision=?",(revision,)).fetchone()
            if earlier:
                if (earlier["actor"],earlier["category"],earlier["reason"],earlier["report_digest"])!=(actor,category,reason,report["digest"]):
                    raise HTTPException(409,"The original Finance decision is immutable.")
                return {"revision":revision,"category":category,"already_recorded":True,"external_actions":False}
            db.execute("INSERT INTO vi_invoice_finance_decisions VALUES(?,?,?,?,?,?)",
                       (revision,category,actor,reason,report["digest"],_now()))
            audit.append(db,actor,"finance_classification",revision,{"category":category,"report_digest":report["digest"],"reason":reason})
            return {"revision":revision,"category":category,"external_actions":False}

    def _historical_quote_for_followup(self,db,draft):
        """Read the exact approved historical scope, without treating expiry as permission to send or post."""
        head=self._head(db,draft["message_id"])
        if not head or head["revision"]!=draft["revision"]:
            raise HTTPException(409,"Approved quote changed.")
        msg=self._source(db,head["message_id"])
        q=_fields(msg["document"],"quote")
        computed=_digest([head["message_id"],head["version"],head["document_sha"],head["ticket_id"],head["vendor_id"],
                          head["recipient"],head["contact_revision"],head["scope"],head["amount_cents"]])
        if (computed!=head["revision"] or msg["document_sha"]!=head["document_sha"] or
            (msg["ticket_id"],msg["vendor_id"])!=(head["ticket_id"],head["vendor_id"]) or
            (q["Work order"],q["Vendor ID"],q["cents"])!=(head["ticket_id"],head["vendor_id"],head["amount_cents"])):
            raise HTTPException(409,"Historical quote evidence differs.")
        votes={r["action"]:r for r in db.execute("SELECT * FROM vi_decisions WHERE revision=?",(head["revision"],))}
        if set(votes)!={"recommend","approve"} or votes["recommend"]["actor"]==votes["approve"]["actor"]:
            raise HTTPException(409,"Separate historical approvals are required.")
        if db.execute("SELECT 1 FROM vi_revocations WHERE revision=?",(head["revision"],)).fetchone():
            raise HTTPException(409,"Revoked quote requires separate reconciliation.")
        return head,q,votes["approve"]["at_utc"]

    def refresh_followups(self,actor,*,confirmed,reason):
        """Reconcile verified approved fictional work into durable invoice follow-up records."""
        reason=self._confirm(confirmed,reason)
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            created=[]
            candidates={}
            for draft in db.execute("""SELECT d.* FROM vi_drafts d JOIN vi_decisions v ON d.revision=v.revision
                                        WHERE v.action='approve' ORDER BY d.at_utc""").fetchall():
                try:
                    head,q,approved_at=self._historical_quote_for_followup(db,draft)
                    if self._legacy_conflict(head["ticket_id"]):continue
                    report=self._report({"ticket_id":head["ticket_id"],"scope_code":q["Scope code"]})
                    if not report or datetime.fromisoformat(report["submitted_at"])<datetime.fromisoformat(approved_at).replace(microsecond=0):continue
                except (HTTPException,ValueError,TypeError):continue
                candidates.setdefault(head["ticket_id"],[]).append((head,report))
            held=[]
            for ticket_id,choices in candidates.items():
                if len(choices)!=1:
                    held.append(ticket_id)
                    continue
                head,report=choices[0]
                prior=db.execute("SELECT * FROM vi_invoice_followups WHERE ticket_id=?",(head["ticket_id"],)).fetchone()
                commitment=db.execute("SELECT * FROM vi_invoice_commitments WHERE ticket_id=?",(head["ticket_id"],)).fetchone()
                if prior or (commitment and commitment["quote_revision"]!=head["revision"]):continue
                if not commitment:
                    db.execute("INSERT INTO vi_invoice_commitments VALUES(?,?,?)",(head["revision"],head["ticket_id"],head["amount_cents"]))
                db.execute("INSERT INTO vi_invoice_followups VALUES(?,?,?,?,?,?,?,?)",
                           (head["revision"],head["ticket_id"],head["vendor_id"],report["report_id"],report["digest"],
                            head["amount_cents"],actor,_now()))
                audit.append(db,actor,"invoice_followup_registered",head["revision"],{"ticket_id":head["ticket_id"],
                             "report_id":report["report_id"],"cents":head["amount_cents"],"reason":reason})
                created.append(head["ticket_id"])
            return {"created":created,"ambiguous_tickets_held":held,"external_actions":False}

    def followups(self,actor):
        with self.tx() as db:
            self._staff(db,actor,"manager")
            result=[]
            for r in db.execute("SELECT * FROM vi_invoice_followups ORDER BY at_utc").fetchall():
                row=dict(r)
                gross=self._gross(db,row["quote_revision"])
                invoice_count=db.execute("""SELECT COUNT(DISTINCT v.invoice_key) FROM vi_invoice_versions v
                    LEFT JOIN vi_invoice_allocation_metadata a USING(revision)
                    WHERE quote_revision=? AND COALESCE(a.billing,'full')!='credit'""",(row["quote_revision"],)).fetchone()[0]
                received=False
                if not invoice_count:
                    for msg in db.execute("SELECT * FROM vi_inbox WHERE ticket_id=? AND vendor_id=? AND status='pending_review'",
                                          (row["ticket_id"],row["vendor_id"])):
                        try:
                            src=self._source(db,msg["message_id"]);inv=_fields(src["document"],"invoice")
                            if inv["Quote revision"]==row["quote_revision"] and inv["billing"]!="credit" and inv["Work order"]==row["ticket_id"] and inv["Vendor ID"]==row["vendor_id"]:
                                received=True;break
                        except HTTPException:continue
                row.update(gross_allocated_cents=gross,remaining_cents=max(0,row["quote_cents"]-gross),
                           status="fully_invoiced_simulated" if gross>=row["quote_cents"] else
                           ("invoice_pending_review_or_balance" if invoice_count else "invoice_received_unregistered" if received else "invoice_missing"))
                try:
                    _,q=self._quote(db,row["quote_revision"])
                    report=self._report({"ticket_id":row["ticket_id"],"scope_code":q["Scope code"]})
                    row["evidence_current"]=bool(report and report["digest"]==row["report_digest"])
                except HTTPException:row["evidence_current"]=False
                result.append(row)
            return {"followups":result,"external_actions":False}

    def checkpoint(self,actor,anchor=None):
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            return audit.verify(db,anchor)
