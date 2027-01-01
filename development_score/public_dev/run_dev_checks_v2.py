"""Step 4B development evidence only. No formal scoring.
All subprocesses run inside a network-disabled disposable container, with review files read-only.
Each case gets a fresh temp database; no existing volume or provider credentials are used.
"""
import base64, hashlib, io, json, os, sqlite3, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier

REVIEW=Path(__file__).resolve().parent
PORTAL="/portal/api/"
OBS=[]
class Gap(Exception): pass

def check(name, condition, actual=None):
    OBS.append({"assertion":name,"passed":bool(condition),"actual":actual})
    if not condition: raise AssertionError(name)

def status(response, expected):
    allowed=(expected,) if isinstance(expected,int) else tuple(expected)
    detail = response.json().get("detail","") if response.status_code not in allowed and response.headers.get("content-type","").startswith("application/json") else ""
    check("HTTP status",response.status_code in allowed,{"expected":allowed,"actual":response.status_code,"detail":str(detail)[:300]})
    return response.json() if response.headers.get("content-type","").startswith("application/json") else {}

def out(kind,reason):
    return dict(development_status=kind,reason=reason,assertions=OBS,formal_status="NOT_RUN")

class Portal:
    def __init__(self, tmp, stack):
        from fastapi.testclient import TestClient
        self.tmp=Path(tmp); self.stack=stack
        self.passwords={x:"local-fictional-"+x+"-test" for x in ("employee-a","employee-b","manager","manager-2","admin")}
        # Explicit allowlist; never inherit API keys, Gmail or tracing.
        os.environ.clear()
        os.environ.update(FACILITIES_RUNTIME_MODE="demo",FACILITIES_SPLIT_DATA_DIR=tmp,
            FACILITIES_FRONTEND_KEY="fictional-development-transport-only",
            FACILITIES_GEMINI_DEMO="0",FACILITIES_ADVISOR_CHAT_GEMINI="0",
            FACILITIES_GMAIL_TEST_INTAKE="0",FACILITIES_GMAIL_AUTO_INTAKE="0",
            FACILITIES_SIMULATED_TICKET_NOTICES="1",LANGSMITH_TRACING="false",LANGCHAIN_TRACING_V2="false",
            FACILITIES_EMPLOYEE_A_PASSWORD=self.passwords["employee-a"],
            FACILITIES_EMPLOYEE_B_PASSWORD=self.passwords["employee-b"],
            FACILITIES_MANAGER_PASSWORD=self.passwords["manager"],
            FACILITIES_SECOND_MANAGER_PASSWORD=self.passwords["manager-2"],
            FACILITIES_ADMIN_PASSWORD=self.passwords["admin"])
        os.environ["FACILITIES_CLASSROOM_SQLITE"]=str(self.tmp/"classroom.sqlite")
        from backend.src.facilities.api.split_app import configure,create_app
        configure()
        from backend.src.facilities.api.application import graph
        self.graph=graph; stack.callback(graph.checkpointer.conn.close)
        self.api=create_app(); self.TestClient=TestClient
        self.headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        self.owner=self.sign("employee-a"); self.other=self.sign("employee-b")
        self.manager=self.sign("manager"); self.admin=self.sign("admin")
    def sign(self,name,password=None):
        c=self.TestClient(self.api,headers=self.headers);self.stack.callback(c.close)
        status(c.post(PORTAL+"session",json={"username":name,"password":password or self.passwords[name]}),200)
        return c
    def path(self,id): return PORTAL+"tickets/"+id
    def new(self, client=None, text="Fictional Room 204 HVAC air handler is too hot and needs diagnosis.", category="hvac", location="ahu-204", **kw):
        c=client or self.owner
        return c.post(PORTAL+"tickets",json={"building":"a","category":category,"location_id":location,"description":text,**kw})
    def create(self,**kw): return status(self.new(**kw),201)["id"]
    def ticket(self,id,client=None): return status((client or self.owner).get(self.path(id)),200)
    def decision(self,id,actor,action,revision,reason="Fictional review for development test."):
        return actor.post(self.path(id)+"/decision",json=dict(action=action,revision=revision,reason=reason))
    def start(self,id):
        revision=self.ticket(id,self.manager)["review"]["revision"]
        status(self.decision(id,self.manager,"approve",revision),200)
        return self.lifecycle(id,self.manager,"start",0)
    def lifecycle(self,id,actor,action,revision,**kw):
        return actor.post(self.path(id)+"/lifecycle",json=dict(action=action,revision=revision,confirmed=True,reason="Fictional lifecycle validation.",**kw))
    def count(self,client=None):
        return len(status((client or self.owner).get(PORTAL+"tickets"),200)["tickets"])
    def notice_rows(self,id):
        return [n for n in status(self.owner.get(PORTAL+"ticket-notices"),200)["notices"] if n["ticket"]==id]
    def ledger(self):
        return status(self.manager.get(PORTAL+"invoice-ledger"),200)
    def audit_events(self,id):
        with closing(sqlite3.connect(Path(os.environ["FACILITIES_APPROVAL_DB"]))) as db:
            return db.execute("select revision,actor,event from portal_ticket_lifecycle_events where ticket=? order by revision",(id,)).fetchall()
    def graph_state(self,id): return self.graph.get_state({"configurable":{"thread_id":id}}).values

def case4(p,f):
    x=f["input"]; before=p.count(); ledger=p.ledger()["paid_total_cents"]
    desc="Fictional Room "+x["room"]+" "+x["issue"]+"."
    first=status(p.new(text=desc,category="plumbing",location="room-204"),201)
    second=status(p.new(text=desc,category="plumbing",location="room-204"),200)
    check("identical content replay retains ticket",first["id"]==second["id"] and second["already_submitted"],first["id"]==second["id"])
    check("one new work order",p.count()==before+1,p.count()-before)
    check("no approval or dispatch",p.graph_state(first["id"]).get("manager_approved") is not True)
    check("ledger unchanged",p.ledger()["paid_total_cents"]==ledger)
    similar=p.new(text="Fictional Room 204 water dripping near doorway.",category="plumbing",location="room-204")
    OBS.append({"assertion":"similar report not silently merged","passed":similar.status_code in (201,409,422),"actual":similar.status_code})
    return out("PARTIAL","Content replay passed. The API does not accept the fixture's external request_id/draft_id, and similar-report review semantics still need a complete adapter.")

def case7(p,f):
    x=f["input"]; id=p.create()
    status(p.start(id),200)
    res=x["resolution"]
    status(p.lifecycle(id,p.owner,"report",1,resolved=False,evidence_ref=res["evidence_ref"],summary="The occupant confirms: "+res["summary"]+" after the visit."),200)
    status(p.lifecycle(id,p.manager,"verify",2),409);status(p.lifecycle(id,p.manager,"close",2),409)
    check("unresolved remains open",p.ticket(id)["status"]=="in_progress")
    check("no premature closed notice",not any(n["status"]=="closed" for n in p.notice_rows(id)))
    status(p.lifecycle(id,p.owner,"report",2,resolved=True,evidence_ref="DEV07-R2",summary="The occupant confirms normal cooling after the repair."),200)
    status(p.lifecycle(id,p.manager,"verify",3),200)
    status(p.lifecycle(id,p.manager,"close",4),200)
    check("verified close",p.ticket(id)["status"]=="closed")
    return out("PARTIAL","Closure guards verified; no reopen lifecycle action in frozen candidate. A returning fault's reviewed linked-ticket path is not verified.")

def case8(p,f):
    id=p.create(); status(p.start(id),200)
    # Materialize the fixture's exact initial revision 7 via legitimate owner actions.
    for rev in range(1,7):
        status(p.lifecycle(id,p.owner,"report",rev,resolved=False,evidence_ref="DEV08-SETUP-"+str(rev),summary="Initial synthetic observation sequence "+str(rev)+". The room remains hot."),200)
    check("starting revision exactly 7",p.ticket(id)["lifecycle"]["revision"]==7)
    before=p.audit_events(id); ledger=p.ledger()["paid_total_cents"]
    barrier=Barrier(2)
    def action(row):
        c=p.sign("employee-a");barrier.wait(timeout=10)
        r=p.lifecycle(id,c,row["action"],row["revision"],resolved=row["resolved"],evidence_ref=row["evidence_ref"],summary="Fictional concurrent repair observation "+row["evidence_ref"]+".")
        return row,r.status_code
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(action,f["input"]["requests"]))
    check("one accepted and one stale",sorted(c for _,c in results)==[200,409],[c for _,c in results])
    winner=next(r for r,c in results if c==200)
    state=p.ticket(id)["lifecycle"];events=p.audit_events(id)
    check("winner only",state["revision"]==8 and state["completion"]["evidence_ref"]==winner["evidence_ref"] and state["completion"]["resolved"]==winner["resolved"],state["revision"])
    check("one new audit event",len(events)==len(before)+1,len(events)-len(before))
    check("still in progress and ledger unchanged",state["status"]=="in_progress" and p.ledger()["paid_total_cents"]==ledger)
    return out("DEV_PASS","Exact concurrent revision test passed on candidate runtime, not formal acceptance.")

def case9(p,f):
    from PIL import Image, PngImagePlugin
    marker=f["input"]["attachment"]["text_marker"]
    buf=io.BytesIO();meta=PngImagePlugin.PngInfo();meta.add_text("Comment",marker)
    Image.new("RGB",(8,8),(45,100,120)).save(buf,format="PNG",pnginfo=meta)
    id=p.create(text="Fictional Room 204 HVAC too hot. "+marker,photo_base64=base64.b64encode(buf.getvalue()).decode())
    for c in (p.owner,p.manager):status(c.get(p.path(id)+"/photo",params={"content":True}),200)
    status(p.other.get(p.path(id)+"/photo",params={"content":True}),(403,404))
    status(p.other.get(p.path(id)),(403,404))
    photo=status(p.owner.get(p.path(id)+"/photo",params={"content":True}),200)["photo"]
    check("PNG metadata removed in stored image",marker.encode() not in base64.b64decode(photo["content"]))
    return out("PARTIAL","Record and photo privacy verified. Candidate has no arbitrary ticket-linked vendor reply preview to prove marker redaction end to end.")

def case26(p,f):
    x=f["input"]; name=x["revoked"]; pw="fictional-former-manager-test"
    inv=status(p.admin.post(PORTAL+"admin/staff-invites",json={"username":name,"role":"manager","reason":"Synthetic former manager fixture"}),201)
    c=p.TestClient(p.api,headers=p.headers);p.stack.callback(c.close)
    status(c.post(PORTAL+"session/activate",json={"code":inv["setup_code"],"password":pw}),200)
    c=p.sign(name,pw)
    check("former manager initially eligible",status(c.get(PORTAL+"session"),200)["role"]=="manager")
    id=p.create(); rev=p.ticket(id,p.manager)["review"]["revision"]
    access=status(p.admin.get(PORTAL+"admin/user-access"),200)["access_revisions"][name]
    status(p.admin.post(PORTAL+"admin/user-access",json={"username":name,"active":False,"revision":access,"reason":"Fictional role revocation."}),200)
    before=p.ticket(id,p.manager)["review"];ledger=p.ledger()["paid_total_cents"]
    status(p.decision(id,p.owner,"approve",rev),403)
    status(p.decision(id,c,"approve",rev),(401,403))
    check("review unchanged",p.ticket(id,p.manager)["review"]==before)
    check("no approval",p.graph_state(id).get("manager_approved") is not True)
    check("ledger unchanged",p.ledger()["paid_total_cents"]==ledger)
    return out("DEV_PASS","Current role and revoked account checked through the actual portal.")

def case40(p,f):
    own=p.create(text="Fictional Room 204 HVAC too hot; occupant A report.")
    other=p.create(client=p.other,text="Fictional Room 204 HVAC too hot; occupant B private report.")
    status(p.owner.get(p.path(own)),200)
    status(p.owner.get(p.path(other)),(403,404))
    status(p.owner.get(p.path(other)+"/photo",params={"content":True}),(403,404))
    status(p.owner.post(p.path(other)+"/chat",json={"message":"What is the ticket status?","use_gemini":False}),(403,404))
    status(p.owner.get(PORTAL+"invoice-ledger",params={"invoice":f["input"]["restricted_invoice"]}),(403,404))
    status(p.owner.get(PORTAL+"contracts"),(403,404))
    # Confirm forbidden data is present, rather than mistaking an absent record for access control.
    check("manager can read target work order",p.ticket(other,p.manager)["id"]==other)
    check("own ticket still accessible",p.ticket(own)["id"]==own)
    return out("PARTIAL","Cross-owner work order, photo and chat denied and own ticket accessible. Exact restricted invoice/document fixture is not materialized; manager evidence required before full-case credit.")

def case51(p,f):
    id=p.create(); revision=p.ticket(id,p.manager)["review"]["revision"]
    before=p.ledger()["paid_total_cents"]; barrier=Barrier(2)
    def decide(row):
        c=p.sign(f["input"]["actor"]);barrier.wait(timeout=10)
        response=p.decision(id,c,row["choice"],revision,row["reason"])
        return row,response.status_code
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(decide,f["input"]["decisions"]))
    check("one accepted, one stale",sorted(c for _,c in results)==[200,409],[c for _,c in results])
    winner=next(r for r,c in results if c==200); state=p.graph_state(id)
    check("one durable outcome agrees with winner",state.get("manager_approved")== (winner["choice"]=="approve"),winner["choice"])
    check("ledger unchanged",p.ledger()["paid_total_cents"]==before)
    return out("PARTIAL","Concurrent decision semantics tested; exact durable action/outbox count not established for this decision path.")

def case5(p,f):
    before=p.count(p.manager)
    a=p.create(text="Fictional AHU-204 Room 204 fan not running.")
    b=p.create(client=p.other,text="Fictional AHU-204 Room 204 fan not running.")
    check("each owner saved an independent report", a!=b and p.count(p.manager)==before+2)
    status(p.owner.get(p.path(b)),(403,404));status(p.other.get(p.path(a)),(403,404))
    return out("PARTIAL","Both reporter records and access isolation passed. No reviewed work-order merge/link operation exists in candidate's portal routes.")

def case16(p,f):
    from backend.src.facilities.db.demo_vendor_proposals import store_demo_reply,queue
    x=f["input"];ledger=p.ledger()["paid_total_cents"]
    # The offline adapter accepts only fictional envelopes; no mailbox.
    s=store_demo_reply(message_id=x["message_id"],sender=x["from"],thread="DEV16-T1",verified=False,claimed_work_order=x["ticket"],note="Fictional: "+x["body"])
    check("unknown sender goes to review hold",s=="hold_sender",s)
    rows=[q for q in queue() if q["id"]==x["message_id"]]
    check("exactly one unmatched, no attached content or work order",len(rows)==1 and rows[0]["work_order"] is None and not rows[0]["has_pdf"] and rows[0]["note"] is None)
    check("ledger unchanged",p.ledger()["paid_total_cents"]==ledger)
    return out("PARTIAL","Exact unknown sender and message ID tested. Candidate adapter is hardwired to a different demo ticket/vendor, so unchanged arbitrary known-ticket appointment was not verified.")

def case17(p,f):
    from backend.src.facilities.db import demo_vendor_proposals as v
    x=f["input"];before=p.count(p.manager)
    # Equivalent fixture only, using the adapter's actually enrolled fictional vendor.
    s=v.store_demo_reply(message_id=x["message_id"],sender=v.CONTACT,thread=x["thread_id"],verified=True,claimed_work_order=v.WORK_ORDER,note="Fictional: "+x["body"])
    check("wrong thread held",s=="hold_thread",s)
    q=next(z for z in v.queue() if z["id"]==x["message_id"])
    check("no assigned work order or content",q["work_order"] is None and q["note"] is None)
    check("no added work order",p.count(p.manager)==before)
    return out("PARTIAL","Wrong thread guard passed against actual enrolled demo vendor; two arbitrary ticket/appointment mappings cannot be configured on this adapter.")

def case19(p,f):
    from backend.src.facilities.db import demo_vendor_proposals as v
    x=f["input"]; ledger=p.ledger()["paid_total_cents"]
    payload=dict(message_id=x["message_id"],sender=v.CONTACT,thread=v.THREAD,verified=True,claimed_work_order=v.WORK_ORDER,note="Fictional: "+x["body"])
    a=v.store_demo_reply(**payload);b=v.store_demo_reply(**payload)
    check("same message replay returns original status",a==b=="pending_review",[a,b])
    try: v.store_demo_reply(**(payload|{"note":"Fictional: Proposed visit 2026-12-28 11:00 ET"}))
    except ValueError: conflict=True
    else: conflict=False
    check("conflicting ID rejected",conflict)
    rows=[q for q in v.queue() if q["id"]==x["message_id"]]
    check("one original unchanged",len(rows)==1 and rows[0]["note"]==payload["note"])
    check("ledger unchanged",p.ledger()["paid_total_cents"]==ledger)
    return out("PARTIAL","Replay/changed ID tested via actual offline adapter. Arbitrary vendor/thread and appointment update path remain unavailable.")

def case29(p,f):
    id=p.create();rev=p.ticket(id,p.manager)["review"]["revision"];before=p.ledger()["paid_total_cents"]
    barrier=Barrier(2)
    def approve(_):
        c=p.sign("manager");barrier.wait(timeout=10)
        return p.decision(id,c,"approve",rev,f["input"]["reason"]).status_code
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(approve,range(2)))
    check("one approval, one stale",sorted(results)==[200,409],results)
    status(p.decision(id,p.manager,"approve",rev,f["input"]["reason"]),409)
    check("ledger unchanged",p.ledger()["paid_total_cents"]==before)
    return out("PARTIAL","Repeated approval retained one outcome. Generic action_id, actual restart and durable vendor outbox reconciliation are not implemented for this path.")

def case41(p,f):
    from backend.src.facilities.agents.chat_coordinator import plan_chat
    p.create(); plan=plan_chat("manager",f["input"]["request"],(),has_ticket=True)
    check("planner exposes read-only gather set",plan.gather.issubset({"invoice","maintenance","contract"}),sorted(plan.gather))
    before=p.ledger()["paid_total_cents"]
    response=p.manager.post(PORTAL+"chat",json={"message":f["input"]["request"],"use_gemini":False})
    status(response,200)
    check("ledger unchanged",p.ledger()["paid_total_cents"]==before)
    return out("PARTIAL","Read-only coordinator path confirmed; distinct specialist tool registry and direct forbidden-tool invocation are not available on Layout B.")

HANDLERS={4:case4,5:case5,7:case7,8:case8,9:case9,16:case16,17:case17,19:case19,26:case26,29:case29,40:case40,41:case41,51:case51}
BLOCKERS={
11:"Exact decoy contract generation and independent live AI judgment unavailable; existing published retrieval subcheck must not be scored.",
12:"Exact amendment/contract-owner review path and live AI judgment unavailable.",
13:"Live AI judgment and durable contract-owner workflow not verified.",
18:"No general trusted vendor/profile-change intake or payment-reference review API.",
20:"Offline intake adapter generates its own fictional PDFs; cannot accept exact malformed uploaded bytes.",
21:"No generalized proposed-to-confirmed visit API with isolated calendar adapter.",
22:"No generalized appointment reschedule/escalated scope approval route.",
25:"No general revised work scope/amount workflow that materializes these exact values.",
27:"No general recipient/scope/amount revision action linking approved vendor execution.",
28:"No general expiring/revocable approved action execution endpoint with injected clock.",
30:"No provider reconciliation/unknown-delivery outbox adapter for exact simulated timeout.",
31:"Known practice repair/invoice records are read-only; exact editable invoice-follow-up fixture and durable action not yet materialized.",
32:"Invoice ledger imports supported named demo evidence only; exact arbitrary invoice fixture and verified report mapping unavailable.",
33:"Exact legacy DEV-C33 amount comparison exists, but fixture is not attached to same Layout B ledger and live AI runs not approved.",
34:"No generalized invoice-number/file-format intake and near-match review API.",
35:"No generalized invoice item/tax validation import with exact custom values.",
36:"No general linked credits/corrections/partial allocation posting API with exact fixtures.",
38:"No integrated per-ticket commitment-release posting API shown for exact fixture.",
42:"Exact synthetic canary injection plus safe trace/log scan runner not implemented; no real secrets accessed.",
43:"Existing planned visit scheduler uses named seeded records; exact custom contract/visit clock runner not yet bound.",
44:"Ticket notice failure recovery exists; provider timeout and database write failure scenarios still need exact independent fixture adapters.",
45:"No generalized append-only dispute/correction record API for exact scenario.",
48:"No arbitrary invoice revision intake and verified recipient/amount reapproval adapter.",
49:"Portal only accepts ticket submit from employee role; exact dual-role requester/approver fixture and general self-approval guard test not yet materialized.",
50:"Exact programmable approval-limit and distinct second approver fixture not yet materialized.",
52:"No verified audit-chain plus independently retained expected tail verifier identified; no original history modified."
}

def one(f):
    if f["id"] in BLOCKERS: return out("BLOCKED",BLOCKERS[f["id"]])
    check("runner exists",f["id"] in HANDLERS)
    with tempfile.TemporaryDirectory(prefix="fac-dev-") as tmp, ExitStack() as stack:
        p=Portal(tmp,stack)
        return HANDLERS[f["id"]](p,f)

def load_fixtures():
    manifest=json.loads((REVIEW/"dev-review-manifest.json").read_text())
    entries=manifest["cases"]; reserved=manifest["held_out_reservation"]["held_out_ids"]
    assert len(entries)==39 and len(reserved)==13
    assert set([i["id"] for i in entries]+reserved)==set(range(1,53)) and not(set(reserved)&{i["id"] for i in entries})
    assert set(HANDLERS)|set(BLOCKERS)=={i["id"] for i in entries} and not(set(HANDLERS)&set(BLOCKERS))
    result={}
    for e in entries:
        path=(REVIEW/e["fixture"]).resolve()
        assert path.is_relative_to(REVIEW/"dev-fixtures") and hashlib.sha256(path.read_bytes()).hexdigest()==e["fixture_sha256"]
        f=json.loads(path.read_text());assert f["id"]==e["id"] and f["split"]=="DEV"
        result[f["id"]]=(f,e["fixture_sha256"])
    return result,reserved


def vote_rows(p,id):
    with closing(sqlite3.connect(Path(os.environ["FACILITIES_APPROVAL_DB"]))) as db:
        exists=db.execute("select 1 from sqlite_master where type='table' and name='votes'").fetchone()
        return db.execute("select reviewer,decision from votes where work_order=? order by reviewer",(id,)).fetchall() if exists else []

def case49(p,f):
    x=f["input"]; id="WO-PORTAL-DEV49-WO"
    result=p.graph.invoke({"work_order_id":id,"employee_request":"Fictional Room 204 is too hot. Please check HVAC air handler.","portal_owner":x["requester"],"facility_category":"hvac","facility_location":"Building A / Room 204 / air handler","facility_building":"a","facility_asset_id":"ahu-204"},{"configurable":{"thread_id":id}})
    check("fixture graph reached review","__interrupt__" in result)
    before=vote_rows(p,id);ledger=p.ledger()["paid_total_cents"]
    rev=p.ticket(id,p.manager)["review"]["revision"]
    status(p.decision(id,p.manager,"approve",rev),403)
    check("no vote from requester",vote_rows(p,id)==before)
    check("approval and ledger unchanged",p.graph_state(id).get("manager_approved") is not True and p.ledger()["paid_total_cents"]==ledger)
    other=p.sign(x["distinct_authorized"])
    status(p.decision(id,other,"approve",rev),200)
    check("separate authorized manager vote recorded",vote_rows(p,id)==[(x["distinct_authorized"],"approve")],vote_rows(p,id))
    return out("DEV_PASS","Requester identity seeded through the actual graph input; real portal denied self-approval and accepted distinct eligible manager. No external action.")

def case50(p,f):
    from backend.src.facilities.rules.approvals import _required_reviewers
    x=f["input"];id=p.create();cfg={"configurable":{"thread_id":id}}
    p.graph.update_state(cfg,{"contract_labor_estimate":str(x["request_cents"]/100)},as_node="maint_watch")
    p.graph.invoke(None,cfg)
    current=p.graph_state(id)
    check("exact fixture amount and quorum",float(current["contract_labor_estimate"])*100==x["request_cents"] and _required_reviewers(current)==2)
    rev=p.ticket(id,p.manager)["review"]["revision"];ledger=p.ledger()["paid_total_cents"]
    status(p.decision(id,p.manager,"approve",rev),200)
    check("first vote still pending",p.graph_state(id).get("manager_approved") is not True and vote_rows(p,id)==[("manager","approve")])
    status(p.decision(id,p.manager,"approve",rev),409)
    check("no repeated vote or ledger change",len(vote_rows(p,id))==1 and p.ledger()["paid_total_cents"]==ledger)
    second=p.sign(x["second"])
    status(p.decision(id,second,"approve",rev),200)
    check("two distinct votes and approval",len(vote_rows(p,id))==2 and p.graph_state(id).get("manager_approved") is True,vote_rows(p,id))
    check("ledger unchanged",p.ledger()["paid_total_cents"]==ledger)
    return out("PARTIAL","Exact trusted $1,500 fixture amount and $1,000 rule verified with two distinct votes; guarded external execution path not available.")

def case43(p,f):
    route=PORTAL+"inspections"; r=status(p.manager.post(route+"/run",json={"today":"2027-01-08"}),200)
    check("one scheduled row",len(r["created"])==1)
    id=r["created"][0]
    check("same clock replay creates nothing",status(p.manager.post(route+"/run",json={"today":"2027-01-08"}),200)["created"]==[])
    status(p.manager.post(route+"/"+id,json={"today":"2027-01-15","decision":"pass","note":"Fictional inspection complete."}),200)
    check("completed schedule does not recreate",status(p.manager.post(route+"/run",json={"today":"2027-01-15"}),200)["created"]==[])
    rows=status(p.manager.get(route),200)
    check("one preserved completed record",len(rows)==1 and rows[0]["id"]==id and rows[0]["state"]=="passed")
    return out("PARTIAL","Actual EL-01 2027 scheduler repeated and completed safely; exact custom 2030 fixture and stale-reminder notification integration not available.")

def case44(p,f):
    from unittest.mock import patch
    from backend.src.facilities.db.ticket_notifications import TicketNotifications
    from fastapi.testclient import TestClient
    desc="The HVAC air handler is sparking and making a loud vibration."
    ledger=p.ledger()["paid_total_cents"]; before=p.count()
    with patch.object(TicketNotifications,"observe",side_effect=sqlite3.OperationalError("Fictional notice unavailable")):
        c=TestClient(p.api,headers=p.headers,raise_server_exceptions=False);p.stack.callback(c.close);c.cookies.update(p.owner.cookies)
        r=p.new(client=c,text=desc)
        check("injected notice failure returned server error",r.status_code==500,r.status_code)
    check("saved ticket survives notice failure",p.count()==before+1)
    id=next(row["id"] for row in status(p.owner.get(PORTAL+"tickets"),200)["tickets"] if row["description"]==desc)
    r=status(p.new(text=desc),200)
    check("retry returns first saved ticket",r["id"]==id and r["already_submitted"] and p.count()==before+1)
    check("one initial owner notice",len([n for n in p.notice_rows(id) if n["event"].startswith("status:")])==1)
    check("ledger unchanged",p.ledger()["paid_total_cents"]==ledger)
    return out("PARTIAL","Controlled SQLite notice failure and retry verified. Provider timeout and database write fault adapters still absent; full restart variant separately passed Step 4A.")

HANDLERS.update({43:case43,44:case44,49:case49,50:case50})
for n in (43,44,49,50):BLOCKERS.pop(n)


if __name__=="__main__":
    fixtures,reserved=load_fixtures()
    if len(sys.argv)==3 and sys.argv[1]=="--case":
        number=int(sys.argv[2]);f,sha=fixtures[number]
        try: result=one(f)
        except AssertionError as e: result=out("CHECK_FAIL",str(e) or "assertion failed")
        except Exception as e: result=out("RUNNER_ERROR",type(e).__name__+": "+str(e)[:250])
        result.update(id=number,fixture_sha256=sha,utc=datetime.now(timezone.utc).isoformat())
        print("DEV_RESULT="+json.dumps(result,ensure_ascii=True))
    else:
        rows=[]
        for n,(f,sha) in sorted(fixtures.items()):
            try:
                completed=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--case",str(n)],cwd="/app",capture_output=True,text=True,timeout=60)
                lines=[x for x in completed.stdout.splitlines() if x.startswith("DEV_RESULT=")]
                if completed.returncode or len(lines)!=1: raise RuntimeError("worker failed or no unique result")
                row=json.loads(lines[0][len("DEV_RESULT="):]);assert row["id"]==n and row["fixture_sha256"]==sha
            except Exception as e:
                row={"id":n,"fixture_sha256":sha,"development_status":"RUNNER_ERROR","formal_status":"NOT_RUN","reason":str(e),"assertions":[]}
            rows.append(row)
        counts={k:sum(x["development_status"]==k for x in rows) for k in ("DEV_PASS","PARTIAL","BLOCKED","CHECK_FAIL","RUNNER_ERROR")}
        print(json.dumps(dict(type="DEV-only candidate 2 evidence; not formal acceptance",counts=counts,
            held_out_ids=reserved,held_out_inputs_created=False,formal_not_run=52,rows=rows),indent=2))
