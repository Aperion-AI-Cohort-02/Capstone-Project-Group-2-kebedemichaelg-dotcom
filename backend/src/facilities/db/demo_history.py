
"""Opt-in, repeatable fictional history for Layout B. No workflow actions are executed."""
import argparse
from contextlib import ExitStack, closing
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

from .demo_spend import _money, _path, _pdf, read_spend_documents
from .vendor_directory import VENDOR_DIRECTORY

PREFIX = "WO-PORTAL-DEMO-SPEND-HISTORY-"
CATEGORIES = {
    "HVAC": ("hvac", "Replaced air-handler filters", "Verified cooling after a fan adjustment", "Serviced the condensate drain", "Proposed a controls tune-up"),
    "ELEV": ("elevator", "Completed routine elevator inspection", "Adjusted the door operator", "Checked elevator door safety sensors", "Proposed a door-guide replacement"),
    "GEN": ("generator", "Completed a routine generator service", "Serviced the starting battery terminals", "Verified the charging system", "Proposed a future load test"),
    "GROUNDS": ("grounds", "Completed routine landscape maintenance", "Cleared a grounds drainage channel", "Completed seasonal grounds cleanup", "Proposed a walkway maintenance visit"),
    "PEST": ("pest", "Completed a routine pest inspection", "Sealed a documented entry gap", "Verified pest monitoring stations", "Proposed follow-up monitoring"),
    "SPRINKLER": ("sprinkler", "Completed routine sprinkler inspection", "Documented a control-valve inspection", "Verified sprinkler inspection follow-up", "Proposed a future inspection visit"),
}
VISIT_DATES = ("2026-07-16", "2026-09-17", "2026-11-19")
RECEIVED = ("2026-07-21", "2026-09-22", "2026-11-24")
QUOTE_DATES = ("2026-07-09", "2026-09-10", "2026-11-12", "2026-12-10")


def _same_or_insert(db, table, key, data):
    """Compare by reserved fixture identifier. Never update a different existing row."""
    current = db.execute(f"SELECT * FROM {table} WHERE {key}=?", (data[0],)).fetchone()
    if current is not None:
        if tuple(current) != data:
            raise RuntimeError(f"Existing {table} fixture differs: {data[0]}")
        return
    db.execute(f"INSERT INTO {table} VALUES (" + ",".join("?" for _ in data) + ")", data)


def _source(spend, ident, work, kind, quote, vendor, location, scope, cents, quoted_on, lifecycle):
    label = "QUOTE / PROPOSAL" if kind == "quote" else "INVOICE - DO NOT PAY"
    issue = quoted_on if kind == "quote" else lifecycle[4]
    labor = (cents * 7) // 10
    lines = [f"FICTIONAL VENDOR {label} - TRAINING ONLY", f"Document ID: {ident}",
             f"Work order ID: {work}", f"Location: {location}", f"Vendor ID: {vendor}", "Currency: USD",
             f"Scope: {scope}", ("Quote total: " if kind == "quote" else "Invoice total: ") + _money(cents),
             "Document revision: 2", f"Issue date: {issue}",
             "Service date: " + (lifecycle[1] or "Not scheduled" if kind == "invoice" else "Not scheduled"),
             "Payment terms: Simulation only; no payment instruction", f"Labor line: {_money(labor)}",
             f"Materials line: {_money(cents-labor)}", "Tax line: 0.00", "Fees line: 0.00",
             "Cost center: FAC-TRAINING", "Completion record: " + (lifecycle[5] if kind == "invoice" else "Not applicable")]
    if quote:
        lines.append("Linked quote ID: " + quote)
    pdf = _pdf(lines)
    digest = sha256(pdf).hexdigest()
    _same_or_insert(spend,"demo_spend_documents","id",(ident,work,kind,quote,digest,pdf))
    revision = spend.execute("SELECT original_digest,digest,pdf FROM demo_spend_revisions WHERE id=? AND revision=2",
                             (ident,)).fetchone()
    if revision is None:
        spend.execute("INSERT INTO demo_spend_revisions VALUES (?,2,?,?,?)",(ident,digest,digest,pdf))
    elif tuple(revision) != (digest,digest,pdf):
        raise RuntimeError(f"Existing training document differs: {ident}")


def seed_history(service):
    from invoice_ledger import _db, _ledger_path
    from planned_contracts import list_planned_contracts

    if os.environ.get("FACILITIES_SPLIT_MODE") != "1" or not _path().is_file():
        raise RuntimeError("Run this only against an initialized Layout B demo.")
    if service._status_of("WO-PORTAL-DEMO-HVAC204") == "not_found":
        raise RuntimeError("The base demo work order is missing.")
    library = {row["document_id"]: row for row in list_planned_contracts()}
    saved = []
    records = []
    for group, (code, (category,*scopes)) in enumerate(CATEGORIES.items()):
        contract_id = f"DEMO-{code}-2026"
        contract = library[contract_id]
        vendor = contract["vendor_id"]
        if vendor not in VENDOR_DIRECTORY:
            raise RuntimeError(f"Not a recognized fictional vendor: {contract_id}")
        building = contract["site"].split()[-1].lower()
        asset = contract["asset_id"].lower()
        location = contract["site"] + " / " + contract["asset_id"]
        for i, action in enumerate(scopes):
            tag = f"{code}-{i+1:02d}"
            work = PREFIX + tag
            quote, invoice = f"DEMO-HIST-QUOTE-{tag}", f"DEMO-HIST-INV-{tag}"
            scope = action + " (fictional history)"
            amount = 30000 + group * 7500 + i * 5000
            completed = i < 3
            revision = "fixture-history-v1-" + tag
            report = f"DEMO-HIST-REPORT-{tag}"
            lifecycle = (("closed",VISIT_DATES[i],VISIT_DATES[i],VISIT_DATES[i],RECEIVED[i],report)
                         if completed else ("quote_received",None,None,None,None,None))
            config = service._config(work)
            state = {"work_order_id":work,"employee_request":"FICTIONAL HISTORY: " + scope,
                     "portal_owner":"employee-a","facility_category":category,"facility_building":building,
                     "facility_asset_id":asset,"facility_location":location,"contract_service_id":contract_id,
                     "ticket_category":"maintenance","ticket_status":lifecycle[0],
                     "assigned_specialist":"MaintWatch","work_verified":completed}
            prior = service.graph.get_state(config).values
            if prior:
                if any(prior.get(field) != value for field,value in state.items()):
                    raise RuntimeError(f"Existing work-order fixture differs: {work}")
            else:
                # Materialize a historical snapshot directly. Never run vendor outreach or approval nodes.
                service.graph.update_state(config,state,as_node="maintenance_followup")
            records.append((work, lifecycle, quote, invoice, vendor, location, scope,
                            amount, i, completed, revision, report, tag))
    with ExitStack() as stack:
        ledger = stack.enter_context(_db(_ledger_path(), write=True))
        if _path().resolve() == _ledger_path().resolve():
            spend = ledger
        else:
            spend = stack.enter_context(closing(connect_sqlite(_path(), timeout=8)))
            stack.enter_context(spend)
        for (work, lifecycle, quote, invoice, vendor, location, scope,
             amount, i, completed, revision, report, tag) in records:
            _same_or_insert(spend,"demo_spend_lifecycle","work_order",(work,*lifecycle))
            _source(spend,quote,work,"quote",None,vendor,location,scope,amount,QUOTE_DATES[i],lifecycle)
            if completed:
                day = VISIT_DATES[i]
                _same_or_insert(ledger,"portal_service_reports","work_order",
                    (work,report,revision,"fictional-fixture-technician",scope,f"DEMO-VISIT-{tag}",day,
                     "Fictional historical service report; no real visit is claimed.",day+"T15:00:00Z",
                     "fictional-fixture-reviewer",day+"T18:00:00Z"))
                status = ("simulated_paid","approved","hold_mismatch")[i]
                invoice_amount = amount + 12500 if status == "hold_mismatch" else amount
                paid = RECEIVED[i]+"T16:30:00Z" if status == "simulated_paid" else None
                _source(spend,invoice,work,"invoice",quote,vendor,location,scope,invoice_amount,QUOTE_DATES[i],lifecycle)
                _same_or_insert(ledger,"invoices","id",
                    (invoice,"fictional-history:"+tag,work,scope,invoice+" p. 1, r2",invoice_amount,amount,
                     status,1,RECEIVED[i]+"T12:00:00Z",paid))
            saved.append(work)
    for work in saved:
        docs = read_spend_documents(work)
        expected = 1 if work.endswith("-04") else 2
        if len(docs) != expected:
            raise RuntimeError(f"Incomplete fixture documents: {work}")
    return len(saved)


def inventory(root):
    for path in sorted(Path(root).glob("*.sqlite")):
        with closing(connect_sqlite(path.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
            names = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
            for (name,) in names.fetchall():
                table = '"' + name.replace('"','""') + '"'
                print(f"{path.name}:{name}={conn.execute('SELECT count(*) FROM '+table).fetchone()[0]}")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    mode = args.add_mutually_exclusive_group(required=True)
    mode.add_argument("--apply",action="store_true")
    mode.add_argument("--inventory",action="store_true")
    values = args.parse_args()
    if values.inventory:
        inventory(os.environ["FACILITIES_SPLIT_DATA_DIR"])
        return
    from ..api.split_app import configure
    configure()
    os.environ["FACILITIES_GEMINI_DEMO"] = "0"
    from ..api import application
    print("Verified fictional work-order snapshots:",seed_history(application))


if __name__ == "__main__":
    main()
