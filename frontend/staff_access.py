"""Standalone staff workflow. HR demo does not connect to a real HR system."""
import streamlit as st
from api_client import APIError

def access_request_page(client, role):
    st.header("Staff access requests")
    snapshot = client.access_requests()
    if not snapshot["enabled"]:
        st.info("HR workflow is not configured. Provision a fictional HR reviewer for the demo.")
        return
    st.caption("Fictional HR workflow: manager requests, HR confirms, administrator executes. No live HR integration.")
    if role=="manager":
        with st.form("new_access_request",clear_on_submit=True):
            username=st.text_input("Staff username",max_chars=50)
            action=st.selectbox("Request type",["onboard","change_role","offboard","restore"])
            desired=st.selectbox("Requested role (for onboarding or role change)",["employee","manager"])
            reason=st.text_input("Business reason",max_chars=250)
            submitted=st.form_submit_button("Submit request to HR")
        if submitted:
            try:
                client.request_access({"username":username.strip().lower(),"action":action,
                    "role":desired if action in ("onboard","change_role") else None,"reason":reason.strip()})
                st.success("Submitted for HR review.")
                snapshot=client.access_requests()
            except APIError as exc:
                st.error(str(exc))
    rows=snapshot["requests"]
    if not rows:
        st.info("No staff access requests.")
        return
    st.dataframe(rows,hide_index=True)
    pending=[row for row in rows if row["state"]==("pending_hr" if role=="hr" else "pending_admin")]
    if role not in ("hr","admin") or not pending:
        return
    selected=st.selectbox("Request to review",pending,format_func=lambda r:f"#{r['id']} {r['action']} {r['username']}")
    with st.form("staff_request_decision",clear_on_submit=True):
        approve=st.radio("Decision",["Approve","Reject"],horizontal=True)=="Approve"
        reason=st.text_input("Verified reason",max_chars=250)
        submit=st.form_submit_button("Record decision")
    if submit:
        try:
            result=client.decide_access(selected["id"],role,approve,reason.strip())
            st.success(f"Recorded: {result['state']}")
            if result.get("setup_code"):
                st.caption("One-time code, expires in one hour. Share privately after confirming identity. Nothing is emailed.")
                st.code(result["setup_code"],language=None)
        except APIError as exc:
            st.error(str(exc))

def audit_and_recovery(client, access):
    st.subheader("Credential recovery")
    eligible=[row["username"] for row in access["users"] if row["active"] and row["role"] in ("employee","manager","hr")]
    if eligible:
        with st.form("credential_recovery",clear_on_submit=True):
            username=st.selectbox("Verified staff account",eligible)
            reason=st.text_input("Identity verification reason",max_chars=250)
            go=st.form_submit_button("Issue one-time recovery code")
        if go:
            try:
                result=client.issue_recovery(username,access["access_revisions"][username],reason.strip())
                st.caption("Share privately with the verified user. Expires in 15 minutes; no message sent.")
                st.code(result["code"],language=None)
            except APIError as exc:
                st.error(str(exc))
    st.subheader("Access audit history")
    events=client.access_audit()
    if events: st.dataframe(events,hide_index=True)
    else: st.info("No recorded access changes.")
