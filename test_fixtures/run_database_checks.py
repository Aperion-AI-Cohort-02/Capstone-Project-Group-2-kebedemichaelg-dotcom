"""One local command for the fictional database fixtures. Does not run the 52-case gate."""
from argparse import ArgumentParser
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DB_DIR = ROOT / ".facilities-data" / "test-foundation"
CHECKS = (
    ("Buildings, locations, equipment", "build_foundation.py", "foundation.sqlite"),
    ("Employee reports and role access", "build_access_and_reports.py", "access_and_reports.sqlite"),
    ("Contract evidence", "build_contract_evidence.py", "contract_evidence.sqlite"),
    ("Quote revisions and approvals", "build_quote_approvals.py", "quote_approvals.sqlite"),
    ("Visits, verified work and invoice matching", "build_verified_work.py", "verified_work.sqlite"),
    ("Invoice corrections and simulated budget", "build_invoice_budget.py", "invoice_budget.sqlite"),
    ("Saved Room 204 walkthrough", "show_completed_room204.py", "room204_completed.sqlite"),
    ("Invoice audit and checkpoint", "show_invoice_audit.py", "invoice_audit.sqlite"),
    ("Scheduled inspections and reinspections", "build_inspection_links.py", "inspection_links.sqlite"),
    ("Issue types and intake rules", "build_issue_intake.py", "issue_intake.sqlite"),
    ("Vendor message matching and replay", "build_inbound_messages.py", "inbound_messages.sqlite"),
    ("Simulated approved action queue", "build_action_outbox.py", "action_outbox.sqlite"),
    ("Separate audit checkpoint table", "build_audit_checkpoints.py", "audit_checkpoints.sqlite"),
)
PLAN = {
    "People and access": "users roles user_roles manager_buildings vendors vendor_memberships vendor_invitations work_order_vendor_assignments",
    "Buildings and intake": "buildings locations assets issue_types work_orders ticket_reports work_order_links inbound_messages documents",
    "Contract and specialist findings": "contracts contract_versions contract_clauses contract_coverage specialist_findings",
    "Approvals and work": "work_order_revisions approval_decisions visits service_reports action_outbox inspection_schedules",
    "Quotes, invoices and budget": "quotes invoices invoice_lines budget_entries",
    "Audit": "audit_events audit_checkpoints",
}


def list_tables(path):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        existing = db.execute("""SELECT name FROM sqlite_schema
            WHERE type='table' AND name NOT LIKE 'sqlite_%'""")
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(f"Broken saved database links in {path.name}")
        return {row[0] for row in existing}


def main():
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--verbose", action="store_true", help="show all individual checks")
    verbose=cli.parse_args().verbose
    all_tables=set()
    passed=0
    for title,script,filename in CHECKS:
        result=subprocess.run([sys.executable,"-B",str(HERE/script)],cwd=ROOT,
                              capture_output=True,text=True,encoding="utf-8",errors="replace")
        if result.returncode!=0:
            print(f"FAIL: {title} ({script})",flush=True)
            print(result.stdout+result.stderr, end="")
            raise SystemExit(result.returncode)
        all_tables.update(list_tables(DB_DIR/filename))
        print(f"PASS: {title}",flush=True)
        if verbose:
            print(result.stdout, end="",flush=True)
        passed+=1

    planned={name for names in PLAN.values() for name in names.split()}
    if len(planned)!=34:
        raise RuntimeError("Expected the agreed 34-table plan")
    print(f"\nFixture scripts: {passed}/{len(CHECKS)} passed.")
    print(f"Planned tables present across the separate databases: {len(all_tables & planned)}/{len(planned)}.")
    for title,names in PLAN.items():
        group=set(names.split())
        print(f"  {title}: {len(all_tables & group)}/{len(group)}")
    missing = sorted(planned-all_tables)
    print("Not in these SQLite fixtures: "+", ".join(missing) if missing else "All planned table names are represented across the fixtures.")
    if "audit_checkpoints" not in all_tables and (DB_DIR/"invoice_audit_checkpoint.json").is_file():
        print("  The demo audit checkpoint is a separate JSON file, not a database table.")
    helpers=all_tables-planned
    if helpers:
        print("Additional fixture-only tables: "+", ".join(sorted(helpers)))
    print("These are isolated database checks, not production tables or the formal 52-case acceptance run.")


if __name__=="__main__":
    main()
