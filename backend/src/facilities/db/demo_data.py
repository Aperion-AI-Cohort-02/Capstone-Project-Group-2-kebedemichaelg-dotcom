"""Explicit fictional seed for the isolated Layout B database and regular demos."""
def seed_workflows(service):
    from invoice_ledger import register_review
    fixtures=(
        {"work_order_id":"WO-PORTAL-DEMO-HVAC204","employee_request":"Fictional practice: Room 204 is too hot. Please check the air handler.",
         "portal_owner":"employee-a","facility_category":"hvac","facility_location":"Building A / Room 204 / air handler","facility_building":"a","facility_asset_id":"ahu-204"},
        {"work_order_id":"WO-PORTAL-DEMO-GENERATOR-B","employee_request":"Fictional practice: The backup generator is not starting.",
         "portal_owner":"employee-a","facility_category":"generator","facility_location":"Building B / Generator GEN-B01","facility_building":"b","facility_asset_id":"gen-b01"},
        {"work_order_id":"WO-PORTAL-DEMO-URGENT-REVIEW","employee_request":"Fictional practice: The Room 204 air handler is sparking. Immediate danger.",
         "portal_owner":"employee-a","facility_category":"hvac","facility_location":"Building A / Room 204 / air handler","facility_building":"a","facility_asset_id":"ahu-204"},
        {"work_order_id":"WO-GEMINI-DEMO-PORTAL204-INVOICE","employee_request":"Review invoice DEMO-INV-PORTAL-HVAC204 against WO-PORTAL-DEMO-HVAC204."},
    )
    for f in fixtures:
        ident=f["work_order_id"]
        if service._status_of(ident)=="not_found":
            saved=service.graph.invoke(f,service._config(ident))
            if "__interrupt__" not in saved:
                raise RuntimeError("A demo work order did not pause as expected.")
    return register_review(service.graph,"WO-GEMINI-DEMO-PORTAL204-INVOICE","fictional-demo-import")
