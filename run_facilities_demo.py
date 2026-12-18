"""Start the local Facilities demo on its stable port, retaining saved practice records."""

import os, socket, sqlite3
from pathlib import Path
from unittest.mock import patch
import uvicorn


def main(*, advisor=False):
    port = 8024 if advisor else 8022
    with socket.socket() as probe:
        probe.settimeout(0.3)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            print(f"Port {port} is already in use. No existing server was changed.")
            print(f"http://127.0.0.1:{port}/portal/login")
            return
    os.environ.update(FACILITIES_ROLE_DEMO="1",FACILITIES_PORTAL_FORM_DEMO="1",FACILITIES_INVOICE_LEDGER_DEMO="1",FACILITIES_INSPECTION_DEMO="1",
        FACILITIES_GEMINI_DEMO="0" if advisor else "1",
        FACILITIES_ADVISOR_DEMO="1" if advisor else "0",
        FACILITIES_ADVISOR_CHAT_GEMINI="1" if advisor else "0",
        FACILITIES_GMAIL_TEST_INTAKE="0",FACILITIES_GMAIL_AUTO_INTAKE="0")
    data=Path(".facilities-data").resolve()/("advisor-walkthrough" if advisor else "linked-walkthrough")
    data.mkdir(parents=True,exist_ok=True)
    if advisor:
        os.environ.update(FACILITIES_CATALOG_DB=str(data/"catalog.sqlite"),
                          FACILITIES_DOCUMENT_DB=str(data/"documents.sqlite"))
    if advisor:
        from planned_contracts import seed_planned_contracts
        print("New planned maintenance contracts:", seed_planned_contracts(), flush=True)
    connect=sqlite3.connect
    with patch("sqlite3.connect",lambda db,*a,**kw:connect(data/"tickets.sqlite" if str(db)=="checkpoints.sqlite" else db,*a,**kw)):
        import app as service
    import invoice_ledger, scheduled_inspections
    service._approval_store=lambda: data/"manager-reviews.sqlite"
    invoice_ledger._ledger_path=lambda: data/"invoice-ledger.sqlite"
    scheduled_inspections.ledger_path=lambda: data/"inspections.sqlite"
    fixtures=(
      {"work_order_id":"WO-PORTAL-DEMO-HVAC204","employee_request":"Fictional practice: Room 204 is too hot. Please check the air handler.",
       "portal_owner":"employee-a","facility_category":"hvac","facility_location":"Building A / Room 204 / air handler","facility_building":"a","facility_asset_id":"ahu-204"},
      {"work_order_id":"WO-PORTAL-DEMO-GENERATOR-B","employee_request":"Fictional practice: The backup generator is not starting.",
       "portal_owner":"employee-a","facility_category":"generator","facility_location":"Building B / Generator GEN-B01","facility_building":"b","facility_asset_id":"gen-b01"},
      {"work_order_id":"WO-PORTAL-DEMO-URGENT-REVIEW","employee_request":"Fictional practice: The Room 204 air handler is sparking. Immediate danger.",
       "portal_owner":"employee-a","facility_category":"hvac","facility_location":"Building A / Room 204 / air handler","facility_building":"a","facility_asset_id":"ahu-204"},
      {"work_order_id":"WO-GEMINI-DEMO-PORTAL204-INVOICE","employee_request":"Review invoice DEMO-INV-PORTAL-HVAC204 against WO-PORTAL-DEMO-HVAC204."},
    )
    for fixture in fixtures:
        wo=fixture["work_order_id"]
        if service._status_of(wo)=="not_found":
            result=service.graph.invoke(fixture,service._config(wo))
            assert "__interrupt__" in result
        print(wo,service._status_of(wo),flush=True)
    # Backfill advisory text for the one already-approved fictional walkthrough.
    # Do not recreate, reapprove, or update any pending work order.
    from nodes import maintenance_followup
    elevator="WO-PORTAL-2DE1A3AC22E440C5"
    cfg=service._config(elevator)
    snapshot=service.graph.get_state(cfg)
    saved=snapshot.values
    if (not snapshot.next and saved.get("manager_approved") is True
            and not saved.get("work_verified") and saved.get("maintenance_model_status") != "gemini"
            and str(saved.get("contract_coverage", "")).startswith("Billable")):
        advice=maintenance_followup(saved)
        if advice["maintenance_model_status"] == "gemini":
            service.graph.update_state(cfg,advice,as_node="maintenance_followup")
        print("Elevator recommendation:",advice["maintenance_model_status"],flush=True)
    invoice=invoice_ledger.register_review(service.graph,"WO-GEMINI-DEMO-PORTAL204-INVOICE","fictional-demo-import")
    assert invoice["work_order"]=="WO-PORTAL-DEMO-HVAC204"
    print("Exact linked invoice seeded:",invoice["id"],invoice["status"],flush=True)
    uvicorn.run(service.app,host="127.0.0.1",port=port)


if __name__ == '__main__':
    main()
