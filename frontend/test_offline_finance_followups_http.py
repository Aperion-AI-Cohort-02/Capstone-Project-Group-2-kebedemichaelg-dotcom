"""Actual separate Finance sign-in and manager invoice follow-up walkthrough."""
import os
from pathlib import Path
from streamlit.testing.v1 import AppTest
from api_client import APIClient
from test_offline_invoice_review_http import app,click,setval
from test_offline_invoice_allocations_http import register_and_recommend
HERE=Path(__file__).resolve().parent

def main():
    m,mapi=app("manager","FACILITIES_MANAGER_PASSWORD")
    setval(m,"text_input","Reason for recording invoice follow-ups","Verified fictional work; reconcile pending invoice.")
    click(m,"Refresh verified work follow-ups")
    rows=mapi.offline_invoice_followups()
    assert len(rows)==1 and rows[0]["status"]=="invoice_received_unregistered" and rows[0]["remaining_cents"]==120000,rows
    a,api=app("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
    invoice=register_and_recommend(a,api,"E2E-INVOICE")
    m.run();setval(m,"selectbox","Invoice to inspect",invoice["invoice_key"]);m.run()
    setval(m,"text_input","Reason for invoice approve","Exact fictional invoice approval.")
    setval(m,"checkbox","I reviewed this exact invoice source and current evidence.",True)
    click(m,"Approve exact invoice")
    assert "Record simulated invoice posting" not in [b.label for b in m.button]
    assert mapi.offline_invoice_followups()[0]["status"]=="invoice_pending_review_or_balance"
    finance=APIClient();finance.sign_in("finance-reviewer",os.environ["FACILITIES_FINANCE_REVIEWER_PASSWORD"])
    f=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=30)
    f.session_state["api"]=finance;f.run()
    assert not f.exception and any(h.value=="Independent Finance classification" for h in f.header)
    assert "Offline vendor review and outbox" not in [b.label for b in f.button]
    click(f,"Load Finance invoice PDF")
    setval(f,"selectbox","Finance confirmed category","OpEx")
    setval(f,"text_area","Finance classification reason","Fictional operating expense reviewed by independent Finance.")
    setval(f,"checkbox","I reviewed the exact invoice and quote and confirm this classification.",True)
    click(f,"Record Finance category")
    assert finance.offline_finance_queue()==[]
    m.run()
    setval(m,"text_input","Reason for separate simulated posting","Separate fictional accounting posting.")
    setval(m,"checkbox","Confirm this exact invoice for simulated accounting only. No payment.",True)
    click(m,"Record simulated invoice posting")
    result=mapi.offline_invoice_ledger()
    assert result["classified_net_cents"]=={"OpEx":120000} and result["unclassified_net_cents"]==0 and result["simulated_committed_cents"]==0
    assert mapi.offline_invoice_followups()[0]["status"]=="fully_invoiced_simulated"
    api.close();mapi.close();finance.close()
    print("PASS actual Streamlit -> APIClient -> backend: verified work follow-up, received/unregistered then pending, independent Finance category, posting blocked until confirmed, OpEx simulated posting only; no payment.")
if __name__=="__main__":main()
