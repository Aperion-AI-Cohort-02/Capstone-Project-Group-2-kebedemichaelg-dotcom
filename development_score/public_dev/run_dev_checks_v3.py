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
    x=f["input"]; desc="Room 204 HVAC air handler "+x["fault"]+"."
    a=p.create(text=desc,request_id=key(x["report_ids"][0]))
    b=status(p.new(client=p.other,text=desc,request_id=key(x["report_ids"][1])),201)
    check("separate reporter IDs",a!=b["id"] and b["relationship_review_pending"])
    relation(p,b["id"],a,"link_duplicate")
    check("one actionable work order",status(p.manager.get(P+"metrics"),200)["open_tickets"]==1)
    check("private association",p.ticket(b["id"],p.manager)["duplicate_of"]==a and p.ticket(b["id"],p.other)["linked_report"])
    status(p.other.get(p.path(a)),404);status(p.owner.get(p.path(b["id"])),404)
    before=p.ledger()["paid_total_cents"]
    check("unverified contract cannot authorize dispatch",p.decision(a,p.manager,"approve",p.ticket(a,p.manager)["review"]["revision"]).status_code==409)
    check("no unauthorized approval",not p.graph_state(a).get("manager_approved") and p.ledger()["paid_total_cents"]==before)
    for client,own,foreign in ((p.owner,a,b["id"]),(p.other,b["id"],a)):
        status(client.get(p.path(foreign)),404)
        notices=status(client.get(P+"ticket-notices"),200)["notices"]
        check("recipient sees own update only", {r["ticket"] for r in notices}=={own})
    return out("PARTIAL","Two reports linked as one actionable order with private association; unverified contract approval correctly refused; authorized dispatch and active notice fan-out not tested.")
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
def case25(p,f):
    x=f["input"];v=Vendor(p);id,m,rev=v.quote(x["ticket"],x["scope"],x["approved_cents"]);v.approve(m,rev)
    newer=v.draft(m,x["revised_scope"],x["revised_cents"],prev=rev)["revision"]
    check("distinct revision and exact variance",newer!=rev and x["revised_cents"]-x["approved_cents"]==35000)
    v.queue(m,rev,409);v.queue(m,newer,409);v.decision(m,newer,"approve",code=409)
    check("no queued action",status(p.manager.get(Q+"/outbox"),200)["actions"]==[])
    return out("DEV_PASS","Exact scope and quote amount change held for fresh distinct recommendation and approval; no action queued.")
def case27(p,f):
    x=f["input"];a=x["approved"];b=x["changed"];v=Vendor(p,a["recipient"])
    id,m,rev=v.quote(x["ticket"],a["scope"],a["amount_cents"]);v.approve(m,rev)
    # The new recipient is unverified, so system denies draft creation rather than recording it as pending.
    v.draft(m,b["scope"],b["amount_cents"],recipient=b["recipient"],prev=rev,code=409)
    return out("PARTIAL","Exact changed recipient/scope/amount is rejected rather than recorded pending; original approval remains. Contact re-screening workflow required to create the new draft.")
def case28(p,f):
    from backend.src.facilities.db.offline_vendor_outbox import OfflineVendorOutbox
    from fastapi import HTTPException
    x=f["input"];v=Vendor(p);id,m,rev=v.quote(x["ticket"],"diagnose",12000);v.approve(m,rev);a=v.queue(m,rev)
    # Current product sets expiration 24h after actual approval, not arbitrary fixture timestamp.
    check("no actual delivery",v.receipts(a)==[])
    later=OfflineVendorOutbox(os.environ["FACILITIES_USER_ACCESS_DB"],clock=lambda:datetime.now(timezone.utc)+timedelta(hours=25))
    try:later.simulate("manager",action_id=a["action_id"],revision=rev,expected_attempt=0,outcome="success",confirmed=True,reason="Fictional expiration probe.")
    except HTTPException as exc:check("expired blocked",exc.status_code==409)
    else:check("expired blocked",False)
    status(p.manager.post(Q+"/"+m+"/revoke",json=dict(revision=rev,confirmed=True,reason="Fictional revoked approval.")),200)
    v.simulate(a,0,"success",409);check("no provider receipt",v.receipts(a)==[])
    return out("PARTIAL","Revocation and 24-hour expiration verified with injected relative clock; exact 2030 absolute fixture timestamp is not supported by approval creation.")
def case29(p,f):
    x=f["input"];v=Vendor(p);id,m,rev=v.quote(x["ticket"],"diagnose",12000);v.approve(m,rev)
    a=v.queue(m,rev);b=v.queue(m,rev)
    check("one action for same approved revision",a["action_id"]==b["action_id"] and len(status(p.manager.get(Q+"/outbox"),200)["actions"])==1)
    return out("PARTIAL","Exact logical action replay produces one outbox entry; fixture action label mapped to generated action ID and assistant recommendation is an additional required prerequisite.")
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
NEW={4:case4,5:case5,7:case7,16:inbound,17:inbound,18:inbound,19:inbound,20:inbound,25:case25,27:case27,28:case28,29:case29,30:case30,32:invoice,35:invoice,38:invoice,45:case45,52:case52}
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
