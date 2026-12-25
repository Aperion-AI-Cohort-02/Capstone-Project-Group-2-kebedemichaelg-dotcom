"""Actual Streamlit/APIClient partial and credit review against private fictional backend."""
from test_offline_invoice_review_http import app,click,setval

def register_and_recommend(at,api,message):
    setval(at,"selectbox","Matched invoice PDF",message)
    setval(at,"text_input","Reason for invoice registration","Fictional allocation source reviewed.")
    setval(at,"checkbox","I checked this exact fictional invoice source. Registration is not approval.",True)
    click(at,"Register invoice for review")
    row=next(r for r in api.offline_invoice_ledger()["invoices"] if r["message_id"]==message)
    assert row["status"]=="pending_review",row
    setval(at,"selectbox","Invoice to inspect",row["invoice_key"]);at.run()
    setval(at,"text_input","Reason for invoice recommend","Exact fictional work and amount.")
    setval(at,"checkbox","I reviewed this exact invoice source and current evidence.",True)
    click(at,"Recommend exact invoice")
    assert next(r for r in api.offline_invoice_ledger()["invoices"] if r["invoice_key"]==row["invoice_key"])["status"]=="recommended"
    return row

def approve_and_post(at,api,row):
    at.run()
    setval(at,"selectbox","Invoice to inspect",row["invoice_key"]);at.run()
    setval(at,"text_input","Reason for invoice approve","Exact reviewed allocation approved.")
    setval(at,"checkbox","I reviewed this exact invoice source and current evidence.",True)
    click(at,"Approve exact invoice")
    assert next(r for r in api.offline_invoice_ledger()["invoices"] if r["invoice_key"]==row["invoice_key"])["status"]=="approved_unposted"
    setval(at,"text_input","Reason for separate simulated posting","Separate fictional accounting action.")
    setval(at,"checkbox","Confirm this exact invoice for simulated accounting only. No payment.",True)
    click(at,"Record simulated invoice posting")
    assert next(r for r in api.offline_invoice_ledger()["invoices"] if r["invoice_key"]==row["invoice_key"])["status"]=="simulated_posted"

def main():
    a,api=app("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
    partial=register_and_recommend(a,api,"E2E-INVOICE")
    assert partial["billing"]=="partial" and partial["claimed_cents"]==40000 and partial["remaining_authorized_cents"]==120000
    m,mapi=app("manager","FACILITIES_MANAGER_PASSWORD")
    approve_and_post(m,mapi,partial)
    after=mapi.offline_invoice_ledger()
    assert (after["simulated_committed_cents"],after["simulated_gross_cents"],after["simulated_credit_cents"],after["simulated_posted_cents"])==(80000,40000,0,40000)
    a.run()
    credit=register_and_recommend(a,api,"E2E-CREDIT")
    assert credit["billing"]=="credit" and credit["credit_revision"]==partial["revision"] and credit["claimed_cents"]==10000
    approve_and_post(m,mapi,credit)
    after=mapi.offline_invoice_ledger()
    assert (after["simulated_committed_cents"],after["simulated_gross_cents"],after["simulated_credit_cents"],after["simulated_posted_cents"])==(80000,40000,10000,30000)
    assert any("Gross invoiced" in x.value and "Credits" in x.value for x in m.caption)
    api.close();mapi.close()
    print("PASS actual Streamlit -> APIClient -> backend: partial 40000, credit 10000, net 30000, open commitment 80000; separate recommendation/approval/post; no payment.")
if __name__=="__main__":main()
