"""Fictional, standalone classroom rehearsal; never points at application data."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

# Explicit stable IDs and integer cents; no credentials or real records.
FIXTURES = {
    "tickets": (
        "CREATE TABLE tickets(id TEXT PRIMARY KEY, status TEXT NOT NULL);",
        "INSERT INTO tickets VALUES ('DEMO-204','review');",
        ("tickets",),
    ),
    "ledger": (
        """CREATE TABLE invoices(id TEXT PRIMARY KEY,ticket_id TEXT NOT NULL,cents INTEGER NOT NULL);
        CREATE TABLE audit(id TEXT PRIMARY KEY,invoice_id TEXT NOT NULL,event TEXT NOT NULL);""",
        """INSERT INTO invoices VALUES ('DEMO-INV-1','DEMO-204',12345);
        INSERT INTO audit VALUES ('DEMO-AUDIT-1','DEMO-INV-1','reviewed');""",
        ("invoices", "audit"),
    ),
    "access": (
        "CREATE TABLE grants(actor TEXT, ticket_id TEXT, role TEXT, PRIMARY KEY(actor,ticket_id,role));",
        "INSERT INTO grants VALUES ('fictional-user','DEMO-204','viewer');",
        ("grants",),
    ),
}
SPEC = (
    ("tickets", "tickets", ("id", "status"),
     "CREATE TABLE tickets(id TEXT PRIMARY KEY,status TEXT NOT NULL)"),
    ("ledger", "invoices", ("id", "ticket_id", "cents"),
     """CREATE TABLE invoices(id TEXT PRIMARY KEY,ticket_id TEXT NOT NULL REFERENCES tickets(id),
         cents INTEGER NOT NULL CHECK(cents>=0))"""),
    ("ledger", "audit", ("id", "invoice_id", "event"),
     "CREATE TABLE audit(id TEXT PRIMARY KEY,invoice_id TEXT NOT NULL REFERENCES invoices(id),event TEXT NOT NULL)"),
    ("access", "grants", ("actor", "ticket_id", "role"),
     """CREATE TABLE grants(actor TEXT NOT NULL,ticket_id TEXT NOT NULL REFERENCES tickets(id),
         role TEXT NOT NULL CHECK(role IN ('viewer','reviewer')), PRIMARY KEY(actor,ticket_id,role))"""),
)
STAMP = 0x46414350

def inspect_db(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchall():
        raise ValueError("Foreign-key check failed")

def connect_ro(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)

def seed(root):
    for name, (ddl, rows, tables) in FIXTURES.items():
        with closing(sqlite3.connect(root / f"{name}.sqlite")) as db:
            db.executescript(f"PRAGMA application_id={STAMP};" + ddl + rows)

def read_seed(path):
    db = connect_ro(path)
    if db.execute("PRAGMA application_id").fetchone()[0] != STAMP:
        db.close()
        raise ValueError("Only course rehearsal fixtures are supported")
    return db

def rehearse(root):
    """Snapshot sources first; any failed import removes its new target only."""
    dest = root / "unified.sqlite"
    snapshots = root / "snapshots"
    snapshots.mkdir()
    for name in FIXTURES:
        with closing(read_seed(root / f"{name}.sqlite")) as src:
            inspect_db(src)
            with closing(sqlite3.connect(snapshots / f"{name}.sqlite")) as copy:
                src.backup(copy)
                inspect_db(copy)
    created = False
    try:
        dest.touch(exist_ok=False)
        created = True
        with closing(sqlite3.connect(dest)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN")
                for name, table, columns, ddl in SPEC:
                    db.execute(ddl)
                    cols = ", ".join(columns)
                    marks = ", ".join("?" for _ in columns)
                    with closing(read_seed(snapshots / f"{name}.sqlite")) as src:
                        select = f"SELECT {cols} FROM {table} ORDER BY {cols}"
                        rows = src.execute(select).fetchall()
                        db.executemany(f"INSERT INTO {table}({cols}) VALUES ({marks})", rows)
                        if db.execute(select).fetchall() != rows:
                            raise ValueError("Imported rows did not match snapshot")
                inspect_db(db)
    except Exception:
        if created:
            dest.unlink(missing_ok=True)
        raise
    return dest

def restore(root):
    """Restore snapshots to NEW files; never overwrite source or application files."""
    target = root / "restored"
    target.mkdir()
    for name in FIXTURES:
        with closing(read_seed(root / "snapshots" / f"{name}.sqlite")) as src:
            with closing(sqlite3.connect(target / f"{name}.sqlite")) as dst:
                src.backup(dst)
                inspect_db(dst)
    return target

def logical_rows(path, tables):
    with closing(connect_ro(path)) as db:
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}

class MigrationTest(unittest.TestCase):
    def test_copy_keeps_ids_finance_audit_and_grants_and_restores(self):
        with TemporaryDirectory(prefix="facilities-fiction-only-") as scratch:
            root = Path(scratch)
            seed(root)
            original = {name: (root / f"{name}.sqlite").read_bytes() for name in FIXTURES}
            unified = rehearse(root)
            with closing(connect_ro(unified)) as db:
                inspect_db(db)
                self.assertEqual(db.execute("SELECT sum(cents) FROM invoices").fetchone(), (12345,))
                self.assertEqual(db.execute("SELECT id FROM tickets").fetchone(), ("DEMO-204",))
                self.assertEqual(db.execute("SELECT id FROM audit").fetchone(), ("DEMO-AUDIT-1",))
                self.assertEqual(db.execute("SELECT actor,role FROM grants").fetchall(), [("fictional-user","viewer")])
            restored = restore(root)
            for name, (_, _, tables) in FIXTURES.items():
                live = root / f"{name}.sqlite"
                self.assertEqual(live.read_bytes(), original[name])
                self.assertEqual(logical_rows(live,tables), logical_rows(restored / live.name,tables))

    def test_orphan_fails_closed_and_snapshots_survive(self):
        with TemporaryDirectory(prefix="facilities-fiction-only-") as scratch:
            root = Path(scratch)
            seed(root)
            with closing(sqlite3.connect(root / "ledger.sqlite")) as db, db:
                db.execute("UPDATE invoices SET ticket_id='MISSING'")
            with self.assertRaises(sqlite3.IntegrityError):
                rehearse(root)
            self.assertFalse((root / "unified.sqlite").exists())
            self.assertTrue((root / "snapshots" / "ledger.sqlite").is_file())

    def test_unknown_input_is_rejected(self):
        with TemporaryDirectory(prefix="facilities-fiction-only-") as scratch:
            root = Path(scratch)
            seed(root)
            with closing(sqlite3.connect(root / "tickets.sqlite")) as db:
                db.execute("PRAGMA application_id=0")
            with self.assertRaisesRegex(ValueError,"Only course rehearsal",):
                rehearse(root)

if __name__ == "__main__":
    unittest.main(verbosity=2)

