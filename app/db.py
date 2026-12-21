"""SQLite business records and approval history.

The LangGraph checkpoint is stored separately (see app/graph). UNIQUE keys here
back the "write once" rule: one posting per invoice, one execution per approved action.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (               -- server-side roles; approvals check this, not the client
    user_id         TEXT PRIMARY KEY,
    name            TEXT,
    role            TEXT NOT NULL,     -- manager | facilities | finance | employee
    active          INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS sites (
    site_id         TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    address         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rooms (
    site_id         TEXT NOT NULL REFERENCES sites(site_id),
    room            TEXT NOT NULL,
    PRIMARY KEY (site_id, room)        -- "204" exists at more than one site (#2)
);

CREATE TABLE IF NOT EXISTS assets (
    asset_id        TEXT PRIMARY KEY,
    site_id         TEXT NOT NULL REFERENCES sites(site_id),
    type            TEXT NOT NULL,
    serves          TEXT,
    covered         INTEGER NOT NULL   -- listed in the HVAC contract §3
);

CREATE TABLE IF NOT EXISTS vendors (               -- approved vendor directory
    vendor_id       TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    phone_on_file   TEXT,
    remit_to        TEXT,              -- known payment details; never updated by the app
    approved        INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS vendor_contacts (       -- only these addresses are trusted senders (#16)
    vendor_id       TEXT NOT NULL REFERENCES vendors(vendor_id),
    email           TEXT NOT NULL UNIQUE,
    PRIMARY KEY (vendor_id, email)
);

CREATE TABLE IF NOT EXISTS contract_clauses (
    clause_id       TEXT PRIMARY KEY,  -- citation, e.g. "HVAC-2026-MSA §4.2"
    doc_id          TEXT NOT NULL,
    contract_id     TEXT NOT NULL,
    vendor_id       TEXT NOT NULL REFERENCES vendors(vendor_id),
    site_id         TEXT NOT NULL REFERENCES sites(site_id),
    title           TEXT NOT NULL,
    effective_from  TEXT NOT NULL,     -- ISO date
    effective_to    TEXT,
    superseded_by   TEXT,              -- clause_id of the amendment clause that replaces it
    superseded_from TEXT,              -- date the replacement takes effect
    text            TEXT NOT NULL,
    source_doc      TEXT NOT NULL      -- file path for citation
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id       TEXT PRIMARY KEY,
    submitted_by    TEXT NOT NULL REFERENCES users(user_id),
    submitted_at    TEXT NOT NULL,
    site_id         TEXT REFERENCES sites(site_id),   -- may be missing (#1, #2)
    room            TEXT,
    asset_id        TEXT REFERENCES assets(asset_id),
    description     TEXT NOT NULL      -- untrusted text: data, not instructions
);

CREATE TABLE IF NOT EXISTS maintenance_schedule (
    visit_id        TEXT PRIMARY KEY,
    contract_clause TEXT NOT NULL,
    due_month       TEXT NOT NULL,     -- YYYY-MM
    assets_json     TEXT NOT NULL,
    completed_on    TEXT,
    work_order_id   TEXT UNIQUE REFERENCES work_orders(work_order_id)  -- one work order per visit (#43)
);

CREATE TABLE IF NOT EXISTS budget_lines (
    fiscal_year     INTEGER NOT NULL,
    category        TEXT NOT NULL CHECK (category IN ('capex', 'opex')),
    amount          TEXT NOT NULL,
    PRIMARY KEY (fiscal_year, category)
);

CREATE TABLE IF NOT EXISTS work_orders (
    work_order_id   TEXT PRIMARY KEY,
    ticket_id       TEXT REFERENCES tickets(ticket_id),
    origin          TEXT NOT NULL CHECK (origin IN ('ticket', 'scheduled', 'project')),
    vendor_id       TEXT REFERENCES vendors(vendor_id),
    service_status  TEXT NOT NULL,
    finance_status  TEXT NOT NULL,
    category        TEXT CHECK (category IN ('capex', 'opex')),
    version         INTEGER NOT NULL DEFAULT 1,   -- bumped on every change; approvals bind to it
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (                  -- simulated inbox / outbox
    message_id      TEXT PRIMARY KEY,  -- the email Message-ID: a replayed reply has the same one (#19)
    thread_id       TEXT,
    work_order_id   TEXT REFERENCES work_orders(work_order_id),
    direction       TEXT NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    audience        TEXT NOT NULL CHECK (audience IN ('employee', 'vendor', 'internal')),
    sender          TEXT NOT NULL,
    recipient       TEXT NOT NULL,
    subject         TEXT,
    body            TEXT NOT NULL,
    sent_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quotes (
    quote_id        TEXT PRIMARY KEY,
    work_order_id   TEXT NOT NULL REFERENCES work_orders(work_order_id),
    vendor_id       TEXT NOT NULL REFERENCES vendors(vendor_id),
    amount          TEXT NOT NULL,     -- Decimal stored as text
    scope           TEXT,
    source_message_id TEXT REFERENCES messages(message_id),
    received_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (           -- every received copy is kept, duplicates included
    received_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id       TEXT NOT NULL REFERENCES vendors(vendor_id),
    invoice_number  TEXT NOT NULL,     -- as printed
    invoice_key     TEXT NOT NULL,     -- normalized number (app.models.normalize_invoice_number)
    work_order_id   TEXT NOT NULL REFERENCES work_orders(work_order_id),
    amount          TEXT NOT NULL,
    remit_to        TEXT,
    received_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commitments (
    work_order_id   TEXT PRIMARY KEY REFERENCES work_orders(work_order_id),
    amount          TEXT NOT NULL,
    category        TEXT NOT NULL CHECK (category IN ('capex', 'opex')),
    period          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS postings (
    vendor_id       TEXT NOT NULL REFERENCES vendors(vendor_id),
    invoice_key     TEXT NOT NULL,
    work_order_id   TEXT NOT NULL REFERENCES work_orders(work_order_id),
    amount          TEXT NOT NULL,     -- amount counted as actual
    disputed        TEXT NOT NULL DEFAULT '0',  -- billed but rejected (e.g. the $150 excess)
    category        TEXT NOT NULL CHECK (category IN ('capex', 'opex')),
    period          TEXT NOT NULL,
    posted_at       TEXT NOT NULL,
    PRIMARY KEY (vendor_id, invoice_key)          -- one posting per vendor invoice number (#34)
);

CREATE TABLE IF NOT EXISTS planned_items (
    item_id         TEXT PRIMARY KEY,
    work_order_id   TEXT,
    amount          TEXT NOT NULL,
    category        TEXT NOT NULL CHECK (category IN ('capex', 'opex')),
    period          TEXT NOT NULL,
    recurring       INTEGER NOT NULL
);


CREATE TABLE IF NOT EXISTS decisions (           -- manager decisions (see app/guards/decisions.py)
    decision_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id       TEXT NOT NULL,
    situation           TEXT NOT NULL,
    option              TEXT NOT NULL,
    effect              TEXT NOT NULL CHECK (effect IN ('proceed', 'hold', 'reject', 'route')),
    action_fingerprint  TEXT,          -- set for 'proceed': the exact action approved
    approver_id         TEXT NOT NULL REFERENCES users(user_id),
    decided_at          TEXT NOT NULL,
    expires_at          TEXT,
    revoked_at          TEXT,
    revoked_by          TEXT
);

CREATE TABLE IF NOT EXISTS executed_actions (
    fingerprint     TEXT PRIMARY KEY,  -- write once; a retry returns result_json
    action_type     TEXT NOT NULL,
    work_order_id   TEXT NOT NULL,
    decision_id     INTEGER NOT NULL REFERENCES decisions(decision_id),
    executed_at     TEXT NOT NULL,
    result_json     TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    entry_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id   TEXT,
    event           TEXT NOT NULL,     -- evidence | recommendation | decision | outcome
    detail_json     TEXT NOT NULL,     -- redact sensitive fields before writing
    created_at      TEXT NOT NULL
);
"""


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()
