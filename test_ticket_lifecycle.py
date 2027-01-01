"""Case 8: explicit lifecycle with a verified resolution, isolated fictional HTTP fixtures."""
import json
import os
import sqlite3
from contextlib import ExitStack, closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient


def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "FACILITIES_RUNTIME_MODE":"demo", "FACILITIES_SPLIT_DATA_DIR":data,
            "FACILITIES_FRONTEND_KEY":"synthetic-lifecycle-transport-key", "FACILITIES_SIMULATED_TICKET_NOTICES":"1",
            "FACILITIES_GEMINI_DEMO":"0", "FACILITIES_ADVISOR_CHAT_GEMINI":"0",
            "FACILITIES_GMAIL_TEST_INTAKE":"0", "FACILITIES_GMAIL_AUTO_INTAKE":"0",
            "FACILITIES_EMPLOYEE_A_PASSWORD":"synthetic-employee-a", "FACILITIES_EMPLOYEE_B_PASSWORD":"synthetic-employee-b",
            "FACILITIES_MANAGER_PASSWORD":"synthetic-manager-001", "FACILITIES_SECOND_MANAGER_PASSWORD":"synthetic-manager-002",
            "FACILITIES_ADMIN_PASSWORD":"synthetic-admin-001", "LANGSMITH_TRACING":"false", "LANGCHAIN_TRACING_V2":"false",
        }, clear=True))
        from test_fixtures.classroom_mode import enable, verify
        enable(data)
        from backend.src.facilities.api.split_app import configure, create_app
        configure()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close)
        app=create_app()
        headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        p="/portal/api/"
        stack.enter_context(TestClient(app,headers=headers))
        def sign(name,key):
            c=TestClient(app,headers=headers); stack.callback(c.close)
            assert c.post(p+"session",json={"username":name,"password":os.environ[key]}).status_code==200
            return c
        def require(r,code):
            assert r.status_code==code,(r.status_code,r.text)
            return r.json()
        owner=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
        other=sign("employee-b","FACILITIES_EMPLOYEE_B_PASSWORD")
        mgr=sign("manager","FACILITIES_MANAGER_PASSWORD")
        admin=sign("admin","FACILITIES_ADMIN_PASSWORD")
        payload={"building":"a","category":"hvac","location_id":"ahu-204","description":"Fictional Room 204 air handler needs an approved diagnostic visit."}
        ident=require(owner.post(p+"tickets",json=payload),201)["id"]
        path=p+"tickets/"+ident
        def ticket(c):return require(c.get(path),200)
        def action(c,act,rev,code=200,**kwargs):
            return require(c.post(path+"/lifecycle",json=dict(action=act,revision=rev,confirmed=True,reason="Fictional lifecycle verification.",**kwargs)),code)
        def notices(c):return [n for n in require(c.get(p+"ticket-notices"),200)["notices"] if n["ticket"]==ident]
        assert ticket(owner)["lifecycle"]["status"]=="open"
        assert [n["status"] for n in notices(owner)]==["paused_for_approval"]
        action(mgr,"start",0,409)
        rev=ticket(mgr)["review"]["revision"]
        require(mgr.post(path+"/decision",json={"action":"approve","revision":rev,"reason":"Fictional diagnostic only."}),200)
        assert ticket(owner)["status"]=="approved_diagnosis_pending"
        action(owner,"start",0,403)
        started=action(mgr,"start",0); assert started["status"]=="in_progress" and started["lifecycle"]["revision"]==1
        action(mgr,"start",0,409)
        action(mgr,"close",1,409)
        action(other,"report",1,404,resolved=True,evidence_ref="TEST-OTHER",summary="Unauthorized fictional evidence.")
        action(admin,"close",1,403)
        report=require(owner.post(path+"/service-report",json={"completed_on":date.today().isoformat(),"visit_ref":"TEST-DIAG-08","summary":"Completed the approved diagnostic visit only; repair is not authorized."}),201)
        require(mgr.post(path+"/service-report/verify",json={"report_id":report["report_id"]}),200)
        assert ticket(owner)["status"]=="in_progress"
        action(mgr,"close",1,409)
        action(owner,"report",1,resolved=False,evidence_ref="OBS-UNRESOLVED",summary="The room is still hot after diagnostic inspection.")
        action(mgr,"verify",2,409); action(mgr,"close",2,409)
        action(owner,"report",2,resolved=True,evidence_ref="OBS-RESOLVED-08",summary="The room is cooling normally again; the occupant observed that the original issue is resolved; no further work is requested.")
        action(owner,"verify",3,403); action(mgr,"close",3,409)
        verified=action(mgr,"verify",3)
        assert verified["status"]=="in_progress" and verified["lifecycle"]["completion"]["verified_by"]=="manager"
        action(mgr,"close",3,409)
        # A changed owner report invalidates the earlier verification and closure.
        action(owner,"report",4,resolved=False,evidence_ref="OBS-RECHECK",summary="The original issue returned, so the occupant does not consider it resolved.")
        action(mgr,"close",4,409); action(mgr,"close",5,409)
        action(owner,"report",5,resolved=True,evidence_ref="OBS-FINAL-08",summary="The occupant independently confirmed normal cooling and no unresolved symptom remains.")
        action(mgr,"verify",6)
        closed=action(mgr,"close",7); assert closed["status"]=="closed" and closed["lifecycle"]["status"]=="closed"
        action(mgr,"close",7,409); action(mgr,"close",8,409)
        assert ticket(owner)["status"]=="closed"
        assert [n["status"] for n in reversed(notices(owner))]==["paused_for_approval","approved_diagnosis_pending","in_progress","closed"]
        assert not notices(other) and not [n for n in notices(mgr) if n["event"].startswith("status:")]
        assert "closed" in require(owner.post(path+"/chat",json={"message":"Is it fixed yet?","use_gemini":False}),200)["reply"].lower()
        with closing(sqlite3.connect(os.environ["FACILITIES_APPROVAL_DB"])) as db:
            events=db.execute("select revision,actor,event from portal_ticket_lifecycle_events where ticket=? order by revision",(ident,)).fetchall()
            assert [row[2] for row in events]==["start","report","report","verify","report","report","verify","close"]
            assert events[-1][1]=="manager"
        verify(data)
        print(json.dumps({"case":8,"status":"PASS","lifecycle":["open","in_progress","closed"],"owner_notice_statuses":["paused_for_approval","approved_diagnosis_pending","in_progress","closed"],"audit_events":len(events),"diagnostic_only_cannot_close":True,"stale_closed_and_wrong_role_blocked":True,"replaced_report_requires_reverification":True,"no_live_mail":True}))


if __name__ == "__main__": main()

