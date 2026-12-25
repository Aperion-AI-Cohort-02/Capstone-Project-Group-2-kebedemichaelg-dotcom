"""Actual Streamlit/APIClient fictional schedule walkthrough."""
import os
from datetime import date
from test_offline_invoice_review_http import widget,click,setval
from pathlib import Path
from streamlit.testing.v1 import AppTest
from api_client import APIClient
HERE=Path(__file__).resolve().parent
def app(username,key):
    api=APIClient();api.sign_in(username,os.environ[key])
    at=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=30)
    at.session_state["api"]=api;at.run()
    assert not at.exception
    click(at,"Offline vendor review and outbox");click(at,"Open offline maintenance scheduling")
    return at,api
def main():
    m,api=app("manager","FACILITIES_MANAGER_PASSWORD")
    setval(m,"selectbox","Schedule agreement","DEMO-SPRINKLER-2026")
    setval(m,"text_input","Reason for occurrence registration","Reviewed fictional inspection clause and due date.")
    setval(m,"checkbox","I reviewed the exact contract clause and this due date.",True)
    click(m,"Register scheduled occurrence")
    rows=api.offline_schedule()["jobs"];assert len(rows)==1,(rows,[w.value for w in m.warning])
    key=rows[0]["id"]
    setval(m,"text_input","Reason for internal reminder","Fictional visit not confirmed.")
    click(m,"Prepare internal reminder")
    assert api.offline_schedule()["jobs"][0]["reminders"][0]["status"]=="prepared"
    a,assistant=app("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
    setval(a,"date_input","Proposed fictional appointment",date(2027,1,15))
    setval(a,"text_input","Fictional appointment evidence reference","FICTIONAL-VENDOR-PROPOSAL")
    setval(a,"text_input","Reason for scheduling decision","Propose the reviewed visit date.")
    setval(a,"checkbox","Confirm this exact fictional scheduling decision.",True)
    click(a,"Record scheduling decision")
    row=assistant.offline_schedule()["jobs"][0]
    assert row["status"]=="proposed" and row["reminders"][0]["status"]=="held_stale"
    assistant.close();m.run()
    setval(m,"selectbox","Appointment decision","confirm")
    setval(m,"text_input","Fictional appointment evidence reference","FICTIONAL-PARTY-CONFIRMATION")
    setval(m,"text_input","Reason for scheduling decision","Both fictional parties confirmed exact proposal.")
    setval(m,"checkbox","Confirm this exact fictional scheduling decision.",True)
    click(m,"Record scheduling decision")
    row=api.offline_schedule()["jobs"][0]
    assert row["id"]==key and row["status"]=="confirmed" and row["appointment"]=="2027-01-15"
    assert "Prepare internal reminder" not in [b.label for b in m.button]
    api.close()
    print("PASS actual Streamlit -> APIClient -> backend: register, reminder, assistant proposal, manager confirmation; stale reminder held; no email or calendar booking.")
if __name__=="__main__":main()
