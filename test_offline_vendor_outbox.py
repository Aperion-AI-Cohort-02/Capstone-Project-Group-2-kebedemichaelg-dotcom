"""Fictional outbox checks through actual Layout B routes, including fresh process recovery."""
import json, os, sqlite3, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import datetime, timezone, timedelta
from threading import Barrier
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi import HTTPException
from fastapi.testclient import TestClient

def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "FACILITIES_RUNTIME_MODE":"demo","FACILITIES_SPLIT_DATA_DIR":data,
            "FACILITIES_FRONTEND_KEY":"fictional-outbox-only-transport",
            "FACILITIES_SIMULATED_TICKET_NOTICES":"1","FACILITIES_GEMINI_DEMO":"0","FACILITIES_ADVISOR_CHAT_GEMINI":"0",
            "FACILITIES_GMAIL_TEST_INTAKE":"0","FACILITIES_GMAIL_AUTO_INTAKE":"0","LANGSMITH_TRACING":"false","LANGCHAIN_TRACING_V2":"false",
            "FACILITIES_EMPLOYEE_A_PASSWORD":"fictional-outbox-employee-a",
            "FACILITIES_EMPLOYEE_B_PASSWORD":"fictional-outbox-employee-b",
            "FACILITIES_MANAGER_PASSWORD":"fictional-outbox-manager",
            "FACILITIES_SECOND_MANAGER_PASSWORD":"fictional-outbox-reviewer",
            "FACILITIES_ADMIN_PASSWORD":"fictional-outbox-admin",
        },clear=True))
        from backend.src.facilities.api.split_app import configure,create_app
        configure()
        from backend.src.facilities.api.application import graph
        from backend.src.facilities.db.demo_spend import _pdf
        from backend.src.facilities.db.offline_vendor_outbox import OfflineVendorOutbox
        stack.callback(graph.checkpointer.conn.close)
        api=create_app();p="/portal/api/";q=p+"vendor-intake"
        headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        stack.enter_context(TestClient(api,headers=headers))
        def require(r,code):
            assert r.status_code==code,(r.status_code,code,r.text[:400])
            return r.json()
        def sign(user,key):
            c=TestClient(api,headers=headers);stack.callback(c.close)
            require(c.post(p+"session",json={"username":user,"password":os.environ[key]}),200)
            return c
        emp=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
        mgr=sign("manager","FACILITIES_MANAGER_PASSWORD")
        mgr2=sign("manager","FACILITIES_MANAGER_PASSWORD")
        assistant=sign("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
        admin=sign("admin","FACILITIES_ADMIN_PASSWORD")
        email="vendor-a@example.invalid"; vendor="DEMO-MECHANICAL"
        contact=dict(vendor_id=vendor,email=email,active=True,revision=0,verified_ref="FICTIONAL-VERIFICATION",reason="Explicit fictional intake permission.")
        require(admin.post(p+"admin/vendor-intake-access",json=contact),200)
        ticket=require(emp.post(p+"tickets",json={"building":"a","category":"hvac","location_id":"ahu-204","description":"Fictional Room 204 HVAC too hot."}),201)["id"]
        require(mgr.post(q+"/threads",json=dict(thread_id="DEV-OUTBOX-THREAD",ticket_id=ticket,vendor_id=vendor,email=email,reason="Verified fictional thread.")),200)
        intake=OfflineVendorOutbox(os.environ["FACILITIES_USER_ACCESS_DB"])
        pdf=_pdf(["Fictional quote.", "Review exact scope and amount.", "No work authorized."])
        def make(label,amount=12000):
            id="DEV-OUTBOX-"+label
            r=intake.ingest_offline(message_id=id,claimed_sender=email,authenticated_sender=email,thread_id="DEV-OUTBOX-THREAD",
                claimed_ticket=ticket,subject="Fictional quote "+label,body="Review this fictional document "+label,filename="quote.pdf",mime="application/pdf",blob=pdf)
            assert r["status"]=="pending_review"
            payload=dict(expected_revision=None,scope="Fictional diagnosis "+label,recipient=email,amount_cents=amount,reason="Review this exact document.")
            rev=require(assistant.post(q+"/"+id+"/draft",json=payload),200)["revision"]
            return id,rev,payload
        def confirmation(rev,reason="Explicit fictional action review."):
            return dict(revision=rev,confirmed=True,reason=reason)
        def approve(id,rev):
            require(assistant.post(q+"/"+id+"/decision",json=confirmation(rev)|{"action":"recommend"}),200)
            require(mgr.post(q+"/"+id+"/decision",json=confirmation(rev)|{"action":"approve"}),200)
        def queue(id,rev,c=mgr,code=200,confirmed=True):
            return require(c.post(q+"/"+id+"/queue-action",json=confirmation(rev)|{"confirmed":confirmed}),code)
        def simulate(action,attempt,outcome,code=200,c=mgr):
            return require(c.post(q+"/outbox/"+action["action_id"]+"/simulate",json=confirmation(action["revision"])|
                dict(expected_attempt=attempt,outcome=outcome)),code)
        def reconcile(action,attempt,code=200):
            return require(mgr.post(q+"/outbox/"+action["action_id"]+"/reconcile",json=confirmation(action["revision"])|
                dict(expected_attempt=attempt)),code)
        def receipts(action):
            with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
                return db.execute("SELECT attempt,outcome FROM vi_simulated_provider_receipts WHERE action_id=? ORDER BY attempt",(action["action_id"],)).fetchall()
        initial_ledger=require(mgr.get(p+"invoice-ledger"),200)["paid_total_cents"]
        require(emp.get(q+"/outbox"),403);require(admin.get(q+"/outbox"),403)
        id,rev,payload=make("STALE")
        queue(id,rev,code=409)
        approve(id,rev);queue(id,rev,code=422,confirmed=False)
        queue(id,rev,c=assistant,code=403)
        action=queue(id,rev)
        assert action["status"]=="queued" and action["attempt"]==0 and receipts(action)==[]
        newer=require(assistant.post(q+"/"+id+"/draft",json=payload|{"expected_revision":rev,"scope":"Revised repair scope","amount_cents":45000}),200)["revision"]
        assert newer!=rev
        queue(id,rev,code=409);simulate(action,0,"success",409);assert receipts(action)==[]
        queue(id,newer,code=409)

        id,rev,_=make("REVOKE");approve(id,rev);revoked=queue(id,rev)
        require(mgr.post(q+"/"+id+"/revoke",json=confirmation(rev)),200)
        simulate(revoked,0,"success",409);assert receipts(revoked)==[]
        id,rev,_=make("EXPIRE");approve(id,rev);expired=queue(id,rev)
        later=OfflineVendorOutbox(os.environ["FACILITIES_USER_ACCESS_DB"],clock=lambda:datetime.now(timezone.utc)+timedelta(hours=25))
        try:
            later.simulate("manager",action_id=expired["action_id"],revision=rev,expected_attempt=0,outcome="success",confirmed=True,reason="Expiry check only.")
        except HTTPException as exc:assert exc.status_code==409 and "expired" in str(exc.detail)
        else:raise AssertionError("Expired approval was executed.")
        assert receipts(expired)==[]

        id,rev,_=make("RACE");approve(id,rev)
        barrier=Barrier(2)
        def cq(c):
            barrier.wait(timeout=10);return queue(id,rev,c=c)
        with ThreadPoolExecutor(max_workers=2) as pool: rows=list(pool.map(cq,(mgr,mgr2)))
        race=rows[0];assert race["action_id"]==rows[1]["action_id"]
        barrier=Barrier(2)
        def attempt(c):
            barrier.wait(timeout=10)
            return c.post(q+"/outbox/"+race["action_id"]+"/simulate",json=confirmation(rev)|dict(expected_attempt=0,outcome="success")).status_code
        with ThreadPoolExecutor(max_workers=2) as pool: codes=list(pool.map(attempt,(mgr,mgr2)))
        assert sorted(codes)==[200,409] and receipts(race)==[(1,"delivered")]
        simulate(race,1,"success",409)
        id,rev,_=make("UNKNOWN-YES");approve(id,rev);accepted=queue(id,rev)
        assert simulate(accepted,0,"timeout_delivered")["status"]=="delivery_unknown"
        simulate(accepted,1,"success",409)
        assert reconcile(accepted,1)["status"]=="simulated_delivered"
        simulate(accepted,1,"success",409); assert receipts(accepted)==[(1,"delivered")]
        id,rev,_=make("UNKNOWN-NO");approve(id,rev);non=queue(id,rev)
        assert simulate(non,0,"timeout_not_delivered")["status"]=="delivery_unknown"
        simulate(non,1,"success",409)
        assert reconcile(non,1)["status"]=="confirmed_not_delivered"
        assert simulate(non,1,"success")["status"]=="simulated_delivered"
        assert receipts(non)==[(1,"not_delivered"),(2,"delivered")]
        simulate(non,2,"success",409)

        # Reconciliation may record an already-completed simulated result after revocation.
        id,rev,_=make("REVOKE-UNKNOWN");approve(id,rev);uncertain=queue(id,rev)
        simulate(uncertain,0,"timeout_delivered")
        require(mgr.post(q+"/"+id+"/revoke",json=confirmation(rev)),200)
        assert reconcile(uncertain,1)["status"]=="simulated_delivered"
        assert receipts(uncertain)==[(1,"delivered")];simulate(uncertain,1,"success",409)

        id,rev,_=make("REVIEWER-REVOKED");approve(id,rev);stale=queue(id,rev)
        access=require(admin.get(p+"admin/user-access"),200)
        require(admin.post(p+"admin/user-access",json=dict(username="manager-2",active=False,
            revision=access["access_revisions"]["manager-2"],reason="Fictional reviewer disabled.")),200)
        simulate(stale,0,"success",403);assert receipts(stale)==[]
        require(admin.post(p+"admin/vendor-intake-access",json=contact|{"active":False,"revision":1}),200)
        rows={r["action_id"]:r for r in require(mgr.get(q+"/outbox"),200)["actions"]}
        assert all(not row["can_simulate"] for row in rows.values())
        assert rows[accepted["action_id"]]["status"]=="simulated_delivered"
        assert require(mgr.get(p+"invoice-ledger"),200)["paid_total_cents"]==initial_ledger
        assert require(emp.get(p+"tickets/"+ticket),200)["status"]=="paused_for_approval"
        # New independent process, no original service/volume, no provider access.
        script="""
import json,os,sys
from fastapi.testclient import TestClient
from backend.src.facilities.api.split_app import create_app
api=create_app()
p='/portal/api/vendor-intake'
headers={'X-Facilities-Frontend-Key':os.environ['FACILITIES_FRONTEND_KEY']}
with TestClient(api,headers=headers) as c:
 assert c.post('/portal/api/session',json={'username':'manager','password':os.environ['FACILITIES_MANAGER_PASSWORD']}).status_code==200
 rows={r['action_id']:r for r in c.get(p+'/outbox').json()['actions']}
 assert rows[sys.argv[1]]['status']=='simulated_delivered' and rows[sys.argv[1]]['attempt']==2
 r=c.post(p+'/outbox/'+sys.argv[1]+'/simulate',json={'revision':rows[sys.argv[1]]['revision'],'expected_attempt':2,'outcome':'success','confirmed':True,'reason':'Fictional duplicate attempt'})
 assert r.status_code==409
 print('FRESH_PROCESS_PASS')
"""
        run=subprocess.run([sys.executable,"-B","-c",script,non["action_id"]],capture_output=True,text=True,timeout=45)
        assert run.returncode==0 and "FRESH_PROCESS_PASS" in run.stdout,(run.returncode,run.stderr[-500:])
        assert receipts(non)==[(1,"not_delivered"),(2,"delivered")]
        print(json.dumps({"status":"PASS","exact_revision":True,"separate_queue_action":True,"revoked_expired_and_stale_blocked":True,
           "duplicate_queue_and_concurrent_attempt_one_delivery":True,"unknown_timeout_blocks_replay":True,
           "reconcile_delivered_no_retry":True,"reconcile_not_delivered_explicit_retry":True,
           "revocation_does_not_erase_delivery_history":True,"fresh_process_preserves_receipts":True,
           "original_ticket_and_ledger_unchanged":True,"simulated_actions_count":len(rows),"external_actions":False}))

if __name__=="__main__":
    main()
