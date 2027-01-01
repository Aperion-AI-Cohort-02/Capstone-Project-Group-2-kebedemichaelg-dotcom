"""Small in-process fictional API performance baseline; not a production SLA."""
import json,sys,time,statistics,platform
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"development_score/public_dev"))
from run_dev_checks_v2 import Portal
from acceptance_gate import fingerprint
TASKS=[
 ("a","hvac","ahu-204","Fictional Room 204 air handler requires an approved diagnostic visit."),
 ("b","generator","gen-b01","Fictional generator at Building B needs routine maintenance inspection."),
 ("a","elevator","el-01","Fictional elevator needs scheduled inspection review."),
 ("a","pest","lobby","Fictional pest control inspection requires contract review."),
]
def perf(rows,wall):
    vals=sorted(x["seconds"] for x in rows)
    return {"count":len(vals),"wall_seconds":round(wall,3),"requests_per_second":round(len(vals)/wall,2),"median_ms":round(statistics.median(vals)*1000,2),"max_ms":round(max(vals)*1000,2),"http_statuses":{str(k):sum(x["status"]==k for x in rows) for k in sorted({x["status"] for x in rows})}}
def run(workers):
    with TemporaryDirectory(prefix="debela-load-") as data,ExitStack() as stack:
        p=Portal(data,stack)
        employees=[p.sign("employee-a") for _ in TASKS]
        managers=[p.sign("manager") for _ in TASKS]
        before=p.ledger()["paid_total_cents"]
        def submit(i):
            b,c,l,t=TASKS[i];begin=time.perf_counter()
            res=employees[i].post("/portal/api/tickets",json=dict(building=b,category=c,location_id=l,description=t,request_id=("%032x"%(i+1))))
            return dict(i=i,status=res.status_code,seconds=time.perf_counter()-begin,ticket=res.json().get("id"))
        def approve(row):
            c=managers[row["i"]];url="/portal/api/tickets/"+row["ticket"];info=c.get(url)
            review=info.json().get("review",{})
            begin=time.perf_counter()
            res=c.post(url+"/decision",json=dict(action="approve",revision=review.get("revision","missing"),reason="Fictional reviewed diagnostic request."))
            return dict(status=res.status_code,seconds=time.perf_counter()-begin)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            tick=time.perf_counter();created=list(pool.map(submit,range(len(TASKS))));duration_create=time.perf_counter()-tick
            assert all(x["status"]==201 for x in created),created
            assert len({x["ticket"] for x in created})==len(TASKS)
            tick=time.perf_counter();votes=list(pool.map(approve,created));duration_votes=time.perf_counter()-tick
        assert all(x["status"] in (200,409) for x in votes)
        assert p.ledger()["paid_total_cents"]==before
        assert p.manager.get("/portal/api/vendor-intake/outbox").json()["actions"]==[]
        return {"concurrency":workers,"creation":perf(created,duration_create),"approval_attempt":perf(votes,duration_votes),"note":"409 is a safe refusal, not a successful approval; no vendor action or payment"}
if __name__=="__main__":
    n=int(sys.argv[1])
    print(json.dumps({"scope":"isolated in-process HTTP test, AI off; small sample; no SLA or production claim","application_sha256":fingerprint(ROOT),"platform":platform.platform(),"measurement":run(n)},indent=2))
