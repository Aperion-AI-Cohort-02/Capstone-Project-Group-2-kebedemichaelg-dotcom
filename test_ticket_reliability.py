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
        asst=sign("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
        q=p+"ticket-relationships"
        from concurrent.futures import ThreadPoolExecutor
        from backend.src.facilities.db.ticket_notifications import TicketNotifications
        from backend.src.facilities.db.ticket_reliability import TicketReliability
        memory=p+"employee/chat-memory"
        req={"building":"a","category":"hvac","location_id":"ahu-204","description":"Fictional Room 204 air handler needs an approved diagnostic visit."}
        draft=require(owner.put(memory,json={"revision":0,"draft":req["description"],"messages":[]}),200)["revision"]
        payload=req|{"draft_revision":draft}
        # Concurrent duplicate confirmation of the same persisted draft.
        owner2=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
        with ThreadPoolExecutor(max_workers=2) as pool:
            rr=list(pool.map(lambda c:c.post(p+"tickets",json=payload),[owner,owner2]))
        assert sorted(r.status_code for r in rr)==[200,201],[(r.status_code,r.text) for r in rr]
        ident=rr[0].json()["id"];assert rr[1].json()["id"]==ident
        require(owner.post(p+"tickets",json=payload|{"description":req["description"]+" Changed."}),409)
        require(owner.put(memory,json={"revision":draft,"draft":None,"messages":[]}),200)
        assert require(owner.post(p+"tickets",json=payload),200)["id"]==ident
        other_req=req|{"description":"Fictional Room 204 air handler needs an approved diagnostic visit today.","request_id":"b"*32}
        second=require(other.post(p+"tickets",json=other_req),201)
        child=second["id"];assert child!=ident and second["relationship_review_pending"] is True
        require(other.get(p+"tickets/"+ident),404);require(owner.get(p+"tickets/"+child),404)
        require(other.get(q),403);require(admin.get(q),403)
        rows=require(mgr.get(q),200)["reviews"];review=next(r for r in rows if r["secondary"]["id"]==child)
        assert any(r["id"]==ident for r in review["candidates"])
        def decision(review,action,target=None,c=mgr,code=200):
            return require(c.post(q+"/decision",json={"secondary":review["secondary"]["id"],"primary_ticket":target,
                "action":action,"review_revision":review["review_revision"],"confirmed":True,"reason":"Reviewed both fictional reports."}),code)
        decision(review,"link_duplicate",ident,c=asst,code=403)
        # Approval of secondary is held until relationship review is resolved.
        secondary=require(mgr.get(p+"tickets/"+child),200)
        assert secondary["review"]["actions"]==[]
        require(mgr.post(p+"tickets/"+child+"/decision",json={"action":"approve","revision":secondary["review"]["revision"],"reason":"Attempt second work order."}),409)
        path=p+"tickets/"+ident
        original=require(mgr.get(path),200)
        require(mgr.post(path+"/decision",json={"action":"approve","revision":original["review"]["revision"],"reason":"Fictional primary diagnostic approval."}),200)
        decision(review,"link_duplicate",ident,code=409)
        review=next(r for r in require(mgr.get(q),200)["reviews"] if r["secondary"]["id"]==child)
        decision(review,"link_duplicate",ident)
        linked=require(other.get(p+"tickets/"+child),200)
        assert linked["linked_report"] and linked["status"]=="approved_diagnosis_pending"
        assert "duplicate_of" not in linked and ident not in json.dumps(linked)
        assert require(mgr.get(p+"tickets/"+child),200)["duplicate_of"]==ident
        require(mgr.post(p+"tickets/"+child+"/decision",json={"action":"approve","revision":"old","reason":"No duplicate work."}),409)
        assert require(mgr.get(p+"metrics"),200)["open_tickets"]==1
        def lifecycle(c,action,revision,**kw):
            return require(c.post(path+"/lifecycle",json=dict(action=action,revision=revision,confirmed=True,reason="Exact fictional lifecycle.",**kw)),200)
        lifecycle(mgr,"start",0)
        lifecycle(owner,"report",1,resolved=True,evidence_ref="FICT-OBS",summary="Occupant independently confirms cooling restored and issue is resolved.")
        lifecycle(mgr,"verify",2);lifecycle(mgr,"close",3)
        assert require(owner.get(path),200)["status"]=="closed"
        assert require(other.get(p+"tickets/"+child),200)["status"]=="closed"
        # Every requester sees only their own ticket, including close after primary verification.
        notices_a=require(owner.get(p+"ticket-notices"),200)["notices"]
        notices_b=require(other.get(p+"ticket-notices"),200)["notices"]
        assert {x["ticket"] for x in notices_a}=={ident} and {x["ticket"] for x in notices_b}=={child}
        assert any(n["status"]=="closed" for n in notices_a) and any(n["status"]=="closed" for n in notices_b)
        assert require(owner.post(p+"tickets",json=payload),200)["status"]=="closed"
        # New report after closure is a separate ticket, linked as recurrence, never reopening earlier history.
        recurring=require(owner.post(p+"tickets",json=req|{"request_id":"c"*32}),201)
        rid=recurring["id"];assert rid!=ident and recurring["relationship_review_pending"]
        rev=next(x for x in require(mgr.get(q),200)["reviews"] if x["secondary"]["id"]==rid)
        decision(rev,"link_duplicate",ident,code=409)
        decision(rev,"link_recurrence",ident)
        item=require(mgr.get(p+"tickets/"+rid),200)
        assert item["recurrence_of"]==ident and item["status"]=="paused_for_approval"
        assert require(owner.get(path),200)["status"]=="closed"
        # An urgent similar report cannot lose its independent alert under a nonurgent primary.
        urgent=require(other.post(p+"tickets",json=req|{"description":"Fictional Room 204 air handler needs an approved diagnostic visit and is sparking.","request_id":"d"*32}),201)
        urgent_id=urgent["id"];assert urgent["urgency"]=="urgent"
        rev=next(x for x in require(mgr.get(q),200)["reviews"] if x["secondary"]["id"]==urgent_id)
        decision(rev,"link_duplicate",rid,code=409)
        decision(rev,"keep_separate")
        assert any(n["ticket"]==urgent_id and n["event"]=="urgent" for n in require(mgr.get(p+"ticket-notices"),200)["notices"])
        # Simulated notice failure after the graph save cannot duplicate a reserved submission.
        failure={"building":"a","category":"hvac","location_id":"ahu-204","description":"Fictional thermostat heating controller shows a code instead of temperature.","request_id":"e"*32}
        bad=TestClient(app,headers=headers,raise_server_exceptions=False);stack.callback(bad.close);bad.cookies.update(owner.cookies)
        with patch.object(TicketNotifications,"observe",side_effect=sqlite3.OperationalError("Fictional outbox unavailable")):
            res=bad.post(p+"tickets",json=failure)
            assert res.status_code==500,res.text
        ids=[x["id"] for x in require(owner.get(p+"tickets"),200)["tickets"] if x["description"]==failure["description"]]
        assert len(ids)==1
        # Fresh app/session reads the same durable reservation; no second workflow or owner notice.
        fresh_app=create_app()
        fresh=TestClient(fresh_app,headers=headers);stack.callback(fresh.close)
        require(fresh.post(p+"session",json={"username":"employee-a","password":os.environ["FACILITIES_EMPLOYEE_A_PASSWORD"]}),200)
        assert require(fresh.post(p+"tickets",json=failure),200)["id"]==ids[0]
        assert len([x for x in require(fresh.get(p+"tickets"),200)["tickets"] if x["description"]==failure["description"]])==1
        assert len([n for n in require(fresh.get(p+"ticket-notices"),200)["notices"] if n["ticket"]==ids[0] and n["event"]=="status:0"])==1
        # Graph save succeeds but recording the receipt completion fails.
        lost={"building":"a","category":"plumbing","location_id":"room-204","description":"Fictional sink water leak under the cabinet.","request_id":"f"*32}
        with patch.object(TicketReliability,"saved",side_effect=sqlite3.OperationalError("Fictional receipt write unavailable")):
            res=bad.post(p+"tickets",json=lost)
            assert res.status_code==500,res.text
        lost_ids=[x["id"] for x in require(owner.get(p+"tickets"),200)["tickets"] if x["description"]==lost["description"]]
        assert len(lost_ids)==1
        assert require(fresh.post(p+"tickets",json=lost),200)["id"]==lost_ids[0]
        assert len([x for x in require(fresh.get(p+"tickets"),200)["tickets"] if x["description"]==lost["description"]])==1
        receipt_db=Path(data)/"ticket-reliability.sqlite"
        with closing(sqlite3.connect(receipt_db)) as db:
            assert db.execute("SELECT count(*) FROM portal_submission_receipts WHERE owner='employee-a' AND request_key=?",("draft:"+str(draft),)).fetchone()[0]==1
            assert db.execute("SELECT count(*) FROM portal_relationship_decisions WHERE secondary=?",(child,)).fetchone()[0]==1
        assert TicketReliability(receipt_db).relation(rid)["primary_ticket"]==ident
        print("PASS: same draft concurrent confirmation and replay after close save once; changed payload blocked; manager exact reviewed link preserves owners, one actionable primary, private status notices, separate recurrence, urgency guard, uncertain notice recovery using fresh app. No external action.")
if __name__=="__main__":main()
