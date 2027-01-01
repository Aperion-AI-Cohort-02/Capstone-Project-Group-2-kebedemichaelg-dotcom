"""Exact public allocation variants; one isolated DB per subprocess."""
import os,sys,json,sqlite3
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from tempfile import TemporaryDirectory
from contextlib import ExitStack,closing
from datetime import date
from run_dev_checks_v2 import Portal,PORTAL
from run_dev_checks_v4 import Vendor,I
def main(phase,x):
    with TemporaryDirectory(prefix="case36-") as td,ExitStack() as stack:
        p=Portal(td,stack);v=Vendor(p)
        cap=x["original_amount_cents"] if phase=="credit" else x["partial"]["matching_remaining_commitment_cents"] if phase=="partial" else x["correction"]["corrected_amount_cents"]
        ticket,thread=v.work("DEV36-"+phase)
        assert p.decision(ticket,p.manager,"approve",p.ticket(ticket,p.manager)["review"]["revision"]).status_code==200
        state=p.graph_state(ticket);scope=state["manager_review_scope"]
        msg="DEV36-QUOTE";pdf=v.pdf(["Document type: quote","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Quote total cents: "+str(cap)])
        assert v.store.ingest_offline(**v.env({"message_id":msg},ticket,thread,filename="quote.pdf",mime="application/pdf",blob=pdf))["status"]=="pending_review"
        qr=v.draft(msg,"Fictional diagnostic scope",cap)["revision"];v.approve(msg,qr)
        assert p.lifecycle(ticket,p.manager,"start",0).status_code==200
        sr=p.owner.post(p.path(ticket)+"/service-report",json=dict(completed_on=date.today().isoformat(),visit_ref="DEV36-SR",summary="Fictional authorized diagnostic work verified independently."));assert sr.status_code==201
        assert p.manager.post(p.path(ticket)+"/service-report/verify",json={"report_id":sr.json()["report_id"]}).status_code==200
        def register(mid,no,amount,kind,prev=None,ref=None):
            lines=["Document type: invoice","Work order: "+ticket,"Vendor ID: "+v.vendor,"Scope code: "+scope,"Invoice number: "+no,"Quote revision: "+qr,"Billing type: "+kind,"Line: qty=1; unit_cents="+str(amount),"Tax cents: 0","Claimed total cents: "+str(amount)]
            if ref:lines.extend(["Credit for invoice: "+ref[0],"Credit for revision: "+ref[1]])
            assert v.store.ingest_offline(**v.env({"message_id":mid},ticket,thread,filename="invoice.pdf",mime="application/pdf",blob=v.pdf(lines)))["status"]=="pending_review"
            resp=v.a.post(I+"/register",json=dict(message_id=mid,expected_revision=prev,confirmed=True,reason="Fictional review."));assert resp.status_code==200,resp.text
            return resp.json()
        def review(row,actor,action,expected=200):
            resp=actor.post(I+"/"+row["invoice_key"]+"/review",json=dict(revision=row["revision"],confirmed=True,reason="Fictional evidence review.",action=action));assert resp.status_code==expected,resp.text
        def post(row,expected=200):
            resp=p.manager.post(I+"/"+row["invoice_key"]+"/post",json=dict(revision=row["revision"],confirmed=True,reason="Fictional posting."));assert resp.status_code==expected,resp.text
            return resp.json()
        def approve(row):review(row,v.a,"recommend");review(row,p.manager,"approve")
        if phase=="credit":
            old=register(x["original"]+"-M",x["original"],cap,"full");approve(old);post(old)
            bad=register("DEV36-WRONG","DEV36-BAD",abs(x["credit"]["amount_cents"]),"credit",ref=(x["original"],"a"*64))
            assert bad["hold_reason"]=="credit_target_missing";post(bad,409)
            credit=register(x["credit"]["id"]+"-M",x["credit"]["id"],abs(x["credit"]["amount_cents"]),"credit",ref=(x["original"],old["revision"]))
            approve(credit);res=post(credit);assert res["simulated_posted_cents"]==x["credit"]["amount_cents"] and post(credit)["already_posted"]
            net=cap+x["credit"]["amount_cents"];remaining=0
        elif phase=="partial":
            row=register(x["partial"]["id"]+"-M",x["partial"]["id"],x["partial"]["amount_cents"],"partial");approve(row);post(row)
            net=x["partial"]["amount_cents"];remaining=cap-net
        else:
            old=register(x["original"]+"-M",x["original"],x["original_amount_cents"],"full")
            assert old["hold_reason"];post(old,409);review(old,p.manager,"request_correction")
            row=register(x["correction"]["id"],x["original"],cap,"full",old["revision"])
            assert row["version"]==2 and row["hold_reason"] is None
            approve(row);post(row)
            with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
                assert db.execute("SELECT claimed_cents FROM vi_invoice_versions WHERE revision=?",(old["revision"],)).fetchone()[0]==x["original_amount_cents"]
            net=cap;remaining=0
        totals=p.manager.get(I).json()
        assert totals["simulated_posted_cents"]==net and totals["simulated_committed_cents"]==remaining and p.ledger()["paid_total_cents"]==0
        print(json.dumps({"status":"PASS","phase":phase,"net_cents":net,"remaining_cents":remaining,"external_payments":0}))
if __name__=="__main__":main(sys.argv[1],json.loads(sys.argv[2]))
