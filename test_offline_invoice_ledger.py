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
        w=work("DEV33",120000)
        msg=incoming(w,"INV-ORIGINAL","DEV33-INV",1,135000,0,135000)
        register(msg,c=emp,code=403);register(msg,c=mgr,code=403)
        original=register(msg);assert original["hold_reason"]=="quote_mismatch" and totals()==(120000,0)
        review(original,"recommend",asst,409);post(original,code=409)
        review(original,"request_correction",mgr)
        corrected_msg=incoming(w,"INV-CORRECTED","dev33 inv",1,120000,0,120000)
        register(corrected_msg,code=409)
        corrected=register(corrected_msg,original["revision"])
        assert corrected["version"]==2 and corrected["invoice_key"]==original["invoice_key"] and corrected["hold_reason"] is None
        assert register(corrected_msg)["already_registered"] is True
        # Unverified completion blocks recommendation and posting even with a matching amount.
        review(corrected,"recommend",asst,409);post(corrected,code=409)
        sr=require(emp.post(p+"tickets/"+w["ticket"]+"/service-report",json={
            "completed_on":date.today().isoformat(),"visit_ref":"FICTIONAL-DEV33-SR",
            "summary":"Completed the exact approved fictional diagnostic visit; no extra scope authorized."}),201)
        review(corrected,"recommend",asst,409)
        require(mgr.post(p+"tickets/"+w["ticket"]+"/service-report/verify",json={"report_id":sr["report_id"]}),200)
        review(original,"recommend",asst,409)
        review(corrected,"approve",mgr,409);review(corrected,"recommend",mgr,403)
        review(corrected,"recommend",asst);review(corrected,"approve",asst,403)
        post(corrected,code=409)
        review(corrected,"approve",mgr);assert totals()==(120000,0)
        posted=post(corrected);assert posted["simulated_posted_cents"]==120000 and posted["commitment_released_cents"]==120000
        assert totals()==(0,120000)
        assert post(corrected)["already_posted"] is True and totals()==(0,120000)
        near=register(incoming(w,"INV-NEAR","DEV33-INV-A",1,120000,0,120000))
        assert near["hold_reason"]=="work_order_already_posted";post(near,code=409);assert totals()==(0,120000)
        w2=work("DEV35",3300)
        arith=register(incoming(w2,"INV-ARITH","DEV35-INV",3,1000,300,3900))
        assert arith["hold_reason"]=="arithmetic_mismatch";review(arith,"recommend",asst,409)
        assert totals()==(3300,120000)
        # A near-number variant held before any simulated posting.
        near2=register(incoming(w2,"INV-ARITH-NEAR","DEV35-INV-A",3,1000,300,3300))
        assert near2["hold_reason"]=="near_duplicate";post(near2,code=409)
        original_state=require(mgr.get(q+"/audit"),200)
        assert original_state["status"]=="internal_chain_only" and original_state["sequence"]>=6
        anchor={"sequence":original_state["sequence"],"tail_hash":original_state["tail_hash"]}
        anchor_file=Path(data)/"independent-retained-invoice-checkpoint.json";anchor_file.write_text(json.dumps(anchor))
        check=require(mgr.post(q+"/audit/verify",json=anchor),200)
        assert check["status"]=="verified_against_checkpoint" and check["latest_checkpoint_matches"]
        require(emp.get(q+"/audit"),403)
        require(asst.get(q+"/audit"),403)
        # Copy only the new synthetic test DB. Original history stays intact.
        src=Path(os.environ["FACILITIES_USER_ACCESS_DB"])
        for change in ("middle","tail"):
            target=Path(data)/("audit-copy-"+change+".sqlite")
            with closing(sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True)) as a, closing(sqlite3.connect(target)) as b:
                a.backup(b)
            with closing(sqlite3.connect(target)) as b,b:
                assert audit.verify(b,(anchor["sequence"],anchor["tail_hash"]))["status"]=="verified_against_checkpoint"
                if change=="middle":
                    try:b.execute("UPDATE vi_invoice_audit_chain SET actor='tamper' WHERE seq=2")
                    except sqlite3.IntegrityError:pass
                    else:raise AssertionError("Append-only update was allowed.")
                    b.execute("DROP TRIGGER vi_invoice_audit_no_update")
                    b.execute("UPDATE vi_invoice_audit_chain SET actor='tamper' WHERE seq=2")
                else:
                    try:b.execute("DELETE FROM vi_invoice_audit_chain WHERE seq=?",(anchor["sequence"],))
                    except sqlite3.IntegrityError:pass
                    else:raise AssertionError("Append-only delete was allowed.")
                    b.execute("DROP TRIGGER vi_invoice_audit_no_delete")
                    b.execute("DELETE FROM vi_invoice_audit_chain WHERE seq=?",(anchor["sequence"],))
                assert audit.verify(b,(anchor["sequence"],anchor["tail_hash"]))["status"]=="integrity_failure"
        assert require(mgr.post(q+"/audit/verify",json=anchor),200)["latest_checkpoint_matches"]
        # A copied ledger row tampered after bypassing its trigger still fails the exact source check.
        target=Path(data)/"invoice-row-copy.sqlite"
        with closing(sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True)) as a, closing(sqlite3.connect(target)) as b:
            a.backup(b)
        with closing(sqlite3.connect(target)) as b,b:
            b.execute("DROP TRIGGER vi_invoice_versions_no_update")
            b.execute("UPDATE vi_invoice_versions SET quote_cents=9999 WHERE revision=?",(near2["revision"],))
        from backend.src.facilities.db.offline_invoice_ledger import OfflineInvoiceLedger
        altered=OfflineInvoiceLedger(target,graph)
        from fastapi import HTTPException
        try:
            altered.review("manager-2",invoice_key=near2["invoice_key"],revision=near2["revision"],action="recommend",confirmed=True,reason="Check altered copied row.")
        except HTTPException as exc:
            assert exc.status_code==409 and "integrity verification" in str(exc.detail)
        else:
            raise AssertionError("Tampered quote amount was accepted.")
        assert require(mgr.get(p+"invoice-ledger"),200)["paid_total_cents"]==legacy
        with closing(sqlite3.connect(src)) as db:
            assert db.execute("SELECT count(*) FROM vi_invoice_postings").fetchone()[0]==1
            assert db.execute("SELECT count(*) FROM vi_invoice_versions WHERE invoice_key=?",(original["invoice_key"],)).fetchone()[0]==2
        print(json.dumps({"status":"PASS","quote_variance_150_dollars_held":True,"exact_arithmetic_mismatch_held":True,
            "corrected_version_retains_original":True,"verified_service_required":True,"distinct_recommend_and_approve":True,
            "simulated_post_separate":True,"duplicate_and_near_match_held":True,"commitment_released_once":True,
            "actual_legacy_ledger_unchanged":True,"audit_chain_middle_and_missing_tail_detected":True,
            "independent_checkpoint_required":True,"tampered_invoice_row_rejected":True,"external_actions":False}))

if __name__=="__main__":
    main()
