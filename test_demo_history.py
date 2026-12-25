
"""Isolated verification of the optional, read-only presentation history."""
import os
from contextlib import closing
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from unittest.mock import patch

def main():
    with TemporaryDirectory() as temp:
        os.environ.update(FACILITIES_RUNTIME_MODE="demo", FACILITIES_SPLIT_DATA_DIR=temp, FACILITIES_FRONTEND_KEY="fixture-transport-key-32-characters",
                          FACILITIES_MANAGER_PASSWORD="synthetic-manager-001",
                          FACILITIES_EMPLOYEE_A_PASSWORD="synthetic-employee-a",
                          FACILITIES_EMPLOYEE_B_PASSWORD="synthetic-employee-b",
                          FACILITIES_GEMINI_DEMO="0")
        from backend.src.facilities.api.split_app import create_app
        app=create_app()
        from backend.src.facilities.db.seed import main as baseline
        from backend.src.facilities.api import application
        from backend.src.facilities.db.demo_history import CATEGORIES, PREFIX, seed_history
        from backend.src.facilities.db.vendor_directory import VENDOR_DIRECTORY
        baseline()
        h={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        p="/portal/api/"
        with closing(application.graph.checkpointer.conn), TestClient(app,headers=h) as manager, TestClient(app,headers=h) as other:
            assert manager.post(p+"session",json={"username":"manager","password":os.environ["FACILITIES_MANAGER_PASSWORD"]}).is_success
            assert other.post(p+"session",json={"username":"employee-b","password":os.environ["FACILITIES_EMPLOYEE_B_PASSWORD"]}).is_success
            original=manager.get(p+"tickets/WO-PORTAL-DEMO-HVAC204").json()
            baseline_invoices={row["id"]:row for row in manager.get(p+"invoice-ledger").json()["invoices"]}
            for _ in range(2):
                assert seed_history(application)==24
                assert manager.get(p+"tickets/WO-PORTAL-DEMO-HVAC204").json()==original
            tickets=[row for row in manager.get(p+"tickets").json()["tickets"] if row["id"].startswith(PREFIX)]
            assert len(tickets)==24
            assert sum(row["status"]=="closed" for row in tickets)==18
            assert sum(row["status"]=="quote_received" for row in tickets)==6
            saved={row["id"]:row for row in manager.get(p+"invoice-ledger").json()["invoices"]}
            assert all(saved[k]==v for k,v in baseline_invoices.items())
            seeded=[row for key,row in saved.items() if key.startswith("DEMO-HIST-INV-")]
            assert len(seeded)==18 and all(not row["actions"] for row in seeded)
            for status in ("simulated_paid","approved","hold_mismatch"):
                assert sum(row["status"]==status for row in seeded)==6
            directory={row["document_id"]:row for row in manager.get(p+"contracts").json()["contracts"]}
            for group,code in enumerate(CATEGORIES):
                row=directory[f"DEMO-{code}-2026"]
                company=VENDOR_DIRECTORY[row["vendor_id"]]
                visits=manager.post(p+"chat",json={"message":f"How many services did {company} provide this year?"}).json()
                assert "3 verified service visits" in visits["reply"],visits
                paid=manager.post(p+"chat",json={"message":f"How much did we pay {company} this year?"}).json()
                assert f"${(30000+group*7500)//100}.00" in paid["reply"],paid
                detail=manager.get(p+"tickets/"+PREFIX+code+"-01").json()
                assert len(detail["review"]["spend_documents"])==2 and not detail["review"]["actions"],detail
                quote=manager.get(p+"tickets/"+PREFIX+code+"-04").json()
                assert [doc["kind"] for doc in quote["review"]["spend_documents"]]==["quote"], quote
            conversation = []
            def turn(text, **extra):
                reply = manager.post(p+"chat", json={"message":text,"conversation":conversation,**extra}).json()
                conversation.extend([{"speaker":"user","text":text},{"speaker":"assistant","text":reply["reply"]}])
                return reply
            turn("open the dashboard")
            assert "Cedar Peak Mechanical" in turn("who is the vendor for hvac")["reply"]
            pending=turn("how many time did we get service from this vendor")
            assert pending["analytics_context"] == {"metric":"visits","scope":"DEMO-MECHANICAL","period":None}, pending
            # A short reply works from either the remembered request or the actual visible exchange.
            answered=turn("year 2026")
            assert answered["analytics_evidence"]["visit_count"]==3,answered
            assert [r["date"] for r in answered["analytics_evidence"]["visits"]]==["2026-11-19","2026-09-17","2026-07-16"]
            corrected=turn("i told you to look for hvac vendor", analytics_context=answered["analytics_context"])
            assert corrected["analytics_evidence"]["visit_count"]==3,corrected
            with patch("backend.src.facilities.agents.chat_coordinator.interpret_manager_intent",return_value="maintenance"), \
                 patch("backend.src.facilities.agents.gemini_contract._explain",return_value="1") as wording:
                revised=turn("actually, use 2025",analytics_context=answered["analytics_context"],use_gemini=True)
                assert revised["analytics_evidence"]["visit_count"]==0,revised
                if wording.called:
                    assert "Cedar Peak" not in wording.call_args.args[0] and "2025" not in wording.call_args.args[0]
                    assert revised["presentation"]=="verified_records"
            switched=turn("How many elevator agreements do we have?",analytics_context=answered["analytics_context"])
            assert switched["analytics_evidence"]["subject"]=="elevator" and switched["analytics_evidence"]["agreement_count"]==1,switched
            elevator = [{"speaker":"user","text":"Who is the contractor for our elevator?"},
                        {"speaker":"assistant","text":"Harborline Elevator Services."}]
            short = manager.post(p+"chat",json={"message":"How many services provided by this company?",
                                                 "conversation":elevator,"use_gemini":False}).json()
            assert short["reply"] == "What time frame should I check?" and short["source"] == "records", short
            assert short["analytics_context"] == {"metric":"visits","scope":"DEMO-LIFT","period":None}, short
            result = manager.post(p+"chat",json={"message":"year 2026","analytics_context":short["analytics_context"],
                                                  "use_gemini":False}).json()
            assert result["analytics_evidence"]["subject"]=="Harborline Elevator Services", result
            assert result["analytics_evidence"]["visit_count"]==3, result
            for wording in ("How many times did they come out?", "How many times did they stop by?"):
                conversation.clear()
                assert turn("Open the dashboard.", use_gemini=False)["workspace_view"] == "review_dashboard"
                assert "Cedar Peak Mechanical" in turn("Who's our HVAC contractor?", use_gemini=False)["reply"]
                casual = turn(wording, use_gemini=False)
                assert casual["reply"] == "What time frame should I check?", casual
                assert casual["analytics_context"]["scope"] == "DEMO-MECHANICAL", casual
                visits = turn("2026", use_gemini=False, analytics_context=casual["analytics_context"])
                assert visits["analytics_evidence"]["visit_count"] == 3, visits
                paid = turn("What did we pay them?", use_gemini=False,
                            analytics_context=visits["analytics_context"])
                assert "$300.00" in paid["reply"] and "Cedar Peak Mechanical" in paid["reply"], paid
                assert paid["analytics_context"]["period"] == visits["analytics_context"]["period"], paid
            for wording in ("How many times did they come out?", "What did we pay them?"):
                no_context = manager.post(p+"chat",json={"message":wording, "use_gemini":False}).json()
                assert no_context.get("lookup_outcome") == "clarify", no_context
                assert "analytics_evidence" not in no_context, no_context
            denied=other.get(p+"tickets/"+PREFIX+"HVAC-01")
            assert denied.status_code==404
            denied=manager.post(p+"invoice-ledger/DEMO-HIST-INV-HVAC-02/decision",
                                json={"action":"simulate_paid","revision":1})
            assert denied.status_code==409 and "read-only" in denied.json()["detail"]
        print("PASS: 24 histories, 18 verified visits, 24 quote PDFs, 18 invoice PDFs, six simulated-paid invoices, six unpaid and six held; read-only and repeatable.")
if __name__=="__main__":
    main()
