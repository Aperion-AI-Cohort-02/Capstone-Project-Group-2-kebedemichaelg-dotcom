"""Actual Streamlit -> APIClient -> fictional invoice ledger walkthrough."""
import os
from pathlib import Path
from streamlit.testing.v1 import AppTest
from api_client import APIClient

HERE=Path(__file__).resolve().parent
def widget(at,kind,label):
    matches=[w for w in getattr(at,kind) if w.label==label]
    assert len(matches)==1,(kind,label,[w.label for w in getattr(at,kind)])
    return matches[0]
def click(at,label):
    widget(at,"button",label).click().run()
    assert not at.exception,[(r.value) for r in at.exception]
def setval(at,kind,label,v):widget(at,kind,label).set_value(v)
def app(username,key):
    api=APIClient();api.sign_in(username,os.environ[key])
    at=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=30)
    at.session_state["api"]=api;at.run()
    assert not at.exception
    click(at,"Offline vendor review and outbox");click(at,"Open offline invoice ledger")
    return at,api
def main():
    a,c=app("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
    setval(a,"selectbox","Matched invoice PDF","E2E-INVOICE")
    setval(a,"text_input","Reason for invoice registration","Synthetic exact source.")
    setval(a,"checkbox","I checked this exact fictional invoice source. Registration is not approval.",True)
    click(a,"Register invoice for review")
    after=c.offline_invoice_ledger();assert after["simulated_committed_cents"]==120000 and after["simulated_posted_cents"]==0
    assert len(after["invoices"])==1 and after["invoices"][0]["status"]=="pending_review",(after,[w.value for w in a.warning])
    setval(a,"text_input","Reason for invoice recommend","Verified fictional work and quote.")
    setval(a,"checkbox","I reviewed this exact invoice source and current evidence.",True)
    click(a,"Recommend exact invoice")
    row=c.offline_invoice_ledger()["invoices"][0];assert row["status"]=="recommended";key,rev=row["invoice_key"],row["revision"];c.close()
    m,api=app("manager","FACILITIES_MANAGER_PASSWORD")
    assert "Record simulated invoice posting" not in [w.label for w in m.button]
    setval(m,"text_input","Reason for invoice approve","Exact reviewed invoice approved.")
    setval(m,"checkbox","I reviewed this exact invoice source and current evidence.",True)
    click(m,"Approve exact invoice")
    state=api.offline_invoice_ledger();assert state["invoices"][0]["status"]=="approved_unposted" and state["simulated_posted_cents"]==0
    setval(m,"text_input","Reason for separate simulated posting","Explicit fictional accounting action.")
    setval(m,"checkbox","Confirm this exact invoice for simulated accounting only. No payment.",True)
    click(m,"Record simulated invoice posting")
    state=api.offline_invoice_ledger();row=state["invoices"][0]
    assert row["invoice_key"]==key and row["revision"]==rev and row["status"]=="simulated_posted"
    assert state["simulated_committed_cents"]==0 and state["simulated_posted_cents"]==120000 and state["external_actions"] is False
    anchor=api.offline_invoice_audit()
    setval(m,"number_input","Previously retained sequence",anchor["sequence"])
    setval(m,"text_input","Previously retained tail SHA256",anchor["tail_hash"])
    click(m,"Verify against retained checkpoint")
    assert any("Exact retained checkpoint matches" in s.value for s in m.success)
    api.close()
    print("PASS: actual screen -> API: register/recommend/approve/separate simulated post; 120000 cents moves commitment to simulated posting exactly once; audit checkpoint verified; no real payment.")
if __name__=="__main__": main()
