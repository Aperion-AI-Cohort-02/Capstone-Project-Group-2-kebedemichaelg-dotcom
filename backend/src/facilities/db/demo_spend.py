"""Fictional work orders and read-only quote/invoice PDFs, isolated from approval and payment."""
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite, derived_path

from pypdf import PdfReader

# code, building, category, catalog asset, location, scope, quote cents, invoice cents
SAMPLES = (
    ("HVAC301","c","hvac","room-301","Building C / Room 301","Check and service the air supply in Room 301",64000,64000),
    ("ELEV-A","a","elevator","el-01","Building A / Elevator EL-01","Inspect and adjust the elevator door operator",120000,145000),
    ("GEN-B","b","generator","gen-b01","Building B / Generator GEN-B01","Diagnose the generator battery charging fault",78000,72000),
    ("PLUMB-B","b","plumbing","suite-104","Building B / Suite 104","Assess and repair a restroom supply-line leak",52500,62500),
    ("LIGHT-C","c","electrical","room-301","Building C / Room 301","Replace failed ceiling light drivers",39000,39000),
    ("PEST-A","a","pest","lobby","Building A / Lobby","Inspect for pests and seal a suspected entry gap",27500,None),
    ("DOOR-B","b","building","entrance","Building B / Main entrance","Assess a door closer that does not fully latch",44500,None),
    ("NEW-PLUMB-A","a","plumbing","lobby","Building A / Lobby","Check a slow drain by the lobby restroom",None,None),
    ("SCHED-GEN-C","c","generator","gen-c01","Building C / Generator GEN-C01","Arrange diagnosis for an intermittent generator alarm",None,None),
    ("WAIT-HVAC-A","a","hvac","ahu-204","Building A / Room 204","Review findings from the air-handler inspection and await a quote",None,None),
)
EARLY_STAGE = {"NEW-PLUMB-A":"new_request", "SCHED-GEN-C":"diagnosis_to_schedule", "WAIT-HVAC-A":"awaiting_quote"}
STAGE_TEXT = {
    "new_request":"New ticket. No technician visit, quote, or invoice is recorded.",
    "diagnosis_to_schedule":"Arrange the diagnostic visit. A quote and invoice have not arrived.",
    "awaiting_quote":"Diagnostic findings were recorded. Waiting for a quote; no invoice has arrived.",
    "quote_received":"Quote received. Work is not complete and no invoice has arrived.",
    "closed":"Work is complete and the ticket is closed. Invoice review is separate from work closure.",
}


def _path():
    return derived_path(os.environ["FACILITIES_SPLIT_DATA_DIR"], "spend-demo.sqlite")


def _money(cents):
    return f"{Decimal(cents) / 100:.2f}"


def _pdf(lines):
    # Small, self-contained PDF with selectable text, no external resources.
    def literal(text):
        return text.replace("\\","\\\\").replace("(","\\(").replace(")","\\)")
    stream=b"BT /F1 12 Tf 48 750 Td 19 TL " + " T* ".join(
        "(" + literal(line) + ") Tj" for line in lines).encode("ascii") + b" ET"
    objects=(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    )
    out=bytearray(b"%PDF-1.4\n")
    offsets=[0]
    for number, obj in enumerate(objects,1):
        offsets.append(len(out))
        out.extend(f"{number} 0 obj\n".encode()+obj+b"\nendobj\n")
    start=len(out)
    out.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(out)


def _detail_lines(code, kind, total, lifecycle):
    # Fictional itemization uses exact cents and never confuses a quote with approval.
    labor = total // 5 * 3
    materials = total - labor
    return [
        "Document revision: 2",
        "Issue date: " + ("2026-12-13" if kind=="invoice" else "2026-12-08"),
        "Service date: " + (lifecycle[1] if kind=="invoice" else "Not yet scheduled at quote issue"),
        "Payment terms: " + ("Net 30 from receipt; training only" if kind=="invoice" else "Not a bill"),
        "Labor line: " + _money(labor),
        "Materials line: " + _money(materials),
        "Tax line: 0.00",
        "Fees line: 0.00",
        "Cost center: FAC-" + code.split("-")[0],
        "Completion record: " + (lifecycle[-1] if kind=="invoice" else "Not applicable at quote"),
    ]


def seed_spend_documents(service):
    if os.getenv("FACILITIES_SPLIT_MODE") != "1":
        raise RuntimeError("The fictional spend fixtures are for Layout B only.")
    for code,building,category,asset,location,scope,quoted,billed in SAMPLES:
        work = "WO-PORTAL-DEMO-SPEND-" + code
        if service._status_of(work)=="not_found":
            service.graph.invoke({
                "work_order_id":work, "portal_owner":"employee-a", "facility_category":category,
                "facility_location":location, "facility_building":building, "facility_asset_id":asset,
                "employee_request":"Fictional facilities practice: "+scope+".",
            },service._config(work))
    with closing(connect_sqlite(_path(), timeout=8)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS demo_spend_documents(
            id TEXT PRIMARY KEY, work_order TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('quote','invoice')),
            linked_quote TEXT, digest TEXT NOT NULL, pdf BLOB NOT NULL, UNIQUE(work_order,kind))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS demo_spend_revisions(
            id TEXT NOT NULL REFERENCES demo_spend_documents(id), revision INTEGER NOT NULL,
            original_digest TEXT NOT NULL, digest TEXT NOT NULL, pdf BLOB NOT NULL,
            PRIMARY KEY(id,revision))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS demo_spend_lifecycle(
            work_order TEXT PRIMARY KEY, stage TEXT NOT NULL, completed_at TEXT, closed_at TEXT,
            verified_at TEXT, received_at TEXT, completion_ref TEXT,
            CHECK(verified_at IS NULL OR (closed_at IS NOT NULL AND verified_at >= closed_at)),
            CHECK(received_at IS NULL OR (completed_at IS NOT NULL AND closed_at IS NOT NULL
                                           AND closed_at >= completed_at AND received_at >= closed_at)))""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS demo_spend_invoice_needs_completed_work
          BEFORE INSERT ON demo_spend_documents WHEN NEW.kind='invoice'
          AND NOT EXISTS (SELECT 1 FROM demo_spend_lifecycle l WHERE l.work_order=NEW.work_order
                          AND l.completed_at IS NOT NULL AND l.closed_at IS NOT NULL AND l.received_at IS NOT NULL)
          BEGIN SELECT RAISE(ABORT,'A demo invoice requires completed and closed work'); END""")
        for code,building,category,asset,location,scope,quoted,billed in SAMPLES:
            work="WO-PORTAL-DEMO-SPEND-"+code
            if billed is not None:
                if quoted is None:
                    raise ValueError("A fictional invoice requires a quote.")
                lifecycle=("closed","2026-12-10","2026-12-11",
                           None if code=="LIGHT-C" else "2026-12-12","2026-12-13","PRACTICE-COMP-"+code)
            elif code=="DOOR-B":
                lifecycle=("closed","2026-12-10","2026-12-11","2026-12-12",None,"PRACTICE-COMP-"+code)
            else:
                lifecycle=("quote_received" if quoted is not None else EARLY_STAGE[code],None,None,None,None,None)
            conn.execute("INSERT OR IGNORE INTO demo_spend_lifecycle VALUES (?,?,?,?,?,?,?)",(work,*lifecycle))
            if code=="DOOR-B":
                # Migrate only this original read-only fixture, never a real or user-created work order.
                conn.execute("""UPDATE demo_spend_lifecycle SET stage=?,completed_at=?,closed_at=?,
                             verified_at=?,received_at=?,completion_ref=? WHERE work_order=?
                             AND stage='quote_received' AND completed_at IS NULL AND closed_at IS NULL
                             AND verified_at IS NULL AND received_at IS NULL""",(*lifecycle,work))
            if quoted is None:
                continue
            quote="PRACTICE-QUOTE-"+code
            common=[f"Work order ID: {work}",f"Location: {location}", f"Vendor ID: FICTIONAL-{code}",
                    "Currency: USD", "Scope: "+scope]
            records=[(quote,"quote",None,["FICTIONAL VENDOR QUOTE - TRAINING ONLY",f"Document ID: {quote}",
                     *common,f"Quote total: {_money(quoted)}","This training quote does not authorize work."])]
            if billed is not None:
                invoice="PRACTICE-INV-"+code
                records.append((invoice,"invoice",quote,["FICTIONAL VENDOR INVOICE - DO NOT PAY",f"Document ID: {invoice}",
                                                       *common,f"Linked quote ID: {quote}",f"Invoice total: {_money(billed)}"]))
            for ident,kind,linked,lines in records:
                raw=_pdf(lines)
                digest=sha256(raw).hexdigest()
                conn.execute("INSERT OR IGNORE INTO demo_spend_documents VALUES (?,?,?,?,?,?)",
                             (ident,work,kind,linked,digest,raw))
                if conn.execute("SELECT digest FROM demo_spend_documents WHERE id=?",(ident,)).fetchone()!=(digest,):
                    raise ValueError("A seeded training document changed; review its stored evidence.")
                detail = _pdf(lines + _detail_lines(code, kind, billed if kind=="invoice" else quoted, lifecycle))
                detail_digest = sha256(detail).hexdigest()
                conn.execute("INSERT OR IGNORE INTO demo_spend_revisions VALUES (?,2,?,?,?)",
                             (ident,digest,detail_digest,detail))
                if conn.execute("SELECT digest FROM demo_spend_revisions WHERE id=? AND revision=2",(ident,)).fetchone()!=(detail_digest,):
                    raise ValueError("Training document revision changed; use a new revision.")
        return dict(conn.execute("SELECT kind,count(*) FROM demo_spend_documents GROUP BY kind"))


def read_lifecycle(work_order):
    if not work_order.startswith("WO-PORTAL-DEMO-SPEND-") or not _path().is_file():
        return None
    with closing(connect_sqlite(_path().as_uri()+"?mode=ro",uri=True,timeout=4)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='demo_spend_lifecycle'").fetchone():
            return None
        conn.row_factory=sqlite3.Row
        row=conn.execute("SELECT * FROM demo_spend_lifecycle WHERE work_order=?",(work_order,)).fetchone()
    return dict(row) if row else None


def read_spend_documents(work_order):
    if not work_order.startswith("WO-PORTAL-DEMO-SPEND-") or not _path().is_file():
        return []
    with closing(connect_sqlite(_path().as_uri()+"?mode=ro",uri=True,timeout=4)) as conn:
        rows=conn.execute("""SELECT doc.id,doc.kind,doc.linked_quote,rev.digest,rev.pdf
                             FROM demo_spend_documents doc
                             JOIN demo_spend_revisions rev ON rev.id=doc.id AND rev.revision=2
                               AND rev.original_digest=doc.digest
                             WHERE doc.work_order=? ORDER BY doc.kind DESC""",(work_order,)).fetchall()
    result=[]
    for ident,kind,linked,digest,pdf in rows:
        if sha256(pdf).hexdigest()!=digest:
            raise ValueError("Stored training document failed verification.")
        text=PdfReader(BytesIO(pdf)).pages[0].extract_text()
        fields=dict(line.split(": ",1) for line in text.splitlines() if ": " in line)
        if fields.get("Document ID")!=ident or fields.get("Work order ID")!=work_order or fields.get("Currency")!="USD":
            raise ValueError("Stored training document reference did not match.")
        if kind=="invoice" and fields.get("Linked quote ID")!=linked:
            raise ValueError("Stored invoice did not match its linked quote.")
        amount=fields["Quote total" if kind=="quote" else "Invoice total"]
        if not re.fullmatch(r"[0-9]+\.[0-9]{2}",amount):
            raise ValueError("Invalid training amount.")
        items={name:fields[label] for name,label in (("labor","Labor line"),("materials","Materials line"),
                                                     ("tax","Tax line"),("fees","Fees line"))}
        if any(not re.fullmatch(r"[0-9]+\.[0-9]{2}",value) for value in items.values()) or (
                sum(Decimal(value) for value in items.values()) != Decimal(amount)):
            raise ValueError("The fictional line items do not match the document total.")
        result.append({"id":ident,"kind":kind,"amount":amount,"vendor":fields["Vendor ID"],"scope":fields["Scope"],
                       "linked_quote":linked,"source":ident+" p. 1, r2",
                       "itemized":items,"issue_date":fields["Issue date"],"service_date":fields["Service date"],
                       "terms":fields["Payment terms"],"cost_center":fields["Cost center"],
                       "completion_ref":fields["Completion record"]})
    quote=next((r for r in result if r["kind"]=="quote"),None)
    invoice=next((r for r in result if r["kind"]=="invoice"),None)
    if invoice:
        if not quote or invoice["linked_quote"]!=quote["id"] or invoice["vendor"]!=quote["vendor"]:
            raise ValueError("Fictional invoice and quote do not agree on vendor or document reference.")
        lifecycle=read_lifecycle(work_order)
        if not lifecycle or not all(lifecycle[key] for key in ("completed_at","closed_at","received_at")):
            raise ValueError("The invoice does not have linked completed and closed work.")
    return result
