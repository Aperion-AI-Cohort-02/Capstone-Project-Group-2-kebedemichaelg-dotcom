"""Paths and connection for split services; legacy defaults stay compatible."""
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite
import tempfile
from pathlib import Path

from ..config import configured_path

def checkpoint_connection():
    return connect_sqlite(str(configured_path("FACILITIES_CHECKPOINT_DB", "checkpoints.sqlite")),
                           check_same_thread=False)

def store_path(variable, default_name):
    path = configured_path(variable, Path(tempfile.gettempdir()) / "Group2FacilitiesManualBuild" / default_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
