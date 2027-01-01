"""One optional fictional photo per ticket; raw images never enter the graph or model."""
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import os
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

from PIL import Image, ImageOps

MAX_PHOTO = 1_500_000


def normalize(value):
    """Decode a small JPEG/PNG, remove metadata, and store a bounded JPEG copy."""
    try:
        raw = b64decode(value, validate=True)
        if not raw or len(raw) > MAX_PHOTO:
            raise ValueError("Use a JPG or PNG photo under 1.5 MB.")
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG")) as photo:
            if photo.width * photo.height > 12_000_000 or getattr(photo, "n_frames", 1) != 1:
                raise ValueError("Use a single photo up to 12 megapixels.")
            adjusted = ImageOps.exif_transpose(photo).convert("RGB")
            adjusted.thumbnail((1400, 1400))
            out = BytesIO()
            adjusted.save(out, "JPEG", quality=82, optimize=True)
        cleaned = out.getvalue()
        if len(cleaned) > MAX_PHOTO:
            raise ValueError("Use a JPG or PNG photo under 1.5 MB.")
        return cleaned
    except (Base64Error, OSError, Image.DecompressionBombError, SyntaxError, TypeError) as exc:
        raise ValueError("This file is not a readable JPG or PNG photo.") from exc


def connect():
    conn = connect_sqlite(os.environ["FACILITIES_TICKET_PHOTOS_DB"], timeout=5)
    conn.execute("""CREATE TABLE IF NOT EXISTS ticket_photos (
        ticket_id TEXT PRIMARY KEY, attached_at TEXT NOT NULL, sha256 TEXT NOT NULL,
        photo BLOB NOT NULL)""")
    return conn


def save(ticket_id, photo):
    with closing(connect()) as conn, conn:
        conn.execute("INSERT INTO ticket_photos VALUES (?, ?, ?, ?)",
                     (ticket_id, datetime.now(timezone.utc).isoformat(),
                      sha256(photo).hexdigest(), photo))


def read(ticket_id, include_photo):
    fields = "attached_at, sha256" + (", photo" if include_photo else "")
    with closing(connect()) as conn:
        row = conn.execute("SELECT " + fields + " FROM ticket_photos WHERE ticket_id=?",
                           (ticket_id,)).fetchone()
    if row is None:
        return None
    result = {"attached_at": row[0], "sha256": row[1], "mime_type": "image/jpeg"}
    if include_photo:
        if sha256(row[2]).hexdigest() != row[1]:
            raise ValueError("Saved photo could not be verified.")
        result["content"] = b64encode(row[2]).decode("ascii")
    return result
