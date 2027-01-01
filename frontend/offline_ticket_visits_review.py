"""Work-order visit proposal and confirmation panel. No actual calendar connector."""
import streamlit as st
from api_client import APIError
from offline_vendor_review import _submit

def render_ticket_visits(api,ticket,role):
    ticket_id=ticket["id"]
    with st.expander("Vendor visit appointments (fictional)"):
        st.caption("A proposal is not a booking. A simulated confirmed visit is not authorization for repair, dispatch or payment.")
        try:
            view=api.ticket_visits(ticket_id)
        except APIError as exc:
            if exc.status==401:raise
            st.caption("Visit review is unavailable for this ticket.")
            return
        rows=view["visits"]
        if rows:st.dataframe(rows,hide_index=True)
        else:st.caption("No proposed appointment.")
        if role!="manager" or ticket.get("linked_report") or ticket.get("relationship_review_pending") or ticket.get("approval_recovery_pending") or ticket.get("status") in {"closed","rejected","completed","work_verified"}:return
        if not st.checkbox("Open explicit visit review",key=f"visit-review-{ticket_id}"):return
        try:
            queue=api.offline_vendor_messages()
        except APIError as exc:
            if exc.status==401:raise
            st.warning("Verified vendor evidence is unavailable.")
            return
        messages={m["message_id"]:m for m in queue["messages"] if m.get("ticket_id")==ticket_id and m["status"]=="pending_review"}
        current=rows[-1] if rows else None
        key=f"visit-{ticket_id}"
        duty=queue.get("viewer_duty")
        if duty=="recommend" and messages:
            selected=st.selectbox("Matched fictional vendor message",list(messages),key=key+"-source")
            st.text(messages[selected].get("body") or "")
            with st.form(key+"-propose"):
                start=st.text_input("Exact proposed timestamp (include time zone)",placeholder="2027-01-15T10:00:00-05:00")
                priced=st.checkbox("Proposal includes reviewed scope and quoted amount")
                scope=st.text_input("Exact scope (if priced)")
                cents=st.number_input("Exact quoted amount in cents (if priced)",min_value=0,max_value=1_000_000_000,step=1)
                reason=st.text_input("Reason")
                confirmed=st.checkbox("I reviewed the exact vendor message and propose only this time.")
                submit=st.form_submit_button("Record tentative visit")
            if submit:
                if confirmed and start and len(reason.strip())>=3 and (not priced or scope.strip()):
                    _submit(lambda:api.propose_ticket_visit(ticket_id,dict(message_id=selected,expected_revision=current["revision"] if current else 0,start_at=start,scope=scope if priced else None,amount_cents=int(cents) if priced else None,confirmed=True,reason=reason)),"Proposed visit recorded. Not booked.")
                else:st.warning("Review the source, enter valid fields and confirm.")
        elif duty=="approve" and current and current["status"]=="proposed":
            approved={m["draft"]["revision"]:m for m in messages.values() if m.get("draft") and m.get("decision_status")=="approved_record_only" and m["draft"]["scope"]==current.get("scope") and m["draft"]["amount_cents"]==current.get("amount_cents")}
            if current.get("scope") is not None and not approved:
                st.warning("Fresh matching quote approval required. No appointment can be confirmed.")
                return
            approval=st.selectbox("Exact approved quote revision",list(approved),key=key+"-approval") if current.get("scope") is not None else None
            with st.form(key+"-confirm"):
                st.write("Proposed time: "+current["start_at"])
                reason=st.text_input("Confirmation reason")
                checked=st.checkbox("Confirm this exact simulated appointment; no external booking or spending.")
                submit=st.form_submit_button("Confirm simulated visit")
            if submit:
                if checked and len(reason.strip())>=3:
                    _submit(lambda:api.confirm_ticket_visit(ticket_id,dict(revision=current["revision"],start_at=current["start_at"],approval_revision=approval,confirmed=True,reason=reason)),"Simulated appointment confirmed.")
                else:st.warning("Confirm and enter a reason.")
