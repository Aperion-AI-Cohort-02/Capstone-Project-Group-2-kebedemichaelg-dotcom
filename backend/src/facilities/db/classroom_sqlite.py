"""Explicit, fresh-fixture-only one-file Layout B experiment."""
import os
from pathlib import Path
import sqlite3

VARIABLE = "FACILITIES_CLASSROOM_SQLITE"
APPLICATION_ID = 0x46414331


def classroom_path():
    raw = os.getenv(VARIABLE)
    if raw:
        if os.getenv("FACILITIES_RUNTIME_MODE") != "demo":
            raise RuntimeError("Classroom SQLite requires explicit demo runtime.")
        return Path(raw).resolve()
    return None


def initialize(directory):
    path = classroom_path()
    marker = directory / ".classroom-sqlite-layout"
    if path is None:
        if marker.exists():
            raise RuntimeError("Use a separate directory for split and classroom layouts.")
        return None
    if path.parent != directory or path.suffix.lower() != ".sqlite":
        raise RuntimeError("Classroom SQLite must be a .sqlite file immediately inside its dedicated data directory.")
    if any(item != path for item in directory.glob("*.sqlite")):
        raise RuntimeError("Use an empty, separate data directory for classroom consolidation.")
    if marker.exists() and marker.read_text(encoding="utf-8") != path.name:
        raise RuntimeError("Classroom configuration does not match the data directory marker.")
    if path.exists():
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise RuntimeError("Refusing to reuse a database not created by classroom mode.")
        finally:
            db.close()
        if not marker.exists():
            marker.write_text(path.name, encoding="utf-8")
        return path
    # Reserve the new file without overwriting anything, even on a startup race.
    with path.open("xb"):
        pass
    db = sqlite3.connect(path)
    try:
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
            raise RuntimeError("The classroom database requires local WAL support.")
    finally:
        db.close()
    marker.write_text(path.name, encoding="utf-8")
    return path


def derived_path(directory, name):
    path = classroom_path()
    directory = Path(directory).resolve()
    return path if path is not None and path.parent == directory else directory / name


def connect_sqlite(database, *args, **kwargs):
    """Pin FK checks per candidate connection; preserve split/legacy behavior."""
    path = classroom_path()
    value = str(database)
    candidate = path is not None and (
        value.split("?", 1)[0] == path.as_uri() or
        (not value.startswith("file:") and Path(value).resolve() == path)
    )
    if candidate:
        kwargs["timeout"] = max(10, kwargs.get("timeout", 5))
    db = sqlite3.connect(database, *args, **kwargs)
    if candidate:
        try:
            db.execute("PRAGMA foreign_keys=ON")
        except BaseException:
            db.close()
            raise
    return db
