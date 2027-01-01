"""Durable, relational reference data for employee Facilities forms."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

ROOT = Path(__file__).resolve().parent
SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog_version(version INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS buildings(id TEXT PRIMARY KEY,label TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS issues(id TEXT PRIMARY KEY,label TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS locations(
 building_id TEXT REFERENCES buildings(id),id TEXT,label TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,
 PRIMARY KEY(building_id,id)
);
CREATE TABLE IF NOT EXISTS choices(
 building_id TEXT,issue_id TEXT REFERENCES issues(id),location_id TEXT,active INTEGER NOT NULL DEFAULT 1,
 PRIMARY KEY(building_id,issue_id,location_id), FOREIGN KEY(building_id,location_id) REFERENCES locations(building_id,id)
);
"""
QUERY = """
SELECT b.id AS building_id,b.label AS building_label,i.id AS issue_id,i.label AS issue_label,l.id AS location_id,l.label AS location_label
FROM choices c JOIN buildings b ON c.building_id=b.id JOIN issues i ON c.issue_id=i.id
JOIN locations l ON c.building_id=l.building_id AND c.location_id=l.id
WHERE b.active=1 AND i.active=1 AND l.active=1 AND c.active=1
"""


def catalog_db_path():
    return Path(os.environ.get("FACILITIES_CATALOG_DB", str(ROOT/".facilities-data"/"catalog.sqlite"))).expanduser().resolve()


def seed_once(db):
    if db.execute("SELECT 1 FROM catalog_version WHERE version=1").fetchone():
        return
    data=json.loads((ROOT/"demo_data"/"facility-catalog-seed.json").read_text(encoding="utf-8"))
    db.executemany("INSERT INTO issues(id,label) VALUES (?,?)", data["issue_labels"].items())
    for b, info in data["buildings"].items():
        db.execute("INSERT INTO buildings(id,label) VALUES (?,?)", (b,info["label"]))
        for issue, locations in info["issues"].items():
            for loc, label in locations.items():
                db.execute("INSERT OR IGNORE INTO locations(building_id,id,label) VALUES (?,?,?)",(b,loc,label))
                db.execute("INSERT INTO choices(building_id,issue_id,location_id) VALUES (?,?,?)",(b,issue,loc))
    db.execute("INSERT INTO catalog_version VALUES (1)")


@contextmanager
def connection():
    path=catalog_db_path()
    path.parent.mkdir(parents=True,exist_ok=True)
    db=connect_sqlite(path,timeout=8)
    try:
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        if not db.execute("SELECT 1 FROM catalog_version WHERE version=1").fetchone():
            with db:
                db.execute("BEGIN IMMEDIATE")
                seed_once(db)
        yield db
    finally:
        db.close()


def read_catalog():
    output={"buildings":{},"issue_labels":{}}
    with connection() as db:
        for row in db.execute(QUERY+" ORDER BY b.id,i.rowid,l.id"):
            building=output["buildings"].setdefault(row["building_id"],{"label":row["building_label"],"issues":{}})
            building["issues"].setdefault(row["issue_id"],{})[row["location_id"]]=row["location_label"]
            output["issue_labels"][row["issue_id"]]=row["issue_label"]
    return output


def validate_choice(building,issue,location):
    with connection() as db:
        db.execute("BEGIN")
        result=db.execute(QUERY+" AND b.id=? AND i.id=? AND l.id=?",(building,issue,location)).fetchone()
        if not result:
            return None
        available={row["issue_id"] for row in db.execute(QUERY+" AND b.id=?",(building,))}
        return result["building_label"]+" / "+result["location_label"], available
