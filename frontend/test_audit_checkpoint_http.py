"""Actual Streamlit-to-HTTP audit screen check with isolated fictional backend."""
import os
from pathlib import Path
from streamlit.testing.v1 import AppTest
from api_client import APIClient
from test_offline_invoice_review_http import click,setval
HERE=Path(__file__).resolve().parent
def user(name,key):
    api=APIClient();api.sign_in(name,os.environ[key]);return api
def show(api):
    at=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=35)
    at.session_state["api"]=api;at.run();assert not at.exception
    return at
def main():
    a=user("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
    m=user("manager","FACILITIES_MANAGER_PASSWORD")
    b=user("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
    ticket=a.submit_ticket("a","hvac","ahu-204","Fictional Room 204 air handler needs an approved diagnostic visit.",request_id="a"*32)["id"]
    rev=m.ticket(ticket)["review"]["revision"]
    m.ticket_decision(ticket,"approve",rev,"Fictional diagnostic approval.")
    m._call("POST","/portal/api/tickets/"+ticket+"/lifecycle",payload={"action":"start","revision":0,"confirmed":True,"reason":"Fictional original start."})
    assert not any(w.label=="Audit evidence and corrections" for w in show(a).button)
    review=show(b);click(review,"Audit evidence and corrections")
    setval(review,"selectbox","Ticket for audit correction",ticket)
    setval(review,"text_area","Proposed correction","Fictional clarification of initial diagnostic visit.")
    setval(review,"text_input","Fictional evidence reference","FICT-SCREEN-1")
    setval(review,"text_input","Reason for correction","Reviewed original fictional record.")
    setval(review,"checkbox","I reviewed the exact original event.",True)
    click(review,"Record correction proposal")
    assert b.audit_ticket(ticket)["corrections"][0]["outcome"] is None
    manager=show(m);click(manager,"Audit evidence and corrections")
    setval(manager,"selectbox","Ticket for audit correction",ticket)
    setval(manager,"text_input","Reason for correction decision","Independent fictional review.")
    setval(manager,"checkbox","I reviewed the original and exact proposed annotation.",True)
    click(manager,"Record independent correction decision")
    assert m.audit_ticket(ticket)["corrections"][0]["outcome"]=="annotation_only"
    assert len(m.audit_ticket(ticket)["events"])==1 and a.ticket(ticket)["status"]=="in_progress"
    click(manager,"Create audit checkpoint")
    exported=manager.session_state["audit_export"]
    setval(manager,"text_area","Previously retained checkpoint JSON",exported["manifest"])
    setval(manager,"text_input","Separately retained SHA-256",exported["sha256"])
    click(manager,"Verify retained audit")
    assert any("Previously retained rows verified" in w.value for w in manager.success)
    a.close();m.close();b.close()
    print("PASS: actual Streamlit independent correction annotation and retained audit verification; original lifecycle and ticket status unchanged.")
if __name__=="__main__":main()
