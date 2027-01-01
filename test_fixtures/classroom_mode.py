"""Test-only opt-in for a dedicated synthetic single SQLite layout."""
from pathlib import Path
import os,sys,sqlite3
from contextlib import closing

def enable(directory):
    if "--classroom" not in sys.argv:
        return None
    root=Path(directory).resolve()
    path=root/"classroom.sqlite"
    os.environ["FACILITIES_CLASSROOM_SQLITE"]=str(path)
    from backend.src.facilities.db.classroom_sqlite import initialize
    initialize(root)
    return path

def verify(directory):
    if "--classroom" not in sys.argv:
        return
    root=Path(directory).resolve()
    path=root/"classroom.sqlite"
    assert list(root.glob("*.sqlite"))==[path],list(root.glob("*.sqlite"))
    configured={Path(v).resolve() for k,v in os.environ.items() if k.startswith("FACILITIES_") and k.endswith("_DB")}
    assert configured=={path},configured
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    print("PASS: only one application SQLite file; integrity and foreign keys verified.",flush=True)
