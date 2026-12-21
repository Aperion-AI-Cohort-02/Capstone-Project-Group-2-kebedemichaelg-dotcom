"""Data for the dashboard page (app/api/static/dashboard.html).

Everything here is read-only. The dashboard changes nothing by itself: starting a
run and recording a manager decision go through the same API endpoints and guards
as any other client (POST /work-orders/{id}/start and /resume).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.config import settings
from app.data_loader import ledger_from_db
from app.graph.routing import RunContext, check_invoice
from app.llm import key_status
from app.models import normalize_invoice_number

ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = ROOT / "eval" / "results"
# A work order is finished when the service is done and nothing is left to pay.
DONE_SERVICE = {"resolved", "cancelled"}
DONE_FINANCE = {"posted", "none"}


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _rows(conn: sqlite3.Connection, sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args)]


def budget(conn: sqlite3.Connection, fiscal_year: int) -> list[dict[str, str]]:
    """Per category: budget, actual (posted), committed (approved, not yet invoiced), planned, remaining."""
    ledger = ledger_from_db(conn)
    year = str(fiscal_year)
    lines = []
    for line in _rows(conn, "SELECT category, amount FROM budget_lines WHERE fiscal_year = ? ORDER BY category",
                      fiscal_year):
        cat = line["category"]
        actual = sum((p.amount for p in ledger.postings.values()
                      if p.category == cat and p.period.startswith(year)), Decimal("0"))
        disputed = sum((p.disputed for p in ledger.postings.values()
                        if p.category == cat and p.period.startswith(year)), Decimal("0"))
        committed = sum((c.amount for c in ledger.commitments.values()
                         if c.category == cat and c.period.startswith(year)), Decimal("0"))
        counted = ledger.counted_work_orders()
        planned = sum((Decimal(p["amount"]) for p in _rows(
            conn, "SELECT * FROM planned_items WHERE category = ? AND period LIKE ?", cat, f"{year}%")
            if p["work_order_id"] not in counted), Decimal("0"))
        total = Decimal(line["amount"])
        lines.append({
            "category": cat, "budget": _money(total), "actual": _money(actual), "committed": _money(committed),
            "planned": _money(planned), "disputed": _money(disputed),
            "remaining": _money(total - actual - committed - planned),
        })
    return lines


def invoices(conn: sqlite3.Connection, as_of: date) -> list[dict[str, Any]]:
    """Every received invoice copy with the result of the pure-code checks (#32-#38)."""
    ctx = RunContext.from_state(conn, as_of, {})
    posted = {(r["vendor_id"], r["invoice_key"]): r for r in _rows(conn, "SELECT * FROM postings")}
    first_copy: dict[tuple[str, str], int] = {}
    for r in _rows(conn, "SELECT vendor_id, invoice_key, MIN(received_id) AS first FROM invoices"
                         " GROUP BY vendor_id, invoice_key"):
        first_copy[(r["vendor_id"], r["invoice_key"])] = r["first"]

    out = []
    for inv in _rows(conn, "SELECT * FROM invoices ORDER BY received_at"):
        key = (inv["vendor_id"], inv["invoice_key"] or normalize_invoice_number(inv["invoice_number"]))
        row = {k: inv[k] for k in ("vendor_id", "invoice_number", "work_order_id", "amount", "received_at")}
        row["ref"] = f"{inv['vendor_id']}/{inv['invoice_number']}"
        if key in posted and first_copy.get(key) == inv["received_id"]:
            p = posted[key]
            row.update(status="posted", issues=[], posted_amount=p["amount"], disputed=p["disputed"])
        else:
            checked = check_invoice(inv, ctx)
            if checked is None:
                row.update(status="needs_review", issues=["unknown_work_order"])
            else:
                _, result, approved = checked
                row.update(status="ready" if result.ok else "needs_review",
                           issues=[i.value for i in result.issues], approved_amount=_money(approved),
                           difference=_money(result.difference))
        out.append(row)
    return out


def startable_inputs(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """What a run can start from, with a suggested work order ID for each."""
    items = []
    for t in _rows(conn, "SELECT ticket_id, site_id, room, description FROM tickets ORDER BY ticket_id"):
        items.append({"input_type": "ticket", "ref": t["ticket_id"],
                      "work_order_id": "WO-" + t["ticket_id"].removeprefix("T-"),
                      "label": f"{t['ticket_id']}: {t['description'][:70]}"})
    for m in _rows(conn, "SELECT message_id, work_order_id, sender, subject FROM messages"
                         " WHERE direction = 'inbound' ORDER BY message_id"):
        items.append({"input_type": "message", "ref": m["message_id"],
                      "work_order_id": m["work_order_id"] or "WO-" + m["message_id"],
                      "label": f"{m['message_id']}: {m['subject'] or '(no subject)'} from {m['sender']}"})
    seen = set()
    for i in _rows(conn, "SELECT vendor_id, invoice_number, work_order_id, amount FROM invoices ORDER BY received_at"):
        ref = f"{i['vendor_id']}/{i['invoice_number']}"
        if ref in seen:
            continue
        seen.add(ref)
        items.append({"input_type": "invoice", "ref": ref, "work_order_id": i["work_order_id"],
                      "label": f"{i['invoice_number']} from {i['vendor_id']}: ${i['amount']} for {i['work_order_id']}"})
    for v in _rows(conn, "SELECT visit_id, due_month, work_order_id FROM maintenance_schedule"
                         " WHERE completed_on IS NULL ORDER BY due_month"):
        items.append({"input_type": "schedule", "ref": v["visit_id"],
                      "work_order_id": v["work_order_id"] or "WO-" + v["visit_id"],
                      "label": f"{v['visit_id']}: preventive maintenance due {v['due_month']}"})
    return items


def eval_results() -> list[dict[str, Any]]:
    """The saved evaluation reports (eval/results/*.json), newest first."""
    out = []
    for path in sorted(RESULTS_DIR.glob("*.json")):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out.append({"file": path.name, "system": report.get("system"), "split": report.get("split"),
                    "run_at": report.get("run_at"), "metrics": report.get("metrics", {}),
                    "targets": report.get("targets", {}), "targets_met": report.get("targets_met", {}),
                    "model_calls": report.get("model_calls"),
                    "model_errors": len(report.get("model_errors") or [])})
    return sorted(out, key=lambda r: r["run_at"] or "", reverse=True)


def summary(conn: sqlite3.Connection, engine: Any, public: Any, as_of: date | None = None) -> dict[str, Any]:
    """Everything the dashboard shows. `public` redacts a run state the way the API does."""
    as_of = as_of or date.today()
    work_orders = _rows(conn, "SELECT w.*, v.name AS vendor_name FROM work_orders w"
                              " LEFT JOIN vendors v ON v.vendor_id = w.vendor_id ORDER BY w.created_at DESC")
    runs = []
    for wo_id in engine.run_ids():
        state = engine.get(wo_id)
        if state is not None:
            runs.append(public(state))

    return {
        "as_of": as_of.isoformat(),
        "engine": type(engine).__name__.removesuffix("Engine").lower(),
        "model": {"provider": settings.llm_provider, "name": settings.llm_model, "key": key_status()},
        "counts": {
            "open_work_orders": sum(1 for w in work_orders
                                    if not (w["service_status"] in DONE_SERVICE and w["finance_status"] in DONE_FINANCE)),
            "awaiting_manager": sum(1 for r in runs if r.get("status") == "awaiting_manager"),
        },
        "budget": budget(conn, as_of.year),
        "work_orders": work_orders,
        "runs": runs,
        "invoices": invoices(conn, as_of),
        "managers": _rows(conn, "SELECT user_id, name, role, active FROM users"
                                " WHERE role IN ('manager', 'facilities', 'finance') ORDER BY role, user_id"),
        "outbox": _rows(conn, "SELECT message_id, work_order_id, audience, recipient, subject, sent_at"
                              " FROM messages WHERE direction = 'outbound' ORDER BY sent_at DESC LIMIT 20"),
        "audit": _rows(conn, "SELECT entry_id, work_order_id, event, detail_json, created_at FROM audit_log"
                             " ORDER BY entry_id DESC LIMIT 25"),
        "inputs": startable_inputs(conn),
        "evaluation": eval_results(),
    }
