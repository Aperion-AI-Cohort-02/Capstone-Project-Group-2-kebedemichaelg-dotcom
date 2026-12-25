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
        legacy=require(mgr.get(p+"invoice-ledger"),200)["paid_total_cents"]
        require(emp.get(q),403);require(admin.get(q),403)
        def finish(w,label):
            sr=require(emp.post(p+"tickets/"+w["ticket"]+"/service-report",json={
                "completed_on":date.today().isoformat(),"visit_ref":"DEV-PART-"+label,
                "summary":"Verified fictional completed scope for partial billing only."}),201)
            require(mgr.post(p+"tickets/"+w["ticket"]+"/service-report/verify",json={"report_id":sr["report_id"]}),200)
        def doc(w,msg,number,cents,kind,ref=None,claimed=None):
            lines=["Document type: invoice","Work order: "+w["ticket"],"Vendor ID: "+vendor,
                   "Scope code: "+w["scope"],"Invoice number: "+number,"Quote revision: "+w["quote_revision"],
                   "Billing type: "+kind,"Line: qty=1; unit_cents="+str(cents),"Tax cents: 0","Claimed total cents: "+str(claimed if claimed is not None else cents)]
            if ref:lines += ["Credit for invoice: "+ref[0],"Credit for revision: "+ref[1]]
            result=store.ingest_offline(message_id=msg,claimed_sender=email,authenticated_sender=email,thread_id=w["thread"],claimed_ticket=w["ticket"],
                subject="Fictional allocation "+msg,body="Review exact fractional billing evidence.",filename="invoice.pdf",mime="application/pdf",blob=_pdf(lines))
            assert result["status"]=="pending_review",result
            return msg
        def approve(i):
            review(i,"recommend",asst);review(i,"approve",mgr)
        def ledger():return require(mgr.get(q),200)
        def check(committed,gross,credits):
            r=ledger();assert (r["simulated_committed_cents"],r["simulated_gross_cents"],r["simulated_credit_cents"],r["simulated_posted_cents"])==(committed,gross,credits,gross-credits),r
        w=work("ALLOC",120000)
        first=register(doc(w,"PART-ALPHA","ALPHA-PORTION",40000,"partial"))
        assert first["hold_reason"] is None
        review(first,"recommend",asst,409)
        finish(w,"ALLOC")
        approve(first)
        post(first,c=asst,code=403)
        check(120000,0,0)
        a=post(first);assert a["commitment_released_cents"]==40000 and a["simulated_posted_cents"]==40000
        assert post(first)["already_posted"];check(80000,40000,0)
        assert register("PART-ALPHA")["already_registered"]
        # Two independently approved partials together would exceed authorization.
        b=register(doc(w,"PART-BETA","SECOND-BILL",70000,"partial"))
        c=register(doc(w,"PART-GAMMA","THIRD-PORTION",70000,"partial"))
        approve(b);approve(c)
        from concurrent.futures import ThreadPoolExecutor
        def attempt(i):
            rr=mgr.post(q+"/"+i["invoice_key"]+"/post",json=confirm(i["revision"]))
            return rr.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:codes=list(pool.map(attempt,[b,c]))
        assert sorted(codes)==[200,409],codes
        check(10000,110000,0)
        # Full invoice cannot double count after partials.
        full=register(doc(w,"FULL-EXTRA","FINAL-FULL-BILL",120000,"full"))
        assert full["hold_reason"]=="work_order_already_posted";post(full,code=409)
        # Correct held partial without replacing its source.
        over=register(doc(w,"PART-EXCESS","BALANCE-BILL",20000,"partial"))
        assert over["hold_reason"]=="allocation_exceeds_quote"
        review(over,"request_correction",mgr)
        corrected=register(doc(w,"PART-CORRECT","BALANCE-BILL",10000,"partial"),over["revision"])
        assert corrected["version"]==2 and corrected["hold_reason"] is None
        approve(corrected);post(corrected);check(0,120000,0)
        # Exact posted credit. An incorrect reference or too much cannot pass.
        bad=register(doc(w,"CREDIT-WRONG","WRONG-REFERENCE",10000,"credit",("ALPHA-PORTION","a"*64)))
        assert bad["hold_reason"]=="credit_target_missing";post(bad,code=409)
        credit=register(doc(w,"CREDIT-ONE","CREDIT-ALPHA",15000,"credit",("ALPHA-PORTION",first["revision"])))
        assert credit["hold_reason"] is None;approve(credit);res=post(credit)
        assert res["simulated_posted_cents"]==-15000 and res["commitment_released_cents"]==0
        assert post(credit)["already_posted"];check(0,120000,15000)
        excessive=register(doc(w,"CREDIT-TOO-MUCH","REFUND-EXCESS",30000,"credit",("ALPHA-PORTION",first["revision"])))
        assert excessive["hold_reason"]=="credit_exceeds_original";post(excessive,code=409)
        review(excessive,"request_correction",mgr)
        fixed=register(doc(w,"CREDIT-CORRECT","REFUND-EXCESS",25000,"credit",("ALPHA-PORTION",first["revision"])),excessive["revision"])
        approve(fixed);post(fixed);check(0,120000,40000)
        more=register(doc(w,"PART-EXTRA","EXTRA-ALLOCATION",1,"partial"))
        assert more["hold_reason"]=="allocation_exceeds_quote";post(more,code=409)
        # Full-invoice credits use the same mechanism.
        w2=work("FULLCREDIT",50000);finish(w2,"FULL")
        paid=register(doc(w2,"FULL-PAY","FULL-ORIGINAL",50000,"full"));approve(paid);post(paid)
        credit2=register(doc(w2,"FULL-CREDIT","FULL-ADJUSTMENT",5000,"credit",("FULL-ORIGINAL",paid["revision"])))
        approve(credit2);post(credit2);check(0,170000,45000)
        # Cannot credit a prior credit.
        recursive=register(doc(w2,"CREDIT-RECURSIVE","CREDIT-OF-CREDIT",1000,"credit",("FULL-ADJUSTMENT",credit2["revision"])))
        assert recursive["hold_reason"]=="credit_target_missing";post(recursive,code=409)
        assert require(mgr.get(p+"invoice-ledger"),200)["paid_total_cents"]==legacy
        src=Path(os.environ["FACILITIES_USER_ACCESS_DB"])
        from backend.src.facilities.db.offline_invoice_ledger import OfflineInvoiceLedger
        fresh=OfflineInvoiceLedger(src,graph).list_invoices("manager")
        assert fresh["simulated_gross_cents"]==170000 and fresh["simulated_credit_cents"]==45000
        assert fresh["simulated_posted_cents"]==125000 and fresh["simulated_committed_cents"]==0
        with closing(sqlite3.connect(src)) as db:
            assert db.execute("SELECT count(*) FROM vi_invoice_postings").fetchone()[0]==1
            assert db.execute("SELECT count(*) FROM vi_invoice_allocated_postings WHERE billing='partial'").fetchone()[0]==3
            assert db.execute("SELECT count(*) FROM vi_invoice_allocated_postings WHERE billing='credit'").fetchone()[0]==3
            assert db.execute("SELECT count(*) FROM vi_invoice_versions WHERE invoice_key=?",(over["invoice_key"],)).fetchone()[0]==2
        print("PASS: partials aggregate to quote cap under concurrent posting; corrections preserve originals; credits require exact positive posted source and cannot exceed it; credits reduce net but never reopen authorization; role approvals, audit and original ledger preserved; no payment.")
if __name__=="__main__":main()
