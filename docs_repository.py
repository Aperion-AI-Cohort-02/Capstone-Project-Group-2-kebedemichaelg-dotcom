"""Persistent SQLite catalog of the known fictional PDFs, never a source of contract terms."""
from argparse import ArgumentParser
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
import tempfile

from pypdf import PdfReader
from pypdf.errors import PdfReadError

_FILES = {
    "contract-DEMO-ELEV-2026.pdf": ("DEMO-ELEV-2026", "contract", "Document ID"),
    "contract-DEMO-GEN-2026.pdf": ("DEMO-GEN-2026", "contract", "Document ID"),
    "contract-DEMO-HVAC-2025.pdf": ("DEMO-HVAC-2025", "contract", "Document ID"),
    "contract-DEMO-HVAC-2026.pdf": ("DEMO-HVAC-2026", "contract", "Document ID"),
    "contract-DEMO-PEST-2026.pdf": ("DEMO-PEST-2026", "contract", "Document ID"),
    "invoice-DEMO-INV-204.pdf": ("DEMO-INV-204", "invoice", "Invoice ID"),
    "invoice-DEMO-INV-HVAC204.pdf": ("DEMO-INV-HVAC204", "invoice", "Invoice ID"),
    "invoice-DEMO-INV-HVAC204-CORRECTED.pdf": ("DEMO-INV-HVAC204-CORRECTED", "invoice", "Invoice ID"),
    "quote-DEMO-QUOTE-204.pdf": ("DEMO-QUOTE-204", "quote", "Quote ID"),
    "quote-DEMO-QUOTE-HVAC204.pdf": ("DEMO-QUOTE-HVAC204", "quote", "Quote ID"),
}
_FILES.update({"invoice-DEMO-INV-PORTAL-HVAC204.pdf": ("DEMO-INV-PORTAL-HVAC204", "invoice", "Invoice ID"),
               "quote-DEMO-QUOTE-PORTAL-HVAC204.pdf": ("DEMO-QUOTE-PORTAL-HVAC204", "quote", "Quote ID")})
_DEFAULT_FOLDER = "Group2FacilitiesManualBuild"
_MAX_PDF_BYTES = 2 * 1024 * 1024
_PROFILE_PATH = Path(__file__).with_name("demo_data")
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS documents(
        file_name TEXT PRIMARY KEY,
        document_id TEXT UNIQUE NOT NULL,
        kind TEXT NOT NULL,
        source_sha256 TEXT NOT NULL,
        page INTEGER NOT NULL CHECK(page=1),
        extracted_text TEXT NOT NULL,
        indexed_at_utc TEXT NOT NULL
    )
"""


def registry_path():
    configured = os.getenv("FACILITIES_DOCUMENT_DB", "").strip()
    if configured:
        return configured
    folder = Path(tempfile.gettempdir()) / _DEFAULT_FOLDER
    folder.mkdir(exist_ok=True)
    return str(folder / "documents.sqlite")


def _extract(name, source_root):
    if name not in _FILES:
        raise ValueError("Unknown fictional PDF.")
    doc_id, kind, id_label = _FILES[name]
    directory = Path(source_root).resolve()
    path = (directory / name).resolve()
    if path.parent != directory or path.name != name:
        raise ValueError("Invalid fictional PDF location.")
    with path.open("rb") as source:
        content = source.read(_MAX_PDF_BYTES + 1)
    if not content.startswith(b"%PDF-") or len(content) > _MAX_PDF_BYTES:
        raise ValueError("Invalid fictional PDF.")
    try:
        pdf = PdfReader(BytesIO(content))
        if len(pdf.pages) != 1:
            raise ValueError("Fictional document must have exactly one page.")
        extracted = pdf.pages[0].extract_text()
    except (PdfReadError, IndexError) as exc:
        raise ValueError("Fictional PDF could not be read.") from exc
    markers = [line.partition(":")[2].strip() for line in extracted.splitlines()
               if line.partition(":")[0].strip() == id_label]
    if markers != [doc_id]:
        raise ValueError("The PDF identity does not match the fictional registry.")
    return doc_id, kind, sha256(content).hexdigest(), extracted


def read_demo_pdf_page(name, source_root=_PROFILE_PATH):
    """Read one allowlisted actual PDF and synchronize its search/provenance entry."""
    doc_id, kind, digest, text = _extract(name, source_root)
    try:
        with closing(connect_sqlite(registry_path(), timeout=5)) as db, db:
            db.execute(_SCHEMA)
            db.execute("""
                INSERT INTO documents VALUES (?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(file_name) DO UPDATE SET
                    source_sha256=excluded.source_sha256,
                    extracted_text=excluded.extracted_text,
                    indexed_at_utc=excluded.indexed_at_utc
                WHERE documents.source_sha256<>excluded.source_sha256
                   OR documents.extracted_text<>excluded.extracted_text
            """, (name, doc_id, kind, digest, text, datetime.now(timezone.utc).isoformat()))
    except sqlite3.Error as exc:
        raise OSError("The fictional document index is unavailable.") from exc
    # Never return cached/search text instead of the bytes verified above.
    return text


def index_demo_documents(source_root=_PROFILE_PATH):
    for name in _FILES:
        read_demo_pdf_page(name, source_root)
    return len(_FILES)


def list_registered_documents(kind=None):
    """Read catalog metadata only; extracted contents are not needed for listing."""
    if kind not in {None, "contract", "invoice", "quote"}:
        raise ValueError("Unknown document category.")
    with closing(connect_sqlite(registry_path(), timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute(_SCHEMA)
        result = db.execute("""SELECT file_name, document_id, kind, source_sha256, page, indexed_at_utc
                              FROM documents WHERE (? IS NULL OR kind=?) ORDER BY kind, document_id""",
                            (kind, kind))
        return [dict(row) for row in result]


if __name__ == "__main__":
    parser = ArgumentParser(description="Index the ten fictional source PDFs.")
    parser.parse_args()
    print(f"Indexed {index_demo_documents()} fictional documents.")
