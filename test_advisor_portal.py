
"""Advisor screens and their actions, on a fresh fictional database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import sqlite3

from fastapi.testclient import TestClient
from backend.src.facilities.db.demo_accounts import DEMO_USERS


def check(ok,message):
    if not ok:
        raise AssertionError(message)


def main():
    with TemporaryDirectory() as folder:
        path=Path(folder)
        sqlite=sqlite3.connect
        names={"FACILITIES_ROLE_DEMO":"1","FACILITIES_PORTAL_FORM_DEMO":"1","FACILITIES_ADVISOR_DEMO":"1",
               "FACILITIES_INVOICE_LEDGER_DEMO":"1","FACILITIES_INSPECTION_DEMO":"1","FACILITIES_GEMINI_DEMO":"0",
               "FACILITIES_GMAIL_TEST_INTAKE":"0","FACILITIES_GMAIL_AUTO_INTAKE":"0",
               "FACILITIES_CATALOG_DB":str(path/"catalog.sqlite"),"FACILITIES_DOCUMENT_DB":str(path/"documents.sqlite")}
        accounts={key:f"synthetic-portal-test-{i}" for i,(_,key) in enumerate(DEMO_USERS.values())}
        with patch.dict(os.environ,names),patch("sqlite3.connect",lambda db,*a,**kw:sqlite(":memory:" if str(db)=="checkpoints.sqlite" else db,*a,**kw)):
            import app as service
            import invoice_ledger
            with patch.object(service,"_load_env",return_value=accounts), \
                 patch.object(service,"_approval_store",return_value=path/"reviews.sqlite"), \
                 patch.object(invoice_ledger,"_ledger_path",return_value=path/"ledger.sqlite"), \
                 TestClient(service.app,base_url="http://127.0.0.1:8024",client=("127.0.0.1",50000)) as c:

                def login(username):
                    role,key=DEMO_USERS[username]
                    reply=c.post("/portal/api/session",json={"username":username,"role":role,"password":accounts[key]})
                    check(reply.status_code==200,"Sign-in failed")
                    page=c.get("/portal")
                    check(page.status_code==200 and "queue-grid" in page.text,"Advisor page not served")

                from planned_contracts import (import_planned_contract, list_planned_contracts,
                                               read_planned_contract_pdf, seed_planned_contracts)
                check(seed_planned_contracts()==6 and seed_planned_contracts()==0,
                      "Planned maintenance seed was missing or duplicated")
                contracts=list_planned_contracts()
                check({r["category"] for r in contracts}=={"elevator","generator","hvac","snow-landscaping","pest-control","fire-sprinkler"},
                      "Planned maintenance catalog did not include all six services")
                grounds=read_planned_contract_pdf("DEMO-GROUNDS-2026")
                check(grounds == (Path(__file__).parent/"demo_data/contract-DEMO-GROUNDS-2026.pdf").read_bytes(),
                      "Stored contract PDF did not match source bytes")
                later=path/"contract-DEMO-GROUNDS-2027.pdf"
                later.write_bytes(grounds.replace(b"Document ID: DEMO-GROUNDS-2026",
                                                  b"Document ID: DEMO-GROUNDS-2027"))
                check(import_planned_contract(later,"snow-landscaping","DEMO-GROUNDS",2),
                      "A future version could not be imported")
                later.unlink()
                check(read_planned_contract_pdf("DEMO-GROUNDS-2027").startswith(b"%PDF")
                      and read_planned_contract_pdf("DEMO-GROUNDS-2026")==grounds,
                      "Future version required the source file or changed the original")
                login("employee-a")
                check(c.get("/portal/contracts").status_code==403,"Employee could view contract library")
                check(c.get("/portal/api/facility-catalog").status_code==200,"Catalog unavailable")
                check(c.get("/portal/contract-source/DEMO-HVAC-2026").status_code==403,"Contract source exposed to employee")
                reply=c.post("/portal/api/tickets",json={"building":"a","category":"hvac","location_id":"ahu-204",
                                                        "description":"Fictional Room 204 is too hot. Check the air handler."})
                check(reply.status_code==201,reply.text)
                job=reply.json()["id"]
                check(job in {r["id"] for r in c.get("/portal/api/tickets").json()["tickets"]},"Employee cannot see own ticket")
                chat="/portal/api/tickets/"+job+"/chat"
                kind=c.post(chat,json={"message":"What kind of ticket is this?"}).json()
                check(kind["reply"]=="This is an HVAC service request." and kind["source"]=="records",
                      "Chat should answer ticket type directly without a redundant model note")
                view=c.post(chat,json={"message":"What is my request status?"})
                check(view.status_code==200 and view.json()["agent"]=="Facilities Request Assistant","Employee chat missing")
                forbidden=c.post(chat,json={"message":"What is the quote amount?","specialty":"invoice"}).json()
                check("manager view" in forbidden["reply"] and not forbidden["links"] and forbidden["source"]=="records",
                      "Employee received finance advice or links")
                login("employee-b")
                check(c.post(chat,json={"message":"What is the status?"}).status_code==404,"Chat exposed another employee's ticket")
                check(job not in {r["id"] for r in c.get("/portal/api/tickets").json()["tickets"]},"Other employee can see ticket")
                login("manager")
                shelf=c.get("/portal/contracts")
                check(shelf.status_code==200 and "DEMO-GROUNDS-2027" in shelf.text,
                      "Manager contract library did not show database-backed versions")
                check(c.get("/portal/contract-source/DEMO-GROUNDS-2026").content==grounds,
                      "Manager could not open the database-backed PDF")
                pdf=c.get("/portal/contract-source/DEMO-HVAC-2026")
                check(pdf.status_code==200 and pdf.content.startswith(b"%PDF"),"Contract link did not serve PDF")
                endpoint="/portal/api/tickets/"+job
                detail=c.get(endpoint).json()["review"]
                check(any(f["label"]=="Contract source" for f in detail["findings"]),"No cited evidence")
                contract=c.post(chat,json={"message":"What contract applies?"}).json()
                check(contract["agent"]=="Contract Specialist" and "Source:" in contract["reply"] and contract["links"],
                      "Chat did not cite saved contract finding")
                maintenance=c.post(chat,json={"message":"What should the manager do next?","specialty":"maintenance"}).json()
                check(maintenance["agent"]=="Maintenance Specialist" and "Waiting for manager" in maintenance["reply"],
                      "Chat did not report maintenance status")
                held=c.post(endpoint+"/decision",json={"action":"flag","revision":detail["revision"],"reason":"Review test hold"})
                check(held.status_code==200,held.text)
                detail=c.get(endpoint).json()["review"]
                check(detail["hold"] and not any(x["id"]=="approve" for x in detail["actions"]),"Flag did not hold")
                clear=c.post(endpoint+"/decision",json={"action":"clear_flag","revision":detail["revision"],"reason":"Test cleared"})
                check(clear.status_code==200,clear.text)
                detail=c.get(endpoint).json()["review"]
                approved=c.post(endpoint+"/decision",json={"action":"approve","revision":detail["revision"],"reason":""})
                check(approved.status_code==200,approved.text)
                check(c.get(endpoint).json()["status"]=="approved_diagnosis_pending","Approved diagnosis was marked complete")
                sample={"work_order_id":"WO-PORTAL-DEMO-HVAC204",
                        "employee_request":"Fictional Room 204 is too hot. Check the air handler.",
                        "portal_owner":"employee-a","facility_category":"hvac","facility_location":"Building A / Room 204 / air handler",
                        "facility_building":"a","facility_asset_id":"ahu-204"}
                service.graph.invoke(sample,service._config(sample["work_order_id"]))
                seeded=service.graph.invoke({"work_order_id":"WO-GEMINI-DEMO-PORTAL204-INVOICE",
                    "employee_request":"Review invoice DEMO-INV-PORTAL-HVAC204 against WO-PORTAL-DEMO-HVAC204."},
                    service._config("WO-GEMINI-DEMO-PORTAL204-INVOICE"))
                check("__interrupt__" in seeded,"Invoice review did not pause")
                row=invoice_ledger.register_review(service.graph,"WO-GEMINI-DEMO-PORTAL204-INVOICE","test")
                check(row["status"]=="hold_mismatch","Invoice not held")
                bill_chat=c.post("/portal/api/tickets/WO-PORTAL-DEMO-HVAC204/chat",
                                 json={"message":"Why is the bill on hold?","specialty":"invoice"}).json()
                check(bill_chat["agent"]=="Invoice & Budget Specialist" and all(x in bill_chat["reply"]
                      for x in ("$750.00","$600.00","$150.00")) and bill_chat["links"],"Invoice chat did not read saved ledger")
                import json
                from advisor_chat import answer
                with patch.dict(os.environ,{"FACILITIES_ADVISOR_CHAT_GEMINI":"1"}), patch(
                    "gemini_contract._explain",return_value="This is an HVAC service request."
                ) as model:
                    local_only=c.post(chat,json={"message":"What kind of ticket is this?"}).json()
                    check(local_only["source"]=="records" and not model.called,"Chat called Gemini without opt-in")
                    first=c.post(chat,json={"message":"What kind of ticket is this?","use_gemini":True}).json()
                    check(first["source"]=="gemini" and first["reply"]=="This is an HVAC service request."
                          and "note" not in first,"Model is not the primary chat response")
                    call=model.call_args
                    check("Maintenance Specialist" in call.kwargs["system_instruction"],"No specialist role in prompt")
                    inputs=json.loads(call.args[0])
                    check(inputs["current_question"]=="What kind of ticket is this?"
                          and inputs["current_ticket_facts"]["ticket_type"]=="HVAC service request",
                          "Model lacks the real question or saved ticket type")
                    check(job not in call.args[0] and "Fictional Room 204 is too hot" not in call.args[0],
                          "Unneeded ticket data sent to model")
                    model.return_value="Start with the diagnostic visit, not the repair."
                    follow=c.post(chat,json={"message":"What should I do next?",
                                             "history":["What kind of ticket is this?"],"use_gemini":True}).json()
                    check(follow["reply"]==model.return_value and
                          json.loads(model.call_args.args[0])["earlier_questions"]==["What kind of ticket is this?"],
                          "Follow-up context was not passed")
                    model.return_value="Verify the effective contract before relying on a clause."
                    scenario=c.post(chat,json={"message":"Fictional scenario. The HVAC contract may be expired.",
                                               "specialty":"contract","use_gemini":True}).json()
                    sample_input=json.loads(model.call_args.args[0])
                    check(scenario["reply"]==model.return_value and not scenario["links"] and
                          sample_input["current_ticket_facts"]=={"mode":"hypothetical; no saved ticket records supplied"}
                          and not sample_input["earlier_questions"],"Scenario leaked selected work-order evidence")
                    model.reset_mock()
                    login("employee-a")
                    employee=c.post(chat,json={"message":"What kind of ticket is this?","use_gemini":True}).json()
                    check(employee["source"]=="gemini" and set(json.loads(model.call_args.args[0])
                          ["current_ticket_facts"])=={"ticket_type","work_status"},"Employee received manager context")
                    model.reset_mock()
                    c.post(chat,json={"message":"What is the invoice amount?","use_gemini":True})
                    check(not model.called,"Restricted employee question called the model")
                    login("employee-b")
                    check(c.post(chat,json={"message":"What is this?","use_gemini":True}).status_code==404 and not model.called,
                          "Unauthorized chat called the model")
                    login("manager")
                    model.side_effect=RuntimeError("Simulated model failure")
                    fallback=answer({"category":"elevator","status":"paused_for_approval"},"manager",
                                    "What kind of ticket is this?","auto",use_gemini=True)
                    check(fallback["reply"]=="This is an elevator repair request." and fallback["source"]=="records",
                          "Model failure was not handled as a records-only fallback")
                p=c.get("/portal/ledger")
                check(p.status_code==200 and "ledger-layout" in p.text,"Advisor ledger not served")
                reply=c.post(f"/portal/api/invoice-ledger/{row['id']}/decision",json={"action":"request_correction",
                             "revision":row["revision"],"reason":"The amount exceeds the quote."})
                check(reply.status_code==200,reply.text)
                ledger=c.get("/portal/api/invoice-ledger").json()
                check(any(r["status"]=="correction_requested" for r in ledger["invoices"]),"Correction not recorded")
                check(ledger["paid_total_cents"]==0,"Correction changed simulated payment total")
                check(c.get("/portal/inspections").status_code==200,"Scheduled inspections link broken")
    print("PASS: advisor pages, employee submission and ownership, manager PDF, hold/clear/approval, invoice correction, and inspections link")


if __name__=="__main__":
    main()
