"""Actual Layout B contract schedule and reminder checks, no provider or original data."""
import os, sqlite3
from contextlib import ExitStack, closing
from tempfile import TemporaryDirectory
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient

def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "FACILITIES_RUNTIME_MODE":"demo","FACILITIES_SPLIT_DATA_DIR":data,
            "FACILITIES_FRONTEND_KEY":"fictional-schedule-only-transport",
            "FACILITIES_SIMULATED_TICKET_NOTICES":"1","FACILITIES_GEMINI_DEMO":"0","FACILITIES_ADVISOR_CHAT_GEMINI":"0",
            "FACILITIES_GMAIL_TEST_INTAKE":"0","FACILITIES_GMAIL_AUTO_INTAKE":"0","LANGSMITH_TRACING":"false","LANGCHAIN_TRACING_V2":"false",
            "FACILITIES_EMPLOYEE_A_PASSWORD":"fictional-schedule-employee-a",
            "FACILITIES_EMPLOYEE_B_PASSWORD":"fictional-schedule-employee-b",
            "FACILITIES_MANAGER_PASSWORD":"fictional-schedule-manager",
            "FACILITIES_SECOND_MANAGER_PASSWORD":"fictional-schedule-reviewer",
            "FACILITIES_ADMIN_PASSWORD":"fictional-schedule-admin",
        },clear=True))
        from backend.src.facilities.api.split_app import configure,create_app
        configure()
        from backend.src.facilities.api.application import graph
        from planned_contracts import seed_planned_contracts, connect
        from backend.src.facilities.db.offline_schedule import OfflineSchedule
        stack.callback(graph.checkpointer.conn.close)
        api=create_app(); p="/portal/api/"; q=p+"offline-schedule"
        seed_planned_contracts()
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
        asst=sign("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
        admin=sign("admin","FACILITIES_ADMIN_PASSWORD")
        require(emp.get(q),403);require(admin.get(q),403)
        contracts={r["document_id"]:r for r in require(mgr.get(p+"contracts"),200)["contracts"]}
        # Two different current contract assets; registration dates are staff-reviewed fictional dates.
        source=contracts["DEMO-SPRINKLER-2026"]
        due="2027-01-15";today="2027-01-08"
        payload=dict(document_id=source["document_id"],document_sha=source["pdf_sha256"],due=due,today=today,
                     notice_days=7,reason="Reviewed exact fictional maintenance date.",confirmed=True)
        require(emp.post(q+"/register",json=payload),403)
        require(asst.post(q+"/register",json=payload),403)
        require(mgr.post(q+"/register",json=payload|{"today":"2027-01-07"}),409)
        require(mgr.post(q+"/register",json=payload|{"document_sha":"0"*64}),409)
        require(mgr.post(q+"/register",json=payload|{"date":"2027-01-15"}),422)
        old=contracts["DEMO-ELEV-2026"]
        require(mgr.post(q+"/register",json=payload|{"document_id":old["document_id"],"document_sha":old["pdf_sha256"]}),409)
        # Two parallel registrations against one database.
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:require(mgr.post(q+"/register",json=payload),200),range(2)))
        assert len({r["id"] for r in results})==1 and sorted(r["already_exists"] for r in results)==[False,True]
        row=results[0];key=row["id"]
        assert (row["site"],row["asset"],row["due"])==(source["site"],source["asset_id"],due)
        def data(revision=1,day=today):
            return dict(revision=revision,today=day,reason="Explicit fictional schedule review.",confirmed=True)
        def reminder(rev=1,c=mgr,code=200):
            return require(c.post(q+"/"+key+"/reminder",json=data(rev)),code)
        def update(actor,rev,action,appointment=None,day=today,code=200):
            return require(actor.post(q+"/"+key+"/update",json=data(rev,day)|dict(action=action,appointment=appointment,evidence="FICTIONAL-VISIT-EVIDENCE")),code)
        reminder(c=asst,code=403)
        assert reminder()["status"]=="prepared" and reminder()["status"]=="prepared" and reminder()["reason"]=="Explicit fictional schedule review."
        update(mgr,1,"propose","2027-01-15",code=403)
        update(asst,1,"propose","2027-01-15")
        reminder(1,code=409)
        row=require(mgr.get(q),200)["jobs"][0]
        assert row["status"]=="proposed" and row["reminders"][0]["status"]=="held_stale"
        update(mgr,2,"confirm","2027-01-16",code=409)
        update(mgr,2,"confirm","2027-01-15")
        reminder(3,code=409)
        update(asst,3,"propose","2027-01-16")
        update(mgr,3,"confirm","2027-01-15",code=409)
        assert reminder(4)["status"]=="prepared"
        update(mgr,4,"confirm","2027-01-16")
        update(mgr,5,"complete",day="2027-01-15",code=409)
        update(mgr,5,"complete",day="2027-01-16")
        reminder(6,code=409)
        row=OfflineSchedule(os.environ["FACILITIES_USER_ACCESS_DB"]).view("manager")["jobs"][0]
        assert row["status"]=="completed" and len(row["history"])==6
        assert [x["appointment"] for x in row["history"] if x["action"]=="confirm"]==["2027-01-15","2027-01-16"]
        assert len(row["reminders"])==2 and all(r["status"]=="held_stale" for r in row["reminders"])
        other=contracts["DEMO-GEN-2026"]
        second=require(mgr.post(q+"/register",json=payload|{"document_id":other["document_id"],"document_sha":other["pdf_sha256"]}),200)
        assert second["id"]!=key and second["asset"]==other["asset_id"]
        r=require(mgr.post(q+"/"+second["id"]+"/reminder",json=data()),200)
        assert r["status"]=="prepared"
        # Intentional tamper of isolated source registry, and stale-source guard.
        with closing(connect()) as db,db:
            db.execute("UPDATE planned_maintenance_contracts SET pdf_sha256=? WHERE document_id=?",("f"*64,other["document_id"]))
        result=require(mgr.post(q+"/"+second["id"]+"/reminder",json=data()),200)
        assert result["status"]=="held_stale"
        assert len(require(mgr.get(q),200)["jobs"])==2
        print("PASS: exact asset/contract/due; role separation; pre-window and stale source rejected; concurrent registration one occurrence; repeated reminders one per revision; rescheduling retains original confirmation; completion holds reminders; new store reads saved history; independent asset separate. No external booking or email.")
if __name__=="__main__":main()
