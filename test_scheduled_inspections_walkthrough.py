
import os, tempfile
from pathlib import Path
from unittest.mock import patch
from fastapi import APIRouter, FastAPI, Header
from fastapi.testclient import TestClient
import scheduled_inspections as subject

def run():
    def identity(x_demo_role: str = Header(default="employee")):
        return ("fictional-test-user", x_demo_role)
    app=FastAPI()
    router=APIRouter(prefix="/portal")
    subject.register_scheduled_inspections(router,identity)
    app.include_router(router)
    with tempfile.TemporaryDirectory() as d, patch.object(subject,"ledger_path",return_value=Path(d)/"schedule.sqlite"), patch.dict(os.environ,{"FACILITIES_INSPECTION_DEMO":"1"}):
        with TestClient(app) as c:
            route="/portal/api/inspections"
            manager={"x-demo-role":"manager"}
            assert c.get(route).status_code==403
            def advance(date):
                return c.post(route+"/run",headers=manager,json={"today":date}).json()["created"]
            def decide(key,date,action):
                return c.post(route+"/"+key,headers=manager,json={"today":date,"decision":action,"note":"Fictional inspected result."})
            assert not advance("2027-01-07")
            key,=advance("2027-01-08")
            assert not advance("2027-01-08")
            assert decide(key,"2027-01-14","fail").status_code==409
            assert decide(key,"2027-01-15","fail").json()["state"]=="failed"
            assert decide(key+"-RECHECK","2027-01-15","pass").status_code==409
            assert decide(key+"-REPAIR","2027-01-15","verify_repair").json()["state"]=="corrected"
            assert decide(key+"-RECHECK","2027-01-16","pass").json()["state"]=="passed"
            rows={r["id"]:r for r in c.get(route,headers=manager).json()}
            assert len(rows)==3 and rows[key]["state"]=="failed"
            assert rows[key+"-REPAIR"]["state"]=="corrected" and rows[key+"-RECHECK"]["state"]=="passed"
            print("PASS inspection role, trigger, replay, failed result retained, repair verification, and next-day reinspection.")
if __name__=="__main__":
    run()
