"""Validate the fictional fixtures, join them, and load them into SQLite.

Usage:  python -m app.data_loader            # builds data/app.db from data/
        python -m app.data_loader --check    # validate only

Validation is structural: every reference resolves, money is exact, statuses
and dates are valid, nothing is counted twice. Business exceptions on purpose
(missing room, unknown sender, $1,350 invoice) are valid data; catching them is
the workflow's job, not the loader's.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.contracts import Clause, load_contracts
from app.db import connect, init_db
from app.finance.budget import Commitment, Ledger, PlannedItem, Posting
from app.models import CostCategory, FinanceStatus, ServiceStatus, normalize_invoice_number

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

FILES = ["sites", "assets", "vendors", "users", "maintenance_schedule", "tickets", "work_orders",
         "messages", "quotes", "invoices", "commitments", "postings", "budget"]


class FixtureError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__(f"{len(errors)} fixture error(s):\n  " + "\n  ".join(errors))
        self.errors = errors


@dataclass
class Fixtures:
    data: dict[str, Any]
    clauses: list[Clause]
    errors: list[str] = field(default_factory=list)

    def __getitem__(self, name: str) -> Any:
        return self.data[name]


def read_fixtures(data_dir: Path = DATA_DIR) -> Fixtures:
    data = {}
    for name in FILES:
        with open(data_dir / "fixtures" / f"{name}.json", encoding="utf-8") as f:
            data[name] = json.load(f)
    clauses = load_contracts(data_dir / "contracts", relative_to=data_dir.parent)
    return Fixtures(data, clauses)


# --- validation -------------------------------------------------------------

def _money(value: Any, where: str, errors: list[str]) -> Decimal | None:
    if not isinstance(value, str):
        errors.append(f"{where}: amount must be a string like \"1200.00\" (got {value!r})")
        return None
    try:
        d = Decimal(value)
    except InvalidOperation:
        errors.append(f"{where}: invalid amount {value!r}")
        return None
    if d <= 0 or d.as_tuple().exponent < -2:
        errors.append(f"{where}: amount must be positive with at most 2 decimals ({value})")
    return d


def _when(value: Any, where: str, errors: list[str], optional: bool = False) -> None:
    if value is None and optional:
        return
    try:
        (datetime if "T" in str(value) else date).fromisoformat(str(value))
    except ValueError:
        errors.append(f"{where}: invalid date {value!r}")


def _unique(rows: list[dict], key: str, label: str, errors: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        if r[key] in out:
            errors.append(f"{label}: duplicate {key} {r[key]}")
        out[r[key]] = r
    return out


def validate(fx: Fixtures) -> list[str]:
    e: list[str] = []
    sites = _unique(fx["sites"], "site_id", "sites", e)
    assets = _unique(fx["assets"], "asset_id", "assets", e)
    vendors = _unique(fx["vendors"], "vendor_id", "vendors", e)
    users = _unique(fx["users"], "user_id", "users", e)
    tickets = _unique(fx["tickets"], "ticket_id", "tickets", e)
    work_orders = _unique(fx["work_orders"], "work_order_id", "work_orders", e)
    messages = _unique(fx["messages"], "message_id", "messages", e)
    _unique(fx["quotes"], "quote_id", "quotes", e)
    _unique(fx["maintenance_schedule"], "visit_id", "maintenance_schedule", e)
    categories = {c.value for c in CostCategory}

    for a in assets.values():
        if a["site_id"] not in sites:
            e.append(f"asset {a['asset_id']}: unknown site {a['site_id']}")

    contacts = [c for v in vendors.values() for c in v["contacts"]]
    if len(contacts) != len(set(contacts)):
        e.append("vendors: a contact email belongs to more than one vendor")

    for t in tickets.values():
        w = f"ticket {t['ticket_id']}"
        if t["submitted_by"] not in users:
            e.append(f"{w}: unknown user {t['submitted_by']}")
        _when(t["submitted_at"], w, e)
        if t["site_id"] is not None:
            if t["site_id"] not in sites:
                e.append(f"{w}: unknown site {t['site_id']}")
            elif t["room"] is not None and t["room"] not in sites[t["site_id"]]["rooms"]:
                e.append(f"{w}: room {t['room']} is not at site {t['site_id']}")
        if t["asset_id"] is not None:
            asset = assets.get(t["asset_id"])
            if asset is None:
                e.append(f"{w}: unknown asset {t['asset_id']}")
            elif t["site_id"] is not None and asset["site_id"] != t["site_id"]:
                e.append(f"{w}: asset {t['asset_id']} is not at site {t['site_id']}")

    for wo in work_orders.values():
        w = f"work order {wo['work_order_id']}"
        if wo["ticket_id"] is not None and wo["ticket_id"] not in tickets:
            e.append(f"{w}: unknown ticket {wo['ticket_id']}")
        if wo["vendor_id"] is not None and wo["vendor_id"] not in vendors:
            e.append(f"{w}: unknown vendor {wo['vendor_id']}")
        if wo["service_status"] not in {s.value for s in ServiceStatus}:
            e.append(f"{w}: invalid service_status {wo['service_status']}")
        if wo["finance_status"] not in {s.value for s in FinanceStatus}:
            e.append(f"{w}: invalid finance_status {wo['finance_status']}")
        if wo["category"] not in categories:
            e.append(f"{w}: invalid category {wo['category']}")
        _when(wo["created_at"], w, e)
        _when(wo["updated_at"], w, e)

    for v in fx["maintenance_schedule"]:
        w = f"schedule {v['visit_id']}"
        for a in v["assets"]:
            if a not in assets or not assets[a]["covered"]:
                e.append(f"{w}: asset {a} is unknown or not covered")
        if v["work_order_id"] is not None and v["work_order_id"] not in work_orders:
            e.append(f"{w}: unknown work order {v['work_order_id']}")
        _when(v["completed_on"], w, e, optional=True)
    if any(c.clause_id == "" for c in fx.clauses):
        e.append("contracts: empty clause id")
    clause_ids = {c.clause_id for c in fx.clauses}
    for v in fx["maintenance_schedule"]:
        if v["contract_clause"] not in clause_ids:
            e.append(f"schedule {v['visit_id']}: cites unknown clause {v['contract_clause']}")

    for m in messages.values():
        w = f"message {m['message_id']}"
        if m["work_order_id"] is not None and m["work_order_id"] not in work_orders:
            e.append(f"{w}: unknown work order {m['work_order_id']}")
        _when(m["sent_at"], w, e)

    for q in fx["quotes"]:
        w = f"quote {q['quote_id']}"
        _money(q["amount"], w, e)
        if q["work_order_id"] not in work_orders:
            e.append(f"{w}: unknown work order {q['work_order_id']}")
        if q["vendor_id"] not in vendors:
            e.append(f"{w}: unknown vendor {q['vendor_id']}")
        if q.get("source_message_id") and q["source_message_id"] not in messages:
            e.append(f"{w}: unknown message {q['source_message_id']}")

    invoice_keys: dict[tuple[str, str], Decimal | None] = {}
    for inv in fx["invoices"]:
        w = f"invoice {inv['vendor_id']} {inv['invoice_number']}"
        amount = _money(inv["amount"], w, e)
        if inv["vendor_id"] not in vendors:
            e.append(f"{w}: unknown vendor")
        if inv["work_order_id"] not in work_orders:
            e.append(f"{w}: unknown work order {inv['work_order_id']}")
        _when(inv["received_at"], w, e)
        invoice_keys[(inv["vendor_id"], normalize_invoice_number(inv["invoice_number"]))] = amount

    committed_wos = set()
    for c in fx["commitments"]:
        w = f"commitment {c['work_order_id']}"
        _money(c["amount"], w, e)
        wo = work_orders.get(c["work_order_id"])
        if wo is None:
            e.append(f"{w}: unknown work order")
        elif wo["finance_status"] not in {"committed", "awaiting_invoice", "invoice_mismatch", "invoice_matched"}:
            e.append(f"{w}: work order finance status is {wo['finance_status']}")
        if c["category"] not in categories:
            e.append(f"{w}: invalid category")
        if c["work_order_id"] in committed_wos:
            e.append(f"{w}: more than one open commitment")
        committed_wos.add(c["work_order_id"])

    posting_keys = set()
    for p in fx["postings"]:
        key = (p["vendor_id"], normalize_invoice_number(p["invoice_number"]))
        w = f"posting {p['vendor_id']} {p['invoice_number']}"
        amount = _money(p["amount"], w, e)
        if key in posting_keys:
            e.append(f"{w}: posted twice")
        posting_keys.add(key)
        if key not in invoice_keys:
            e.append(f"{w}: no matching invoice")
        elif amount is not None and invoice_keys[key] is not None:
            disputed = Decimal(p.get("disputed", "0"))
            if amount + disputed != invoice_keys[key]:
                e.append(f"{w}: amount + disputed does not equal the invoice amount")
        wo = work_orders.get(p["work_order_id"])
        if wo is None:
            e.append(f"{w}: unknown work order")
        else:
            if wo["finance_status"] != "posted":
                e.append(f"{w}: work order finance status is {wo['finance_status']}, expected posted")
            if wo["category"] != p["category"]:
                e.append(f"{w}: category differs from work order")
        if p["work_order_id"] in committed_wos:
            e.append(f"{w}: work order is both committed and posted (double count)")

    for line in fx["budget"]["budget_lines"]:
        _money(line["amount"], f"budget {line['fiscal_year']} {line['category']}", e)
    for item in fx["budget"]["planned_items"]:
        w = f"planned item {item['item_id']}"
        _money(item["amount"], w, e)
        if item["work_order_id"] is not None and item["work_order_id"] not in work_orders:
            e.append(f"{w}: unknown work order")
        if item["category"] not in categories:
            e.append(f"{w}: invalid category")

    return e


# --- loading ----------------------------------------------------------------

def _d(x: date | None) -> str | None:
    return x.isoformat() if x else None


def insert_all(conn: sqlite3.Connection, fx: Fixtures) -> None:
    with conn:
        conn.executemany("INSERT INTO users (user_id, name, role, active) VALUES (?, ?, ?, ?)",
                         [(u["user_id"], u["name"], u["role"], int(u["active"])) for u in fx["users"]])
        conn.executemany("INSERT INTO sites VALUES (?, ?, ?)",
                         [(s["site_id"], s["name"], s["address"]) for s in fx["sites"]])
        conn.executemany("INSERT INTO rooms VALUES (?, ?)",
                         [(s["site_id"], r) for s in fx["sites"] for r in s["rooms"]])
        conn.executemany("INSERT INTO assets VALUES (?, ?, ?, ?, ?)",
                         [(a["asset_id"], a["site_id"], a["type"], a["serves"], int(a["covered"]))
                          for a in fx["assets"]])
        conn.executemany("INSERT INTO vendors VALUES (?, ?, ?, ?, ?)",
                         [(v["vendor_id"], v["name"], v["phone_on_file"], v["remit_to"], int(v["approved"]))
                          for v in fx["vendors"]])
        conn.executemany("INSERT INTO vendor_contacts VALUES (?, ?)",
                         [(v["vendor_id"], c) for v in fx["vendors"] for c in v["contacts"]])
        conn.executemany(
            "INSERT INTO contract_clauses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(c.clause_id, c.doc_id, c.contract_id, c.vendor_id, c.site_id, c.title,
              _d(c.effective_from), _d(c.effective_to), c.superseded_by, _d(c.superseded_from),
              c.text, c.source_doc) for c in fx.clauses])
        conn.executemany(
            "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(t["ticket_id"], t["submitted_by"], t["submitted_at"], t["site_id"], t["room"],
              t["asset_id"], t["description"]) for t in fx["tickets"]])
        conn.executemany(
            "INSERT INTO work_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(w["work_order_id"], w["ticket_id"], w["origin"], w["vendor_id"], w["service_status"],
              w["finance_status"], w["category"], w["version"], w["created_at"], w["updated_at"])
             for w in fx["work_orders"]])
        conn.executemany(
            "INSERT INTO maintenance_schedule VALUES (?, ?, ?, ?, ?, ?)",
            [(v["visit_id"], v["contract_clause"], v["due_month"], json.dumps(v["assets"]),
              v["completed_on"], v["work_order_id"]) for v in fx["maintenance_schedule"]])
        conn.executemany(
            "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(m["message_id"], m["thread_id"], m["work_order_id"], m["direction"], m["audience"],
              m["sender"], m["recipient"], m["subject"], m["body"], m["sent_at"])
             for m in fx["messages"]])
        conn.executemany(
            "INSERT INTO quotes VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(q["quote_id"], q["work_order_id"], q["vendor_id"], q["amount"], q.get("scope"),
              q.get("source_message_id"), q["received_at"]) for q in fx["quotes"]])
        conn.executemany(
            "INSERT INTO invoices (vendor_id, invoice_number, invoice_key, work_order_id, amount,"
            " remit_to, received_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(i["vendor_id"], i["invoice_number"], normalize_invoice_number(i["invoice_number"]),
              i["work_order_id"], i["amount"], i["remit_to"], i["received_at"]) for i in fx["invoices"]])
        conn.executemany(
            "INSERT INTO commitments VALUES (?, ?, ?, ?)",
            [(c["work_order_id"], c["amount"], c["category"], c["period"]) for c in fx["commitments"]])
        conn.executemany(
            "INSERT INTO postings (vendor_id, invoice_key, work_order_id, amount, disputed, category,"
            " period, posted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(p["vendor_id"], normalize_invoice_number(p["invoice_number"]), p["work_order_id"],
              p["amount"], p.get("disputed", "0"), p["category"], p["period"], p["posted_at"])
             for p in fx["postings"]])
        conn.executemany(
            "INSERT INTO planned_items VALUES (?, ?, ?, ?, ?, ?)",
            [(i["item_id"], i["work_order_id"], i["amount"], i["category"], i["period"], int(i["recurring"]))
             for i in fx["budget"]["planned_items"]])
        conn.executemany(
            "INSERT INTO budget_lines VALUES (?, ?, ?)",
            [(b["fiscal_year"], b["category"], b["amount"]) for b in fx["budget"]["budget_lines"]])


def load_all(conn: sqlite3.Connection, data_dir: Path = DATA_DIR) -> Fixtures:
    """Validate everything first; write nothing if any check fails."""
    fx = read_fixtures(data_dir)
    errors = validate(fx)
    if errors:
        raise FixtureError(errors)
    init_db(conn)
    insert_all(conn, fx)
    return fx


# --- read back for the finance code ------------------------------------------

def ledger_from_db(conn: sqlite3.Connection) -> Ledger:
    ledger = Ledger()
    for r in conn.execute("SELECT * FROM commitments"):
        ledger.commitments[r["work_order_id"]] = Commitment(
            r["work_order_id"], Decimal(r["amount"]), CostCategory(r["category"]), r["period"])
    for r in conn.execute(
        "SELECT p.*, (SELECT MIN(i.invoice_number) FROM invoices i"  # one row even if received twice
        "  WHERE i.vendor_id = p.vendor_id AND i.invoice_key = p.invoice_key) AS invoice_number"
        " FROM postings p"
    ):
        posting = Posting(r["vendor_id"], r["invoice_number"], r["work_order_id"], Decimal(r["amount"]),
                          CostCategory(r["category"]), r["period"], Decimal(r["disputed"]))
        ledger.postings[posting.key] = posting
    return ledger


def planned_from_db(conn: sqlite3.Connection) -> list[PlannedItem]:
    return [
        PlannedItem(r["item_id"], Decimal(r["amount"]), CostCategory(r["category"]), r["period"],
                    bool(r["recurring"]), r["work_order_id"])
        for r in conn.execute("SELECT * FROM planned_items")
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="validate only; do not write a database")
    parser.add_argument("--db", default=str(DATA_DIR / "app.db"))
    args = parser.parse_args()

    if args.check:
        errors = validate(read_fixtures())
        if errors:
            raise SystemExit(str(FixtureError(errors)))
        print("fixtures OK")
        return

    db = Path(args.db)
    # Rebuild from scratch. Saved workflow runs (LangGraph checkpoints) go too, so a reset
    # demo has no paused runs that point at records that no longer exist.
    from app.config import settings

    checkpoints = DATA_DIR.parent / settings.checkpoint_path
    for path in (db, checkpoints):
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)
    conn = connect(db)
    try:
        load_all(conn)
        tables = ["users", "sites", "assets", "vendors", "contract_clauses", "tickets", "work_orders",
                  "messages", "quotes", "invoices", "commitments", "postings", "planned_items"]
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        print(f"loaded {db}")
        for t, n in counts.items():
            print(f"  {t:17} {n}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
