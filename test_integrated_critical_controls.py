"""Public DEV controls on actual one-file portal: races and former manager.
Not a formal acceptance case or a real employee data test.
"""
import json,os,sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack,closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from fastapi.testclient import TestClient

def main():
    with TemporaryDirectory(prefix="facilities-integrated-controls-") as temp, ExitStack() as stack:
        db=Path(temp)/"classroom.sqlite"
        env={"FACILITIES_RUNTIME_MODE":"demo","FACILITIES_SPLIT_DATA_DIR":temp,
             "FACILITIES_CLASSROOM_SQLITE":str(db),"FACILITIES_FRONTEND_KEY":"fictional-control-transport-long",
             "FACILITIES_EMPLOYEE_A_PASSWORD":"fictional-control-employee-a",
             "FACILITIES_EMPLOYEE_B_PASSWORD":"fictional-control-employee-b",
             "FACILITIES_MANAGER_PASSWORD":"fictional-control-manager-1",
             "FACILITIES_SECOND_MANAGER_PASSWORD":"fictional-control-manager-2",
             "FACILITIES_ADMIN_PASSWORD":"fictional-control-administrator",
             "FACILITIES_HR_PASSWORD":"fictional-control-hr-reviewer",
             "FACILITIES_GEMINI_DEMO":"0","FACILITIES_ADVISOR_CHAT_GEMINI":"0",
             "FACILITIES_GMAIL_TEST_INTAKE":"0","FACILITIES_GMAIL_AUTO_INTAKE":"0",
             "LANGSMITH_TRACING":"false","LANGCHAIN_TRACING_V2":"false"}
        stack.enter_context(patch.dict(os.environ,env,clear=True))
        from backend.src.facilities.api.split_app import create_app
        api=create_app()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close)
        h={"X-Facilities-Frontend-Key":env["FACILITIES_FRONTEND_KEY"]}
        P="/portal/api/"
        def expect(r,code):
            assert r.status_code==code,(code,r.status_code,r.text[:350])
            return r.json()
        def sign(name,key):
            c=stack.enter_context(TestClient(api,headers=h));expect(c.post(P+"session",json={"username":name,"password":env[key]}),200)
            return c
        a=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
        b=sign("employee-b","FACILITIES_EMPLOYEE_B_PASSWORD")
        m=sign("manager","FACILITIES_MANAGER_PASSWORD")
        n=sign("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
        hr=sign("hr-demo","FACILITIES_HR_PASSWORD")
        admin=sign("admin","FACILITIES_ADMIN_PASSWORD")
        def submit(c,building,category,location,description):
            return expect(c.post(P+"tickets",json={"building":building,"category":category,"location_id":location,"description":description}),201)["id"]
        ident=submit(a,"a","hvac","ahu-204","Fictional Room 204 air handler requires an approved diagnostic visit.")
        url=P+"tickets/"+ident
        rev=expect(m.get(url),200)["review"]["revision"]
        expect(m.post(url+"/decision",json={"action":"approve","revision":rev,"reason":"Fictional diagnostic authorization only."}),200)
        barrier=Barrier(2)
        def start(client):
            barrier.wait(timeout=10)
            return client.post(url+"/lifecycle",json={"action":"start","revision":0,"confirmed":True,"reason":"Fictional concurrent revision check."}).status_code
        with ThreadPoolExecutor(max_workers=2) as ex:
            responses=[ex.submit(start,c) for c in (m,n)]
            results=sorted(x.result(timeout=30) for x in responses)
        assert results==[200,409],results
        life=expect(m.get(url),200)["lifecycle"]
        assert life["revision"]==1 and life["status"]=="in_progress"
        with closing(sqlite3.connect(db)) as d:
            events=d.execute("SELECT revision,event FROM portal_ticket_lifecycle_events WHERE ticket=? ORDER BY revision",(ident,)).fetchall()
        assert events==[(1,"start")],events
        print("PASS case 8 targeted control: concurrent same-revision updates, one success, one conflict, one immutable history event.")
        pending=submit(b,"b","generator","gen-b01","Fictional generator at Building B needs routine maintenance inspection.")
        url2=P+"tickets/"+pending
        review=expect(m.get(url2),200)["review"]
        assert review["revision"] and not review.get("approval_recovery")
        rev2=review["revision"]
        req=expect(m.post(P+"access-requests",json={"username":"manager-2","action":"offboard","role":None,"reason":"Fictional staff departure."}),201)["id"]
        for actor,phase in [(hr,"hr"),(admin,"admin")]:
            expect(actor.post(P+f"access-requests/{req}/{phase}",json={"approve":True,"reason":"Confirmed fictional staff departure."}),200)
        def counts():
            with closing(sqlite3.connect(db)) as c:
                tables=("votes","approval_intents","vi_outbox","vi_invoice_postings")
                return {t:c.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(t,)).fetchone()}
        before=counts()
        expect(n.get(P+"session"),401)
        expect(n.post(url2+"/decision",json={"action":"approve","revision":rev2,"reason":"Former manager test only."}),401)
        assert counts()==before
        state=graph.get_state({"configurable":{"thread_id":pending}})
        assert state.values.get("manager_approved") is not True
        assert expect(m.get(url2),200)["review"]["revision"]==rev2
        print("PASS case 26 targeted control: actual revoked manager session denied at approval endpoint; vote, intent, outbox and posting counts unchanged.")
        with closing(sqlite3.connect(db)) as c:
            assert c.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert list(Path(temp).glob("*.sqlite"))==[db]
        print("PASS one-file integrity; no external provider or real record used.")

if __name__=="__main__":main()
