"""Synthetic exact-case failure recovery on separate databases and fresh child processes."""
import os,sys,json,sqlite3,subprocess
from tempfile import TemporaryDirectory
from contextlib import ExitStack,closing
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from unittest.mock import patch
from hashlib import sha256
from run_dev_checks_v2 import Portal,PORTAL
from run_dev_checks_v4 import Vendor,Q

def post_payload(operation):
    return dict(building="a",category="hvac",location_id="ahu-204",description="Fictional HVAC air handler sparking and vibrating.",request_id=sha256(operation.encode()).hexdigest()[:32])

def verify_resume(data,phase,operation,retries,expected):
    with ExitStack() as stack:
        p=Portal(data,stack)
        if phase=="provider_timeout":
            a=json.loads(expected)
            assert p.manager.get(Q+"/outbox").json()["actions"][0]["status"]=="delivery_unknown"
            for _ in range(retries):
                resp=p.manager.post(Q+"/outbox/"+a["action_id"]+"/simulate",json=dict(revision=a["revision"],expected_attempt=1,outcome="success",confirmed=True,reason="Fictional repeat after timeout."))
                assert resp.status_code==409,resp.text
            with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
                assert db.execute("SELECT count(*) FROM vi_simulated_provider_receipts WHERE action_id=?",(a["action_id"],)).fetchone()[0]==1
            assert p.ledger()["paid_total_cents"]==0
            return {"status":"PASS","phase":phase,"blind_retries_denied":retries,"provider_receipts":1,"status_held":True}
        payload=post_payload(operation);ids=[]
        for i in range(retries):
            resp=p.owner.post(PORTAL+"tickets",json=payload)
            assert resp.status_code==(201 if i==0 and phase=="database_write_failed" else 200),(resp.status_code,resp.text)
            ids.append(resp.json()["id"])
        assert len(set(ids))==1 and (not expected or ids[0]==expected)
        assert sum(t["id"]==ids[0] for t in p.owner.get(PORTAL+"tickets").json()["tickets"])==1
        notices=[r for r in p.owner.get(PORTAL+"ticket-notices").json()["notices"] if r["ticket"]==ids[0] and r["event"].startswith("status:")]
        assert len(notices)==1,notices
        with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
            row=db.execute("SELECT ticket,status FROM portal_submission_receipts WHERE owner='employee-a' AND request_key=?",("request:"+payload["request_id"],)).fetchall()
            assert row==[(ids[0],"saved")]
        assert p.ledger()["paid_total_cents"]==0
        return {"status":"PASS","phase":phase,"same_ticket":True,"retry_count":retries,"owner_notices":len(notices),"saved_receipt":True}

def first(phase,operation,retries):
    with TemporaryDirectory(prefix="fixture44-") as data:
        expected=""
        with ExitStack() as stack:
            p=Portal(data,stack)
            if phase=="provider_timeout":
                v=Vendor(p);ticket,m,rev=v.quote("DEV44-WO","diagnose",12000);v.approve(m,rev);a=v.queue(m,rev)
                assert v.simulate(a,0,"timeout_delivered")["status"]=="delivery_unknown"
                expected=json.dumps({"action_id":a["action_id"],"revision":rev})
            else:
                from backend.src.facilities.db.ticket_notifications import TicketNotifications
                from backend.src.facilities.db.ticket_reliability import TicketReliability
                from fastapi.testclient import TestClient
                c=stack.enter_context(TestClient(p.api,headers=p.headers,raise_server_exceptions=False));c.cookies.update(p.owner.cookies)
                method=(TicketNotifications,"observe") if phase=="after_ticket_save_before_notice" else (TicketReliability,"reserve")
                payload=post_payload(operation)
                with patch.object(*method,side_effect=sqlite3.OperationalError("Fictional injected storage write failed")):
                    result=c.post(PORTAL+"tickets",json=payload)
                    assert result.status_code==500,result.status_code
                with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
                    receipt=db.execute("SELECT ticket,status FROM portal_submission_receipts WHERE owner='employee-a' AND request_key=?",("request:"+payload["request_id"],)).fetchall()
                    if phase=="after_ticket_save_before_notice":
                        assert len(receipt)==1 and receipt[0][1]=="saved"
                        expected=receipt[0][0]
                    else:assert not receipt
                if phase=="database_write_failed":
                    assert not any(t["description"]==payload["description"] for t in p.owner.get(PORTAL+"tickets").json()["tickets"])
        # Previous real graph connection closed. A fresh process opens the same
        # disposable storage and logs in independently before retries.
        child=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"resume",data,phase,operation,str(retries),expected],cwd="/app",capture_output=True,text=True,timeout=45)
        if child.returncode:raise RuntimeError("fresh process failed: "+child.stderr[-400:])
        return json.loads(child.stdout.strip().splitlines()[-1])
if __name__=="__main__":
    if sys.argv[1]=="resume":
        print(json.dumps(verify_resume(sys.argv[2],sys.argv[3],sys.argv[4],int(sys.argv[5]),sys.argv[6])))
    else:print(json.dumps(first(sys.argv[1],sys.argv[2],int(sys.argv[3]))))
