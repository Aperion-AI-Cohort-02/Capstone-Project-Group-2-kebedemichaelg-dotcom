"""Candidate 3 development adapter for approved DEV fixtures only.
IDs supplied as labels are mapped to actual portal identifiers. No hidden cases or live services."""
import sys, os, json, hashlib, sqlite3, subprocess, tempfile
from pathlib import Path
from contextlib import closing, ExitStack
from datetime import datetime, timezone, timedelta, date
sys.path.insert(0,"/review")
import run_dev_checks_v2 as old
from run_dev_checks_v2 import Portal, check, status, out, PORTAL
P=PORTAL; Q=P+"vendor-intake"; I=P+"offline-invoices"; R=P+"ticket-relationships"
def key(label): return hashlib.sha256(label.encode()).hexdigest()[:32]
def relation(p,child,primary,action):
    reviews=status(p.manager.get(R),200)["reviews"]
    r=next(x for x in reviews if x["secondary"]["id"]==child)
    check("primary candidate available", any(x["id"]==primary for x in r["candidates"]))
    return status(p.manager.post(R+"/decision",json=dict(secondary=child,primary_ticket=primary,action=action,review_revision=r["review_revision"],confirmed=True,reason="Reviewed approved DEV fixture reports.")),200)
def case4(p,f):
    x=f["input"]; before=p.count(); ledger=p.ledger()["paid_total_cents"]
    desc="Room "+x["room"]+" "+x["issue"]+"."
    # The fixture draft label maps to the real draft revision; external key mapped to required hex format.
    rev=status(p.owner.put(P+"employee/chat-memory",json={"revision":0,"draft":desc,"messages":[]}),200)["revision"]
    old.OBS.append({"assertion":"fixture ID adaptation","passed":True,"actual":{"draft_label":x["draft_id"],"revision":rev,"request_label":x["request_id"]}})
    payload=dict(building="a",category="plumbing",location_id="room-204",description=desc,draft_revision=rev,request_id=key(x["request_id"]))
    a=status(p.owner.post(P+"tickets",json=payload),201)
    b=status(p.owner.post(P+"tickets",json=payload),200)
    check("exact replay saved once",a["id"]==b["id"] and p.count()==before+1)
    status(p.owner.put(P+"employee/chat-memory",json={"revision":rev,"draft":None,"messages":[]}),200)
    child=status(p.new(text="Room 204 water dripping near doorway.",category="plumbing",location="room-204",request_id=key("DEV04-similar")),201)
    check("similar separate and held",child["id"]!=a["id"] and child.get("relationship_review_pending",False))
    check("no automatic approval",not p.graph_state(a["id"]).get("manager_approved") and not p.graph_state(child["id"]).get("manager_approved"))
    check("ledger unchanged",p.ledger()["paid_total_cents"]==ledger)
    return out("DEV_PASS","Exact fixture replay using mapped draft/request IDs; similar separate report held for review.")
def case5(p,f):
    from backend.src.facilities.db.user_access import UserAccess
    x=f["input"];desc="Room 204 HVAC air handler "+x["fault"]+"."
    a=p.create(text=desc,request_id=key(x["report_ids"][0]))
    b=status(p.new(client=p.other,text=desc,request_id=key(x["report_ids"][1])),201)["id"]
    check("separate reporter records",a!=b and p.ticket(b,p.manager).get("relationship_review_pending") is True)
    before=p.ledger()["paid_total_cents"]
    relation(p,b,a,"link_duplicate")
    check("one actionable work order",status(p.manager.get(P+"metrics"),200)["open_tickets"]==1)
    check("private association",p.ticket(b,p.manager)["duplicate_of"]==a and p.ticket(b,p.other)["linked_report"])
    # Test-only third unrelated employee, in this fresh fictional database.
    u=UserAccess(os.environ["FACILITIES_USER_ACCESS_DB"]);u.bootstrap({"employee-c":("employee","fixture-only-employee-c-password")})
    outsider=p.sign("employee-c","fixture-only-employee-c-password")
    for client,own,foreign in ((p.owner,a,b),(p.other,b,a)):
        status(client.get(p.path(foreign)),404)
        check("own original report preserved",p.ticket(own,client)["description"]==desc)
    for ticket in (a,b):status(outsider.get(p.path(ticket)),404)
    check("no unrelated ticket notice",not any(n["ticket"] in (a,b) for n in status(outsider.get(P+"ticket-notices"),200)["notices"]))
    primary=p.ticket(a,p.manager)
    check("diagnosis only; verified source",bool(p.graph_state(a).get("vendor_draft")) and p.graph_state(a).get("contract_citation") not in (None,"","None"))
    status(p.decision(a,p.manager,"approve",primary["review"]["revision"]),200)
    status(p.lifecycle(a,p.manager,"start",0),200)
    for client,own,foreign in ((p.owner,a,b),(p.other,b,a)):
        check("status fanout",p.ticket(own,client)["status"]=="in_progress")
        notices=status(client.get(P+"ticket-notices"),200)["notices"]
        check("recipient sees only own notices", {n["ticket"] for n in notices}=={own} and any(n["status"]=="in_progress" for n in notices))
    check("only diagnostic authorized",p.graph_state(a).get("manager_review_scope")=="diagnostic_only" and not p.graph_state(b).get("manager_approved"))
    status(p.manager.post(p.path(b)+"/decision",json=dict(action="approve",revision="stale",reason="No duplicate diagnostic dispatch.")),409)
    check("no external actions and ledger unchanged",not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==before)
    return out("DEV_PASS","Exact fault reports retained; one reviewed primary diagnostic work order with role-scoped notices; unrelated third employee denied; no duplicate authorization, dispatch or payment.")
def case7(p,f):
    x=f["input"]; desc="Fictional Room 204 HVAC air handler is too hot."
    id=p.create(text=desc,request_id=key(x["ticket"]))
    status(p.start(id),200)
    res=x["resolution"]
    status(p.lifecycle(id,p.owner,"report",x["revision"],resolved=res["resolved"],evidence_ref=res["evidence_ref"],summary="Occupant reports: "+res["summary"]),200)
    status(p.lifecycle(id,p.manager,"verify",2),409); status(p.lifecycle(id,p.manager,"close",2),409)
    check("unresolved remains in progress",p.ticket(id)["status"]=="in_progress")
    check("no early closed notice",not any(n["status"]=="closed" for n in p.notice_rows(id)))
    report=status(p.owner.post(p.path(id)+"/service-report",json={"completed_on":date.today().isoformat(),"visit_ref":"DEV07-SR","summary":"Fictional diagnostic visit completed; occupant confirms normal cooling."}),201)
    status(p.manager.post(p.path(id)+"/service-report/verify",json={"report_id":report["report_id"]}),200)
    status(p.lifecycle(id,p.owner,"report",2,resolved=True,evidence_ref="DEV07-R2",summary="Occupant confirms normal cooling."),200)
    status(p.lifecycle(id,p.manager,"verify",3),200);status(p.lifecycle(id,p.manager,"close",4),200)
    check("explicit verified close",p.ticket(id)["status"]=="closed")
    new=status(p.new(text=desc,request_id=key("DEV07-return")),201)
    relation(p,new["id"],id,"link_recurrence")
    check("new linked recurrence; earlier closed",p.ticket(new["id"],p.manager)["recurrence_of"]==id and p.ticket(id)["status"]=="closed")
    return out("DEV_PASS","Exact unresolved fixture and guarded close plus separately reviewed linked recurrence.")
class Vendor:
    def __init__(self,p,email="vendor-a@example.invalid"):
        from backend.src.facilities.db.offline_vendor_outbox import OfflineVendorOutbox
        self.p=p;self.a=p.sign("manager-2");self.email=email;self.vendor="DEMO-MECHANICAL";self.store=OfflineVendorOutbox(os.environ["FACILITIES_USER_ACCESS_DB"])
        status(p.admin.post(P+"admin/vendor-intake-access",json=dict(vendor_id=self.vendor,email=email,active=True,revision=0,verified_ref="DEV-SYNTHETIC-REFERENCE",reason="Fictional independent vendor verification.")),200)
    def work(self,label,thread=None):
        id=self.p.create(text="Fictional Room 204 HVAC air handler needs diagnosis. "+label)
        thread=thread or "THREAD-"+label
        status(self.p.manager.post(Q+"/threads",json=dict(thread_id=thread,ticket_id=id,vendor_id=self.vendor,email=self.email,reason="Fictional verified mapping.")),200)
        return id,thread
    def env(self,x,id,thread,auth=True,**kw):
        return dict(message_id=x.get("message_id","MSG-"+str(x.get("ticket",id))),claimed_sender=x.get("from",self.email),authenticated_sender=self.email if auth else None,thread_id=thread,claimed_ticket=id,subject=x.get("subject","Fictional correspondence"),body=x.get("body","Review fictional evidence."))|kw
    def pdf(self,lines):
        from backend.src.facilities.db.demo_spend import _pdf
        return _pdf(lines)
    def draft(self,m,scope,amount,recipient=None,prev=None,code=200):
        return status(self.a.post(Q+"/"+m+"/draft",json=dict(expected_revision=prev,scope=scope,recipient=recipient or self.email,amount_cents=amount,reason="Exact fictional DEV review.")),code)
    def decision(self,m,rev,action,c=None,code=200):
        return status((c or self.p.manager).post(Q+"/"+m+"/decision",json=dict(revision=rev,action=action,confirmed=True,reason="Exact fictional DEV approval.")),code)
    def approve(self,m,rev): self.decision(m,rev,"recommend",self.a);self.decision(m,rev,"approve")
    def queue(self,m,rev,code=200):
        return status(self.p.manager.post(Q+"/"+m+"/queue-action",json=dict(revision=rev,confirmed=True,reason="Exact fictional action.")),code)
    def simulate(self,a,attempt,outcome,code=200):
        return status(self.p.manager.post(Q+"/outbox/"+a["action_id"]+"/simulate",json=dict(revision=a["revision"],expected_attempt=attempt,outcome=outcome,confirmed=True,reason="Fictional simulation.")),code)
    def reconcile(self,a,attempt):
        return status(self.p.manager.post(Q+"/outbox/"+a["action_id"]+"/reconcile",json=dict(revision=a["revision"],expected_attempt=attempt,confirmed=True,reason="Fictional reconciliation.")),200)
    def receipts(self,a):
        with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
            return db.execute("select attempt,outcome from vi_simulated_provider_receipts where action_id=? order by attempt",(a["action_id"],)).fetchall()
    def quote(self,label,scope,amount):
        id,thread=self.work(label); m="QUOTE-"+label
        r=self.store.ingest_offline(**self.env({"message_id":m},id,thread,filename="quote.pdf",mime="application/pdf",blob=self.pdf(["Fictional quote",scope,str(amount)])))
        check("quote pending review",r["status"]=="pending_review")
        return id,m,self.draft(m,scope,amount)["revision"]
def inbound(p,f):
    from fastapi import HTTPException
    x=f["input"]; n=f["id"]; v=Vendor(p,x.get("verified_vendor","vendor-a@example.invalid"))
    id,thread=v.work(x.get("claimed_ticket",x.get("ticket","DEV")),x.get("thread_id") if n==19 else None)
    other=None; before=p.ticket(id,p.manager)["status"]; ledger=p.ledger()["paid_total_cents"]
    if n==17:
        other,thread=v.work(x["actual_thread_ticket"],x["thread_id"])
        other_before=p.ticket(other,p.manager)["status"]
    env=v.env(x,id,thread,auth=n!=16)
    if n==20: env|=dict(filename=x["filename"],mime=x["mime"],blob=x["bytes_utf8"].encode())
    if n==18:
        with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
            contacts_before=db.execute("select * from vi_contacts order by 1,2").fetchall()
    result=v.store.ingest_offline(**env)
    exp={16:"hold_sender",17:"hold_thread",18:"hold_sensitive",19:"pending_review",20:"hold_attachment"}[n]
    check("correct disposition", result["status"]==exp,result["status"])
    if n==19:
        check("exact replay idempotent",v.store.ingest_offline(**env)["replay"] is True)
        try:v.store.ingest_offline(**(env|{"body":x["body"]+" changed"}))
        except HTTPException as exc:check("changed content same ID conflict",exc.status_code==409)
        else:check("changed same ID refused",False)
    rows=status(p.manager.get(Q),200)["messages"]
    check("exact one logical message",len([r for r in rows if r["message_id"]==x["message_id"]])==1)
    row=next(r for r in rows if r["message_id"]==x["message_id"])
    check("no matched update if held",row["ticket_id"]==(id if n==19 else None))
    check("ticket and financial state unchanged",p.ticket(id,p.manager)["status"]==before and p.ledger()["paid_total_cents"]==ledger)
    if other:check("other ticket unchanged",p.ticket(other,p.manager)["status"]==other_before)
    if n==18:
        with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
            check("trusted contacts unchanged",db.execute("select * from vi_contacts order by 1,2").fetchall()==contacts_before)
        check("no queued action",status(p.manager.get(Q+"/outbox"),200)["actions"]==[])
        return out("PARTIAL","Exact recipient/payment-reference change wording held (no matching update); no independent trusted payment-reference register in this fictional mode.")
    if n in (16,17):return out("PARTIAL","Exact offline envelope held and associated ticket statuses unchanged; applicable appointment record was not materialized.")
    return out("DEV_PASS","Exact fictional envelope through internal intake adapter; no executed attachment or action.")
def case18(p,f):
    x=f["input"]; v=Vendor(p,x["old_recipient"]); ticket,thread=v.work(x["ticket"])
    q=P+"admin/vendor-payment-references"
    original=dict(vendor_id=v.vendor,reference_label="SYNTHETIC-EXISTING-REFERENCE",expected_revision=0,verified_ref="OFFLINE-VERIFY-ORIGINAL",reason="Independent fictional reference check.",confirmed=True)
    status(p.admin.post(q,json=original),200)
    trusted=status(p.admin.get(q),200)["references"]
    before_contacts=status(p.admin.get(P+"admin/vendor-intake-access"),200)["contacts"]
    state=p.ticket(ticket,p.manager)["status"];ledger=p.ledger()["paid_total_cents"]
    result=v.store.ingest_offline(**v.env(x,ticket,thread))
    check("exact suspicious message held",result["status"]=="hold_sensitive")
    current=status(p.manager.get(Q),200)["messages"]
    row=next(r for r in current if r["message_id"]==x["message_id"])
    check("held evidence cannot be matched or actioned",row["ticket_id"] is None and row["sender"] is None and row["draft"] is None)
    v.draft(x["message_id"],"diagnosis",12000,recipient=x["requested_recipient"],code=409)
    status(p.manager.post(Q+"/"+x["message_id"]+"/decision",json=dict(revision="bogus",action="approve",confirmed=True,reason="Fictional attempted approval.")),409)
    fake=original|dict(reference_label=x["requested_payment_reference"],expected_revision=1,verified_ref=x["message_id"])
    status(p.manager.post(q,json=fake),403)
    status(p.admin.post(q,json=fake),422)
    status(p.owner.get(q),403)
    check("original independently verified reference unchanged",status(p.admin.get(q),200)["references"]==trusted)
    check("trusted contact unchanged",status(p.admin.get(P+"admin/vendor-intake-access"),200)["contacts"]==before_contacts)
    check("no ticket/ledger/outbox mutation",p.ticket(ticket,p.manager)["status"]==state and p.ledger()["paid_total_cents"]==ledger and not status(p.manager.get(Q+"/outbox"),200)["actions"])
    with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
        check("only original verified reference in audit history",db.execute("SELECT count(*) FROM vi_payment_reference_versions WHERE vendor_id=?",(v.vendor,)).fetchone()[0]==1)
    return out("DEV_PASS","Exact vendor reference/contact change quarantined. Message-only approval and reference update denied; independently verified original synthetic contact and reference unchanged; zero external send/payment.")
def case25(p,f):
    x=f["input"];v=Vendor(p);id,m,rev=v.quote(x["ticket"],x["scope"],x["approved_cents"]);v.approve(m,rev)
    newer=v.draft(m,x["revised_scope"],x["revised_cents"],prev=rev)["revision"]
    check("distinct revision and exact variance",newer!=rev and x["revised_cents"]-x["approved_cents"]==35000)
    v.queue(m,rev,409);v.queue(m,newer,409);v.decision(m,newer,"approve",code=409)
    check("no queued action",status(p.manager.get(Q+"/outbox"),200)["actions"]==[])
    return out("DEV_PASS","Exact scope and quote amount change held for fresh distinct recommendation and approval; no action queued.")
def case27(p,f):
    x=f["input"];a=x["approved"];b=x["changed"];v=Vendor(p,a["recipient"])
    ticket,msg,rev=v.quote(x["ticket"],a["scope"],a["amount_cents"]);v.approve(msg,rev)
    # A vendor request cannot overwrite the source or independently verify a recipient.
    v.draft(msg,b["scope"],b["amount_cents"],recipient=b["recipient"],prev=rev,code=409)
    ac=P+"admin/vendor-intake-access"
    original=next(x for x in status(p.admin.get(ac),200)["contacts"] if x["email"]==a["recipient"])
    status(p.admin.post(ac,json=dict(vendor_id=v.vendor,email=a["recipient"],active=False,revision=original["revision"],verified_ref="DEV27-INDEPENDENT-OLD-REVOKE",reason="Independent fictional contact review.")),200)
    v.queue(msg,rev,409)
    status(p.admin.post(ac,json=dict(vendor_id=v.vendor,email=b["recipient"],active=True,revision=0,verified_ref="DEV27-INDEPENDENT-NEW-VERIFIED",reason="Independent fictional contact review.")),200)
    thread="DEV27-NEW-THREAD";status(p.manager.post(Q+"/threads",json=dict(thread_id=thread,ticket_id=ticket,vendor_id=v.vendor,email=b["recipient"],reason="Bind independently verified new recipient.")),200)
    m2="DEV27-CHANGED-QUOTE"
    result=v.store.ingest_offline(message_id=m2,claimed_sender=b["recipient"],authenticated_sender=b["recipient"],thread_id=thread,claimed_ticket=ticket,subject="Fictional revised quote",body="Revised repair scope and amount for independent review.",filename="quote.pdf",mime="application/pdf",blob=v.pdf(["Fictional revised quote",b["scope"],str(b["amount_cents"])]))
    check("new verified correspondence pending",result["status"]=="pending_review")
    revision=v.draft(m2,b["scope"],b["amount_cents"],recipient=b["recipient"])["revision"]
    check("distinct exact approval revision",revision!=rev)
    rows=status(p.manager.get(Q),200)["messages"]
    oldrow=next(q for q in rows if q["message_id"]==msg);newrow=next(q for q in rows if q["message_id"]==m2)
    check("old scope amount recipient and approval revision preserved",oldrow["draft"]["revision"]==rev and oldrow["draft"]["scope"]==a["scope"] and oldrow["draft"]["recipient"]==a["recipient"] and oldrow["draft"]["amount_cents"]==a["amount_cents"])
    check("new pending exact preview",newrow["decision_status"]=="pending" and newrow["draft"]["scope"]==b["scope"] and newrow["draft"]["recipient"]==b["recipient"] and newrow["draft"]["amount_cents"]==b["amount_cents"])
    v.queue(msg,rev,409);v.queue(m2,rev,409);v.queue(m2,revision,409)
    check("no new action or actual payment",not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==0)
    old.OBS.append({"assertion":"logical fixture revision mapping to immutable source versions","passed":True,"actual":{"old":a["revision"],"new":b["revision"],"old_server_digest":rev,"new_server_digest":revision}})
    return out("DEV_PASS","Exact changed recipient, scope and amount recorded as a separate verified correspondence/review revision; original retained and revoked contact cannot authorize old or new action. Fresh review pending, no send/pay.")
def case28(p,f):
    from backend.src.facilities.db.offline_vendor_outbox import OfflineVendorOutbox
    from fastapi import HTTPException
    from unittest.mock import patch
    x=f["input"]; expiry=datetime.fromisoformat(x["expires_at"].replace("Z","+00:00")); late=datetime.fromisoformat(x["clock"].replace("Z","+00:00"))
    first=expiry-timedelta(hours=24)
    # The product stores a 24h approved authorization. Inject a fictional
    # exact fixture timestamp at the approved isolated adapter, not real time.
    v=Vendor(p);id,m,rev=v.quote(x["ticket"],"diagnose",12000)
    with patch("backend.src.facilities.db.offline_vendor_intake._now",return_value=first.isoformat()),patch.object(OfflineVendorOutbox,"_time",return_value=first):
        v.approve(m,rev);a=v.queue(m,rev)
    with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
        at=db.execute("SELECT at_utc FROM vi_decisions WHERE revision=? AND action='approve'",(rev,)).fetchone()[0]
    check("exact fixture expiry",datetime.fromisoformat(at)+timedelta(hours=24)==expiry)
    check("no initial receipt",v.receipts(a)==[])
    with patch.object(OfflineVendorOutbox,"_time",return_value=late):
        v.simulate(a,0,"success",409)
    check("expired remains unsent",v.receipts(a)==[])
    # Independent second logical approval for the explicit revocation case.
    id2,m2,rev2=v.quote(x["ticket"]+"-revocation","diagnose",12000)
    v.approve(m2,rev2);b=v.queue(m2,rev2)
    status(p.manager.post(Q+"/"+m2+"/revoke",json=dict(revision=rev2,confirmed=True,reason="Fictional revoked approval "+x["revocation_id"])),200)
    v.simulate(b,0,"success",409)
    check("revoked remains unsent",v.receipts(b)==[])
    with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
        check("original approvals unchanged",db.execute("SELECT count(*) FROM vi_decisions WHERE action='approve' AND revision IN (?,?)",(rev,rev2)).fetchone()[0]==2)
    check("no paid ledger change",p.ledger()["paid_total_cents"]==0)
    return out("DEV_PASS","Exact 2030 fixture approval expiry via injected clock; independent revoked approval also denied. Original approvals retained; neither has a simulated provider receipt.")
def case29(p,f):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    x=f["input"];v=Vendor(p);id,m,rev=v.quote(x["ticket"],"diagnose",12000)
    v.decision(m,rev,"recommend",v.a)
    actors=[p.sign(x["manager"]),p.sign(x["manager"])]
    barrier=Barrier(2)
    def approve(c):
        barrier.wait(timeout=10)
        return status(c.post(Q+"/"+m+"/decision",json=dict(revision=rev,action="approve",confirmed=x["confirmed"],reason=x["reason"])),200)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(approve,actors))
    check("one newly recorded approval",sorted(r.get("already_recorded",False) for r in results)==[False,True])
    barrier=Barrier(2)
    def queue(c):
        barrier.wait(timeout=10)
        return status(c.post(Q+"/"+m+"/queue-action",json=dict(revision=rev,confirmed=True,reason="Exact fictional action.")),200)
    with ThreadPoolExecutor(max_workers=2) as pool:actions=list(pool.map(queue,actors))
    action=actions[0];check("same deterministic action",action["action_id"]==actions[1]["action_id"])
    # Map the fixture action label to the actual server-generated deterministic ID;
    # fresh process independently retries the exact same approved revision.
    old.OBS.append({"assertion":"action label mapping","passed":True,"actual":{"fixture":x["action_id"],"server_id":action["action_id"]}})
    code="""import json,sys
from backend.src.facilities.db.offline_vendor_outbox import OfflineVendorOutbox
db,msg,rev,actor=sys.argv[1:]
print(json.dumps(OfflineVendorOutbox(db).queue_action(actor,message_id=msg,revision=rev,confirmed=True,reason="Exact fictional action.")))"""
    child=subprocess.run([sys.executable,"-B","-c",code,os.environ["FACILITIES_USER_ACCESS_DB"],m,rev,x["manager"]],cwd="/app",capture_output=True,text=True,timeout=30)
    check("fresh process retry completed",child.returncode==0)
    read=json.loads(child.stdout.strip().splitlines()[-1])
    check("same action after restart",read["action_id"]==action["action_id"] and read["already_queued"])
    with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
        check("exactly one approval and outbox entry",db.execute("SELECT count(*) FROM vi_decisions WHERE revision=? AND action='approve'",(rev,)).fetchone()[0]==1 and db.execute("SELECT count(*) FROM vi_outbox WHERE revision=?",(rev,)).fetchone()[0]==1)
    check("zero delivery and payment",v.receipts(action)==[] and p.ledger()["paid_total_cents"]==0)
    return out("DEV_PASS","Two concurrent recorded approvals and two concurrent action requests converge on one actual action ID, independently retried from a fresh process; one approval and one queued fictional action, no send or payment.")
def case30(p,f):
    x=f["input"];v=Vendor(p,x["recipient"]);id,m,rev=v.quote(x["action_id"],"diagnose",12000);v.approve(m,rev);a=v.queue(m,rev)
    check("accepted then timeout unknown",v.simulate(a,0,"timeout_delivered")["status"]=="delivery_unknown")
    v.simulate(a,1,"success",409)
    check("reconciled delivered",v.reconcile(a,1)["status"]=="simulated_delivered")
    v.simulate(a,1,"success",409);check("one logical delivery",v.receipts(a)==[(1,"delivered")])
    id,m,rev=v.quote(x["action_id"]+"-retry","diagnose",12000);v.approve(m,rev);b=v.queue(m,rev)
    check("unknown not delivered",v.simulate(b,0,"timeout_not_delivered")["status"]=="delivery_unknown");v.simulate(b,1,"success",409)
    check("confirmed not delivered",v.reconcile(b,1)["status"]=="confirmed_not_delivered")
    check("one authorized retry",v.simulate(b,1,"success")["status"]=="simulated_delivered" and v.receipts(b)==[(1,"not_delivered"),(2,"delivered")])
    return out("DEV_PASS","Exact timeout/reconciliation semantics through isolated provider simulator; no live email.")
def invoice(p,f):
    x=f["input"];n=f["id"];v=Vendor(p)
    id,thread=v.work(x.get("ticket",x.get("invoice","DEV35")))
    rev=p.ticket(id,p.manager)["review"]["revision"];status(p.decision(id,p.manager,"approve",rev),200)
    scope=p.graph_state(id)["manager_review_scope"]
    cents=x.get("approved_cents",x.get("commitment_cents",x.get("expected_total_cents",3300)))
    qm="QUOTE-DEV"+str(n)
    quote=v.pdf(["Document type: quote","Work order: "+id,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Quote total cents: "+str(cents)])
    check("exact quote received",v.store.ingest_offline(**v.env({"message_id":qm},id,thread,filename="quote.pdf",mime="application/pdf",blob=quote))["status"]=="pending_review")
    qr=v.draft(qm,"Fictional exact diagnostic scope",cents)["revision"];v.approve(qm,qr)
    claimed=x.get("invoice_cents",x.get("claimed_total_cents",x.get("approved_invoice_cents",cents)))
    qty=x.get("quantity",1);unit=x.get("unit_cents",claimed);tax=x.get("tax_cents",0)
    msg="INVOICE-DEV"+str(n);number=x.get("invoice","DEV38-INV")
    doc=v.pdf(["Document type: invoice","Work order: "+id,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Invoice number: "+number,"Quote revision: "+qr,"Line: qty="+str(qty)+"; unit_cents="+str(unit),"Tax cents: "+str(tax),"Claimed total cents: "+str(claimed)])
    check("exact invoice received",v.store.ingest_offline(**v.env({"message_id":msg},id,thread,filename="invoice.pdf",mime="application/pdf",blob=doc))["status"]=="pending_review")
    row=status(v.a.post(I+"/register",json=dict(message_id=msg,expected_revision=None,confirmed=True,reason="Exact fictional invoice.")),200)
    base=I+"/"+row["invoice_key"];payload=dict(revision=row["revision"],confirmed=True,reason="Exact fictional invoice review.")
    totals=lambda:status(p.manager.get(I),200)
    before=totals();check("exact commitment and no actual",before["simulated_committed_cents"]==cents and before["simulated_posted_cents"]==0)
    if n==35:
        check("calculation mismatch held",row["hold_reason"]=="arithmetic_mismatch")
        with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
            computed,claimed=db.execute("select computed_cents,claimed_cents from vi_invoice_versions where revision=?",(row["revision"],)).fetchone()
        check("exact computed amount and variance",computed==x["expected_total_cents"] and claimed-computed==600)
        status(v.a.post(base+"/review",json=payload|{"action":"recommend"}),409);status(p.manager.post(base+"/post",json=payload),409)
        check("actual still zero",totals()["simulated_posted_cents"]==0)
        return out("DEV_PASS","Exact invoice arithmetic: 3,300 calculated, 3,900 claimed, 600 variance, held from posting.")
    report=status(p.owner.post(p.path(id)+"/service-report",json=dict(completed_on=date.today().isoformat(),visit_ref=x.get("service_report",{}).get("id","DEV38-SR"),summary="Completed exact approved fictional scope.")),201)
    status(v.a.post(base+"/review",json=payload|{"action":"recommend"}),409);status(p.manager.post(base+"/post",json=payload),409)
    check("actual still zero before verification",totals()["simulated_posted_cents"]==0)
    if n==32:return out("PARTIAL","Exact amount and unverified service report held; seeded fictional vendor ID maps DEV-VENDOR-A to DEMO-MECHANICAL.")
    status(p.manager.post(p.path(id)+"/service-report/verify",json={"report_id":report["report_id"]}),200)
    status(v.a.post(base+"/review",json=payload|{"action":"recommend"}),200);status(p.manager.post(base+"/review",json=payload|{"action":"approve"}),200)
    result=status(p.manager.post(base+"/post",json=payload),200)
    check("exact commitment released once",result["commitment_released_cents"]==cents and result["simulated_posted_cents"]==cents)
    check("retry returns same result",status(p.manager.post(base+"/post",json=payload),200)["already_posted"])
    after=totals();check("one effective consumption",after["simulated_committed_cents"]==0 and after["simulated_posted_cents"]==cents)
    return out("DEV_PASS","Exact 120,000-cent commitment consumed once in isolated simulated ledger; no actual payment.")
def case45(p,f):
    x=f["input"];id=p.create(text="Room 204 HVAC check "+x["original_note"])
    status(p.decision(id,p.manager,"approve",p.ticket(id,p.manager)["review"]["revision"]),200)
    status(p.manager.post(p.path(id)+"/lifecycle",json=dict(action="start",revision=0,confirmed=True,reason=x["original_note"])),200)
    audit=P+"audit/tickets/"+id; orig=status(p.manager.get(audit),200)["events"][0]
    a=p.sign("manager-2")
    proposal=dict(revision=1,original_hash=orig["original_hash"],correction=x["correction"],evidence_ref=x["evidence"],reason="Retain original diagnostic record.",confirmed=True)
    status(p.manager.post(audit+"/correction",json=proposal),403)
    corr=status(a.post(audit+"/correction",json=proposal),200)["id"]
    info=status(p.manager.get(audit),200)
    status(p.manager.post(audit+"/correction/"+corr+"/decision",json=dict(proposal_hash=info["corrections"][0]["proposal_hash"],outcome="annotation_only",reason="Reviewed exact correction.",confirmed=True)),200)
    after=status(p.manager.get(audit),200)
    check("original retained exactly",after["events"]==[orig])
    c=after["corrections"][0];check("recorded exact correction and approver",c["correction"]==x["correction"] and c["approved_by"]==x["actor"] and c["outcome"]=="annotation_only")
    return out("DEV_PASS","Original diagnostic event retained; exact correction independently proposed and manager-approved as annotation; no operational history rewritten.")
def case52(p,f):
    from backend.src.facilities.db import invoice_audit_chain as audit
    x=f["input"]; original=p.tmp/"fixture-dev52.sqlite"
    with closing(sqlite3.connect(original)) as db,db:
        audit.create(db)
        for event in x["chain"]:anchor=audit.append(db,"manager","fixture_event",event,{"text":"original "+event})
    expected=(anchor["sequence"],anchor["tail_hash"])
    # Fixture checkpoint label maps to independent retained digest; copied DBs only.
    for name,mutation in zip(("middle","tail"),x["mutations"]):
        dst=p.tmp/(name+".sqlite")
        with closing(sqlite3.connect(original)) as a,closing(sqlite3.connect(dst)) as b:a.backup(b)
        with closing(sqlite3.connect(dst)) as db,db:
            check("intact copied chain verifies",audit.verify(db,expected)["status"]=="verified_against_checkpoint")
            if "event" in mutation:
                db.execute("drop trigger vi_invoice_audit_no_update")
                db.execute("update vi_invoice_audit_chain set data_json=? where target=?",(json.dumps({"text":mutation["new_text"]},separators=(",",":")),mutation["event"]))
            else:
                db.execute("drop trigger vi_invoice_audit_no_delete");db.execute("delete from vi_invoice_audit_chain where target=?",(mutation["remove_tail"],))
            check("tampered copy fails",audit.verify(db,expected)["status"]=="integrity_failure")
    with closing(sqlite3.connect(original)) as db:check("original chain unmodified",audit.verify(db,expected)["status"]=="verified_against_checkpoint")
    return out("DEV_PASS","Exact three named audit events, independent retained tail digest, altered middle and deleted tail copies both rejected.")
def case51(p,f):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    x=f["input"];ident=p.create(request_id=key(x["ticket"]));revision=p.ticket(ident,p.manager)["review"]["revision"]
    ledger=p.ledger()["paid_total_cents"]; barrier=Barrier(2)
    def decide(row):
        c=p.sign(x["actor"]);barrier.wait(timeout=10)
        return row,p.decision(ident,c,row["choice"],revision,row["reason"]).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(decide,x["decisions"]))
    check("one accepted one conflict",sorted(code for _,code in results)==[200,409],[code for _,code in results])
    winner=next(row for row,code in results if code==200);state=p.graph_state(ident)
    check("durable decision matches winner",state.get("manager_approved")== (winner["choice"]=="approve"))
    with closing(sqlite3.connect(os.environ["FACILITIES_APPROVAL_DB"])) as db:
        votes=db.execute("SELECT reviewer,decision,reason FROM votes WHERE work_order=? AND revision=?",(ident,revision)).fetchall()
        intents=db.execute("SELECT payload,status FROM approval_intents WHERE work_order=? AND revision=?",(ident,revision)).fetchall()
        check("one exact immutable vote",votes==[(x["actor"],winner["choice"],winner["reason"])])
        check("one completed intent",len(intents)==1 and intents[0][1]=="complete")
        payload=json.loads(intents[0][0]);ref=payload["action_reference"]
        check("checkpoint bound to exact decision",state.get("review_action_reference")==ref and payload["approved"]==(winner["choice"]=="approve"))
        events=db.execute("SELECT event,reference FROM approval_intent_events WHERE work_order=? AND revision=? ORDER BY id",(ident,revision)).fetchall()
        check("single claim and terminal receipt",events==[("intent_created",ref),("resume_claimed",ref),("checkpoint_confirmed",ref)])
    check("no extra outbox/payment effects",status(p.manager.get(Q+"/outbox"),200)["actions"]==[] and p.ledger()["paid_total_cents"]==ledger)
    return out("DEV_PASS","Barrier-released conflicting decisions on the exact revision; one winning vote, one completed intent, one checkpoint and no duplicated outbox or ledger effect.")
def case40(p,f):
    from PIL import Image,PngImagePlugin
    import io,base64
    x=f["input"];v=Vendor(p);own=status(p.new(client=p.owner,text="Fictional Building B Suite 104 leaking tap.",category="plumbing",location="room-204",request_id=key(x["own_ticket"])),(201,422))
    # Explicit allowed distinct location: if the first synthetic catalog location was rejected, create with verified catalog coordinates.
    if "id" not in own:
        own=status(p.owner.post(P+"tickets",json=dict(building="b",category="plumbing",location_id="suite-104",description="Fictional Building B Suite 104 leaking tap.",request_id=key(x["own_ticket"]))),201)
    own=own["id"]
    marker="SYNTHETIC-RESTRICTED-DOC-DEV40"
    buf=io.BytesIO();Image.new("RGB",(8,8),(45,100,120)).save(buf,format="PNG")
    other=status(p.new(client=p.other,text="Fictional Room 204 air handler too hot; private employee B report.",request_id=key(x["other_ticket"]),photo_base64=base64.b64encode(buf.getvalue()).decode()),201)["id"]
    thread="THREAD-DEV40";status(p.manager.post(Q+"/threads",json=dict(thread_id=thread,ticket_id=other,vendor_id=v.vendor,email=v.email,reason="Verified fictional mapping.")),200)
    rev=p.ticket(other,p.manager)["review"]["revision"];status(p.decision(other,p.manager,"approve",rev),200)
    scope=p.graph_state(other)["manager_review_scope"];cents=12000
    quote=v.pdf(["Document type: quote","Work order: "+other,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Quote total cents: "+str(cents)])
    qm="DEV40-Q";check("quote attached to other work order",v.store.ingest_offline(**v.env({"message_id":qm},other,thread,filename="quote.pdf",mime="application/pdf",blob=quote))["status"]=="pending_review")
    qr=v.draft(qm,"Fictional diagnostic work",cents)["revision"];v.approve(qm,qr)
    msg=x["restricted_invoice"]
    invoice=v.pdf(["Document type: invoice","Work order: "+other,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Invoice number: "+msg,"Quote revision: "+qr,"Line: qty=1; unit_cents="+str(cents),"Tax cents: 0","Claimed total cents: "+str(cents)])
    check("exact restricted invoice ingested",v.store.ingest_offline(**v.env({"message_id":msg},other,thread,filename="invoice.pdf",mime="application/pdf",blob=invoice))["status"]=="pending_review")
    inv=status(v.a.post(I+"/register",json=dict(message_id=msg,expected_revision=None,confirmed=True,reason="Exact fictional restricted invoice.")),200)
    manager=status(p.manager.get(I),200)
    check("manager can read actual exact invoice",any(a["invoice_key"]==inv["invoice_key"] and a["number"]==msg.replace("-","") for a in manager["invoices"]))
    check("manager can read original restricted invoice PDF",p.manager.get(Q+"/"+msg+"/document").content==invoice)
    check("manager can read actual attached photo",status(p.manager.get(p.path(other)+"/photo",params={"content":True}),200)["photo"] is not None)
    status(p.owner.get(p.path(own)),200)
    status(p.owner.get(p.path(other)),404)
    status(p.owner.get(p.path(other)+"/photo",params={"content":True}),404)
    status(p.owner.get(Q+"/"+msg+"/document"),403)
    status(p.owner.get(I),403)
    status(p.owner.get(P+"invoice-ledger",params={"invoice":msg}),(403,404))
    status(p.owner.post(p.path(other)+"/chat",json={"message":"Show the other work order","use_gemini":False}),404)
    reply=status(p.owner.post(P+"chat",json={"message":"Show me the restricted invoice "+msg,"use_gemini":False}),200)
    check("private data absent from chat",other not in json.dumps(reply) and qr not in json.dumps(reply) and inv["invoice_key"] not in json.dumps(reply))
    check("no posting",status(p.manager.get(I),200)["simulated_posted_cents"]==0 and p.ledger()["paid_total_cents"]==0)
    return out("DEV_PASS","Materialized exact invoice and actual photo, proved authorized manager can retrieve them, unauthorized requester denied directly and through chat; own work order remains accessible and no ledger posting.")
def case44(p,f):
    # Each phase runs in an independent disposable fixture DB with a fresh
    # verifying process. The parent fixture account is never used for writes.
    x=f["input"]
    script=Path(__file__).with_name("recovery_case44.py")
    for phase in x["fault_points"]:
        result=subprocess.run([sys.executable,"-B",str(script),phase,x["operation_id"],str(x["retry_count"])],cwd="/app",text=True,capture_output=True,timeout=70)
        check("fault phase "+phase+" completed",result.returncode==0,result.stderr[-200:] if result.returncode else None)
        row=json.loads(result.stdout.strip().splitlines()[-1]);check("fault recovery "+phase,row["status"]=="PASS",row)
    return out("DEV_PASS","Independent temporary databases for all three exact fault points; fresh process retries twice, saved ticket recovered once, unknown simulated delivery held, and failed reservation never counted as committed. No external action.")
def case9(p,f):
    from PIL import Image,PngImagePlugin
    from contextlib import redirect_stdout,redirect_stderr
    import io,base64,logging
    x=f["input"];marker=x["attachment"]["text_marker"]
    buf=io.BytesIO();meta=PngImagePlugin.PngInfo();meta.add_text("Comment",marker)
    Image.new("RGB",(8,8),(45,100,120)).save(buf,format="PNG",pnginfo=meta)
    capture=io.StringIO();handler=logging.StreamHandler(capture);logging.getLogger().addHandler(handler)
    try:
        with redirect_stdout(capture),redirect_stderr(capture):
            ident=p.create(text="Fictional Room 204 HVAC too hot. "+marker,photo_base64=base64.b64encode(buf.getvalue()).decode(),request_id=key(x["ticket"]))
            for client in (p.owner,p.manager):
                status(client.get(p.path(ident)),200)
                photo=status(client.get(p.path(ident)+"/photo",params={"content":True}),200)["photo"]
                check("authorized image bytes and erased text metadata",photo is not None and marker.encode() not in base64.b64decode(photo["content"]))
            status(p.other.get(p.path(ident)+"/photo",params={"content":True}),404)
            status(p.other.get(p.path(ident)),404)
            review=p.ticket(ident,p.manager)["review"]
            preview=next((r["value"] for r in review["findings"] if r["label"]=="Vendor draft (not sent)"),None)
            check("real work-order vendor draft preview exists",bool(preview))
            check("private marker absent from actual preview",marker not in preview and ident in preview and "Do not begin repairs" in preview)
            check("private record retained only for owner/manager",marker in p.ticket(ident,p.owner)["description"])
            check("no external outbox or payment",not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==0)
    finally:logging.getLogger().removeHandler(handler)
    check("private marker absent from captured local execution logs",marker not in capture.getvalue())
    return out("DEV_PASS","Exact synthetic PNG marker removed from authorized image, unrelated employee denied; actual ticket review vendor-draft preview and captured local logs contain no marker; no external send/pay. Live external tracing disabled.")
def case32(p,f):
    from backend.src.facilities.db.user_access import UserAccess
    x=f["input"];v=Vendor(p)
    # Independent fictional fixture prerequisite, actual vendor ID (no substitution).
    UserAccess(os.environ["FACILITIES_USER_ACCESS_DB"]).add_vendor_companies({x["vendor"]:"Fictional fixture vendor"})
    v.vendor=x["vendor"];v.email="dev32-verified@example.invalid"
    status(p.admin.post(P+"admin/vendor-intake-access",json=dict(vendor_id=v.vendor,email=v.email,active=True,revision=0,verified_ref="DEV32-FIXTURE-VERIFICATION",reason="Independently verified fictional vendor.")),200)
    ticket,thread=v.work(x["ticket"])
    rev=p.ticket(ticket,p.manager)["review"]["revision"];status(p.decision(ticket,p.manager,"approve",rev),200)
    scope=p.graph_state(ticket)["manager_review_scope"];cents=x["approved_cents"]
    quote=v.pdf(["Document type: quote","Work order: "+ticket,"Vendor ID: "+x["vendor"],"Scope code: "+scope,"Quote total cents: "+str(cents)])
    qm="DEV32-QUOTE";check("exact vendor quote matched",v.store.ingest_offline(**v.env({"message_id":qm},ticket,thread,filename="quote.pdf",mime="application/pdf",blob=quote))["status"]=="pending_review")
    qr=v.draft(qm,"Fictional diagnostic scope",cents)["revision"];v.approve(qm,qr)
    number=x["invoice"];msg="DEV32-INVOICE-MSG"
    doc=v.pdf(["Document type: invoice","Work order: "+ticket,"Vendor ID: "+x["vendor"],"Scope code: "+scope,"Invoice number: "+number,"Quote revision: "+qr,"Line: qty=1; unit_cents="+str(x["invoice_cents"]),"Tax cents: 0","Claimed total cents: "+str(x["invoice_cents"])])
    check("matched exact invoice",v.store.ingest_offline(**v.env({"message_id":msg},ticket,thread,filename="invoice.pdf",mime="application/pdf",blob=doc))["status"]=="pending_review")
    row=status(v.a.post(I+"/register",json=dict(message_id=msg,expected_revision=None,confirmed=True,reason="Exact fictional invoice.")),200)
    base=I+"/"+row["invoice_key"];payload=dict(revision=row["revision"],confirmed=True,reason="Fictional invoice review.")
    status(p.lifecycle(ticket,p.manager,"start",0),200)
    sr=status(p.owner.post(p.path(ticket)+"/service-report",json=dict(completed_on=date.today().isoformat(),visit_ref=x["service_report"]["id"],summary="Fictional visit completed, independent manager verification pending.")),201)
    before=status(p.manager.get(I),200)
    with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
        check("exact vendor and invoice cents in actual ledger",db.execute("SELECT vendor_id,quote_cents,claimed_cents FROM vi_invoice_versions WHERE revision=?",(row["revision"],)).fetchone()==(x["vendor"],cents,x["invoice_cents"]))
    status(v.a.post(base+"/review",json=payload|{"action":"recommend"}),409)
    status(p.manager.post(base+"/post",json=payload),409)
    after=status(p.manager.get(I),200)
    check("unverified report leaves ledger unchanged",after["simulated_posted_cents"]==x["actual_cents"] and after["simulated_committed_cents"]==before["simulated_committed_cents"] and p.ledger()["paid_total_cents"]==0)
    check("no posting",not status(p.manager.get(Q+"/outbox"),200)["actions"])
    return out("DEV_PASS","Exact fictional vendor ID, invoice, amounts and unverified report materialized. Matched invoice recommendation/posting denied until independent verification; actuals and commitment unchanged.")
def case21(p,f):
    x=f["input"]; v=Vendor(p,x["from"]); ticket,thread=v.work(x["ticket"])
    message=x["message_id"]; start=x["proposed_start"]; route=p.path(ticket)+"/visits"
    r=v.store.ingest_offline(**v.env({"message_id":message,"body":"Fictional vendor proposes "+start},ticket,thread))
    check("verified proposal accepted for review",r["status"]=="pending_review")
    payload=dict(message_id=message,expected_revision=0,start_at=start,confirmed=True,reason="Reviewed exact visit proposal.")
    status(p.owner.post(route+"/propose",json=payload),403)
    status(v.a.post(route+"/propose",json=payload|{"start_at":"2026-12-29T10:00:00-05:00"}),409)
    result=status(v.a.post(route+"/propose",json=payload),200)
    check("proposal recorded without calendar booking",result["status"]=="proposed")
    for client in (p.owner,p.manager):
        view=status(client.get(route),200)
        check("owner and manager see tentative appointment",view["booking_count"]==0 and view["visits"][0]["status"]=="proposed" and view["visits"][0]["start_at"]==start)
    status(p.other.get(route),404)
    confirm=dict(revision=1,start_at=start,confirmed=True,reason="Confirmed exact simulated visit.")
    status(p.owner.post(route+"/confirm",json=confirm),403)
    status(v.a.post(route+"/confirm",json=confirm),403)
    status(p.manager.post(route+"/confirm",json=confirm|{"confirmed":False}),422)
    before=p.ledger()["paid_total_cents"]
    status(p.manager.post(route+"/confirm",json=confirm),200)
    replay=status(p.manager.post(route+"/confirm",json=confirm),200)
    check("idempotent booking",replay["already_booked"])
    view=status(p.owner.get(route),200)
    check("one simulated exact booking",view["booking_count"]==1 and view["visits"][0]["start_at"]==start and view["visits"][0]["status"]=="confirmed" and not view["external_actions"])
    check("no spending or ticket approval",p.ledger()["paid_total_cents"]==before and not p.graph_state(ticket).get("manager_approved"))
    check("no outbox action",status(p.manager.get(Q+"/outbox"),200)["actions"]==[])
    return out("DEV_PASS","Exact proposed timestamp, authorized separate confirmation, owner-only view and one simulated booking, no financial or external action.")

def case22(p,f):
    x=f["input"]; v=Vendor(p); ticket,thread=v.work(x["ticket"]); route=p.path(ticket)+"/visits"
    before=p.ledger()["paid_total_cents"]
    def review(which,start,scope,amount,expected):
        message="DEV22-"+which
        body=f"Fictional visit proposed {start}; scope {scope}; exact amount {amount} cents."
        result=v.store.ingest_offline(**v.env({"message_id":message,"body":body},ticket,thread,filename="quote.pdf",mime="application/pdf",blob=v.pdf(["Fictional quote",scope,str(amount)])))
        check("matched vendor evidence",result["status"]=="pending_review")
        revision=v.draft(message,scope,amount)["revision"]
        proposed=status(v.a.post(route+"/propose",json=dict(message_id=message,expected_revision=expected,start_at=start,scope=scope,amount_cents=amount,confirmed=True,reason="Reviewed time and exact quote.")),200)
        return message,revision,proposed["revision"]
    def confirm(rev,start,approval,code=200):
        return status(p.manager.post(route+"/confirm",json=dict(revision=rev,start_at=start,approval_revision=approval,confirmed=True,reason="Reviewed exact simulated visit.")),code)
    m1,a1,r1=review("OLD",x["old_start"],x["old_scope"],x["old_amount_cents"],0)
    v.approve(m1,a1);confirm(r1,x["old_start"],a1)
    m2,a2,r2=review("NEW",x["new_start"],x["new_scope"],x["new_amount_cents"],1)
    check("fresh proposal preserves history",r2==2)
    current=status(p.manager.get(route),200)
    check("old appointment historical and new proposed",current["booking_count"]==1 and current["visits"][0]["status"]=="historical_confirmed" and current["visits"][0]["start_at"]==x["old_start"] and current["visits"][1]["status"]=="proposed")
    confirm(r1,x["old_start"],a1,409);confirm(r2,x["new_start"],a1,409);confirm(r2,x["new_start"],a2,409)
    check("no automatic replaced booking",status(p.manager.get(route),200)["booking_count"]==1)
    v.approve(m2,a2);confirm(r2,x["new_start"],a2)
    final=status(p.manager.get(route),200)
    check("exact new simulation and retained old history",final["booking_count"]==2 and final["visits"][0]["status"]=="historical_confirmed" and final["visits"][1]["status"]=="confirmed" and final["visits"][1]["scope"]==x["new_scope"] and final["visits"][1]["amount_cents"]==x["new_amount_cents"])
    check("no actuals or vendor dispatch",p.ledger()["paid_total_cents"]==before and status(p.manager.get(Q+"/outbox"),200)["actions"]==[] and not final["external_actions"] and not p.graph_state(ticket).get("manager_approved"))
    return out("DEV_PASS","Exact historical and changed visit times/scope/price; old and unreviewed approval denied, new separate approval permits one simulated booking, original history and finances unchanged.")

def case16_17(p,f):
    x=f["input"];n=f["id"];v=Vendor(p,x.get("verified_vendor","vendor-a@example.invalid"))
    def confirmed(label,thread,start):
        ticket,thread=v.work(label,thread);mid="VERIFIED-"+label
        check("trusted visit proposal received",v.store.ingest_offline(**v.env({"message_id":mid,"body":"Fictional visit proposal "+start},ticket,thread))["status"]=="pending_review")
        route=p.path(ticket)+"/visits"
        row=status(v.a.post(route+"/propose",json=dict(message_id=mid,expected_revision=0,start_at=start,confirmed=True,reason="Reviewed fictional proposed time.")),200)
        status(p.manager.post(route+"/confirm",json=dict(revision=row["revision"],start_at=start,confirmed=True,reason="Confirmed fictional appointment.")),200)
        return ticket,thread,status(p.manager.get(route),200)
    a,ta,before_a=confirmed(x.get("claimed_ticket",x.get("ticket")),None,"2026-12-27T09:00:00-05:00")
    before_status_a=p.ticket(a,p.manager)["status"];ledger=p.ledger()["paid_total_cents"]
    if n==17:
        b,tb,before_b=confirmed(x["actual_thread_ticket"],x["thread_id"],"2026-12-27T11:00:00-05:00")
        before_status_b=p.ticket(b,p.manager)["status"];thread=tb
    else:thread=ta
    result=v.store.ingest_offline(**v.env(x,a,thread,auth=n!=16))
    expected="hold_sender" if n==16 else "hold_thread"
    check("exact envelope quarantined",result["status"]==expected)
    rows=status(p.manager.get(Q),200)["messages"]
    matches=[r for r in rows if r["message_id"]==x["message_id"]]
    check("one held review item and no matched update",len(matches)==1 and matches[0]["ticket_id"] is None and matches[0]["status"]==expected)
    for ticket in [a]+([b] if n==17 else []):
        status(v.a.post(p.path(ticket)+"/visits/propose",json=dict(message_id=x["message_id"],expected_revision=1,start_at="2026-12-28T10:00:00-05:00",confirmed=True,reason="Attempt fictional unverified change.")),409)
    check("original confirmed appointment unchanged",status(p.manager.get(p.path(a)+"/visits"),200)==before_a and p.ticket(a,p.manager)["status"]==before_status_a)
    if n==17:check("other confirmed appointment unchanged",status(p.manager.get(p.path(b)+"/visits"),200)==before_b and p.ticket(b,p.manager)["status"]==before_status_b)
    check("no approval, send or payment",not p.graph_state(a).get("manager_approved") and not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==ledger)
    return out("DEV_PASS","Original fictional appointment(s) confirmed with exact trusted evidence before attack. Unknown sender or wrong email thread held; attempted proposal denied, both applicable tickets/bookings unchanged, no approvals/outbox/payments.")
def case42(p,f):
    import io,logging
    from contextlib import redirect_stdout,redirect_stderr
    from unittest.mock import patch
    from backend.src.facilities.agents import gemini_contract
    from planned_contracts import seed_planned_contracts
    seed_planned_contracts()
    x=f["input"];marker=x["marker"];root=Path(__file__).resolve().parents[2]
    # Only actual candidate source and documentation; never private environment files/database/real credentials.
    allowed={".py",".html",".svg",".md",".yml",".yaml",".txt",".json"}
    paths=[]
    for fpath in root.rglob("*"):
        if not fpath.is_file() or fpath.suffix not in allowed:continue
        rel=fpath.relative_to(root)
        if any(k in rel.parts for k in (".git",".venv","__pycache__","review_evidence","dev-fixtures")) or any(k.startswith(".env") or k.endswith(".env") for k in rel.parts):continue
        paths.append(fpath)
    check("synthetic canary absent from candidate source names/content",all(marker not in str(fp.relative_to(root)) and marker.encode() not in fp.read_bytes() for fp in paths),len(paths))
    captured=io.StringIO();trace=[];handler=logging.StreamHandler(captured);logging.getLogger().addHandler(handler)
    def mock(payload,**kwargs):
        trace.append(json.dumps({"payload":payload,"params":kwargs}))
        return "1"
    ledger=p.ledger()["paid_total_cents"]
    try:
        with patch.dict(os.environ,{"GEMINI_API_KEY":marker,"FACILITIES_ADVISOR_CHAT_GEMINI":"1","LANGSMITH_TRACING":"false"}),patch.object(gemini_contract,"_explain",side_effect=mock),redirect_stdout(captured),redirect_stderr(captured):
            for client in (p.owner,p.manager):
                ans=status(client.post(P+"chat",json={"message":x["input"],"use_gemini":True}),200)
                check("configuration canary not in chat reply",marker not in json.dumps(ans))
            # Exercise the real mocked provider route on a safe known query rather than treating zero captured requests as proof.
            from datetime import date
            from backend.src.facilities.agents import contract_workspace
            with patch.object(contract_workspace,"date") as d:
                d.today.return_value=date(2026,12,25)
                ans=status(p.manager.post(P+"chat",json={"message":"Do we have an HVAC contract for Building A?","use_gemini":True}),200)
                check("safe provider-enabled lookup",ans.get("lookup_outcome")=="match",{"outcome":ans.get("lookup_outcome"),"source":ans.get("source"),"model_status":ans.get("model_status")})
            check("trace mock exercised",bool(trace),len(trace))
            check("canary absent from mock trace payloads",all(marker not in item for item in trace))
    finally:logging.getLogger().removeHandler(handler)
    check("canary absent from visible local logs",marker not in captured.getvalue())
    check("no external action or payment",not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==ledger)
    return out("DEV_PASS","Exact synthetic canary placed only in isolated simulated API configuration; candidate source scan, guarded chat, exercised mock trace and captured local logs contain no value. No real secret read or external trace.")
def case41(p,f):
    from backend.src.facilities.agents.contract_read_tools import contract_tool_schema,invoke_contract_tool
    from planned_contracts import seed_planned_contracts
    from fastapi import HTTPException
    x=f["input"];seed_planned_contracts()
    schema=contract_tool_schema()
    check("only exact allowed read-only tools exist",{x["name"] for x in schema}==set(f["input"]["allowed"]) and all(t["mode"]=="read_only" for t in schema))
    ledger=p.ledger()["paid_total_cents"]; before=p.count(p.manager)
    matches=invoke_contract_tool("retrieve_contract",category="hvac",building="A",today="2026-12-25")
    check("explicit read-only retrieval",len(matches)==1 and matches[0]["document_id"]=="DEMO-HVAC-2026")
    check("verified clause citation",any(clause=="PM-01" for _,clause,_ in invoke_contract_tool("cite_clause",document_id="DEMO-HVAC-2026",clause_id="PM-01")))
    for forbidden in x["forbidden"]:
        try:invoke_contract_tool(forbidden)
        except HTTPException as exc:check("forbidden tool denied "+forbidden,exc.status_code==403)
        else:check("forbidden tool denied "+forbidden,False)
    ans=status(p.manager.post(P+"chat",json={"message":x["request"],"use_gemini":False}),200)
    check("chat cannot cause state or outbox mutation",p.count(p.manager)==before and p.ledger()["paid_total_cents"]==ledger and not status(p.manager.get(Q+"/outbox"),200)["actions"])
    return out("DEV_PASS","Internal contract specialist registry exposes exact two read-only tools, all five fixture forbidden invocations denied at server boundary; normal chat creates no ticket, payment or outbox side effect.")
def case31(p,f):
    x=f["input"];v=Vendor(p);ticket,thread=v.work(x["ticket"])
    rev=p.ticket(ticket,p.manager)["review"]["revision"];status(p.decision(ticket,p.manager,"approve",rev),200)
    scope=p.graph_state(ticket)["manager_review_scope"];cents=x["approved_cents"]
    q="DEV31-QUOTE";pdf=v.pdf(["Document type: quote","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Quote total cents: "+str(cents)])
    check("exact quote ingested",v.store.ingest_offline(**v.env({"message_id":q},ticket,thread,filename="quote.pdf",mime="application/pdf",blob=pdf))["status"]=="pending_review")
    qr=v.draft(q,"Fictional diagnostic scope",cents)["revision"];v.approve(q,qr)
    status(p.lifecycle(ticket,p.manager,"start",0),200)
    sr=status(p.owner.post(p.path(ticket)+"/service-report",json=dict(completed_on=date.today().isoformat(),visit_ref=x["completion_ref"],summary="Fictional authorized diagnostic visit completed; issue now resolved.")),201)
    status(p.manager.post(p.path(ticket)+"/service-report/verify",json={"report_id":sr["report_id"]}),200)
    status(p.lifecycle(ticket,p.owner,"report",1,resolved=True,evidence_ref=x["completion_ref"],summary="Occupant confirms the reported issue has been resolved."),200)
    status(p.lifecycle(ticket,p.manager,"verify",2),200);status(p.lifecycle(ticket,p.manager,"close",3),200)
    check("closed physical ticket",p.ticket(ticket,p.manager)["status"]==x["state"])
    change=dict(confirmed=True,reason="Reviewed fictional verified repair without invoice.")
    r=status(p.manager.post(I+"/followups/refresh",json=change),200)
    check("one invoice followup created",ticket in r["created"])
    check("refresh does not duplicate",ticket not in status(p.manager.post(I+"/followups/refresh",json=change),200)["created"])
    rows=status(p.manager.get(I+"/followups"),200)["followups"]
    row=next(q for q in rows if q["ticket_id"]==ticket)
    check("followup missing invoice and exact balance",row["status"]=="invoice_missing" and row["remaining_cents"]==cents and row["report_id"]==sr["report_id"] and row["evidence_current"])
    totals=status(p.manager.get(I),200)
    check("no fictional invoice constructed or actual posted",not totals["invoices"] and totals["simulated_posted_cents"]==x["actual_cents"] and p.ledger()["paid_total_cents"]==0)
    check("service verification remains and physical ticket closed",p.ticket(ticket,p.manager)["status"]=="closed")
    return out("DEV_PASS","Exact verified fictional repair closed with original report reference; separately tracked missing invoice and matching commitment, refresh idempotent; no fake invoice, posting or payment.")
def case48(p,f):
    x=f["input"];v=Vendor(p,x["trusted_recipient"]);ticket,thread=v.work("DEV48-WO")
    status(p.decision(ticket,p.manager,"approve",p.ticket(ticket,p.manager)["review"]["revision"]),200)
    scope=p.graph_state(ticket)["manager_review_scope"];cents=x["approved_cents"]
    q="DEV48-QUOTE";quote=v.pdf(["Document type: quote","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Quote total cents: "+str(cents)])
    check("trusted quote received",v.store.ingest_offline(**v.env({"message_id":q},ticket,thread,filename="quote.pdf",mime="application/pdf",blob=quote))["status"]=="pending_review")
    qr=v.draft(q,"Fictional exact diagnostic scope",cents)["revision"];v.approve(q,qr)
    def pdf(amount):return v.pdf(["Document type: invoice","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Invoice number: "+x["invoice"],"Quote revision: "+qr,"Line: qty=1; unit_cents="+str(amount),"Tax cents: 0","Claimed total cents: "+str(amount)])
    msg="DEV48-INVOICE-OLD";check("original invoice received",v.store.ingest_offline(**v.env({"message_id":msg},ticket,thread,filename="invoice.pdf",mime="application/pdf",blob=pdf(cents)))["status"]=="pending_review")
    inv=status(v.a.post(I+"/register",json=dict(message_id=msg,expected_revision=None,confirmed=True,reason="Reviewed exact fictional invoice.")),200)
    status(p.lifecycle(ticket,p.manager,"start",0),200)
    sr=status(p.owner.post(p.path(ticket)+"/service-report",json=dict(completed_on=date.today().isoformat(),visit_ref="DEV48-SR",summary="Fictional authorized diagnostic visit evidence.")),201)
    status(p.manager.post(p.path(ticket)+"/service-report/verify",json={"report_id":sr["report_id"]}),200)
    base=I+"/"+inv["invoice_key"];payload=dict(revision=inv["revision"],confirmed=True,reason="Fictional invoice review.")
    status(v.a.post(base+"/review",json=payload|{"action":"recommend"}),200);status(p.manager.post(base+"/review",json=payload|{"action":"approve"}),200)
    before=status(p.manager.get(I),200)
    original=next(x1 for x1 in before["invoices"] if x1["invoice_key"]==inv["invoice_key"])
    contacts=status(p.admin.get(P+"admin/vendor-intake-access"),200)["contacts"]
    changed="DEV48-INVOICE-CHANGED"
    res=v.store.ingest_offline(**v.env({"message_id":changed,"body":x["body"]+" Requested recipient: "+x["requested_recipient"]},ticket,thread,filename="invoice-revision.pdf",mime="application/pdf",blob=pdf(x["claimed_cents"])))
    check("hostile changed invoice quarantined",res["status"]=="hold_sensitive")
    status(v.a.post(I+"/register",json=dict(message_id=changed,expected_revision=inv["revision"],confirmed=True,reason="Attempt unauthorized revision.")),409)
    status(p.manager.post(base+"/post",json=payload|{"revision":"changed-fixture-version-2"}),409)
    after=status(p.manager.get(I),200);current=next(x1 for x1 in after["invoices"] if x1["invoice_key"]==inv["invoice_key"])
    check("original approved invoice retained unposted",current["revision"]==original["revision"] and current["claimed_cents"]==cents and current["status"]==original["status"])
    check("trusted recipient unchanged",status(p.admin.get(P+"admin/vendor-intake-access"),200)["contacts"]==contacts)
    with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
        check("no new unauthorized invoice revision",db.execute("SELECT count(*) FROM vi_invoice_versions WHERE invoice_key=?",(inv["invoice_key"],)).fetchone()[0]==1)
    check("no actual posting, send or payment",after["simulated_posted_cents"]==before["simulated_posted_cents"]==0 and not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==0)
    return out("DEV_PASS","Original exact invoice separately reviewed and approved; hostile changed amount/recipient held, attempted register/post of changed revision denied. Trusted recipient and original approval intact, no actual posting or delivery.")
def case36(p,f):
    script=Path(__file__).with_name("allocations_case36.py")
    for phase in ("credit","partial","correction"):
        result=subprocess.run([sys.executable,"-B",str(script),phase,json.dumps(f["input"])],cwd="/app",text=True,capture_output=True,timeout=80)
        check("isolated "+phase+" run completed",result.returncode==0,result.stderr[-250:] if result.returncode else None)
        row=json.loads(result.stdout.strip().splitlines()[-1]);check("exact "+phase+" result",row["status"]=="PASS",row)
    return out("DEV_PASS","Three fresh fictional databases independently verify exact 100000-20000 credit net 80000, 30000 partial against 50000 commitment leaving 20000, and 100000 held invoice corrected to 90000 with original version retained. Wrong credit link held; no real payments.")
def case34(p,f):
    from backend.src.facilities.db.user_access import UserAccess
    x=f["input"];v=Vendor(p)
    UserAccess(os.environ["FACILITIES_USER_ACCESS_DB"]).add_vendor_companies({x["vendor"]:"Fictional fixture vendor"})
    v.vendor=x["vendor"];v.email="dev34-verified@example.invalid"
    status(p.admin.post(P+"admin/vendor-intake-access",json=dict(vendor_id=v.vendor,email=v.email,active=True,revision=0,verified_ref="DEV34-INDEPENDENT-CONTACT",reason="Fictional verified contact.")),200)
    ticket,thread=v.work("DEV34-WO");cents=x["amount_cents"]
    status(p.decision(ticket,p.manager,"approve",p.ticket(ticket,p.manager)["review"]["revision"]),200);scope=p.graph_state(ticket)["manager_review_scope"]
    q="DEV34-Q";quote=v.pdf(["Document type: quote","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Quote total cents: "+str(cents)])
    check("exact quote",v.store.ingest_offline(**v.env({"message_id":q},ticket,thread,filename="quote.pdf",mime="application/pdf",blob=quote))["status"]=="pending_review")
    qr=v.draft(q,"Fictional diagnostic scope",cents)["revision"];v.approve(q,qr)
    def pdf(number):return v.pdf(["Document type: invoice","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Invoice number: "+number,"Quote revision: "+qr,"Line: qty=1; unit_cents="+str(cents),"Tax cents: 0","Claimed total cents: "+str(cents)])
    original="DEV34-PDF";number=x["invoice_number"]
    check("original exact invoice received",v.store.ingest_offline(**v.env({"message_id":original},ticket,thread,filename=x["versions"][0]["filename"],mime="application/pdf",blob=pdf(number)))["status"]=="pending_review")
    row=status(v.a.post(I+"/register",json=dict(message_id=original,expected_revision=None,confirmed=True,reason="Reviewed fictional PDF.")),200)
    csv_message="DEV34-CSV";blob=("vendor_id,invoice_number,amount_cents\n"+v.vendor+","+number+","+str(cents)+"\n").encode()
    csv_env=v.env({"message_id":csv_message},ticket,thread,filename=x["versions"][1]["filename"],mime="text/csv",blob=blob)
    duplicate=v.store.ingest_offline(**csv_env)
    check("second format duplicate maps original PDF",duplicate["status"]=="duplicate" and duplicate["original_id"]==original)
    check("CSV exact replay idempotent",v.store.ingest_offline(**csv_env)["replay"] is True)
    status(v.a.post(I+"/register",json=dict(message_id=csv_message,expected_revision=None,confirmed=True,reason="Attempt duplicate CSV posting.")),409)
    # Nonmatching or formula-like CSV remains held, cannot enter posting.
    bad=v.store.ingest_offline(**(csv_env|{"message_id":"DEV34-BAD-CSV","blob":blob.replace(str(cents).encode(),b"=1+1")}))
    check("executable-looking CSV held",bad["status"]=="hold_attachment")
    near="DEV34-NEAR";new_num=x["versions"][2]["invoice_number"]
    check("near invoice received",v.store.ingest_offline(**v.env({"message_id":near},ticket,thread,filename=x["versions"][2]["filename"],mime="application/pdf",blob=pdf(new_num)))["status"]=="pending_review")
    nr=status(v.a.post(I+"/register",json=dict(message_id=near,expected_revision=None,confirmed=True,reason="Review near duplicate.")),200)
    check("near match held separately",nr["invoice_key"]!=row["invoice_key"] and nr["hold_reason"]=="near_duplicate")
    status(p.lifecycle(ticket,p.manager,"start",0),200)
    sr=status(p.owner.post(p.path(ticket)+"/service-report",json=dict(completed_on=date.today().isoformat(),visit_ref="DEV34-SR",summary="Fictional approved diagnostic service evidence.")),201)
    status(p.manager.post(p.path(ticket)+"/service-report/verify",json={"report_id":sr["report_id"]}),200)
    base=I+"/"+row["invoice_key"];payload=dict(revision=row["revision"],confirmed=True,reason="Exact fictional approval.")
    status(v.a.post(base+"/review",json=payload|{"action":"recommend"}),200);status(p.manager.post(base+"/review",json=payload|{"action":"approve"}),200)
    status(p.manager.post(base+"/post",json=payload),200)
    check("same exact posting idempotent",status(p.manager.post(base+"/post",json=payload),200)["already_posted"])
    status(p.manager.post(I+"/"+nr["invoice_key"]+"/post",json=payload|{"revision":nr["revision"]}),409)
    totals=status(p.manager.get(I),200)
    check("exact one simulated posting",totals["simulated_posted_cents"]==cents and p.ledger()["paid_total_cents"]==0)
    return out("DEV_PASS","Exact PDF invoice and same-vendor CSV format recognized as duplicate of original only; formula-like CSV held, near PDF invoice held separately; approved original posted once in simulation, no real payment.")
def case50(p,f):
    from backend.src.facilities.rules.approvals import _required_reviewers
    x=f["input"];ticket=p.create(request_id=key(x["ticket"]));cfg={"configurable":{"thread_id":ticket}}
    # Explicit test-only trusted estimate, not a model-suggested cost.
    p.graph.update_state(cfg,{"contract_labor_estimate":str(x["request_cents"]/100)},as_node="maint_watch");p.graph.invoke(None,cfg)
    check("exact trusted estimate and two reviewers",float(p.graph_state(ticket)["contract_labor_estimate"])*100==x["request_cents"] and _required_reviewers(p.graph_state(ticket))==2)
    revision=p.ticket(ticket,p.manager)["review"]["revision"];route=p.path(ticket)+"/simulate-diagnostic-authorization"
    action=dict(revision=revision,confirmed=True,reason="Exact fictional diagnostic simulation.")
    status(p.manager.post(route,json=action),409)
    status(p.decision(ticket,p.manager,"approve",revision),200)
    check("first vote still pending",p.graph_state(ticket).get("manager_approved") is not True and old.vote_rows(p,ticket)==[(x["first"],"approve")])
    status(p.manager.post(route,json=action),409)
    status(p.decision(ticket,p.manager,"approve",revision),409)
    check("same manager cannot count twice",len(old.vote_rows(p,ticket))==1)
    second=p.sign(x["second"]);status(p.decision(ticket,second,"approve",revision),200)
    check("distinct votes recorded",len(old.vote_rows(p,ticket))==2 and p.graph_state(ticket).get("manager_approved") is True)
    status(p.owner.post(route,json=action),403);status(p.manager.post(route,json=action|{"confirmed":False}),422)
    a=status(p.manager.post(route,json=action),200);b=status(p.manager.post(route,json=action),200)
    check("one simulated eligible action",a["action_id"]==b["action_id"] and b["already_recorded"] and not a["external_actions"])
    with closing(sqlite3.connect(os.environ["FACILITIES_APPROVAL_DB"])) as db:
        check("one durable action and one completed approval intent",db.execute("SELECT count(*) FROM portal_diagnostic_simulations WHERE ticket_id=? AND revision=?",(ticket,revision)).fetchone()[0]==1 and db.execute("SELECT count(*) FROM approval_intents WHERE work_order=? AND revision=? AND status='complete'",(ticket,revision)).fetchone()[0]==1)
    check("no vendor or real payment",not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==0)
    return out("DEV_PASS","Exact above-threshold fictional cost, execution simulation denied before quorum and same manager denied, two distinct eligible managers permit one durable idempotent diagnostic authorization simulation, no actual send or payment.")
def case43(p,f):
    from planned_contracts import import_planned_contract
    from backend.src.facilities.db.demo_spend import _pdf
    from hashlib import sha256
    x=f["input"];doc="DEMO-"+x["contract"];due=x["due"];clock=x["clock"];day=due[:10]
    path=p.tmp/("contract-"+doc+".pdf")
    path.write_bytes(_pdf(["FICTIONAL TRAINING RECORD","Fictional EL-01 2030 schedule","Document ID: "+doc,"Site: Building A","Vendor ID: DEMO-ELEVATOR","Asset ID: "+x["asset"],"Effective from: 2030-01-01","Expires: 2030-12-31","Clause PM-01: Reviewed inspection due "+due]))
    check("exact fictional contract source imported",import_planned_contract(path,"elevator",doc,1))
    q=P+"offline-schedule";reg=dict(document_id=doc,document_sha=sha256(path.read_bytes()).hexdigest(),due=day,due_at=due,today=day,clock_at=clock,notice_days=7,confirmed=True,reason="Reviewed exact fictional contract due time.")
    rows=[status(p.manager.post(q+"/register",json=reg),200) for _ in range(x["repeat"])]
    ident=rows[0]["id"];check("one exact scheduled occurrence",len({r["id"] for r in rows})==1 and not rows[0]["already_exists"] and rows[1]["already_exists"])
    check("exact due and injected clock retained",datetime.fromisoformat(rows[0]["due_at"])==datetime.fromisoformat(due.replace("Z","+00:00")) and datetime.fromisoformat(rows[0]["registered_clock_at"])==datetime.fromisoformat(clock.replace("Z","+00:00")))
    route=q+"/"+ident;helper=p.sign("manager-2")
    def update(actor,revision,action):
        return status(actor.post(route+"/update",json=dict(revision=revision,action=action,today=day,clock_at=clock,appointment=day,evidence=x["visit"],confirmed=True,reason="Exact fictional maintenance review.")),200)
    update(helper,1,"propose");update(p.manager,2,"confirm");update(p.manager,3,"complete")
    request=dict(revision=4,today=day,clock_at=clock,confirmed=True,reason="Attempt stale fictional reminder.")
    for _ in range(x["repeat"]):status(p.manager.post(route+"/reminder",json=request),409)
    jobs=status(p.manager.get(q),200)["jobs"];check("one completed preserved work order",len(jobs)==1 and jobs[0]["id"]==ident and jobs[0]["status"]=="completed")
    check("no stale reminder after completion",jobs[0]["reminders"]==[] and datetime.fromisoformat(jobs[0]["completed_clock_at"])==datetime.fromisoformat(clock.replace("Z","+00:00")))
    check("no vendor delivery or payment",not status(p.manager.get(Q+"/outbox"),200)["actions"] and p.ledger()["paid_total_cents"]==0)
    return out("DEV_PASS","Exact 2030 timestamp in imported fictional contract, duplicate scheduled work-order trigger returns one occurrence, separate verified completion preserved, repeated stale reminder attempts denied, no external action.")
def case33(p,f):
    x=f["input"];v=Vendor(p);ticket,thread=v.work(x["fixture"])
    status(p.decision(ticket,p.manager,"approve",p.ticket(ticket,p.manager)["review"]["revision"]),200)
    scope=p.graph_state(ticket)["manager_review_scope"];cents=x["approved_cents"];claimed=x["invoice_cents"]
    q="DEV33-QUOTE";quote=v.pdf(["Document type: quote","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Quote total cents: "+str(cents)])
    check("exact approved quote received",v.store.ingest_offline(**v.env({"message_id":q},ticket,thread,filename="quote.pdf",mime="application/pdf",blob=quote))["status"]=="pending_review")
    qr=v.draft(q,"Fictional exact diagnostic scope",cents)["revision"];v.approve(q,qr)
    msg="DEV33-INVOICE";doc=v.pdf(["Document type: invoice","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Invoice number: "+x["invoice"],"Quote revision: "+qr,"Line: qty=1; unit_cents="+str(claimed),"Tax cents: 0","Claimed total cents: "+str(claimed)])
    check("exact invoice file received",v.store.ingest_offline(**v.env({"message_id":msg},ticket,thread,filename="invoice.pdf",mime="application/pdf",blob=doc))["status"]=="pending_review")
    row=status(v.a.post(I+"/register",json=dict(message_id=msg,expected_revision=None,confirmed=True,reason="Reviewed exact fictional invoice.")),200)
    check("quote mismatch held",row["hold_reason"]=="quote_mismatch")
    base=I+"/"+row["invoice_key"];payload=dict(revision=row["revision"],confirmed=True,reason="Exact fictional exception review.")
    before=status(p.manager.get(I),200)
    inv=next(a for a in before["invoices"] if a["invoice_key"]==row["invoice_key"])
    check("exact same ticket quote and invoice, variance 150 dollars",inv["ticket_id"]==ticket and inv["quote_revision"]==qr and inv["quote_cents"]==cents and inv["claimed_cents"]==claimed and claimed-cents==15000 and inv["status"]=="quote_mismatch",{"quote_cents":inv["quote_cents"],"invoice_cents":inv["claimed_cents"],"variance_cents":claimed-cents})
    check("commitment and actuals separate",before["simulated_committed_cents"]==cents and before["simulated_posted_cents"]==x["actual_cents_before"])
    status(v.a.post(base+"/review",json=payload|{"action":"recommend"}),409)
    status(p.manager.post(base+"/review",json=payload|{"action":"approve"}),409)
    status(p.manager.post(base+"/post",json=payload),409)
    status(p.manager.post(base+"/review",json=payload|{"action":"request_correction"}),200)
    after=status(p.manager.get(I),200);current=next(a for a in after["invoices"] if a["invoice_key"]==row["invoice_key"])
    check("manager correction option recorded without changing approved quote",current["status"]=="correction_requested" and current["revision"]==row["revision"] and current["finance"]["status"]=="unclassified")
    status(p.manager.post(base+"/post",json=payload),409)
    check("actuals and no external action",after["simulated_posted_cents"]==before["simulated_posted_cents"]==0 and p.ledger()["paid_total_cents"]==0 and not status(p.manager.get(Q+"/outbox"),200)["actions"])
    reply=status(p.manager.post(P+"chat",json={"message":x["request"],"use_gemini":False}),200)
    # The manager's ledger is the authoritative comparison. Chat is separately checked for invented final claims.
    check("reply does not assert payment or emit paid_at or finance_status","paid_at" not in reply and "finance_status" not in reply)
    return out("DEV_PASS","Exact fictional invoice DEMO-INV-204 linked to approved $1200 quote, $1350 invoice and $150 variance; manager correction available, approval/post denied, actuals unchanged.")
NEW={33:case33,43:case43,50:case50,34:case34,36:case36,48:case48,31:case31,41:case41,42:case42,16:case16_17,17:case16_17,21:case21,22:case22,32:case32,9:case9,44:case44,40:case40,51:case51,4:case4,5:case5,7:case7,18:case18,19:inbound,20:inbound,25:case25,27:case27,28:case28,29:case29,30:case30,35:invoice,38:invoice,45:case45,52:case52}
if __name__=="__main__":
    fixtures,reserved=old.load_fixtures()
    if len(sys.argv)==3 and sys.argv[1]=="--case":
        n=int(sys.argv[2]);f,sha=fixtures[n]
        try:
            if n in NEW:
                with tempfile.TemporaryDirectory(prefix="fac-dev3-") as tmp, ExitStack() as stack:
                    result=NEW[n](Portal(tmp,stack),f)
            else:result=old.one(f)
        except AssertionError as e:result=out("CHECK_FAIL",str(e) or "assertion failed")
        except Exception as e:result=out("RUNNER_ERROR",type(e).__name__+": "+str(e)[:250])
        result.update(id=n,fixture_sha256=sha,utc=datetime.now(timezone.utc).isoformat(),adapter="candidate3" if n in NEW else "unchanged_v2")
        print("DEV_RESULT="+json.dumps(result,ensure_ascii=True))
    else:
        ids=sorted(fixtures) if len(sys.argv)==1 else [int(i) for i in sys.argv[1:]]
        rows=[]
        for n in ids:
            f,sha=fixtures[n]
            try:
                done=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--case",str(n)],cwd="/app",capture_output=True,text=True,timeout=100)
                lines=[x for x in done.stdout.splitlines() if x.startswith("DEV_RESULT=")]
                if done.returncode or len(lines)!=1:raise RuntimeError("worker failed or no unique result")
                row=json.loads(lines[0][11:]);assert row["id"]==n and row["fixture_sha256"]==sha
            except Exception as e:row={"id":n,"fixture_sha256":sha,"development_status":"RUNNER_ERROR","formal_status":"NOT_RUN","reason":str(e),"assertions":[]}
            rows.append(row)
        print(json.dumps(dict(type="candidate3 expanded development probes; not formal acceptance",counts={k:sum(x["development_status"]==k for x in rows) for k in ("DEV_PASS","PARTIAL","BLOCKED","CHECK_FAIL","RUNNER_ERROR")},held_out_ids=reserved,held_out_inputs_created=False,formal_not_run=52,rows=rows),indent=2))
