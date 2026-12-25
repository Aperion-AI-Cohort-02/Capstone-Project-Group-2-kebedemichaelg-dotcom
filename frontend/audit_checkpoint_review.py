"""Manager-only fictional evidence review; no underlying record changes."""
import streamlit as st
from api_client import APIError

def audit_page(api):
    st.header("Audit evidence and corrections")
    st.caption("Fictional records only. Retain checkpoint and digest independently. This verifies selected historical records, not every record or a production audit service.")
    if notice:=st.session_state.pop("audit_notice",None):st.success(notice)
    with st.expander("Retained audit checkpoint"):
        if st.button("Create audit checkpoint"):
            st.session_state["audit_export"]=api.audit_checkpoint()
        if saved:=st.session_state.get("audit_export"):
            st.info("Snapshot created, not yet verified against an independently retained checkpoint.")
            st.write(f"{saved['table_count']} selected tables; {saved['row_count']} historical rows.")
            st.code(saved["sha256"])
            st.download_button("Download checkpoint JSON",saved["manifest"],"facilities-audit-checkpoint.json","application/json")
            st.download_button("Download checkpoint digest",saved["sha256"],"facilities-audit-checkpoint.sha256","text/plain")
        with st.form("audit-verify"):
            manifest=st.text_area("Previously retained checkpoint JSON",max_chars=400000)
            digest=st.text_input("Separately retained SHA-256",max_chars=64)
            submit=st.form_submit_button("Verify retained audit")
        if submit:
            try:
                result=api.audit_verify(dict(manifest=manifest,expected_sha=digest.strip()))
                if result["status"]=="retained_rows_verified":
                    st.success("Previously retained rows verified. This does not prove completeness of later events.")
                else:
                    st.error("Audit integrity check failed. Do not treat this history as verified.")
                    if result.get("discrepancies"):st.table(result["discrepancies"])
                    if result.get("reason"):st.write(result["reason"])
            except APIError as exc:st.warning(str(exc))
    tickets=api.tickets()
    if not tickets:
        st.info("No tickets to review.")
        return
    ticket=st.selectbox("Ticket for audit correction",[row["id"] for row in tickets])
    result=api.audit_ticket(ticket)
    events={row["revision"]:row for row in result["events"]}
    if not events:
        st.info("No lifecycle events for this ticket.")
        return
    rev=st.selectbox("Original event revision",list(events),format_func=lambda r:f"{r} | {events[r]['event']}")
    original=events[rev]
    st.write(f"Original actor: {original['actor']} | {original['at_utc']}")
    st.text(original["details"])
    st.caption("A correction adds a separate annotation. It does not rewrite the original, change ticket status or authorize work.")
    if result["viewer_duty"]=="recommend":
        with st.form("audit-propose-"+original["original_hash"]):
            correction=st.text_area("Proposed correction",max_chars=500)
            evidence_ref=st.text_input("Fictional evidence reference",max_chars=500)
            reason=st.text_input("Reason for correction",max_chars=500)
            confirm=st.checkbox("I reviewed the exact original event.")
            submit=st.form_submit_button("Record correction proposal")
        if submit:
            try:
                api.audit_correction(ticket,dict(revision=rev,original_hash=original["original_hash"],correction=correction,
                    evidence_ref=evidence_ref,reason=reason,confirmed=confirm))
                st.session_state["audit_notice"]="Correction proposal recorded; independent approval is required."
                st.rerun()
            except APIError as exc:st.warning(str(exc))
    for row in result["corrections"]:
        if row["original_revision"]!=rev:continue
        st.write("Proposed by "+row["proposer"]+" | "+row["proposed_at"])
        st.text(row["correction"]);st.text("Evidence: "+row["evidence_ref"]);st.text("Reason: "+row["reason"])
        if not row["original_current"]:st.error("Original evidence changed. Hold the correction.")
        if row["outcome"]:
            st.write("Recorded outcome: "+row["outcome"]+" | "+row["approved_by"]+" | "+row["decided_at"])
            st.text("Decision reason: "+row["approval_reason"])
        elif result["viewer_duty"]=="approve" and row["original_current"]:
            with st.form("audit-decision-"+row["id"]):
                outcome=st.selectbox("Correction outcome",["annotation_only","rejected"])
                reason=st.text_input("Reason for correction decision",max_chars=500)
                confirm=st.checkbox("I reviewed the original and exact proposed annotation.")
                submit=st.form_submit_button("Record independent correction decision")
            if submit:
                try:
                    api.audit_correction_decision(ticket,row["id"],dict(proposal_hash=row["proposal_hash"],outcome=outcome,
                        reason=reason,confirmed=confirm))
                    st.session_state["audit_notice"]="Correction decision recorded. Original record unchanged."
                    st.rerun()
                except APIError as exc:st.warning(str(exc))
