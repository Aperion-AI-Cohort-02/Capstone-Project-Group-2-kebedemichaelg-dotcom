"""Paths and connection for split services; legacy defaults stay compatible."""
import sqlite3
import tempfile
from pathlib import Path

from ..config import configured_path

def checkpoint_connection():
    return sqlite3.connect(str(configured_path("FACILITIES_CHECKPOINT_DB", "checkpoints.sqlite")),
                           check_same_thread=False)

def store_path(variable, default_name):
    path = configured_path(variable, Path(tempfile.gettempdir()) / "Group2FacilitiesManualBuild" / default_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
