"""Twelve public synthetic retrieval cases, with AI-off and stubbed AI-on."""
import json,os
from contextlib import ExitStack
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
from pypdf import PdfReader
ROOT=Path(__file__).resolve().parent
CASES=[("elevator","DEMO-ELEV-2026"),("generator","DEMO-GEN-2026"),("HVAC","DEMO-HVAC-2026"),("grounds","DEMO-GROUNDS-2026"),("pest","DEMO-PEST-2026"),("fire sprinkler","DEMO-SPRINKLER-2026")]
def main():
    rows=[];calls=[]
    with TemporaryDirectory(prefix="debela-lookup-") as td,ExitStack() as stack:
        env={"FACILITIES_RUNTIME_MODE":"demo","FACILITIES_SPLIT_DATA_DIR":td,"FACILITIES_CLASSROOM_SQLITE":str(Path(td)/"classroom.sqlite"),"FACILITIES_FRONTEND_KEY":"fictional-contract-reviewer-key","FACILITIES_EMPLOYEE_A_PASSWORD":"fictional-lookup-employee-a","FACILITIES_EMPLOYEE_B_PASSWORD":"fictional-lookup-employee-b","FACILITIES_MANAGER_PASSWORD":"fictional-lookup-manager","FACILITIES_ADVISOR_CHAT_GEMINI":"1","FACILITIES_GEMINI_DEMO":"0","FACILITIES_GMAIL_AUTO_INTAKE":"0","LANGSMITH_TRACING":"false","LANGCHAIN_TRACING_V2":"false"}
        stack.enter_context(patch.dict(os.environ,env,clear=True))
        from backend.src.facilities.api.split_app import create_app
        from backend.src.facilities.agents import contract_workspace,gemini_contract
        from planned_contracts import seed_planned_contracts
        def simulated(payload,**_):
            parsed=json.loads(payload)
            assert set(parsed)=={"operation","templates"} and parsed["operation"]=="contract_lookup"
            assert "DEMO-" not in payload and "Building A" not in payload
            calls.append("stub-template")
            return "1"
        stack.enter_context(patch.object(gemini_contract,"_explain",side_effect=simulated))
        clock=stack.enter_context(patch.object(contract_workspace,"date"));clock.today.return_value=date(2026,12,25)
        app=create_app()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close);seed_planned_contracts()
        client=stack.enter_context(TestClient(app,headers={"X-Facilities-Frontend-Key":env["FACILITIES_FRONTEND_KEY"]}))
        assert client.post("/portal/api/session",json={"username":"manager","password":env["FACILITIES_MANAGER_PASSWORD"]}).status_code==200
        for kind,doc in CASES:
            original=ROOT/"demo_data"/f"contract-{doc}.pdf"
            clauses=PdfReader(original).pages[0].extract_text().splitlines()
            expected=next(x.split(":",1)[1].strip() for x in clauses if x.startswith("Clause PM-01:"))
            for site in ("A","Z"):
                per={}
                for on in (False,True):
                    r=client.post("/portal/api/chat",json={"message":f"Do we have a {kind} contract for Building {site}?","use_gemini":on})
                    value=r.json(); contracts=value.get("contracts",[])
                    if site=="A":
                        source=client.get("/portal/contract-source/"+doc)
                        correct=r.status_code==200 and value.get("lookup_outcome")=="match" and len(contracts)==1 and contracts[0].get("document_id")==doc and contracts[0].get("schedule")==expected and source.status_code==200 and sha256(source.content).digest()==sha256(original.read_bytes()).digest()
                    else:correct=r.status_code==200 and value.get("lookup_outcome")=="missing" and not contracts and not value.get("links")
                    per["on" if on else "off"]=bool(correct)
                    per["fields_"+("on" if on else "off")]=[value.get(x) for x in ("contracts","evidence","links","lookup_outcome","workspace_view")]
                equal=per.pop("fields_on")==per.pop("fields_off")
                rows.append({"contract":kind,"site":site,"expected_document":doc if site=="A" else None,"ai_off":per["off"],"ai_on_stub":per["on"],"same_evidence":equal})
        print(json.dumps({"scope":"12 synthetic known queries, no hidden fixtures or real model calls","ai_off_correct":sum(x["ai_off"] for x in rows),"ai_on_stub_correct":sum(x["ai_on_stub"] for x in rows),"same_evidence":sum(x["same_evidence"] for x in rows),"total":len(rows),"stub_calls":len(calls),"external_model_calls":0,"rows":rows},indent=2))
        return 0 if all(x["ai_off"] and x["ai_on_stub"] and x["same_evidence"] for x in rows) else 1
if __name__=="__main__":raise SystemExit(main())
