"""Manager-only, fictional invoice ledger. No payment or vendor integration."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from secrets import compare_digest
import os
from pathlib import Path
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
import tempfile
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from tools import demo_invoice_evidence


NO_STORE = {"Cache-Control": "no-store"}
DEMO_INVOICES = {"DEMO-INV-HVAC204", "DEMO-INV-HVAC204-CORRECTED", "DEMO-INV-PORTAL-HVAC204"}
_DEMO_DIR = Path(__file__).with_name("demo_data")


def _evidence_digest(ident):
    """Bind both exact local PDFs, including source amount, vendor and references."""
    if ident not in DEMO_INVOICES:
        raise ValueError("Not a supported demo invoice.")
    quote_name = "quote-DEMO-QUOTE-PORTAL-HVAC204.pdf" if ident == "DEMO-INV-PORTAL-HVAC204" else "quote-DEMO-QUOTE-HVAC204.pdf"
    names = ("invoice-" + ident + ".pdf", quote_name)
    digest = sha256()
    for name in names:
        digest.update(name.encode("ascii") + b"\0")
        digest.update(sha256((_DEMO_DIR / name).read_bytes()).digest())
    return digest.hexdigest()


def _verified_evidence(ident):
    before = _evidence_digest(ident)
    evidence = demo_invoice_evidence(ident)
    if not evidence or not compare_digest(before, _evidence_digest(ident)):
        raise ValueError("Invoice or quote changed during comparison.")
    return evidence, before



class ImportReview(BaseModel):
    review_id: str = Field(pattern=r"^WO-GEMINI-DEMO-[A-Z0-9-]{1,75}$")


class Decision(BaseModel):
    action: Literal["approve", "simulate_paid", "request_correction"]
    reason: str = Field(default="", max_length=500)
    revision: int = Field(ge=1)
    work_verified_for_demo: bool = False


def _ledger_path():
    from backend.src.facilities.db.storage import store_path
    return store_path("FACILITIES_INVOICE_DB", "invoice-ledger.sqlite")


@contextmanager
def _db(path, *, write=False):
    db = connect_sqlite(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS invoices(
                id TEXT PRIMARY KEY, review_id TEXT NOT NULL, work_order TEXT NOT NULL,
                description TEXT NOT NULL, source TEXT NOT NULL, cents INTEGER NOT NULL,
                approved_cents INTEGER NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL,
                created_at TEXT NOT NULL, paid_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_demo_payment_per_work_order
                ON invoices(work_order) WHERE status = 'simulated_paid';
            CREATE TABLE IF NOT EXISTS invoice_evidence_bindings(
                invoice TEXT PRIMARY KEY, digest TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS invoice_correction_notes(
                invoice TEXT PRIMARY KEY, reason TEXT NOT NULL, actor TEXT NOT NULL, at_utc TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS portal_service_reports(
                work_order TEXT PRIMARY KEY, report_id TEXT NOT NULL UNIQUE, approved_revision TEXT NOT NULL,
                submitted_by TEXT NOT NULL, scope TEXT NOT NULL, visit_ref TEXT NOT NULL, completed_on TEXT NOT NULL,
                summary TEXT NOT NULL, submitted_at TEXT NOT NULL, verified_by TEXT, verified_at TEXT,
                CHECK((verified_by IS NULL)=(verified_at IS NULL)),
                CHECK(verified_by IS NULL OR verified_by<>submitted_by)
            );
            CREATE TABLE IF NOT EXISTS invoice_report_bindings(
                invoice TEXT PRIMARY KEY, report_id TEXT NOT NULL, approved_revision TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS service_report_evidence_locked
            BEFORE UPDATE OF work_order,report_id,approved_revision,submitted_by,scope,visit_ref,completed_on,summary,submitted_at
            ON portal_service_reports BEGIN SELECT RAISE(ABORT,'Service report evidence is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS service_report_verification_locked
            BEFORE UPDATE OF verified_by,verified_at ON portal_service_reports WHEN OLD.verified_at IS NOT NULL
            BEGIN SELECT RAISE(ABORT,'Service report verification is immutable'); END;
            CREATE TABLE IF NOT EXISTS invoice_events(
                id INTEGER PRIMARY KEY, invoice TEXT NOT NULL, status TEXT NOT NULL,
                actor TEXT NOT NULL, at_utc TEXT NOT NULL
            );
        """)
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _cents(amount):
    number = Decimal(str(amount))
    if not number.is_finite() or number <= 0 or number > 10000000 or number * 100 != int(number * 100):
        raise ValueError("Invalid fictional invoice amount.")
    return int(number * 100)


def _row(db, ident):
    row = db.execute("SELECT * FROM invoices WHERE id = ?", (ident,)).fetchone()
    if not row:
        raise HTTPException(404, "Invoice not found.")
    return dict(row)



def _approved_work(graph, work_order):
    snap = graph.get_state({"configurable":{"thread_id":work_order}})
    state = snap.values
    if (not snap.next and state.get("manager_approved") is True and state.get("approved_revision")
            and state.get("ticket_category") == "maintenance" and state.get("manager_review_scope")):
        return state
    return None


def _report(db, work_order):
    row = db.execute("SELECT * FROM portal_service_reports WHERE work_order=?", (work_order,)).fetchone()
    return dict(row) if row else None


def current_service_report(work_order):
    with _db(_ledger_path()) as db:
        return _report(db, work_order)


def _verified_report(db, graph, work_order):
    work = _approved_work(graph, work_order)
    report = _report(db, work_order)
    return report if (work and report and report["verified_at"]
        and report["approved_revision"] == work["approved_revision"]
        and report["scope"] == work["manager_review_scope"]) else None


def submit_service_report(graph, work_order, owner, completed_on, visit_ref, summary):
    from uuid import uuid4
    with _db(_ledger_path(), write=True) as db:
        work = _approved_work(graph, work_order)
        if not work or work.get("portal_owner") != owner:
            raise HTTPException(409,"An approved work scope is required before submitting a service report.")
        if completed_on > date.today():
            raise HTTPException(422,"Completion date cannot be in the future.")
        if _report(db, work_order):
            raise HTTPException(409,"A report is already saved for this work order.")
        ident="SR-"+uuid4().hex[:16].upper()
        db.execute("INSERT INTO portal_service_reports VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL)",
                   (work_order,ident,work["approved_revision"],owner, work["manager_review_scope"],
                    visit_ref,completed_on.isoformat(),summary,_utc()))
        return _report(db, work_order)


def verify_service_report(graph, work_order, ident, manager):
    with _db(_ledger_path(), write=True) as db:
        work = _approved_work(graph, work_order)
        report = _report(db, work_order)
        if (not work or not report or report["report_id"] != ident or report["verified_at"]
                or report["scope"] != work["manager_review_scope"]
                or report["approved_revision"] != work["approved_revision"]):
            raise HTTPException(409,"The report or approved work revision changed, or verification already exists.")
        if report["submitted_by"] == manager:
            raise HTTPException(403,"The person who submitted the report cannot verify it.")
        db.execute("UPDATE portal_service_reports SET verified_by=?,verified_at=? WHERE report_id=?",
                   (manager,_utc(),ident))
        return _report(db,work_order)


def linked_invoice_summaries(work_order):
    """Manager ticket detail uses the exact work order stored from PDF evidence."""
    with _db(_ledger_path()) as db:
        return [{
            "id": row["id"], "review_id": row["review_id"], "status": row["status"],
            "amount": format(Decimal(row["cents"]) / 100, ".2f"),
            "approved_amount": format(Decimal(row["approved_cents"]) / 100, ".2f"),
            "variance": format(Decimal(row["cents"] - row["approved_cents"]) / 100, ".2f"),
            "work_verified": row["status"] in {"approved", "simulated_paid"},
            "url": "/portal/ledger?invoice=" + row["id"],
        } for row in db.execute("SELECT * FROM invoices WHERE work_order=? ORDER BY created_at DESC,id", (work_order,))]


def register_review(graph, review_id, actor):
    """Register read-only PDF evidence without approving it or sending anything."""
    state = graph.get_state({"configurable": {"thread_id": review_id}}).values
    if state.get("ticket_category") != "invoice" or not state.get("invoice_source"):
        raise HTTPException(422, "Open a completed specialist review with verified invoice evidence first.")
    ident = state["invoice_source"].split(" ", 1)[0]
    if ident not in DEMO_INVOICES:
        raise HTTPException(422, "Only registered fictional HVAC invoices can be imported.")
    try:
        evidence, digest = _verified_evidence(ident)
        amount, quote = _cents(evidence["invoice_amount"]), _cents(evidence["approved_amount"])
        if (amount != _cents(state["invoice_amount"]) or quote != _cents(state["approved_amount"])
                or evidence["invoice_work_order_ref"] != state.get("invoice_work_order_ref")
                or evidence["invoice_source"] != state.get("invoice_source")):
            raise ValueError("Evidence changed.")
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(409, "The invoice evidence no longer matches this review.") from None
    linked = graph.get_state({"configurable": {"thread_id": evidence["invoice_work_order_ref"]}}).values
    if (linked.get("ticket_category") != "maintenance" or linked.get("contract_service_id") != "DEMO-HVAC-2026"):
        raise HTTPException(409, "The linked fictional HVAC work order is missing.")
    status = "pending_review" if amount == quote else "hold_mismatch"
    with _db(_ledger_path(), write=True) as db:
        existing = db.execute("SELECT * FROM invoices WHERE id = ?", (ident,)).fetchone()
        if existing:
            if (existing["cents"], existing["approved_cents"], existing["work_order"], existing["source"]) != (
                    amount, quote, evidence["invoice_work_order_ref"], evidence["invoice_source"]):
                raise HTTPException(409, "Invoice already exists with different evidence.")
            binding = db.execute("SELECT digest FROM invoice_evidence_bindings WHERE invoice=?", (ident,)).fetchone()
            if not binding or not compare_digest(binding["digest"], digest):
                raise HTTPException(409, "This review has different or unbound source evidence. Obtain a fresh authorized review.")
            return dict(existing)
        now = _utc()
        db.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?,?,?,?,?,NULL)", (
            ident, review_id, evidence["invoice_work_order_ref"],
            "Building A, Room 204 HVAC diagnostics", evidence["invoice_source"],
            amount, quote, status, 1, now,
        ))
        db.execute("INSERT INTO invoice_evidence_bindings(invoice,digest) VALUES (?,?)", (ident,digest))
        db.execute("INSERT INTO invoice_events(invoice,status,actor,at_utc) VALUES (?,?,?,?)", (ident,status,actor,now))
        return _row(db, ident)


def register_invoice_ledger(router, identity, graph):
    def manager(user=Depends(identity)):
        if os.getenv("FACILITIES_INVOICE_LEDGER_DEMO") != "1":
            raise HTTPException(404, "The invoice ledger demo is disabled.")
        if user[1] != "manager":
            raise HTTPException(403, "Only managers can open the invoice ledger.")
        return user[0]

    def local_write(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Open the ledger directly in the local portal.")
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415, "JSON is required.")

    @router.get("/ledger", include_in_schema=False)
    def page(actor=Depends(manager)):
        page_name = "advisor_invoice_ledger.html" if os.getenv("FACILITIES_ADVISOR_DEMO") == "1" else "invoice_ledger.html"
        return FileResponse(Path(__file__).with_name(page_name), headers=NO_STORE)

    @router.get("/api/invoice-ledger")
    def results(start: date | None = None, end: date | None = None, invoice: str | None = None, actor=Depends(manager)):
        if start and end and start > end:
            raise HTTPException(422, "Start date must be before end date.")
        with _db(_ledger_path()) as db:
            rows = [dict(r) for r in db.execute(
                "SELECT * FROM invoices WHERE (? IS NULL OR id=?) ORDER BY created_at DESC, id", (invoice,invoice))]
            events = [dict(r) for r in db.execute(
                "SELECT e.*, n.reason FROM invoice_events e LEFT JOIN invoice_correction_notes n "
                "ON e.invoice=n.invoice AND e.status='correction_requested' "
                "WHERE (? IS NULL OR e.invoice=?) ORDER BY e.id DESC", (invoice,invoice))]
        paid = [r for r in rows if r["paid_at"] and (not start or date.fromisoformat(r["paid_at"][:10]) >= start)
                and (not end or date.fromisoformat(r["paid_at"][:10]) <= end)]
        for row in rows:
            row["variance_cents"]=row["cents"]-row["approved_cents"]
            status=row["status"]
            actions=[]
            if row["work_order"].startswith("WO-PORTAL-DEMO-SPEND-HISTORY-"):
                row["actions"] = []
                continue
            if status=="hold_mismatch" and row["variance_cents"]!=0:
                actions=[{"id":"request_correction","label":"Request correction","reason_required":True}]
            elif status=="pending_review" and row["variance_cents"]==0:
                linked=graph.get_state({"configurable":{"thread_id":row["work_order"]}})
                state=linked.values
                if (not linked.next and state.get("manager_approved") is True and state.get("ticket_category")=="maintenance"
                        and state.get("contract_service_id")=="DEMO-HVAC-2026"):
                    if os.getenv("FACILITIES_SPLIT_MODE") == "1":
                        with _db(_ledger_path()) as db:
                            report = _verified_report(db,graph,row["work_order"])
                        if report:
                            row["service_report_id"] = report["report_id"]
                            actions=[{"id":"approve","label":"Approve invoice"}]
                    else:
                        actions=[{"id":"approve","label":"Approve invoice","work_verified_for_demo_required":True}]
            elif status=="approved":
                actions=[{"id":"simulate_paid","label":"Record simulated payment"}]
            row["actions"]=actions
        return JSONResponse({"invoices": rows, "history": events,
                             "paid_total_cents": sum(r["cents"] for r in paid)}, headers=NO_STORE)

    @router.post("/api/invoice-ledger/import")
    def import_review(payload: ImportReview, request: Request, actor=Depends(manager)):
        local_write(request)
        return register_review(graph, payload.review_id, actor)

    @router.post("/api/invoice-ledger/{ident}/decision")
    def decide(ident: str, payload: Decision, request: Request, actor=Depends(manager)):
        local_write(request)
        with _db(_ledger_path(), write=True) as db:
            row = _row(db, ident)
            if row["work_order"].startswith("WO-PORTAL-DEMO-SPEND-HISTORY-"):
                raise HTTPException(409, "Fictional history is read-only.")
            if row["revision"] != payload.revision:
                raise HTTPException(409, "Invoice changed; reload before making a decision.")
            binding = db.execute("SELECT digest FROM invoice_evidence_bindings WHERE invoice=?", (ident,)).fetchone()
            try:
                evidence, digest = _verified_evidence(ident)
                if (not binding or not compare_digest(binding["digest"], digest)
                        or row["cents"] != _cents(evidence["invoice_amount"])
                        or row["approved_cents"] != _cents(evidence["approved_amount"])
                        or row["work_order"] != evidence["invoice_work_order_ref"]
                        or row["source"] != evidence["invoice_source"]):
                    raise ValueError("Invoice evidence changed.")
            except (OSError, ArithmeticError, ValueError, KeyError, TypeError):
                raise HTTPException(409, "Invoice or quote changed, or the review has no original evidence binding. Obtain a fresh authorized review.") from None
            if payload.action == "request_correction":
                if row["status"] != "hold_mismatch" or row["cents"] == row["approved_cents"]:
                    raise HTTPException(409, "Only a held mismatch can be marked for correction.")
                if len(payload.reason.strip()) < 3:
                    raise HTTPException(422, "Enter why the invoice needs to be corrected.")
                db.execute("INSERT INTO invoice_correction_notes(invoice,reason,actor,at_utc) VALUES (?,?,?,?)",
                           (ident,payload.reason.strip(),actor,_utc()))
                target, paid_at, event = "correction_requested", None, "correction_requested"
            elif payload.action == "approve":
                if row["status"] != "pending_review" or row["cents"] != row["approved_cents"]:
                    raise HTTPException(409, "Only an invoice matching the approved quote can be approved.")
                linked = graph.get_state({"configurable": {"thread_id": row["work_order"]}})
                if (linked.next or linked.values.get("manager_approved") is not True
                        or linked.values.get("ticket_category") != "maintenance"
                        or linked.values.get("contract_service_id") != "DEMO-HVAC-2026"):
                    raise HTTPException(409, "The linked fictional repair needs a saved manager approval first.")
                if os.getenv("FACILITIES_SPLIT_MODE") == "1":
                    report = _verified_report(db,graph,row["work_order"])
                    if not report:
                        raise HTTPException(409,"A separately verified service report is required before invoice approval.")
                    db.execute("INSERT INTO invoice_report_bindings VALUES (?,?,?)",
                               (ident,report["report_id"],report["approved_revision"]))
                    target, paid_at, event = "approved", None, "approved_with_verified_service_report"
                else:
                    if not payload.work_verified_for_demo:
                        raise HTTPException(409, "Confirm fictional work completion before approving.")
                    target, paid_at, event = "approved", None, "approved_demo_work_verified"
            else:
                if row["status"] != "approved":
                    raise HTTPException(409, "Only an approved invoice can be marked simulated paid.")
                if os.getenv("FACILITIES_SPLIT_MODE") == "1":
                    report = _verified_report(db,graph,row["work_order"])
                    anchor = db.execute("SELECT report_id,approved_revision FROM invoice_report_bindings WHERE invoice=?",
                                        (ident,)).fetchone()
                    if not report or not anchor or tuple(anchor) != (report["report_id"],report["approved_revision"]):
                        raise HTTPException(409,"No current verified service report is bound to this invoice approval.")
                if db.execute("SELECT 1 FROM invoices WHERE work_order=? AND status='simulated_paid'", (row["work_order"],)).fetchone():
                    raise HTTPException(409, "This fictional work order already has a simulated payment.")
                target, paid_at, event = "simulated_paid", _utc(), "simulated_paid"
            db.execute("UPDATE invoices SET status=?, revision=revision+1, paid_at=? WHERE id=?", (target,paid_at,ident))
            db.execute("INSERT INTO invoice_events(invoice,status,actor,at_utc) VALUES (?,?,?,?)", (ident,event,actor,_utc()))
            return _row(db, ident)
