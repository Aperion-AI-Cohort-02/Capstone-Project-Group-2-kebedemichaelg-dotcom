"""Build or verify the isolated starter fixture using only Python's standard library."""
from pathlib import Path
import sqlite3
from contextlib import closing

HERE = Path(__file__).resolve().parent
DATABASE = HERE.parent / ".facilities-data" / "test-foundation" / "foundation.sqlite"
SCHEMA = HERE / "foundation.sql"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def build_or_verify():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    try:
        DATABASE.touch(exist_ok=False)
    except FileExistsError:
        print("Existing fixture retained; verifying without changing it.")
    else:
        with closing(sqlite3.connect(DATABASE)) as db:
            db.executescript(SCHEMA.read_text(encoding="utf-8"))

    # Read the saved file and use an in-memory copy for changes during checks.
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as saved:
        with closing(sqlite3.connect(":memory:")) as db:
            saved.backup(db)
            db.execute("PRAGMA foreign_keys = ON")
            check(db.execute("PRAGMA foreign_keys").fetchone() == (1,), "Foreign keys are disabled")
            check(not db.execute("PRAGMA foreign_key_check").fetchall(), "Broken saved links")
            rooms = db.execute(
                "SELECT id, building_id FROM locations WHERE room_number = '204' ORDER BY building_id"
            ).fetchall()
            check(rooms == [("A-204", "A"), ("B-204", "B")], "The two Room 204s were not kept separate")
            order = db.execute("""
                SELECT b.name, l.room_number, a.label
                FROM work_orders w JOIN locations l ON w.location_id = l.id
                JOIN buildings b ON l.building_id = b.id
                JOIN assets a ON w.asset_id = a.id AND w.location_id = a.location_id
                WHERE w.id = 'WO-TEST-204'
            """).fetchone()
            check(order == ("Building A", "204", "Air handler A-204"), "Work order link is wrong")

            for location_id, asset_id in (("B-204", "AHU-A-204"), ("missing", None)):
                try:
                    db.execute(
                        "INSERT INTO work_orders VALUES (?, ?, ?, ?)",
                        ("WO-CHECK", location_id, asset_id, "Fictional database verification"),
                    )
                except sqlite3.IntegrityError as error:
                    check(error.sqlite_errorname == "SQLITE_CONSTRAINT_FOREIGNKEY", str(error))
                else:
                    raise RuntimeError("The database accepted an invalid location or equipment link")
            check(not db.execute("SELECT id FROM work_orders WHERE id = 'WO-CHECK'").fetchone(),
                  "An invalid record was saved")

    print("PASS: both Room 204s have different IDs.")
    print("PASS: WO-TEST-204 links to Building A / Room 204 / Air handler A-204.")
    print("PASS: wrong-room equipment and missing locations are refused.")
    print(f"Fixture: {DATABASE}")


if __name__ == "__main__":
    build_or_verify()
