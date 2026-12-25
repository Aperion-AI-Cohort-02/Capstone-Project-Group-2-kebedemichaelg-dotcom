"""Fictional schedule review; no booking or email."""
from datetime import date
import streamlit as st
from offline_vendor_review import _submit,_notice

def schedule_review_page(api):
    st.header("Offline maintenance scheduling")
    st.caption("Fictional contract-linked occurrence records only. Confirmed means recorded fictional evidence, not an external calendar booking.")
    _notice()
    view=api.offline_schedule()
    duty=view["viewer_duty"]
    today=st.date_input("Scheduling test date",date(2027,1,8),key="os-today")
    if duty=="approve":
        rows={r["document_id"]:r for r in api.contracts() if r["document_id"].startswith("DEMO-") and not (r["family"]=="DEMO-ELEV" and r["asset_id"].upper()=="EL-01")}
        st.caption("EL-01 continues to use the existing classroom inspection scheduler.")
        if rows:
            with st.expander("Register one contract maintenance occurrence"):
                selected=st.selectbox("Schedule agreement",list(rows),format_func=lambda k:k+" | "+rows[k]["site"])
                source=rows[selected]
                st.text(source["schedule"])
                st.caption(source["site"]+" / "+source["asset_id"])
                due=st.date_input("Reviewed contract due date",date(2027,1,15),key="os-due")
                days=st.number_input("Reminder lead days",min_value=1,max_value=90,value=7,step=1)
                reason=st.text_input("Reason for occurrence registration")
                checked=st.checkbox("I reviewed the exact contract clause and this due date.")
                if st.button("Register scheduled occurrence"):
                    if checked and len(reason.strip())>=3:
                        _submit(lambda:api.offline_schedule_register(dict(document_id=selected,document_sha=source["pdf_sha256"],due=due.isoformat(),today=today.isoformat(),notice_days=days,confirmed=True,reason=reason)),"Fictional occurrence recorded once.")
                    else:st.warning("Confirm the clause and enter a reason.")
    jobs={j["id"]:j for j in view["jobs"]}
    if not jobs:
        st.info("No fictional maintenance occurrences yet.")
        return
    key=st.selectbox("Scheduled occurrence",list(jobs),format_func=lambda k:jobs[k]["site"]+" / "+jobs[k]["asset"]+" / "+jobs[k]["due"])
    row=jobs[key]
    st.write("Status: "+row["status"])
    st.text("Due: "+row["due"]+" | Appointment: "+(row["appointment"] or "Not confirmed"))
    if not row["source_current"]:st.warning("Contract version changed. Reminders on hold.")
    if row["history"]:st.dataframe(row["history"],hide_index=True)
    if row["reminders"]:st.dataframe(row["reminders"],hide_index=True)
    if row["status"] in ("completed","canceled"):return
    def payload(reason):return dict(revision=row["revision"],today=today.isoformat(),confirmed=True,reason=reason)
    if duty=="approve" and row["source_current"] and row["status"] in ("pending","proposed"):
        reason=st.text_input("Reason for internal reminder")
        if st.button("Prepare internal reminder"):
            if len(reason.strip())>=3:_submit(lambda:api.offline_schedule_reminder(key,payload(reason)),"Internal reminder reviewed; no email sent.")
            else:st.warning("Enter a reason.")
    choices=[]
    if row["source_current"]:
        if duty=="recommend":choices=["propose"]
        if duty=="approve" and row["status"]=="proposed":choices=["confirm"]
        if duty=="approve" and row["status"]=="confirmed":choices=["complete"]
    if duty=="approve":choices.append("cancel")
    if choices:
        action=st.selectbox("Appointment decision",choices)
        at=None
        if action=="propose":at=st.date_input("Proposed fictional appointment",today,key="os-appointment").isoformat()
        if action=="confirm":at=row["appointment"]
        evidence=st.text_input("Fictional appointment evidence reference") if action!="cancel" else None
        reason=st.text_input("Reason for scheduling decision")
        checked=st.checkbox("Confirm this exact fictional scheduling decision.")
        if st.button("Record scheduling decision"):
            if checked and len(reason.strip())>=3 and (action=="cancel" or len((evidence or "").strip())>=3):
                _submit(lambda:api.offline_schedule_update(key,payload(reason)|dict(action=action,appointment=at,evidence=evidence)),"Scheduling decision recorded; no external booking.")
            else:st.warning("Confirm the decision and enter the evidence and reason.")
