"""Offline vendor review screens, using APIClient exclusively."""
from decimal import Decimal, InvalidOperation
import streamlit as st
from api_client import APIError

def _submit(call, text):
    try:
        call()
    except APIError as exc:
        st.warning(str(exc))
        return
    st.session_state["offline_vendor_notice"]=text
    st.rerun()

def _notice():
    if message:=st.session_state.pop("offline_vendor_notice",None):
        st.success(message)

def _cents(text):
    try:
        amount=Decimal(text)
        if not amount.is_finite() or amount<0 or amount>10_000_000 or amount*100!=int(amount*100):
            raise ValueError
        return int(amount*100)
    except (InvalidOperation, ValueError, OverflowError):
        return None

def admin_contacts(api, companies):
    st.subheader("Verified vendor email access (offline)")
    st.caption("Only fictional .invalid contacts. No mailbox or vendor portal login is created.")
    _notice()
    rows=api.offline_vendor_contacts()
    st.table([{"Vendor":r["vendor_id"],"Email":r["email"],"Status":"Active" if r["active"] else "Revoked","Version":r["revision"]} for r in rows])
    options={r["vendor_id"]:r["company_name"] for r in companies}
    if options:
        with st.form("vi-contact-new"):
            vendor=st.selectbox("Registered vendor",list(options),format_func=lambda v:options[v])
            email=st.text_input("Verified fictional work email",max_chars=250)
            ref=st.text_input("Independent verification reference",max_chars=150)
            reason=st.text_input("Reason for granting offline access",max_chars=500)
            confirm=st.checkbox("Screening and address verification are recorded. No live email.")
            submit=st.form_submit_button("Grant offline vendor intake access")
        if submit:
            if confirm and email.strip() and ref.strip() and len(reason.strip())>=3:
                _submit(lambda:api.offline_vendor_contact_change(dict(vendor_id=vendor,email=email.strip(),active=True,revision=0,verified_ref=ref.strip(),reason=reason.strip())),"Fictional verified contact recorded.")
            else:st.warning("Enter the address, independent verification, reason and confirmation.")
    if hasattr(api,"offline_payment_references"):
        with st.expander("Independently verified fictional payment references"):
            st.caption("Synthetic labels only; never enter bank account or payment credentials. This does not authorize a payment.")
            refs={x["vendor_id"]:x for x in api.offline_payment_references()}
            st.table([{"Vendor":x["vendor_id"],"Fictional reference":x["reference_label"],"Version":x["revision"]} for x in refs.values()])
            eligible=sorted({x["vendor_id"] for x in rows if x["active"]})
            if eligible:
                selected=st.selectbox("Vendor with independently verified contact",eligible,key="payment-ref-vendor")
                with st.form("payment-ref-review"):
                    label=st.text_input("Synthetic label",placeholder="SYNTHETIC-EXISTING-REFERENCE")
                    verification=st.text_input("Independent fictional verification",placeholder="OFFLINE-VERIFY-REVIEW")
                    reason=st.text_input("Reason for reference review")
                    checked=st.checkbox("I verified this separately from vendor email. No real payment information.")
                    submitted=st.form_submit_button("Record reviewed fictional reference")
                if submitted:
                    if checked and label and verification and len(reason.strip())>=3:
                        _submit(lambda:api.offline_payment_reference_review(dict(vendor_id=selected,reference_label=label,expected_revision=refs.get(selected,{}).get("revision",0),verified_ref=verification,reason=reason,confirmed=True)),"Fictional reference review recorded; no payment.")
                    else:st.warning("Record the independent verification and confirm.")
    active=[r for r in rows if r["active"]]
    if active:
        active_by_email={r["email"]:r for r in active}
        selected_email=st.selectbox("Contact to revoke",list(active_by_email),index=None)
        selected=active_by_email.get(selected_email)
        if selected:
            with st.form("vi-contact-revoke-"+selected["email"]):
                reason=st.text_input("Reason for revoking contact access",max_chars=500)
                confirm=st.checkbox("I confirm this contact must no longer be eligible.")
                revoke=st.form_submit_button("Revoke offline contact access")
            if revoke:
                if confirm and len(reason.strip())>=3:
                    _submit(lambda:api.offline_vendor_contact_change(dict(vendor_id=selected["vendor_id"],email=selected["email"],active=False,revision=selected["revision"],verified_ref=selected["verified_ref"],reason=reason.strip())),"Contact access revoked. Existing approvals cannot authorize delivery.")
                else:st.warning("Confirm and enter a reason.")

def reviewer_queue(api):
    if st.button("Open offline maintenance scheduling"):
        st.session_state["vi_schedule_open"]=True
    if st.session_state.get("vi_schedule_open"):
        if st.button("Back from maintenance scheduling"):
            st.session_state.pop("vi_schedule_open",None)
            st.rerun()
        from offline_schedule_review import schedule_review_page
        schedule_review_page(api)
        return
    if st.button("Open offline invoice ledger"):
        st.session_state["vi_invoice_open"]=True
    if st.session_state.get("vi_invoice_open"):
        if st.button("Back to vendor review"):
            st.session_state.pop("vi_invoice_open",None)
            st.rerun()
        from offline_invoice_review import invoice_review_page
        invoice_review_page(api)
        return
    st.header("Offline vendor document review")
    st.caption("Fictional evidence only. No mailbox is connected. Recommendations and approvals never send, sign, file, pay or authorize work.")
    _notice()
    result=api.offline_vendor_messages()
    duty=result.get("viewer_duty")
    if duty=="approve":
        with st.expander("Bind a verified vendor thread to an existing ticket"):
            contacts=api.offline_vendor_bind_options()
            tickets=api.tickets()
            if contacts and tickets:
                with st.form("vi-bind"):
                    by_email={c["email"]:c for c in contacts}
                    contact=by_email[st.selectbox("Verified contact",list(by_email),format_func=lambda addr:addr+" | "+by_email[addr]["vendor_id"])]
                    by_ticket={t["id"]:t for t in tickets}
                    ticket=by_ticket[st.selectbox("Existing ticket",list(by_ticket))]
                    thread=st.text_input("Fictional provider thread ID",max_chars=150)
                    reason=st.text_input("Reason for verified match",max_chars=500)
                    confirm=st.checkbox("I verified this exact thread, ticket and vendor.")
                    submit=st.form_submit_button("Record verified thread match")
                if submit:
                    if confirm and thread.strip() and len(reason.strip())>=3:
                        _submit(lambda:api.offline_vendor_bind(dict(thread_id=thread.strip(),ticket_id=ticket["id"],vendor_id=contact["vendor_id"],email=contact["email"],reason=reason.strip())),"Verified fictional thread recorded. No message was sent.")
                    else:st.warning("Confirm the match and enter a reason.")
            else:st.info("An admin-verified contact and existing ticket are required.")
    rows=result.get("messages",[])
    pending=[r for r in rows if r["status"]=="pending_review"]
    held=[r for r in rows if r["status"]!="pending_review"]
    if not pending:st.info("No matched fictional vendor documents. Only the offline test provider can load synthetic incoming envelopes.")
    if held:
        st.subheader("Quarantined — not eligible to approve")
        for row in held:st.text(row["message_id"]+" | "+row["status"].replace("_"," "))
    if pending:
        by_id={r["message_id"]:r for r in pending}
        selected_id=st.selectbox("Matched record",list(by_id),format_func=lambda ident:ident+" | "+str(by_id[ident]["ticket_id"]),key="vi-record-selected")
        _review_record(api,by_id[selected_id],duty)
    _outbox(api,duty)

def _review_record(api,row,duty):
    ident=row["message_id"];status=row.get("decision_status","none")
    st.text("Ticket: "+str(row["ticket_id"])+" | Verified sender: "+str(row["sender"]))
    st.text(row.get("subject") or "");st.text(row.get("body") or "")
    draft=row.get("draft");revision=draft["revision"] if draft else None
    if draft:
        st.write("Review version",draft["version"])
        st.text("Scope: "+draft["scope"])
        st.text("Reviewed amount: USD "+format(draft["amount_cents"]/100,",.2f"))
        st.text("Recipient: "+draft["recipient"])
        st.caption("Document SHA256: "+draft["document_sha"])
        st.caption("Revision: "+revision)
    st.write("Approval status: "+status.replace("_"," "))
    if row.get("approval_expires_at"):st.caption("Approval expires: "+row["approval_expires_at"])
    if status=="held_stale":
        st.warning(row.get("hold_reason") or "The contact, document, recommendation or approval is no longer valid.")
        # A stale approval cannot be executed. A still-verified source can be reviewed anew by the assistant manager.
        if duty!="recommend":return
    if row.get("document_sha"):
        if st.button("Load exact verified document",key="vi-doc-"+ident):
            st.session_state["vi_pdf"]=(ident,row["document_sha"],api.offline_vendor_document(ident))
        saved=st.session_state.get("vi_pdf")
        if saved and saved[:2]==(ident,row["document_sha"]) and status!="held_stale":
            st.download_button("Download exact fictional PDF",saved[2],file_name="fictional-evidence.pdf",mime="application/pdf",key="vi-dl-"+ident)
    else:
        st.info("Correspondence only. A readable verified document is required for amount review.")
        return
    if duty=="recommend":
        with st.form("vi-draft-"+ident+"-"+str(revision)):
            st.caption("Share only the minimum work scope. Remove private staff details, links and credentials. Ticket photos stay internal; no attachments go to the simulated vendor.")
            scope=st.text_area("Reviewed scope",value=draft["scope"] if draft else "",max_chars=1000)
            amount=st.text_input("Reviewed amount (USD)",value=f"{draft['amount_cents']/100:.2f}" if draft else "",max_chars=20)
            reason=st.text_input("Reason for this exact review version",max_chars=500)
            confirm=st.checkbox("I reviewed the source document; this is not approval or dispatch.")
            submit=st.form_submit_button("Save new review version")
        if submit:
            cents=_cents(amount)
            if confirm and cents is not None and len(scope.strip())>=3 and len(reason.strip())>=3:
                _submit(lambda:api.offline_vendor_draft(ident,dict(expected_revision=revision,scope=scope.strip(),recipient=row["sender"],amount_cents=cents,reason=reason.strip())),"Exact review version saved. Earlier approvals cannot be reused.")
            else:st.warning("Confirm the source, enter a valid dollar amount, scope and reason.")
    if draft and duty=="recommend" and status=="pending":
        _decision(api,row,"recommend","Record exact-version recommendation")
    if draft and duty=="approve" and status=="recommended":
        _decision(api,row,"approve","Record exact-version approval")
    if draft and duty=="approve" and status=="approved_record_only":
        st.success("Exact review approved. No external action was taken.")
        with st.form("vi-queue-"+ident+"-"+revision):
            reason=st.text_input("Reason for queuing simulated notice",max_chars=500)
            confirm=st.checkbox("Queue only this exact approved version. No live delivery.")
            submit=st.form_submit_button("Queue simulated notice")
        if submit:
            if confirm and len(reason.strip())>=3:
                _submit(lambda:api.offline_vendor_queue_action(ident,dict(revision=revision,confirmed=True,reason=reason.strip())),"Simulated notice queued. Nothing was sent.")
            else:st.warning("Confirm the exact version and enter a reason.")
        with st.form("vi-revoke-"+ident+"-"+revision):
            reason=st.text_input("Reason for revoking this approval",max_chars=500)
            confirm=st.checkbox("I confirm revocation of this exact approval.")
            submit=st.form_submit_button("Revoke exact approval")
        if submit:
            if confirm and len(reason.strip())>=3:
                _submit(lambda:api.offline_vendor_revoke(ident,dict(revision=revision,confirmed=True,reason=reason.strip())),"Approval revoked; no further simulated delivery authorized.")
            else:st.warning("Confirm revocation and enter a reason.")

def _decision(api,row,action,label):
    ident=row["message_id"];revision=row["draft"]["revision"]
    with st.form("vi-decision-"+action+"-"+ident+"-"+revision):
        reason=st.text_input("Reason for this "+action,max_chars=500)
        confirm=st.checkbox("I reviewed the exact source, scope, amount and recipient.")
        submit=st.form_submit_button(label)
    if submit:
        if confirm and len(reason.strip())>=3:
            _submit(lambda:api.offline_vendor_decision(ident,dict(revision=revision,action=action,confirmed=True,reason=reason.strip())),"Exact-version decision recorded. No live action taken.")
        else:st.warning("Confirm the exact version and enter a reason.")

def _outbox(api,duty):
    st.subheader("Simulated vendor outbox")
    st.caption("Results are fictional. A timeout remains unknown until reconciled against the test receipt. No real email, dispatch or payment.")
    rows=api.offline_vendor_outbox()
    if not rows:
        st.info("No approved notices have been queued.")
        return
    by_id={r["action_id"]:r for r in rows}
    selected_id=st.selectbox("Queued or historical action",list(by_id),format_func=lambda ident:by_id[ident]["ticket_id"]+" | "+by_id[ident]["status"].replace("_"," ")+" | "+ident,key="vi-outbox-selected")
    row=by_id[selected_id]
    ident=row["action_id"];rev=row["revision"];attempt=row["attempt"]
    st.text("Recipient: "+row["recipient"]);st.text("Reviewed scope: "+row["scope"])
    st.text("Reviewed amount: USD "+format(row["amount_cents"]/100,",.2f"))
    st.caption("Exact revision: "+rev);st.write("Simulated status: "+row["status"].replace("_"," "))
    if row.get("hold_reason"):st.warning(row["hold_reason"])
    if duty!="approve":return
    if row.get("can_simulate"):
        with st.form("vi-simulate-"+ident+"-"+str(attempt)):
            outcome=st.selectbox("Offline test provider outcome",("success","timeout_delivered","timeout_not_delivered"),format_func=lambda v:{"success":"Simulated success","timeout_delivered":"Timeout after simulated delivery","timeout_not_delivered":"Timeout before simulated delivery"}[v])
            reason=st.text_input("Reason for this simulated attempt",max_chars=500)
            confirm=st.checkbox("I confirm a simulated attempt only. No real delivery.")
            submit=st.form_submit_button("Run simulated delivery")
        if submit:
            if confirm and len(reason.strip())>=3:
                _submit(lambda:api.offline_vendor_simulate(ident,dict(revision=rev,expected_attempt=attempt,outcome=outcome,confirmed=True,reason=reason.strip())),"Simulated attempt recorded. Check its status.")
            else:st.warning("Confirm simulation and enter a reason.")
    elif row["status"]=="delivery_unknown":
        st.warning("No retry is allowed until the test receipt is reconciled.")
        with st.form("vi-reconcile-"+ident+"-"+str(attempt)):
            reason=st.text_input("Reason for reconciling this attempt",max_chars=500)
            confirm=st.checkbox("Read the simulated provider receipt. Do not retry.")
            submit=st.form_submit_button("Reconcile simulated receipt")
        if submit:
            if confirm and len(reason.strip())>=3:
                _submit(lambda:api.offline_vendor_reconcile(ident,dict(revision=rev,expected_attempt=attempt,confirmed=True,reason=reason.strip())),"Simulated receipt reconciled. Review the current status.")
            else:st.warning("Confirm reconciliation and enter a reason.")
