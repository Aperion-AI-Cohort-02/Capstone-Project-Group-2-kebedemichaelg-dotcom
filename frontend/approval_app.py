"""The only Streamlit page that confirms manager decisions.

The stored snapshot was explicitly opened by the manager. A rerun never refreshes
its revision; a stale decision must be rejected by the authoritative backend.
"""
from datetime import date

import streamlit as st


def _save_notice(message):
    st.session_state.pop("approval_review", None)
    st.session_state.pop("chat_decision_card", None)
    st.session_state["notice"] = message
    st.rerun()


def stage_ticket(ticket, only_action=None, placement="approvals", *, rerun=True):
    review = ticket.get("review") or {}
    actions = [a for a in review.get("actions", []) if not only_action or a["id"] == only_action]
    revision = review.get("revision")
    if not revision or not actions:
        st.warning("The backend did not offer that action for this work order.")
        return
    st.session_state["approval_review"] = dict(kind="ticket", id=ticket["id"], revision=revision,
                                               actions=actions, details=review.get("findings", []),
                                               headline=ticket.get("description", ""), placement=placement)
    if rerun:
        st.rerun()


def stage_invoice(invoice, placement="approvals"):
    # In Layout B the backend supplies the allowed actions. No inferred eligibility.
    actions = invoice.get("actions") or []
    if not actions or not invoice.get("revision"):
        st.warning("The backend did not offer a decision on this invoice.")
        return
    st.session_state["approval_review"] = dict(
        kind="invoice", id=invoice["id"], revision=invoice["revision"], actions=actions,
        headline=invoice.get("description", ""), placement=placement, work_order=invoice["work_order"],
        details=[{"label": "Work order", "value": invoice["work_order"]},
                 {"label": "Invoice status", "value": invoice["status"]},
                 {"label": "Verified report", "value": invoice.get("service_report_id", "Not needed for this action")},
                 {"label": "Invoice amount (cents)", "value": invoice["cents"]},
                 {"label": "Approved quote (cents)", "value": invoice["approved_cents"]}])
    st.rerun()


def render_decision(api, snapshot):
    st.subheader("Review exact action")
    st.text(snapshot["headline"])
    st.text(f"{snapshot['id']} · Reviewed revision: {snapshot['revision']}")
    for fact in snapshot["details"]:
        st.caption(fact["label"])
        st.text(str(fact["value"]))
    actions = {item["id"]: item for item in snapshot["actions"]}
    key = f"{snapshot['kind']}-{snapshot['id']}-{snapshot['revision']}"
    selected = st.selectbox("Action", tuple(actions), format_func=lambda action: actions[action]["label"], key=f"action-{key}")
    spec = actions[selected]
    with st.form(f"confirm-{key}-{selected}"):
        reason = st.text_area("Reason" if spec.get("reason_required") else "Reason (optional)", max_chars=500)
        verified = False  # Layout B requires a separately saved and verified report.
        confirmed = st.form_submit_button("Confirm this exact action")
    if st.button("Cancel review"):
        st.session_state.pop("approval_review", None)
        st.rerun()
    if not confirmed:
        return
    if spec.get("reason_required") and not reason.strip():
        st.warning("Enter a reason before confirming.")
        return
    if snapshot["kind"] == "ticket":
        result = api.ticket_decision(snapshot["id"], selected, snapshot["revision"], reason)
        _save_notice(result.get("message", "Decision recorded by the backend."))
    else:
        result = api.invoice_decision(snapshot["id"], selected, snapshot["revision"], reason, verified)
        _save_notice("Invoice updated: " + result.get("status", "saved") + ". No real payment was made.")


def _inspection_approvals(api):
    today = st.date_input("Decision date (fictional)", date(2027, 1, 15), min_value=date(2027, 1, 1),
                          max_value=date(2027, 12, 31)).isoformat()
    schedules = api.inspection_schedules(today)
    if schedules:
        lookup = {s["id"]: s for s in schedules}
        schedule_id = st.selectbox("Inspection schedule", tuple(lookup), format_func=lambda key: lookup[key]["service"])
        if st.button("Confirm schedule run"):
            result = api.run_inspections(today, schedule_id)
            _save_notice(f"Backend created {len(result['created'])} fictional inspection record(s).")
    jobs = {job["id"]: job for job in api.inspections()}
    if not jobs:
        return
    job_id = st.selectbox("Inspection job", tuple(jobs))
    actions = jobs[job_id].get("actions", [])
    if not actions:
        st.info("The backend did not offer a decision on this inspection.")
        return
    choices = {action["id"]: action["label"] for action in actions}
    with st.form(f"inspection-{job_id}"):
        action = st.selectbox("Inspection outcome", tuple(choices), format_func=choices.get)
        note = st.text_area("Inspection note", max_chars=400)
        submitted = st.form_submit_button("Confirm inspection outcome")
    if submitted:
        result = api.inspection_decision(job_id, today, action, note)
        _save_notice("Inspection decision recorded: " + result["state"])


def approval_page(api):
    st.caption("Decisions are fictional and are enforced by the backend. No payment, dispatch or email occurs here.")
    existing = st.session_state.get("approval_review")
    if existing:
        render_decision(api, existing)
        return
    scope = st.selectbox("Approval area", ("Work orders", "Invoices", "Inspections"))
    if scope == "Work orders":
        tickets = {item["id"]: item for item in api.tickets()}
        if tickets:
            ident = st.selectbox("Review work order", tuple(tickets),
                                 format_func=lambda key: f"{key} — {tickets[key].get('description', '')[:60]}")
            if st.button("Open exact work-order review"):
                stage_ticket(api.ticket(ident))
        else:
            st.info("No work orders to review.")
    elif scope == "Invoices":
        invoices = {item["id"]: item for item in api.invoice_ledger()["invoices"]}
        if invoices:
            ident = st.selectbox("Review invoice", tuple(invoices))
            if st.button("Open exact invoice review"):
                stage_invoice(invoices[ident])
        else:
            st.info("No invoices to review.")
    else:
        _inspection_approvals(api)
