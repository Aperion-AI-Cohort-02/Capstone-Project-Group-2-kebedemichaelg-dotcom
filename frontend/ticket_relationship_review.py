"""Manager-only relationship review; no automatic merge or external dispatch."""
import streamlit as st
from api_client import APIError

def relationship_page(api):
    st.header("Related ticket reports")
    st.caption("Review both reports. Linking duplicates keeps each requester and their own ticket ID. Recurrences retain separate work orders.")
    if msg:=st.session_state.pop("relationship_notice",None):st.success(msg)
    result=api.ticket_relationships()
    rows={r["secondary"]["id"]:r for r in result["reviews"]}
    if not rows:
        st.info("No related reports need review.")
        return
    selected=st.selectbox("Report needing review",list(rows))
    row=rows[selected]
    child=row["secondary"]
    st.text(child["id"]+" | "+child["location"]+" | "+child["status"])
    st.text(child["description"])
    candidates={r["id"]:r for r in row["candidates"]}
    if candidates:
        primary=st.selectbox("Related existing work order",list(candidates),format_func=lambda k:k+" | "+str(candidates[k]["status"]))
        st.text(candidates[primary]["description"])
    else:primary=None
    if result.get("viewer_duty")!="approve":
        st.info("Facilities Manager approval is required to record the relationship.")
        return
    with st.form("relationship-"+row["review_revision"]):
        action=st.selectbox("Relationship decision",["keep_separate","link_duplicate","link_recurrence"] if primary else ["keep_separate"],
                            format_func=lambda x:{"keep_separate":"Keep as separate work order","link_duplicate":"Link duplicate to primary work order","link_recurrence":"Link as a new recurrence"}[x])
        reason=st.text_area("Reason for relationship decision",max_chars=500)
        checked=st.checkbox("I reviewed both exact reports and confirm this decision.")
        submit=st.form_submit_button("Record relationship decision")
    if submit:
        if not checked or len(reason.strip())<3:st.warning("Confirm both reports and enter a reason.")
        else:
            try:api.ticket_relationship_decision(dict(secondary=selected,primary_ticket=primary if action!="keep_separate" else None,
                      action=action,review_revision=row["review_revision"],confirmed=True,reason=reason.strip()))
            except APIError as exc:st.warning(str(exc))
            else:
                st.session_state["relationship_notice"]="Relationship recorded. No external work dispatch."
                st.rerun()
