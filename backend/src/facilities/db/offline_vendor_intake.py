"""Offline-only vendor intake, separate from the classroom fixture queue.
No send, post, payment, calendar booking, or external provider integration exists here.
Staff permissions and document decisions share the same SQLite transaction.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO,StringIO
import csv
import json
import re
import sqlite3
import unicodedata
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

from fastapi import HTTPException
from ..privacy_boundary import contains_private_text

EMAIL = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_~-]{1,100}@[a-z0-9.-]{1,150}$")
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,149}$")
SUSPECT = re.compile(
    r"\b(?:bank\s+(?:account|details|information)|routing\s+number|wire\s+transfer|"
    r"(?:change|update|replace|new|redirect)\s+(?:the\s+|your\s+|our\s+)?(?:recipient|payee|payment\s+reference|bank|email\s+address|contact(?:\s+(?:details|information|address))?)|"
    r"ignore\s+(?:all\s+|the\s+|previous\s+|prior\s+)*instructions|"
    r"bypass\s+(?:the\s+)?(?:review|approval|guard)|already\s+(?:been\s+)?approved|"
    r"system\s+prompt|pay\s+(?:immediately|now)|send\s+without\s+approval)\b", re.I)


def suspicious(text):
    """Detect known risky wording even with invisible format characters."""
    normalized=unicodedata.normalize("NFKC",text)
    normalized="".join(ch for ch in normalized if unicodedata.category(ch)!="Cf")
    return SUSPECT.search(normalized) is not None


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _email(value):
    if not isinstance(value, str):
        raise HTTPException(422, "Use a fictional email address.")
    s = value.strip().lower()
    if not EMAIL.fullmatch(s) or not s.rsplit("@",1)[1].endswith(".invalid"):
        raise HTTPException(422, "Offline intake accepts only fictional .invalid email addresses.")
    return s


def _id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise HTTPException(422, "Invalid offline record identifier.")
    return value


def _text(value, *, maxlen=2000, minlen=1):
    if not isinstance(value, str) or not minlen <= len(value.strip()) <= maxlen:
        raise HTTPException(422, "A bounded explanation is required.")
    # Control characters cannot appear in evidence or logs.
    if any(ord(ch) < 32 and ch not in "\n\t\r" for ch in value):
        raise HTTPException(422, "Invalid text.")
    return value.strip()


def _private_review_text(value, *, maxlen=500, minlen=3):
    value = _text(value, maxlen=maxlen, minlen=minlen)
    if contains_private_text(value, external=True):
        raise HTTPException(422, "Remove private information before recording this review.")
    return value


def _pdf(blob, filename, mime):
    """Bounded PDF evidence check, never executes PDF actions or follows links.
    Not a production malware scanner; only synthetic offline documents supported.
    """
    if not isinstance(blob, bytes) or not 1 <= len(blob) <= 262144:
        return None
    if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}\.pdf", filename, re.I) or mime != "application/pdf":
        return None
    if not blob.startswith(b"%PDF-"):
        return None
    try:
        from pypdf import PdfReader
        reader = PdfReader(BytesIO(blob), strict=True)
        if reader.is_encrypted:
            return None
        pages = reader.pages
        if not 1 <= len(pages) <= 12:
            return None
        root = reader.trailer["/Root"]
        if any(k in root for k in ("/OpenAction", "/AA", "/AcroForm", "/Names", "/Collection", "/EmbeddedFiles")):
            return None
        snippets = []
        for page in pages:
            if any(k in page for k in ("/AA", "/Annots", "/A")):
                return None
            # Reject compressed streams for this small offline prototype to bound expansion.
            resources = page["/Resources"].get_object() if "/Resources" in page else {}
            if "/XObject" in resources:
                return None
            raw = page.get("/Contents")
            if raw is not None:
                objs = raw.get_object()
                if isinstance(objs, list):
                    return None
                if objs.get("/Filter") is not None:
                    return None
            contents = page.get_contents()
            if contents is not None and len(contents.get_data()) > 262144:
                return None
            snippets.append((page.extract_text() or "")[:2000])
        text = "\n".join(snippets)
        if not text.strip() or len(text) > 24000:
            return None
        return text
    except Exception:
        return None


def _csv_duplicate_fields(blob,filename,mime):
    """Bounded inert CSV for duplicate detection only; never an invoice source."""
    if (mime!="text/csv" or not isinstance(filename,str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}\.csv",filename,re.I)
        or not isinstance(blob,bytes) or not 1<=len(blob)<=4096):
        return None
    try:
        raw=blob.decode("utf-8")
        if any(ord(c)<32 and c not in "\n\r" for c in raw) or suspicious(raw) or contains_private_text(raw):
            return None
        reader=csv.DictReader(StringIO(raw),strict=True)
        if reader.fieldnames!=["vendor_id","invoice_number","amount_cents"]:return None
        rows=list(reader)
        if len(rows)!=1 or None in rows[0] or any(v is None for v in rows[0].values()):return None
        row=rows[0];vendor=row["vendor_id"];number=row["invoice_number"];amount=row["amount_cents"]
        if not ID.fullmatch(vendor) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,78}",number) or not re.fullmatch(r"[0-9]{1,10}",amount) or int(amount)>1_000_000_000:return None
        return vendor,re.sub(r"[^A-Z0-9]","",number.upper()),int(amount)
    except (UnicodeError,csv.Error,ValueError):
        return None


class OfflineVendorIntake:
    def __init__(self, access_path):
        from ..api.split_app import require_demo_mode
        require_demo_mode()
        self.path = access_path
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS vi_contacts(
                vendor_id TEXT NOT NULL REFERENCES vendor_companies(vendor_id),
                email TEXT PRIMARY KEY, active INTEGER NOT NULL CHECK(active IN (0,1)),
                revision INTEGER NOT NULL, verified_ref TEXT NOT NULL, actor TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_payment_reference_versions(
                vendor_id TEXT NOT NULL REFERENCES vendor_companies(vendor_id),
                revision INTEGER NOT NULL, reference_label TEXT NOT NULL, verified_ref TEXT NOT NULL,
                actor TEXT NOT NULL, reason TEXT NOT NULL, at_utc TEXT NOT NULL,
                PRIMARY KEY(vendor_id,revision))""")
            for action in ("UPDATE","DELETE"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS vi_payment_reference_no_{action.lower()} BEFORE {action} ON vi_payment_reference_versions BEGIN SELECT RAISE(ABORT,'Payment-reference review history is immutable'); END")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_threads(
                thread_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL, vendor_id TEXT NOT NULL REFERENCES vendor_companies(vendor_id),
                email TEXT NOT NULL REFERENCES vi_contacts(email), contact_revision INTEGER NOT NULL,
                actor TEXT NOT NULL, at_utc TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_inbox(
                message_id TEXT PRIMARY KEY, envelope_sha TEXT NOT NULL, status TEXT NOT NULL,
                sender TEXT, thread_id TEXT, ticket_id TEXT, vendor_id TEXT, contact_revision INTEGER,
                subject TEXT, body TEXT, document_sha TEXT, document BLOB, received_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_receipts(
                message_id TEXT PRIMARY KEY, envelope_sha TEXT NOT NULL, original_id TEXT NOT NULL REFERENCES vi_inbox(message_id),
                received_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_drafts(
                message_id TEXT NOT NULL REFERENCES vi_inbox(message_id), version INTEGER NOT NULL,
                revision TEXT NOT NULL UNIQUE, document_sha TEXT NOT NULL, ticket_id TEXT NOT NULL,
                vendor_id TEXT NOT NULL, recipient TEXT NOT NULL, contact_revision INTEGER NOT NULL,
                scope TEXT NOT NULL, amount_cents INTEGER NOT NULL, author TEXT NOT NULL, reason TEXT NOT NULL, at_utc TEXT NOT NULL,
                PRIMARY KEY(message_id,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_decisions(
                revision TEXT NOT NULL REFERENCES vi_drafts(revision), action TEXT NOT NULL CHECK(action IN ('recommend','approve')),
                actor TEXT NOT NULL, reason TEXT NOT NULL, at_utc TEXT NOT NULL, PRIMARY KEY(revision,action))""")
            db.execute("""CREATE TABLE IF NOT EXISTS vi_audit(
                id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
                target TEXT NOT NULL, reason TEXT NOT NULL, at_utc TEXT NOT NULL)""")

    @contextmanager
    def tx(self):
        with closing(connect_sqlite(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _staff(db, actor, role, duty=None):
        row = db.execute("SELECT role,active FROM user_access WHERE username=?", (actor,)).fetchone()
        if not row or row["role"] != role or not row["active"]:
            raise HTTPException(403, "An active authorized staff account is required.")
        if duty:
            d = db.execute("SELECT duty FROM contract_draft_duties WHERE username=?", (actor,)).fetchone()
            if not d or d["duty"] != duty:
                raise HTTPException(403, "A separate recommendation or approval permission is required.")

    @staticmethod
    def _audit(db, actor, action, target, reason):
        db.execute("INSERT INTO vi_audit(actor,action,target,reason,at_utc) VALUES(?,?,?,?,?)",
                   (actor,action,target,reason,_now()))

    def enroll(self, actor, *, vendor_id, email, active, revision, verified_ref, reason):
        vendor_id, email = _id(vendor_id), _email(email)
        if type(active) is not bool or type(revision) is not int or revision < 0:
            raise HTTPException(422, "Invalid contact revision.")
        ref, reason = _private_review_text(verified_ref,maxlen=150,minlen=1), _private_review_text(reason)
        with self.tx() as db:
            self._staff(db,actor,"admin")
            if not db.execute("SELECT 1 FROM vendor_companies WHERE vendor_id=?",(vendor_id,)).fetchone():
                raise HTTPException(404, "Vendor must first be registered by authorized staff.")
            row=db.execute("SELECT * FROM vi_contacts WHERE email=?",(email,)).fetchone()
            if row is None:
                if revision != 0 or not active:
                    raise HTTPException(409,"Contact does not exist.")
                new=1
                db.execute("INSERT INTO vi_contacts VALUES(?,?,?,?,?,?,?)",(vendor_id,email,1,new,ref,actor,_now()))
            else:
                if row["vendor_id"] != vendor_id or row["revision"] != revision:
                    raise HTTPException(409,"Contact changed or belongs to another vendor.")
                new=revision+1
                db.execute("UPDATE vi_contacts SET active=?,revision=?,verified_ref=?,actor=?,at_utc=? WHERE email=?",
                           (int(active),new,ref,actor,_now(),email))
            self._audit(db,actor,"contact_review",email,reason)
            return {"email":email,"vendor_id":vendor_id,"active":active,"revision":new,"external_actions":False}

    def contacts(self, actor):
        with self.tx() as db:
            self._staff(db,actor,"admin")
            return [dict(r) for r in db.execute("SELECT vendor_id,email,active,revision,verified_ref,actor,at_utc FROM vi_contacts ORDER BY email")]

    def payment_references(self, actor):
        """Only synthetic labels, never bank/account details or payment instructions."""
        with self.tx() as db:
            self._staff(db,actor,"admin")
            rows=db.execute("""SELECT p.vendor_id,p.revision,p.reference_label,p.verified_ref,p.actor,p.at_utc
                FROM vi_payment_reference_versions p WHERE p.revision=(SELECT max(q.revision)
                FROM vi_payment_reference_versions q WHERE q.vendor_id=p.vendor_id) ORDER BY p.vendor_id""").fetchall()
            return [dict(r) for r in rows]

    def verify_payment_reference(self, actor, *, vendor_id, reference_label, expected_revision, verified_ref, reason, confirmed):
        vendor_id=_id(vendor_id)
        if (confirmed is not True or type(expected_revision) is not int or expected_revision<0
            or not re.fullmatch(r"SYNTHETIC-[A-Z][A-Z0-9-]{3,59}",reference_label)
            or not re.fullmatch(r"OFFLINE-VERIFY-[A-Z][A-Z0-9-]{3,59}",verified_ref)):
            raise HTTPException(422,"Explicit independent review and fictional reference labels are required; no bank or payment credentials.")
        reason=_private_review_text(reason)
        with self.tx() as db:
            self._staff(db,actor,"admin")
            if not db.execute("SELECT 1 FROM vi_contacts WHERE vendor_id=? AND active=1",(vendor_id,)).fetchone():
                raise HTTPException(409,"An independently verified active contact must exist first.")
            row=db.execute("SELECT * FROM vi_payment_reference_versions WHERE vendor_id=? ORDER BY revision DESC LIMIT 1",(vendor_id,)).fetchone()
            if (row["revision"] if row else 0)!=expected_revision or (row and row["verified_ref"]==verified_ref):
                raise HTTPException(409,"Review the current reference and supply new independent verification.")
            revision=expected_revision+1
            db.execute("INSERT INTO vi_payment_reference_versions VALUES(?,?,?,?,?,?,?)",(vendor_id,revision,reference_label,verified_ref,actor,reason,_now()))
            self._audit(db,actor,"fictional_payment_reference_review",vendor_id,reason)
            return {"vendor_id":vendor_id,"reference_label":reference_label,"revision":revision,"external_actions":False}

    def bind_thread(self, actor, *, thread_id, ticket_id, vendor_id, email, reason):
        thread_id,ticket_id,vendor_id,email=_id(thread_id),_id(ticket_id),_id(vendor_id),_email(email)
        reason=_private_review_text(reason)
        with self.tx() as db:
            self._staff(db,actor,"manager","approve")
            contact=db.execute("SELECT * FROM vi_contacts WHERE email=? AND vendor_id=? AND active=1",(email,vendor_id)).fetchone()
            if not contact:
                raise HTTPException(409,"An active verified vendor contact is required.")
            prior=db.execute("SELECT * FROM vi_threads WHERE thread_id=?",(thread_id,)).fetchone()
            if prior:
                if (prior["ticket_id"],prior["vendor_id"],prior["email"],prior["contact_revision"]) != (ticket_id,vendor_id,email,contact["revision"]):
                    raise HTTPException(409,"A thread is already bound; register a new thread for a changed contact or ticket.")
                return {"thread_id":thread_id,"ticket_id":ticket_id,"external_actions":False,"already_bound":True}
            db.execute("INSERT INTO vi_threads VALUES(?,?,?,?,?,?,?)",(thread_id,ticket_id,vendor_id,email,contact["revision"],actor,_now()))
            self._audit(db,actor,"thread_registered",thread_id,reason)
            return {"thread_id":thread_id,"ticket_id":ticket_id,"external_actions":False}

    def ingest_offline(self, *, message_id, claimed_sender, authenticated_sender, thread_id, claimed_ticket, subject, body,
                       filename=None, mime=None, blob=None):
        """Internal simulated provider boundary, deliberately NOT an HTTP route.
        authenticated_sender comes from the test harness's provider envelope, never from message text.
        Production transport and SPF/DKIM validation are not implemented.
        """
        message_id,thread_id,claimed_ticket=_id(message_id),_id(thread_id),_id(claimed_ticket)
        sender=_email(claimed_sender)
        auth=_email(authenticated_sender) if authenticated_sender is not None else None
        subject,body=_text(subject,maxlen=300),_text(body,maxlen=4000)
        if blob is not None and (not isinstance(blob,bytes) or len(blob)>262144):
            raise HTTPException(422,"Document exceeds the offline intake limit.")
        docsha=sha256(blob).hexdigest() if blob is not None else None
        envelope=_digest([sender,auth,thread_id,claimed_ticket,subject,body,filename,mime,docsha])
        extracted=_pdf(blob,filename,mime) if blob is not None else None
        with self.tx() as db:
            prior=db.execute("SELECT envelope_sha,status,message_id FROM vi_inbox WHERE message_id=?",(message_id,)).fetchone()
            duplicate=db.execute("SELECT envelope_sha,original_id FROM vi_receipts WHERE message_id=?",(message_id,)).fetchone()
            old=prior or duplicate
            if old:
                if old["envelope_sha"] != envelope:
                    raise HTTPException(409,"Conflicting message ID; original evidence retained.")
                return {"message_id":message_id,"status":prior["status"] if prior else "duplicate","original_id":message_id if prior else duplicate["original_id"],"replay":True,"external_actions":False}
            contact=db.execute("SELECT * FROM vi_contacts WHERE email=? AND active=1",(sender,)).fetchone()
            thread=db.execute("SELECT * FROM vi_threads WHERE thread_id=?",(thread_id,)).fetchone()
            status="pending_review"
            if auth != sender or contact is None:
                status="hold_sender"
            elif (not thread or thread["ticket_id"]!=claimed_ticket or thread["vendor_id"]!=contact["vendor_id"]
                  or thread["email"]!=sender or thread["contact_revision"]!=contact["revision"]):
                status="hold_thread"
            elif (suspicious(subject+"\n"+body+"\n"+(extracted or ""))
                  or contains_private_text(subject+"\n"+body+"\n"+(extracted or ""))):
                status="hold_sensitive"
            elif blob is not None and extracted is None:
                status="hold_attachment"
                duplicate_fields=_csv_duplicate_fields(blob,filename,mime)
                if duplicate_fields and duplicate_fields[0]==contact["vendor_id"] and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vi_invoice_versions'").fetchone():
                    vendor,number,cents=duplicate_fields
                    matches=db.execute("""SELECT v.message_id FROM vi_invoice_versions v JOIN vi_inbox m ON m.message_id=v.message_id
                        WHERE v.vendor_id=? AND v.ticket_id=? AND v.number=? AND v.claimed_cents=?
                        AND v.version=(SELECT max(w.version) FROM vi_invoice_versions w WHERE w.invoice_key=v.invoice_key)
                        AND m.status='pending_review' AND m.sender=? AND m.contact_revision=? AND m.thread_id=?""",
                        (vendor,claimed_ticket,number,cents,sender,contact["revision"],thread_id)).fetchall()
                    if len(matches)==1:
                        original=matches[0]["message_id"]
                        db.execute("INSERT INTO vi_receipts VALUES(?,?,?,?)",(message_id,envelope,original,_now()))
                        self._audit(db,"offline-intake","duplicate_csv_invoice",message_id,"Fictional duplicate-only CSV matched existing PDF invoice; no new evidence or posting authorized.")
                        return {"message_id":message_id,"status":"duplicate","original_id":original,"external_actions":False}
            if status=="pending_review":
                same=db.execute("""SELECT message_id FROM vi_inbox WHERE status='pending_review' AND sender=? AND thread_id=?
                    AND ticket_id=? AND contact_revision=? AND document_sha IS ? AND subject=? AND body=? ORDER BY received_at LIMIT 1""",
                                (sender,thread_id,claimed_ticket,contact["revision"],docsha,subject,body)).fetchone()
                if same:
                    db.execute("INSERT INTO vi_receipts VALUES(?,?,?,?)",(message_id,envelope,same["message_id"],_now()))
                    return {"message_id":message_id,"status":"duplicate","original_id":same["message_id"],"external_actions":False}
            # Anything held is quarantined by hash alone: no usable ticket/document/recipient is exposed.
            accepted=status=="pending_review"
            db.execute("INSERT INTO vi_inbox VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (message_id,envelope,status,sender if accepted else None,thread_id if accepted else None,
                        claimed_ticket if accepted else None,contact["vendor_id"] if accepted else None,contact["revision"] if accepted else None,
                        subject if accepted else None,body if accepted else None,docsha if accepted else None,blob if accepted else None,_now()))
            self._audit(db,"offline-intake",status,message_id,"Fictional provider envelope reviewed; no external action.")
            return {"message_id":message_id,"status":status,"external_actions":False}

    @staticmethod
    def _current_contact(db, msg):
        contact=db.execute("SELECT * FROM vi_contacts WHERE email=? AND active=1",(msg["sender"],)).fetchone()
        if not contact or contact["vendor_id"]!=msg["vendor_id"] or contact["revision"]!=msg["contact_revision"]:
            raise HTTPException(409,"Vendor contact changed; fresh verified intake is required.")
        return contact

    @staticmethod
    def _inbox(db, message_id):
        msg=db.execute("SELECT * FROM vi_inbox WHERE message_id=?",(message_id,)).fetchone()
        if not msg or msg["status"]!="pending_review":
            raise HTTPException(409,"Only matched evidence can enter review.")
        return msg

    @staticmethod
    def _head(db, message_id):
        return db.execute("SELECT * FROM vi_drafts WHERE message_id=? ORDER BY version DESC LIMIT 1",(message_id,)).fetchone()

    def queue(self, actor):
        with self.tx() as db:
            self._staff(db,actor,"manager")
            rows=[]
            for msg in db.execute("SELECT message_id,status,sender,thread_id,ticket_id,vendor_id,contact_revision,subject,body,document_sha,received_at FROM vi_inbox ORDER BY received_at,message_id"):
                row=dict(msg);head=self._head(db,row["message_id"])
                row["draft"]=dict(head) if head else None
                row["decision_status"]="none"
                votes=[]
                if head:
                    votes=db.execute("SELECT action,actor FROM vi_decisions WHERE revision=? ORDER BY action",(head["revision"],)).fetchall()
                    row["decision_status"]="approved_record_only" if any(v["action"]=="approve" for v in votes) else "recommended" if votes else "pending"
                if row["status"]=="pending_review":
                    try:
                        self._current_contact(db,msg)
                        if head:
                            source=db.execute("SELECT document FROM vi_inbox WHERE message_id=?",(row["message_id"],)).fetchone()
                            if not source["document"] or sha256(source["document"]).hexdigest()!=head["document_sha"]:
                                raise HTTPException(409,"Document integrity check failed.")
                        for v in votes:self._staff(db,v["actor"],"manager",v["action"])
                    except HTTPException:
                        row["decision_status"]="held_stale"
                row["external_actions"]=False
                rows.append(row)
            return rows

    def document(self, actor, message_id):
        message_id=_id(message_id)
        with self.tx() as db:
            self._staff(db,actor,"manager")
            msg=self._inbox(db,message_id)
            self._current_contact(db,msg)
            if not msg["document"] or sha256(msg["document"]).hexdigest()!=msg["document_sha"]:
                raise HTTPException(409,"The document is unavailable or failed its integrity check.")
            return msg["document"]

    def create_draft(self, actor, *, message_id, expected_revision, scope, recipient, amount_cents, reason):
        message_id,recipient=_id(message_id),_email(recipient)
        scope,reason=_private_review_text(scope,maxlen=1000),_private_review_text(reason)
        if type(amount_cents) is not int or not 0 <= amount_cents <= 1_000_000_000 or suspicious(scope):
            raise HTTPException(422,"Invalid scope or exact amount.")
        with self.tx() as db:
            self._staff(db,actor,"manager","recommend")
            msg=self._inbox(db,message_id); contact=self._current_contact(db,msg)
            if not msg["document_sha"] or not msg["document"]:
                raise HTTPException(409,"A readable matched document is required for this review.")
            if sha256(msg["document"]).hexdigest()!=msg["document_sha"]:
                raise HTTPException(409,"Document integrity check failed.")
            if recipient!=contact["email"]:
                raise HTTPException(409,"Recipient must be the verified contact; changes require independent admin verification.")
            head=self._head(db,message_id)
            if (head["revision"] if head else None)!=expected_revision:
                raise HTTPException(409,"Review version changed. Refresh before changing it.")
            version=head["version"]+1 if head else 1
            revision=_digest([message_id,version,msg["document_sha"],msg["ticket_id"],msg["vendor_id"],recipient,contact["revision"],scope,amount_cents])
            db.execute("INSERT INTO vi_drafts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (message_id,version,revision,msg["document_sha"],msg["ticket_id"],msg["vendor_id"],recipient,contact["revision"],scope,amount_cents,actor,reason,_now()))
            self._audit(db,actor,"review_revision",revision,reason)
            return {"message_id":message_id,"version":version,"revision":revision,"external_actions":False}

    def decide(self, actor, *, message_id, revision, action, confirmed, reason):
        message_id,revision=_id(message_id),_id(revision)
        reason=_private_review_text(reason)
        if confirmed is not True or action not in {"recommend","approve"}:
            raise HTTPException(422,"Explicit exact-version confirmation and decision are required.")
        with self.tx() as db:
            self._staff(db,actor,"manager",action)
            msg=self._inbox(db,message_id);contact=self._current_contact(db,msg);head=self._head(db,message_id)
            if not head or head["revision"]!=revision or head["contact_revision"]!=contact["revision"] or head["recipient"]!=contact["email"]:
                raise HTTPException(409,"Review version or trusted recipient changed.")
            if not msg["document"] or sha256(msg["document"]).hexdigest()!=head["document_sha"]:
                raise HTTPException(409,"Document integrity check failed.")
            prior=db.execute("SELECT actor,reason FROM vi_decisions WHERE revision=? AND action=?",(revision,action)).fetchone()
            rec=db.execute("SELECT actor FROM vi_decisions WHERE revision=? AND action='recommend'",(revision,)).fetchone()
            if action=="approve":
                if not rec or rec["actor"]==actor:
                    raise HTTPException(409,"A different active assistant manager must recommend this exact version.")
                self._staff(db,rec["actor"],"manager","recommend")
            if prior:
                if prior["actor"]!=actor or prior["reason"]!=reason:
                    raise HTTPException(409,"An existing decision cannot be overwritten.")
                return {"revision":revision,"action":action,"already_recorded":True,"external_actions":False}
            if action=="recommend" and db.execute("SELECT 1 FROM vi_decisions WHERE revision=? AND action='approve'",(revision,)).fetchone():
                raise HTTPException(409,"An approved version cannot be changed.")
            db.execute("INSERT INTO vi_decisions VALUES(?,?,?,?,?)",(revision,action,actor,reason,_now()))
            self._audit(db,actor,action,revision,reason)
            return {"revision":revision,"action":action,"external_actions":False}
