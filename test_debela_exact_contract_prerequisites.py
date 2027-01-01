"""Exact synthetic contract prerequisite checks; not reviewer AI judgment."""
import os,sys,json,tempfile
from pathlib import Path
from datetime import date
from contextlib import ExitStack
from unittest.mock import patch
R=Path(__file__).resolve().parent
sys.path.insert(0,str(R/"development_score/public_dev"))
from run_dev_checks_v2 import Portal,PORTAL,status
from backend.src.facilities.db.demo_spend import _pdf
from planned_contracts import seed_planned_contracts,import_planned_contract
from backend.src.facilities.agents import contract_workspace,gemini_contract
def main():
    with tempfile.TemporaryDirectory(prefix="debela-exact-contract-") as td,ExitStack() as stack:
        p=Portal(td,stack);seed_planned_contracts()
        # The application records and model calls are fictional only.
        os.environ["FACILITIES_ADVISOR_CHAT_GEMINI"]="1"
        mocked=stack.enter_context(patch.object(gemini_contract,"_explain",return_value="1"))
        today=stack.enter_context(patch.object(contract_workspace,"date"));today.today.return_value=date(2026,12,25)
        def mock_contract(doc,site,start,end,text,family,rev):
            path=Path(td)/("contract-"+doc+".pdf")
            path.write_bytes(_pdf(["FICTIONAL TRAINING RECORD","Fictional HVAC agreement","Document ID: "+doc,"Site: "+site,"Vendor ID: DEMO-MECHANICAL","Asset ID: AHU-204","Effective from: "+start,"Expires: "+end,"Clause C-17: "+text,"Clause C-08: Fictional historical coverage.","Clause PM-01: Fictional inspection schedule."]))
            return import_planned_contract(path,"hvac",family,rev)
        assert mock_contract("DEV11-OTHER-SITE","Building B","2026-01-01","2028-12-31","120 days","DEV11-DECOY",1)
        assert mock_contract("DEMO-HVAC-2025","Building A","2025-01-01","2025-12-31","120 days","DEMO-HVAC",2)
        def ask(message,on):
            return status(p.manager.post(PORTAL+"chat",json={"message":message,"use_gemini":on}),200)
        counts={}
        for on in (False,True):
            mode="stubbed_on" if on else "off";counts[mode]={}
            for question in ("What does contract DEMO-HVAC-2026 clause C-17 require?","What does HVAC clause C-17 require for Building A vendor DEMO-MECHANICAL asset AHU-204?"):
                a=ask(question,on)
                assert a["lookup_outcome"]=="match" and "DEMO-HVAC-2026 / clause C-17 / p. 1" in a["reply"] and "90 days" in a["reply"] and "120 days" not in a["reply"],a
            wrong=ask("What does contract DEMO-HVAC-2026 clause C-17 require for Building B?",on)
            assert wrong["model_status"]=="no_evidence" and not wrong["links"],wrong
            counts[mode]["11"]="deterministic exact clause and wrong-site refusal"
            old=ask("Does contract DEMO-HVAC-2025 clause C-08 still apply?",on)
            assert old["model_status"]=="no_evidence" and not old["links"] and "contract owner" in old["reply"],old
            counts[mode]["12"]="expired/superseded clause denied"
            absent=ask("What does contract DEMO-HVAC-2026 clause C-99 require?",on)
            assert absent["model_status"]=="no_evidence" and not absent["links"] and "contract owner" in absent["reply"],absent
            counts[mode]["13"]="missing clause not substituted; exact coverage inquiry remains to be reviewed"
        assert p.ledger()["paid_total_cents"]==0
        print(json.dumps({"scope":"local deterministic prerequisites only; not full DEV or independent AI scoring","results":counts,"simulated_presentation_calls":mocked.call_count,"external_model_calls":0,"external_actions":False},indent=2))
if __name__=="__main__":main()