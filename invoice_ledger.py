"""Manager-only, fictional invoice ledger. No payment or vendor integration."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from secrets import compare_digest
import os
from pathlib import Path
import sqlite3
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
    directory = Path(tempfile.gettempdir()) / "Group2FacilitiesManualBuild"
    directory.mkdir(exist_ok=True)
    return directory / "invoice-ledger.sqlite"


@contextmanager
def _db(path, *, write=False):
    db = sqlite3.connect(path, timeout=5)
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
        return FileResponse(Path(__file__).with_name("invoice_ledger.html"), headers=NO_STORE)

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
                if not payload.work_verified_for_demo:
                    raise HTTPException(409, "Confirm fictional work completion before approving.")
                target, paid_at, event = "approved", None, "approved_demo_work_verified"
            else:
                if row["status"] != "approved":
                    raise HTTPException(409, "Only an approved invoice can be marked simulated paid.")
                if db.execute("SELECT 1 FROM invoices WHERE work_order=? AND status='simulated_paid'", (row["work_order"],)).fetchone():
                    raise HTTPException(409, "This fictional work order already has a simulated payment.")
                target, paid_at, event = "simulated_paid", _utc(), "simulated_paid"
            db.execute("UPDATE invoices SET status=?, revision=revision+1, paid_at=? WHERE id=?", (target,paid_at,ident))
            db.execute("INSERT INTO invoice_events(invoice,status,actor,at_utc) VALUES (?,?,?,?)", (ident,event,actor,_utc()))
            return _row(db, ident)
