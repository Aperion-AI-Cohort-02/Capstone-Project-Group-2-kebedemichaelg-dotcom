"""Build a separate Room 204 contract-evidence fixture, then run isolated checks."""
from contextlib import closing
from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import sqlite3

from pypdf import PdfReader

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DB = ROOT / ".facilities-data/test-foundation/contract_evidence.sqlite"


def seed_evidence(db):
    with db:
        db.execute("INSERT INTO contracts VALUES ('HVAC-A','V-A','Fictional Building A service agreement')")
        for year, codes in ((2025, ("C-08",)), (2026, ("C-17", "F-02"))):
            ident = f"DEMO-HVAC-{year}"
            path = ROOT / "demo_data" / f"contract-{ident}.pdf"
            raw = path.read_bytes()
            page = PdfReader(BytesIO(raw)).pages[0].extract_text()
            db.execute("INSERT INTO documents VALUES (?,?,?)",
                       (ident, path.relative_to(ROOT).as_posix(), sha256(raw).hexdigest()))
            db.execute("INSERT INTO contract_versions VALUES (?,?,?,?,?,?)",
                       (ident, "HVAC-A", year-2024, ident, f"{year}-01-01", f"{year+1}-01-01"))
            db.execute("INSERT INTO contract_coverage VALUES (?,'AHU-A-204')", (ident,))
            for code in codes:
                match = re.search(r"^Clause " + re.escape(code) + r":\s*([^\r\n]+)", page, re.M)
                if not match:
                    raise ValueError(f"Clause {code} not found in {ident} page 1")
                db.execute("INSERT INTO contract_clauses VALUES (?,?,1,?)",
                           (ident,code,match[1].strip()))


def lookup_clause(db, job, code, as_of):
    # A matching title is not enough: require the assigned vendor, exact asset and effective dates.
    day = date.fromisoformat(as_of).isoformat()
    rows = db.execute("""
        SELECT v.id, cl.code, cl.page, cl.excerpt, d.id, d.source_path, d.sha256
        FROM work_orders w
        JOIN work_order_vendor_assignments a ON a.work_order_id=w.id
        JOIN contracts c ON c.vendor_id=a.vendor_id
        JOIN contract_versions v ON v.contract_id=c.id
        JOIN contract_coverage cv ON cv.version_id=v.id AND cv.asset_id=w.asset_id
        JOIN contract_clauses cl ON cl.version_id=v.id
        JOIN documents d ON d.id=v.document_id
        WHERE w.id=? AND cl.code=? AND v.valid_from<=? AND ?<v.valid_until
    """,(job,code,day,day)).fetchall()
    if len(rows) != 1:
        return None
    row = rows[0]
    try:
        actual = sha256((ROOT / row[5]).read_bytes()).hexdigest()
    except OSError:
        return None
    return row if actual == row[6] else None


def record_contract_finding(db, job, code, as_of):
    evidence = lookup_clause(db, job, code, as_of)
    with db:
        return db.execute("""INSERT INTO specialist_findings
          (work_order_id,specialist,outcome,summary,clause_version_id,clause_code)
          VALUES (?,'contract',?,?,?,?)""",
          (job,"supported",evidence[3],evidence[0],evidence[1]) if evidence else
          (job,"review_needed","No single verified clause. Human review required.",None,None)).lastrowid


def record_maintenance_advice(db, job, prior):
    with db:
        return db.execute("""INSERT INTO specialist_findings
            (work_order_id,specialist,outcome,summary,prior_finding_id)
            SELECT work_order_id,'maintenance','advisory','Review diagnostic scope with the manager.',id
            FROM specialist_findings WHERE id=? AND work_order_id=? AND specialist='contract'
            AND outcome='supported' RETURNING id""",(prior,job)).fetchone()


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def verify(db):
    job = "WO-TEST-204"
    as_of = "2026-12-16"
    exact = lookup_clause(db,job,"F-02",as_of)
    require(exact and exact[:3]==("DEMO-HVAC-2026","F-02",1),"Wrong clause selected")
    require("150.00" in exact[3] and "4-hour" in exact[3],"Diagnostic terms do not match source")
    require(lookup_clause(db,job,"C-08",as_of) is None,"Expired clause used")
    require(lookup_clause(db,job,"C-08","2025-12-31") is not None,"Historical evidence missing")
    require(lookup_clause(db,job,"F-02","2027-01-01") is None,"Expired version used")
    db.execute("INSERT INTO assets VALUES ('AHU-B-204','B-204','Other building air handler')")
    db.execute("INSERT INTO work_orders VALUES ('WO-OTHER-204','B-204','AHU-B-204','Too warm')")
    db.execute("INSERT INTO work_order_vendor_assignments VALUES ('WO-OTHER-204','V-A','manager-a','Check other room')")
    require(lookup_clause(db,"WO-OTHER-204","F-02",as_of) is None,"Wrong building asset got evidence")
    db.execute("INSERT INTO work_orders VALUES ('WO-WRONG-VENDOR','A-204','AHU-A-204','Too warm')")
    db.execute("INSERT INTO work_order_vendor_assignments VALUES ('WO-WRONG-VENDOR','V-B','manager-a','Check room')")
    require(lookup_clause(db,"WO-WRONG-VENDOR","F-02",as_of) is None,"Wrong vendor got evidence")
    missing = record_contract_finding(db,job,"NOT-A-CLAUSE",as_of)
    finding = record_contract_finding(db,job,"F-02",as_of)
    require(record_maintenance_advice(db,job,missing) is None,"Unsupported finding allowed advice")
    require(record_maintenance_advice(db,"WO-OTHER-204",finding) is None,"Cross-job handoff allowed")
    require(record_maintenance_advice(db,job,finding),"Same-job handoff did not link")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken foreign key")
    print("PASS: Room 204 diagnosis uses DEMO-HVAC-2026 / F-02 / page 1.")
    print("PASS: wrong site, wrong vendor, expired agreement, and missing clause are not used.")
    print("PASS: Maintenance links to the supported Contract finding on the same job only.")


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if DB.exists():
            with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as saved:
                saved.backup(db)
        else:
            for file in ("foundation.sql","access_and_reports.sql","contract_evidence.sql"):
                db.executescript((HERE/file).read_text(encoding="utf-8"))
            seed_evidence(db)
            record_contract_finding(db,"WO-TEST-204","F-02","2026-12-16")
            with closing(sqlite3.connect(":memory:")) as check:
                db.backup(check)
                check.execute("PRAGMA foreign_keys=ON")
                verify(check)
            DB.parent.mkdir(parents=True,exist_ok=True)
            DB.touch(exist_ok=False)
            with closing(sqlite3.connect(DB)) as saved:
                db.backup(saved)
            print(DB.relative_to(ROOT))
            return
        verify(db)
        print("Checked a copy; no saved records changed.")
        print(DB.relative_to(ROOT))


if __name__ == "__main__":
    main()
