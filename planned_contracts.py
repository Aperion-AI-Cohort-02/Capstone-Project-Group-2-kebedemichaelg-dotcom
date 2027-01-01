"""Versioned fictional planned-maintenance PDFs stored in the existing document database."""
from argparse import ArgumentParser
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import re
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

from pypdf import PdfReader
from docs_repository import _SCHEMA, _MAX_PDF_BYTES, registry_path

ROOT = Path(__file__).resolve().parent
SEEDS = (
    ("elevator", "DEMO-ELEV-2026"),
    ("generator", "DEMO-GEN-2026"),
    ("hvac", "DEMO-HVAC-2026"),
    ("snow-landscaping", "DEMO-GROUNDS-2026"),
    ("pest-control", "DEMO-PEST-2026"),
    ("fire-sprinkler", "DEMO-SPRINKLER-2026"),
)
ID = re.compile(r"[A-Z0-9][A-Z0-9-]{2,75}\Z")
CATEGORY = re.compile(r"[a-z][a-z0-9-]{1,39}\Z")
SCHEMA = """
CREATE TABLE IF NOT EXISTS planned_maintenance_contracts(
    document_id TEXT PRIMARY KEY REFERENCES documents(document_id),
    family TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0),
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    site TEXT NOT NULL,
    vendor_id TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    expires_on TEXT NOT NULL CHECK(expires_on >= effective_date),
    schedule TEXT NOT NULL,
    pdf_sha256 TEXT NOT NULL CHECK(length(pdf_sha256) = 64),
    pdf_bytes BLOB NOT NULL CHECK(length(pdf_bytes) > 0),
    UNIQUE(family, revision)
);
CREATE TABLE IF NOT EXISTS planned_contract_clauses(
    document_id TEXT NOT NULL REFERENCES planned_maintenance_contracts(document_id),
    page_number INTEGER NOT NULL CHECK(page_number>=1),
    clause_id TEXT NOT NULL, clause_text TEXT NOT NULL, pdf_sha256 TEXT NOT NULL,
    PRIMARY KEY(document_id,page_number,clause_id)
)
"""


def connect():
    db = connect_sqlite(registry_path(), timeout=5)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(_SCHEMA)
        db.executescript(SCHEMA)
        return db
    except Exception:
        db.close()
        raise


def prepare(path, category, family, revision):
    if not CATEGORY.fullmatch(category) or not ID.fullmatch(family) or revision < 1:
        raise ValueError("Valid category, agreement family, and positive revision are required.")
    path = Path(path)
    with path.open("rb") as source:
        raw = source.read(_MAX_PDF_BYTES + 1)
    if len(raw) > _MAX_PDF_BYTES or not raw.startswith(b"%PDF-"):
        raise ValueError("Expected a PDF no larger than 2 MiB.")
    pdf = PdfReader(BytesIO(raw))
    if not 1 <= len(pdf.pages) <= 100:
        raise ValueError("Expected a contract between 1 and 100 pages.")
    page = pdf.pages[0].extract_text()
    if "FICTIONAL TRAINING RECORD" not in page:
        raise ValueError("Only fictional training records can be imported.")
    lines = page.splitlines()

    def field(label):
        matches = [value.strip() for line in lines for key, sep, value in [line.partition(":")]
                   if sep and key.strip() == label]
        if len(matches) != 1 or not matches[0]:
            raise ValueError(f"Missing or ambiguous PDF field: {label}")
        return matches[0]

    doc_id = field("Document ID")
    if not ID.fullmatch(doc_id) or path.name != f"contract-{doc_id}.pdf":
        raise ValueError("PDF filename and Document ID must match.")
    effective = date.fromisoformat(field("Effective from")).isoformat()
    expiry = date.fromisoformat(field("Expires")).isoformat()
    if expiry < effective:
        raise ValueError("Expiry is earlier than the effective date.")
    return (doc_id, family, revision, category, lines[1], field("Site"), field("Vendor ID"), field("Asset ID"),
            effective, expiry, field("Clause PM-01"), sha256(raw).hexdigest(), raw, page)


def _extract_clauses(raw):
    rows = []
    for number, page in enumerate(PdfReader(BytesIO(raw)).pages, 1):
        # A clause may wrap across multiple lines on the same page.
        for match in re.finditer(r"^Clause ([A-Z]{1,5}-\d+):\s*(.*?)(?=^Clause |\Z)",
                                 page.extract_text(), re.M | re.S):
            rows.append((number, match[1], " ".join(match[2].split())))
    return rows


def _index_clauses(db, raw, ident, digest):
    count = db.execute("SELECT count(*) FROM planned_contract_clauses WHERE document_id=? AND pdf_sha256=?",
                       (ident, digest)).fetchone()[0]
    if not count:
        db.executemany("INSERT OR IGNORE INTO planned_contract_clauses VALUES (?,?,?,?,?)",
                       ((ident, page, code, body, digest) for page, code, body in _extract_clauses(raw)))


def find_planned_clauses(document_id, codes):
    """Use the index to locate clauses and independently verify against the original PDF pages."""
    raw = read_planned_contract_pdf(document_id)
    if raw is None:
        return []
    digest = sha256(raw).hexdigest()
    with closing(connect()) as db:
        indexed = {(row["page_number"],row["clause_id"],row["clause_text"]) for row in db.execute(
            """SELECT page_number,clause_id,clause_text FROM planned_contract_clauses
               WHERE document_id=? AND pdf_sha256=?""", (document_id,digest))}
    actual = _extract_clauses(raw)
    verified = [row for row in actual if row in indexed]
    if len(verified) != len(actual):
        # PDFs remain authoritative if a local index entry was tampered with or is absent.
        verified = actual
    selected = [row for row in verified if row[1] in codes]
    return selected or verified


def save(db, prepared):
    *row, text = prepared
    ident, family, revision, *_ = row
    digest = row[-2]
    existing = db.execute("SELECT * FROM planned_maintenance_contracts WHERE document_id=?", (ident,)).fetchone()
    if existing:
        if tuple(existing) != tuple(row):
            raise ValueError("This document ID already exists. Import a new document ID and revision.")
        _index_clauses(db, row[-1], ident, digest)
        return False
    db.execute("""INSERT INTO documents(file_name,document_id,kind,source_sha256,page,extracted_text,indexed_at_utc)
        VALUES(?,?,'contract',?,1,?,?) ON CONFLICT(document_id) DO NOTHING""",
        (f"contract-{ident}.pdf", ident, digest, text, datetime.now(timezone.utc).isoformat()))
    checked = db.execute("SELECT kind,source_sha256 FROM documents WHERE document_id=?", (ident,)).fetchone()
    if not checked or tuple(checked) != ("contract",digest):
        raise ValueError("Indexed document identity or checksum differs; use a new document ID.")
    db.execute("INSERT INTO planned_maintenance_contracts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
    _index_clauses(db, row[-1], ident, digest)
    return True


def seed_planned_contracts():
    prepared = [prepare(ROOT/"demo_data"/f"contract-{doc}.pdf",category,doc.rsplit("-",1)[0],1)
                for category,doc in SEEDS]
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return sum(save(db,entry) for entry in prepared)


def import_planned_contract(path, category, family, revision):
    prepared = prepare(path,category,family,revision)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return save(db,prepared)


def list_planned_contracts():
    with closing(connect()) as db:
        return [dict(row) for row in db.execute("""SELECT document_id,family,revision,category,title,site,vendor_id,
               asset_id,effective_date,expires_on,schedule,pdf_sha256
               FROM planned_maintenance_contracts ORDER BY category, family, revision DESC""")]


def read_planned_contract_pdf(document_id):
    if not ID.fullmatch(document_id):
        return None
    with closing(connect()) as db:
        row = db.execute("SELECT pdf_bytes,pdf_sha256 FROM planned_maintenance_contracts WHERE document_id=?",
                         (document_id,)).fetchone()
    if row is None:
        return None
    raw = row["pdf_bytes"]
    if sha256(raw).hexdigest() != row["pdf_sha256"]:
        raise ValueError("Stored contract failed its checksum.")
    return raw


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="SQLite document database to use")
    command = parser.add_subparsers(dest="operation", required=True)
    command.add_parser("seed")
    command.add_parser("list")
    load = command.add_parser("add")
    load.add_argument("--pdf",required=True)
    load.add_argument("--category",required=True)
    load.add_argument("--family",required=True)
    load.add_argument("--revision",required=True,type=int)
    args = parser.parse_args()
    target = Path(args.db).resolve()
    target.parent.mkdir(parents=True,exist_ok=True)
    os.environ["FACILITIES_DOCUMENT_DB"] = str(target)
    if args.operation == "seed":
        print(f"Inserted {seed_planned_contracts()} planned-maintenance contract(s).")
    elif args.operation == "add":
        print("Inserted." if import_planned_contract(args.pdf,args.category,args.family,args.revision) else "Already saved unchanged.")
    for row in list_planned_contracts():
        print(f"{row['document_id']} | r{row['revision']} | {row['site']} | {row['expires_on']} | {row['schedule']}")
