
import os, sqlite3, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

def run():
    connect=sqlite3.connect
    flags=dict(FACILITIES_GEMINI_DEMO="1",FACILITIES_GMAIL_TEST_INTAKE="0",FACILITIES_GMAIL_AUTO_INTAKE="0",FACILITIES_DOCUMENT_DB=":memory:")
    settings={"FACILITIES_MANAGER_PASSWORD":"fictional-manager-one","FACILITIES_SECOND_MANAGER_PASSWORD":"fictional-manager-two"}
    with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, flags), \
            patch("sqlite3.connect",lambda db,*a,**kw:connect(":memory:" if str(db)=="checkpoints.sqlite" else db,*a,**kw)):
        import app as service
        with patch.object(service,"_load_env",return_value=settings), \
             patch.object(service,"_approval_store",return_value=Path(td)/"votes.sqlite"), \
             patch("gemini_contract._explain",return_value="Fictional tool-based recommendation."), \
             TestClient(service.app,base_url="http://127.0.0.1",client=("127.0.0.1",50001)) as c:
            one=("manager",settings["FACILITIES_MANAGER_PASSWORD"])
            two=("manager-2",settings["FACILITIES_SECOND_MANAGER_PASSWORD"])
            def create(suffix,body):
                wo="WO-GEMINI-DEMO-"+suffix
                r=c.post("/tickets",json={"work_order_id":wo,"employee_request":body})
                assert r.status_code==200 and r.json()["approval_revision"],r.text
                return wo,r.json()["approval_revision"]
            def vote(wo,rev,auth=one,**kwargs):
                return c.post("/tickets/"+wo+"/approve",auth=auth,json={
                     "approved":True,"approval_revision":rev,**kwargs})
            wo,rev=create("APPROVAL-CHANGE","Room 204 is too hot; please check the air handler filter.")
            assert vote(wo,rev,auth=None).status_code==401
            assert vote(wo,rev,auth=("employee-a","fictional-employee")).status_code==401
            cfg=service._config(wo)
            service.graph.update_state(cfg,{"vendor_draft":"Revised fictional draft for a different department."},as_node="maint_watch")
            service.graph.invoke(None,cfg)
            latest=c.get("/tickets/"+wo).json()["approval_revision"]
            assert latest and latest!=rev
            assert vote(wo,rev).status_code==409
            with ThreadPoolExecutor(max_workers=2) as pool:
                statuses=sorted(pool.map(lambda _:vote(wo,latest).status_code,range(2)))
            assert statuses==[200,409],statuses
            final=c.get("/tickets/"+wo).json()
            assert final["state"]["approved_revision"]==latest and final["state"]["review_action_reference"]
            unk,rev=create("APPROVAL-TWO","Inspect the HVAC issue at Room 999.")
            first=vote(unk,rev)
            assert first.status_code==200 and first.json()["approvals_remaining"]==1,first.text
            assert vote(unk,rev).status_code==409
            assert vote(unk,rev,auth=two).json()["state"]["manager_approved"] is True
            no,rev=create("APPROVAL-REJECT","Inspect the HVAC issue at Room 999.")
            assert vote(no,rev,approved=False).status_code==422
            deny=vote(no,rev,approved=False,reason="Facilities request needs more detail.")
            assert deny.json()["state"]["manager_approved"] is False
            assert deny.json()["state"]["manager_review_reason"]=="Facilities request needs more detail."
            print("PASS: manager sign-in; superseded draft revision; concurrent replay; two distinct managers for unknown fees; rejection reason.")
if __name__ == "__main__":
    run()
