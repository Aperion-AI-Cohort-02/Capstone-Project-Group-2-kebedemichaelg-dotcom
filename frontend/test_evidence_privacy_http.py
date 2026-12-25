"""Actual Streamlit -> APIClient -> isolated FastAPI vendor review walkthrough.
Run only against an isolated synthetic backend with the E2E fixture already loaded.
"""
import os
from pathlib import Path
from streamlit.testing.v1 import AppTest
from api_client import APIClient

HERE=Path(__file__).resolve().parent

def widget(at,kind,label):
    found=[w for w in getattr(at,kind) if w.label==label]
    assert len(found)==1,(kind,label,[w.label for w in getattr(at,kind)])
    return found[0]

def button(at,label):
    widget(at,"button",label).click().run()
    assert not at.exception,[(e.value) for e in at.exception]

def value(at,kind,label,new):
    widget(at,kind,label).set_value(new)

def app(username,env):
    client=APIClient()
    client.sign_in(username,os.environ[env])
    at=AppTest.from_file(str(HERE/"streamlit_app.py"),default_timeout=30)
    at.session_state["api"]=client
    at.run()
    assert not at.exception
    return at,client

def main():
    # Real role access, no mocked API.
    admin,a=app("admin","FACILITIES_ADMIN_PASSWORD")
    button(admin,"Manage verified offline vendor contacts")
    value(admin,"text_input","Verified fictional work email","screen-verified@example.invalid")
    value(admin,"text_input","Independent verification reference","FICTIONAL-SCREEN-REF")
    value(admin,"text_input","Reason for granting offline access","Synthetic screen check")
    value(admin,"checkbox","Screening and address verification are recorded. No live email.",True)
    button(admin,"Grant offline vendor intake access")
    assert any(c["email"]=="screen-verified@example.invalid" for c in a.offline_vendor_contacts())
    a.close()
    emp,e=app("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
    assert "Offline vendor review and outbox" not in [w.label for w in emp.button]
    e.close()
    assist,b=app("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
    button(assist,"Offline vendor review and outbox")
    assert "Record exact-version approval" not in [w.label for w in assist.button]
    assert any("Ticket photos stay internal" in c.value for c in assist.caption)
    canary="FICTIONAL-SCREEN-PRIVACY-CANARY"
    value(assist,"text_area","Reviewed scope","Fictional inspection password: "+canary)
    value(assist,"text_input","Reviewed amount (USD)","120.00")
    value(assist,"text_input","Reason for this exact review version","Reviewed fictional source")
    value(assist,"checkbox","I reviewed the source document; this is not approval or dispatch.",True)
    button(assist,"Save new review version")
    assert any("Remove private information" in w.value for w in assist.warning)
    assert all(canary not in w.value for w in assist.warning)
    row=next(r for r in b.offline_vendor_messages()["messages"] if r["message_id"]=="E2E-OUTBOX-DOC")
    assert row["draft"] is None
    value(assist,"text_area","Reviewed scope","Fictional inspect air handler")
    value(assist,"text_input","Reviewed amount (USD)","120.00")
    value(assist,"text_input","Reason for this exact review version","Reviewed exact fictional source")
    value(assist,"checkbox","I reviewed the source document; this is not approval or dispatch.",True)
    button(assist,"Save new review version")
    after=next(r for r in b.offline_vendor_messages()["messages"] if r["message_id"]=="E2E-OUTBOX-DOC")
    assert after["decision_status"]=="pending" and after["draft"],(after["decision_status"],[w.value for w in assist.warning])
    value(assist,"text_input","Reason for this recommend","Recommend exact fictional version")
    value(assist,"checkbox","I reviewed the exact source, scope, amount and recipient.",True)
    button(assist,"Record exact-version recommendation")
    row=next(r for r in b.offline_vendor_messages()["messages"] if r["message_id"]=="E2E-OUTBOX-DOC")
    assert row["decision_status"]=="recommended" and row["draft"]["amount_cents"]==12000
    rev=row["draft"]["revision"];b.close()
    mgr,c=app("manager","FACILITIES_MANAGER_PASSWORD")
    button(mgr,"Offline vendor review and outbox")
    value(mgr,"text_input","Reason for this approve","Approved exact fictional source")
    value(mgr,"checkbox","I reviewed the exact source, scope, amount and recipient.",True)
    button(mgr,"Record exact-version approval")
    assert c.offline_vendor_outbox()==[]
    value(mgr,"text_input","Reason for queuing simulated notice","Separate queue action")
    value(mgr,"checkbox","Queue only this exact approved version. No live delivery.",True)
    button(mgr,"Queue simulated notice")
    row=c.offline_vendor_outbox()[0];assert row["revision"]==rev and row["status"]=="queued" and row["attempt"]==0
    ident=row["action_id"]
    value(mgr,"selectbox","Offline test provider outcome","timeout_not_delivered")
    value(mgr,"text_input","Reason for this simulated attempt","Test timeout before delivery")
    value(mgr,"checkbox","I confirm a simulated attempt only. No real delivery.",True)
    button(mgr,"Run simulated delivery")
    assert c.offline_vendor_outbox()[0]["status"]=="delivery_unknown"
    assert "Run simulated delivery" not in [w.label for w in mgr.button]
    value(mgr,"text_input","Reason for reconciling this attempt","Read fictional receipt")
    value(mgr,"checkbox","Read the simulated provider receipt. Do not retry.",True)
    button(mgr,"Reconcile simulated receipt")
    assert c.offline_vendor_outbox()[0]["status"]=="confirmed_not_delivered"
    value(mgr,"text_input","Reason for this simulated attempt","Retry only verified not delivered")
    value(mgr,"checkbox","I confirm a simulated attempt only. No real delivery.",True)
    button(mgr,"Run simulated delivery")
    row=c.offline_vendor_outbox()[0]
    assert row["action_id"]==ident and row["revision"]==rev and row["status"]=="simulated_delivered" and row["attempt"]==2
    assert row["external_actions"] is False
    c.close()
    print("PASS: actual Streamlit screen to isolated FastAPI: verified admin contact, employee isolation, assistant draft/recommend, manager approve and separate queue, unknown receipt reconcile then explicit retry; exact one logical simulated action; no real delivery.")

if __name__=="__main__":
    main()
