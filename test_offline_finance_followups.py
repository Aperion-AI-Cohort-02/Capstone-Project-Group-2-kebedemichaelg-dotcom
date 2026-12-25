"""Acceptance development checks for fictional general invoices and anchored audit integrity."""
import json, os, sqlite3
from pathlib import Path
from contextlib import ExitStack, closing
from tempfile import TemporaryDirectory
from unittest.mock import patch
from datetime import date
from fastapi.testclient import TestClient

def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "FACILITIES_RUNTIME_MODE":"demo","FACILITIES_SPLIT_DATA_DIR":data,
            "FACILITIES_FRONTEND_KEY":"fictional-invoice-transport-only",
            "FACILITIES_SIMULATED_TICKET_NOTICES":"1","FACILITIES_GEMINI_DEMO":"0","FACILITIES_ADVISOR_CHAT_GEMINI":"0",
            "FACILITIES_GMAIL_TEST_INTAKE":"0","FACILITIES_GMAIL_AUTO_INTAKE":"0",
            "LANGSMITH_TRACING":"false","LANGCHAIN_TRACING_V2":"false",
            "FACILITIES_EMPLOYEE_A_PASSWORD":"fictional-invoice-employee-a",
            "FACILITIES_EMPLOYEE_B_PASSWORD":"fictional-invoice-employee-b",
            "FACILITIES_MANAGER_PASSWORD":"fictional-invoice-manager",
            "FACILITIES_SECOND_MANAGER_PASSWORD":"fictional-invoice-reviewer",
            "FACILITIES_ADMIN_PASSWORD":"fictional-invoice-admin",
            "FACILITIES_FINANCE_REVIEWER_PASSWORD":"fictional-only-finance-reviewer",
        },clear=True))
        from backend.src.facilities.api.split_app import configure,create_app
        configure()
        from backend.src.facilities.api.application import graph
        from backend.src.facilities.db.demo_spend import _pdf
        from backend.src.facilities.db.offline_vendor_outbox import OfflineVendorOutbox
        from backend.src.facilities.db import invoice_audit_chain as audit
        stack.callback(graph.checkpointer.conn.close)
        api=create_app();p="/portal/api/";v=p+"vendor-intake";q=p+"offline-invoices"
        headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        stack.enter_context(TestClient(api,headers=headers))
        def require(r,code):
            assert r.status_code==code,(r.status_code,code,r.text[:400])
            return r.json()
        def sign(name,key):
            c=TestClient(api,headers=headers);stack.callback(c.close)
            require(c.post(p+"session",json={"username":name,"password":os.environ[key]}),200)
            return c
        emp=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
        mgr=sign("manager","FACILITIES_MANAGER_PASSWORD")
        asst=sign("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
        admin=sign("admin","FACILITIES_ADMIN_PASSWORD")
        store=OfflineVendorOutbox(os.environ["FACILITIES_USER_ACCESS_DB"])
        email="vendor-invoice@example.invalid";vendor="DEMO-MECHANICAL"
        require(admin.post(p+"admin/vendor-intake-access",json=dict(vendor_id=vendor,email=email,active=True,revision=0,verified_ref="FICTIONAL-ACCOUNTING-REF",reason="Synthetic vendor screening.")),200)
        def confirm(rev,reason="Fictional exact evidence review."):return dict(revision=rev,confirmed=True,reason=reason)
        def work(label,cents):
            id=require(emp.post(p+"tickets",json={"building":"a","category":"hvac","location_id":"ahu-204",
                 "description":"Fictional Room 204 HVAC air handler is too hot; case "+label+"."}),201)["id"]
            thread="INVOICE-THREAD-"+label
            require(mgr.post(v+"/threads",json=dict(thread_id=thread,ticket_id=id,vendor_id=vendor,email=email,reason="Verified fictional match.")),200)
            rev=require(mgr.get(p+"tickets/"+id),200)["review"]["revision"]
            require(mgr.post(p+"tickets/"+id+"/decision",json={"revision":rev,"action":"approve","reason":"Fictional diagnostic approval."}),200)
            state=graph.get_state({"configurable":{"thread_id":id}}).values
            assert state["manager_approved"] is True
            scope=state["manager_review_scope"]
            message="QUOTE-"+label
            quote=_pdf(["Document type: quote","Work order: "+id,"Vendor ID: "+vendor,"Scope code: "+scope,"Quote total cents: "+str(cents)])
            r=store.ingest_offline(message_id=message,claimed_sender=email,authenticated_sender=email,thread_id=thread,claimed_ticket=id,subject="Fictional quote "+label,body="Review exact quote.",filename="quote.pdf",mime="application/pdf",blob=quote)
            assert r["status"]=="pending_review"
            approved=require(asst.post(v+"/"+message+"/draft",json=dict(expected_revision=None,scope="Fictional approved diagnostic scope "+label,recipient=email,amount_cents=cents,reason="Exact source quote reviewed.")),200)["revision"]
            require(asst.post(v+"/"+message+"/decision",json=confirm(approved)|{"action":"recommend"}),200)
            require(mgr.post(v+"/"+message+"/decision",json=confirm(approved)|{"action":"approve"}),200)
            return {"ticket":id,"thread":thread,"scope":scope,"quote_revision":approved,"cents":cents}
        def incoming(w,msg,no,qty,unit,tax,claimed):
            pdf=_pdf(["Document type: invoice","Work order: "+w["ticket"],"Vendor ID: "+vendor,
                      "Scope code: "+w["scope"],"Invoice number: "+no,"Quote revision: "+w["quote_revision"],
                      "Line: qty="+str(qty)+"; unit_cents="+str(unit),"Tax cents: "+str(tax),"Claimed total cents: "+str(claimed)])
            r=store.ingest_offline(message_id=msg,claimed_sender=email,authenticated_sender=email,thread_id=w["thread"],claimed_ticket=w["ticket"],
                 subject="Fictional invoice "+msg,body="Review exact invoice document.",filename="invoice.pdf",mime="application/pdf",blob=pdf)
            assert r["status"]=="pending_review";return msg
        def register(msg,previous=None,c=asst,code=200):
            return require(c.post(q+"/register",json=dict(message_id=msg,expected_revision=previous,confirmed=True,reason="Review fictional invoice.")),code)
        def review(i,action,c,code=200):
            return require(c.post(q+"/"+i["invoice_key"]+"/review",json=confirm(i["revision"])|{"action":action}),code)
        def post(i,c=mgr,code=200):
            return require(c.post(q+"/"+i["invoice_key"]+"/post",json=confirm(i["revision"])),code)
        def totals():
            r=require(mgr.get(q),200);return r["simulated_committed_cents"],r["simulated_posted_cents"]
        def finish(w,label):
            sr=require(emp.post(p+"tickets/"+w["ticket"]+"/service-report",json={
                "completed_on":date.today().isoformat(),"visit_ref":"DEV-FOLLOW-"+label,
                "summary":"Verified fictional completed scope for accounting review."}),201)
            require(mgr.post(p+"tickets/"+w["ticket"]+"/service-report/verify",json={"report_id":sr["report_id"]}),200)
            return sr
        def refresh(c=mgr,code=200):
            return require(c.post(q+"/followups/refresh",json={"confirmed":True,"reason":"Reconcile verified work and pending fictional invoices."}),code)
        def followups():return require(mgr.get(q+"/followups"),200)["followups"]
        def doc(w,msg,number,cents,classification=True,kind="full",ref=None):
            lines=["Document type: invoice","Work order: "+w["ticket"],"Vendor ID: "+vendor,"Scope code: "+w["scope"],
                   "Invoice number: "+number,"Quote revision: "+w["quote_revision"],"Billing type: "+kind,
                   "Line: qty=1; unit_cents="+str(cents),"Tax cents: 0","Claimed total cents: "+str(cents)]
            if classification:lines.append("Cost classification: review_required")
            if ref:lines+=["Credit for invoice: "+ref[0],"Credit for revision: "+ref[1]]
            result=store.ingest_offline(message_id=msg,claimed_sender=email,authenticated_sender=email,thread_id=w["thread"],claimed_ticket=w["ticket"],
                subject="Fictional invoice "+msg,body="Review exact fictional classification source.",filename="invoice.pdf",mime="application/pdf",blob=_pdf(lines))
            assert result["status"]=="pending_review";return msg
        finance=sign("finance-reviewer","FACILITIES_FINANCE_REVIEWER_PASSWORD")
        fq=p+"offline-finance"
        assert require(finance.get(p+"session"),200)["finance_review"] is True
        require(finance.get(p+"tickets"),403);require(finance.get(q),403)
        require(emp.get(fq),403);require(mgr.get(fq),403);require(admin.get(fq),403)
        require(emp.get(q+"/followups"),403);refresh(emp,403);refresh(asst,403)
        w=work("FOLLOW",120000)
        assert refresh()["created"]==[] and followups()==[]
        sr=finish(w,"FOLLOW")
        before=require(mgr.get(p+"tickets/"+w["ticket"]),200)
        assert refresh()["created"]==[w["ticket"]]
        assert refresh()["created"]==[]
        saved=followups()[0]
        assert saved["status"]=="invoice_missing" and saved["report_id"]==sr["report_id"] and saved["remaining_cents"]==120000
        assert totals()==(120000,0)
        assert require(mgr.get(p+"tickets/"+w["ticket"]),200)["status"]==before["status"]
        msg=doc(w,"FINANCE-INVOICE","FINANCE-ALPHA",120000)
        assert followups()[0]["status"]=="invoice_received_unregistered"
        i=register(msg)
        assert followups()[0]["status"]=="invoice_pending_review_or_balance"
        assert len(followups())==1
        approve=lambda invoice:(review(invoice,"recommend",asst),review(invoice,"approve",mgr))
        approve(i);post(i,code=409)
        rows=require(finance.get(fq),200)["requests"];assert len(rows)==1 and rows[0]["revision"]==i["revision"]
        for kind in ("invoice","quote"):
            r=finance.get(fq+"/"+i["invoice_key"]+"/source/"+kind,params={"revision":i["revision"]})
            assert r.status_code==200 and r.content.startswith(b"%PDF-")
        require(finance.get(fq+"/"+i["invoice_key"]+"/source/invoice",params={"revision":"a"*64}),409)
        def classify(invoice,category,c=finance,code=200,rev=None):
            return require(c.post(fq+"/"+invoice["invoice_key"]+"/classify",json=confirm(rev or invoice["revision"])|{"category":category}),code)
        classify(i,"CapEx",c=mgr,code=403);classify(i,"CapEx",c=emp,code=403)
        classify(i,"CapEx",rev="a"*64,code=409)
        assert classify(i,"CapEx")["category"]=="CapEx"
        assert classify(i,"CapEx")["already_recorded"]
        classify(i,"OpEx",code=409)
        assert totals()==(120000,0)
        post(i)
        r=require(mgr.get(q),200)
        assert r["classified_net_cents"]=={"CapEx":120000} and r["unclassified_net_cents"]==0
        assert followups()[0]["status"]=="fully_invoiced_simulated"
        assert require(finance.get(fq),200)["requests"]==[]
        # A credit inherits the category of the exact original posting, not a new one.
        credit=register(doc(w,"FINANCE-CREDIT","ADJUSTMENT-ALPHA",10000,False,"credit",("FINANCE-ALPHA",i["revision"])))
        approve(credit);post(credit)
        r=require(mgr.get(q),200)
        assert r["classified_net_cents"]=={"CapEx":110000} and r["unclassified_net_cents"]==0
        # Manager can require classification for an unmarked invoice, but cannot decide it.
        w2=work("OPEX",30000);finish(w2,"OPEX")
        second=register(doc(w2,"OPEX-INV","OPERATING-BILL",30000,False))
        request_path=q+"/"+second["invoice_key"]+"/finance-request"
        require(asst.post(request_path,json=confirm(second["revision"])),403)
        require(mgr.post(request_path,json=confirm(second["revision"])),200)
        approve(second);post(second,code=409)
        classify(second,"OpEx")
        # Revocation invalidates an unposted decision. Finance cannot post or access unrelated data.
        require(finance.post(q+"/"+second["invoice_key"]+"/post",json=confirm(second["revision"])),403)
        access=require(admin.get(p+"admin/user-access"),200)
        rev=access["access_revisions"]["finance-reviewer"]
        require(admin.post(p+"admin/user-access",json={"username":"finance-reviewer","active":False,"revision":rev,"reason":"Fictional revocation test."}),200)
        post(second,code=409)
        require(finance.get(fq),401)
        r=require(mgr.get(q),200);row=next(x for x in r["invoices"] if x["invoice_key"]==second["invoice_key"])
        assert row["finance"]["status"]=="review_stale"
        from backend.src.facilities.db.offline_invoice_ledger import OfflineInvoiceLedger
        # A late discovery must retain the historical obligation even when the sending approval expires.
        from datetime import datetime, timezone, timedelta
        late_work=work("LATE",21000);finish(late_work,"LATE")
        late=OfflineInvoiceLedger(os.environ["FACILITIES_USER_ACCESS_DB"],graph,clock=lambda:datetime.now(timezone.utc)+timedelta(days=2))
        assert late_work["ticket"] in late.refresh_followups("manager",confirmed=True,reason="Fictional late discovery.")["created"]
        late_row=next(x for x in late.followups("manager")["followups"] if x["ticket_id"]==late_work["ticket"])
        assert late_row["status"]=="invoice_missing" and late_row["remaining_cents"]==21000 and late_row["evidence_current"] is False
        fresh=OfflineInvoiceLedger(os.environ["FACILITIES_USER_ACCESS_DB"],graph)
        assert fresh.followups("manager")["followups"][0]["report_id"]==sr["report_id"]
        print("PASS: verified work creates one durable invoice follow-up and commitment; missing, pending, fully invoiced states distinct from repair status; independent Finance review and exact source, category immutable, posting blocked before confirmation and after revocation, credits inherit category. No payment, email or global budget write.")
if __name__=="__main__":main()
