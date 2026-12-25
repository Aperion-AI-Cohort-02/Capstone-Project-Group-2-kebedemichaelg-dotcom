"""Actual employee draft submission, manager related report review, owner-private status."""
import os
from pathlib import Path
from streamlit.testing.v1 import AppTest
from api_client import APIClient,APIError
from test_offline_invoice_review_http import click,setval
HERE=Path(__file__).resolve().parent
def sign(name,key):
    api=APIClient();api.sign_in(name,os.environ[key]);return api
def show(api):
    at=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=35)
    at.session_state["api"]=api;at.run();assert not at.exception
    return at
def main():
    a=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
    b=sign("employee-b","FACILITIES_EMPLOYEE_B_PASSWORD")
    m=sign("manager","FACILITIES_MANAGER_PASSWORD")
    desc="Fictional Room 204 air handler needs an approved diagnostic visit in Building A."
    primary=a.submit_ticket("a","hvac","ahu-204",desc,request_id="a"*32)["id"]
    stored=desc+" Today."
    draft=b.save_chat_memory(0,[],stored,False)["revision"]
    screen=show(b)
    assert any(x.label=="Confirm and submit" for x in screen.button),[x.value for x in screen.text]
    # The UI can save the same draft again on a rerun; capture the exact revision at confirmation.
    reviewed=b.chat_memory()["revision"]
    click(screen,"Confirm and submit")
    rows=b.tickets();assert len(rows)==1 and rows[0]["relationship_review_pending"]
    secondary=rows[0]["id"]
    assert b.submit_ticket("a","hvac","ahu-204",stored,draft_revision=reviewed)["id"]==secondary
    assert len(b.tickets())==1
    manager=show(m);click(manager,"Review related reports")
    assert any(x.value=="Related ticket reports" for x in manager.header)
    setval(manager,"selectbox","Report needing review",secondary)
    setval(manager,"selectbox","Related existing work order",primary)
    setval(manager,"selectbox","Relationship decision","link_duplicate")
    setval(manager,"text_area","Reason for relationship decision","Reviewed the same fictional fault at the same asset.")
    setval(manager,"checkbox","I reviewed both exact reports and confirm this decision.",True)
    click(manager,"Record relationship decision")
    assert m.ticket(secondary)["duplicate_of"]==primary
    assert b.ticket(secondary)["linked_report"] and "duplicate_of" not in b.ticket(secondary)
    try:b.ticket(primary)
    except APIError as exc:assert exc.status==404
    else:raise AssertionError("Owner B accessed another report")
    rev=m.ticket(primary)["review"]["revision"]
    m.ticket_decision(primary,"approve",rev,"Fictional primary diagnostic approval.")
    notices=b.ticket_notices()
    assert any(n["ticket"]==secondary and n["status"]=="approved_diagnosis_pending" for n in notices)
    assert all(n["ticket"]==secondary for n in notices)
    assert m.metrics()["open_tickets"]==1
    a.close();b.close();m.close()
    print("PASS actual Streamlit employee draft confirmation and manager link review; exact replay one ticket, private requester update, one actionable primary.")
if __name__=="__main__":main()
