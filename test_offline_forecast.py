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
        from datetime import datetime,timezone,timedelta
        from backend.src.facilities.reporting.forecast import estimate_from_records,shift_month,collect_forecast
        from backend.src.facilities.db.offline_invoice_ledger import OfflineInvoiceLedger
        from backend.src.facilities.db import offline_vendor_intake as vi,offline_vendor_outbox as vo,invoice_audit_chain as chain
        import invoice_ledger
        from backend.src.facilities.agents import chat_coordinator
        fp=q+"/forecast"
        def forecast(c=mgr,category="all",months=3,code=200):
            return require(c.get(fp,params={"category":category,"months":months}),code)
        require(emp.get(fp),403);require(admin.get(fp),403);forecast(months=2,code=422)
        today=datetime.now(timezone.utc).date()
        assert forecast()["status"]=="insufficient_history"
        with patch.object(chat_coordinator,"interpret_manager_intent",side_effect=AssertionError("Forecast must be deterministic")):
            reply=require(mgr.post(p+"chat",json={"message":"Forecast HVAC costs for the next three months","use_gemini":True}),200)
        assert "can't give a reliable spending forecast" in reply["reply"] and reply["forecast"]["scenario_cents"] is None
        # Test-only clock drives complete fictional historical document/report/posting evidence.
        clock=[datetime.combine(shift_month(today,-6).replace(day=15),datetime.min.time(),timezone.utc)]
        class Frozen(datetime):
            @classmethod
            def now(cls,tz=None):return clock[0].astimezone(tz) if tz else clock[0].replace(tzinfo=None)
        for m in (vi,vo,chain,invoice_ledger):
            stack.enter_context(patch.object(m,"datetime",Frozen))
        def finish(w,label):
            sr=require(emp.post(p+"tickets/"+w["ticket"]+"/service-report",json={
                "completed_on":clock[0].date().isoformat(),"visit_ref":"FORECAST-"+label,
                "summary":"Fictional verified work for a controlled historical scenario."}),201)
            require(mgr.post(p+"tickets/"+w["ticket"]+"/service-report/verify",json={"report_id":sr["report_id"]}),200)
        def approve_post(i):
            review(i,"recommend",asst);review(i,"approve",mgr);post(i)
        positive=[]
        amounts=[10000,20000,30000,40000,50000,600000]
        for n,amount in enumerate(amounts):
            month=shift_month(today,-6+n)
            clock[0]=datetime.combine(month.replace(day=15),datetime.min.time(),timezone.utc)
            w=work("FC"+str(n),amount)
            finish(w,str(n))
            i=register(incoming(w,"FORECAST-INVOICE-"+str(n),"FC"+str(n)+"-BILL",1,amount,0,amount))
            approve_post(i)
            positive.append((w,i))
            if n==0:
                result=forecast();assert result["status"]=="insufficient_history" and result["scenario_cents"] is None,result
                assert result["work_order_count"]==1 and sum(r["net_cents"] is not None for r in result["observed_months"])==1
        # Credits reduce the month in which recorded; do not reopen the authorization.
        clock[0]=datetime.combine(shift_month(today,-1).replace(day=16),datetime.min.time(),timezone.utc)
        w,orig=positive[-1]
        pdf=_pdf(["Document type: invoice","Work order: "+w["ticket"],"Vendor ID: "+vendor,"Scope code: "+w["scope"],
                  "Invoice number: CREDIT-LARGE","Quote revision: "+w["quote_revision"], "Billing type: credit",
                  "Credit for invoice: FC5-BILL","Credit for revision: "+orig["revision"],
                  "Line: qty=1; unit_cents=500000","Tax cents: 0","Claimed total cents: 500000"])
        # Both approval and credit posting are within the demo's 24h window.
        clock[0]=datetime.combine(shift_month(today,-1).replace(day=15),datetime.min.time(),timezone.utc)+timedelta(hours=1)
        result=store.ingest_offline(message_id="FORECAST-CREDIT",claimed_sender=email,authenticated_sender=email,thread_id=w["thread"],claimed_ticket=w["ticket"],
            subject="Fictional credit",body="Exact previous invoice credit.",filename="credit.pdf",mime="application/pdf",blob=pdf)
        assert result["status"]=="pending_review"
        approve_post(register("FORECAST-CREDIT"))
        # Current-month accrual is not input history; approved balance is separate.
        clock[0]=datetime.combine(today,datetime.min.time(),timezone.utc)
        curr=work("FC-CURRENT",40000);finish(curr,"CURRENT")
        assert require(mgr.post(q+"/followups/refresh",json={"confirmed":True,"reason":"Current fictional approved outstanding work."}),200)["created"]
        before=require(mgr.get(p+"tickets"),200)
        anchor=require(mgr.get(q+"/audit"),200)
        output=forecast(category="hvac")
        assert output["status"]=="illustrative_scenario",output
        assert [r["net_cents"] for r in output["observed_months"]]==[10000,20000,30000,40000,50000,100000],output
        assert output["scenario_cents"]==105000 and output["median_monthly_cents"]==35000
        assert output["known_open_commitment_cents"]==40000 and not output["commitments_added_to_estimate"]
        assert output["observed_low_scenario_cents"]==30000 and output["observed_high_scenario_cents"]==300000
        other=forecast(category="elevator");assert other["status"]=="insufficient_history" and other["scenario_cents"] is None
        with patch.object(chat_coordinator,"interpret_manager_intent",side_effect=AssertionError("Forecast must not call model")):
            reply=require(mgr.post(p+"chat",json={"message":"Forecast HVAC costs for the coming quarter","use_gemini":True}),200)
        assert reply["forecast"]["scenario_cents"]==105000 and reply["source"]=="records" and "not added" in reply["reply"]
        assert require(mgr.get(p+"tickets"),200)==before and require(mgr.get(q+"/audit"),200)==anchor
        # Verify a copied postings row whose audit stayed intact cannot enter a forecast.
        src=Path(os.environ["FACILITIES_USER_ACCESS_DB"]);target=Path(data)/"forecast-tampered.sqlite"
        with closing(sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True)) as a,closing(sqlite3.connect(target)) as b:a.backup(b)
        with closing(sqlite3.connect(target)) as db,db:
            db.execute("DROP TRIGGER vi_invoice_postings_no_update")
            db.execute("UPDATE vi_invoice_postings SET cents=cents+1 WHERE revision=?",(positive[0][1]["revision"],))
        altered=collect_forecast(OfflineInvoiceLedger(target,graph),"manager",months=3,today=today)
        assert altered["status"]=="evidence_unavailable" and altered["scenario_cents"] is None and altered["known_open_commitment_cents"] is None
        # Mathematical edge cases independent of source fixture.
        sparse=[{"date":shift_month(today,-1),"cents":900000,"ticket_id":"one"}]
        assert estimate_from_records(sparse,today=today,months=3,commitments=0)["scenario_cents"] is None
        print("PASS: one unusual bill and missing months refuse estimate; six verified positive months yield exact median scenario; credits included, future commitment separate, category filters, model bypass, read-only ticket/audit, altered posting rejected.")
if __name__=="__main__":main()
