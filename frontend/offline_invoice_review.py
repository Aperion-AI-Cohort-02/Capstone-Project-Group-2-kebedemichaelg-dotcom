"""Fictional invoice reconciliation screen, separate from legacy demo financial totals."""
import streamlit as st
from api_client import APIError


def _submit(call,text):
    try:
        call()
    except APIError as exc:
        st.warning(str(exc));return
    st.session_state["vi_invoice_notice"]=text
    st.rerun()


def invoice_review_page(api):
    st.header("Offline invoice reconciliation")
    st.caption("Fictional full invoices, explicit partial invoices and credits. Simulated commitments and net postings are separate from the existing budget; no payment tool is available.")
    if message:=st.session_state.pop("vi_invoice_notice",None):st.success(message)
    ledger=api.offline_invoice_ledger();duty=ledger.get("viewer_duty")
    cols=st.columns(2)
    cols[0].metric("Fictional open commitments (USD)",format(ledger["simulated_committed_cents"]/100,",.2f"))
    cols[1].metric("Simulated posted amount (USD)",format(ledger["simulated_posted_cents"]/100,",.2f"))
    if "simulated_gross_cents" in ledger:
        st.caption("Gross invoiced: $"+format(ledger["simulated_gross_cents"]/100,",.2f")+" | Credits: $"+format(ledger["simulated_credit_cents"]/100,",.2f")+" | Net posted amount shown above. Credits do not reopen authorization.")
    if "classified_net_cents" in ledger:
        cats=ledger["classified_net_cents"]
        st.caption("Finance-confirmed simulation: CapEx $"+format(cats.get("CapEx",0)/100,",.2f")+" | OpEx $"+
                   format(cats.get("OpEx",0)/100,",.2f")+" | Unclassified $"+format(ledger["unclassified_net_cents"]/100,",.2f"))
        with st.expander("Evidence-based spending scenario"):
            st.caption("Only the isolated fictional invoice ledger. No legacy cash payments or budget snapshot. Missing months are not zero spending.")
            category=st.selectbox("Forecast service scope",["all","hvac","elevator","generator","controls","electrical","plumbing","pest","grounds","sprinkler"],
                                  format_func=lambda k:"All Facilities" if k=="all" else k.title())
            horizon=st.selectbox("Next full months",[1,3,12],index=1)
            if st.button("Calculate spending scenario"):
                try:result=api.offline_invoice_forecast(horizon,category)
                except APIError as exc:st.warning(str(exc))
                else:
                    def money(c):return "Not available" if c is None else f"${c/100:,.2f}"
                    st.text("Known open commitments: "+money(result["known_open_commitment_cents"]))
                    st.caption("Commitments are separate; no timing or overlap assumption is used.")
                    if result["status"]=="illustrative_scenario":
                        st.metric("Illustrative scenario (not a trend)",money(result["scenario_cents"]))
                        st.text("Observed low/high scenarios: "+money(result["observed_low_scenario_cents"])+" to "+money(result["observed_high_scenario_cents"]))
                        st.caption(result["reason"])
                    else:st.warning("Insufficient or unverified evidence. No forecast amount. "+result["reason"])
                    st.table([{"Month":r["month"],"Net posting USD":money(r["net_cents"]),"Verified positive work orders":r["positive_work_orders"]} for r in result["observed_months"]])
        with st.expander("Verified work and pending invoices"):
            st.caption("These are separate accounting follow-ups, not repair status. No external notice is sent.")
            if duty=="approve":
                reason=st.text_input("Reason for recording invoice follow-ups")
                if st.button("Refresh verified work follow-ups"):
                    if len(reason.strip())>=3:
                        try:
                            result=api.offline_invoice_followups_refresh({"confirmed":True,"reason":reason.strip()})
                        except APIError as exc:st.warning(str(exc))
                        else:
                            held=result.get("ambiguous_tickets_held",[])
                            st.session_state["vi_invoice_notice"]="Verified work reconciled; "+str(len(result["created"]))+" new follow-ups. "+str(len(held))+" ambiguous work orders held for review."
                            st.rerun()
                    else:st.warning("Enter a reason.")
            followups=api.offline_invoice_followups()
            if followups:
                st.table([{"Work order":r["ticket_id"],"Invoice state":r["status"],"Remaining USD":r["remaining_cents"]/100,
                           "Evidence":"Current" if r["evidence_current"] else "Needs review"} for r in followups])
            else:st.info("No saved invoice follow-ups.")
    rows=ledger["invoices"]
    if duty=="recommend":
        with st.expander("Register a matched invoice document"):
            matched=[r for r in api.offline_vendor_messages()["messages"] if r["status"]=="pending_review" and r.get("document_sha")]
            if matched:
                options={r["message_id"]:r for r in matched}
                corrections={r["revision"]:r for r in rows if r["status"]=="correction_requested"}
                with st.form("vi-invoice-import"):
                    message=st.selectbox("Matched invoice PDF",list(options),key="vi_invoice_import_document")
                    st.caption("Matched ticket: "+str(options[message]["ticket_id"]))
                    selected_revision=st.selectbox("Corrected invoice revision, if applicable",["New invoice"]+list(corrections),
                                                   key="vi_invoice_correction_revision")
                    old=None if selected_revision=="New invoice" else selected_revision
                    if old:st.caption("Original invoice number: "+corrections[old]["number"])
                    reason=st.text_input("Reason for invoice registration",max_chars=500)
                    confirmed=st.checkbox("I checked this exact fictional invoice source. Registration is not approval.")
                    submit=st.form_submit_button("Register invoice for review")
                if submit:
                    if confirmed and len(reason.strip())>=3:
                        _submit(lambda:api.offline_invoice_register(dict(message_id=message,expected_revision=old,confirmed=True,reason=reason.strip())),
                                "Matched fictional invoice registered for review. No simulated posting or payment yet.")
                    else:st.warning("Confirm source and enter reason.")
            else:st.info("No matched fictional PDFs are available.")
    if rows:
        options={r["invoice_key"]:r for r in rows}
        selected=st.selectbox("Invoice to inspect",list(options),format_func=lambda k:options[k]["number"]+" | "+options[k]["ticket_id"],key="vi-invoice-selected")
        row=options[selected];_record(api,row,duty)
    else:st.info("No fictional invoices have been registered.")
    _audit(api,ledger.get("audit",{}),duty)


def _record(api,row,duty):
    key,revision,status=row["invoice_key"],row["revision"],row["status"]
    st.subheader("Exact invoice evidence")
    st.text("Vendor: "+row["vendor_id"]+" | Work order: "+row["ticket_id"])
    st.text("Invoice number: "+row["number"]+" | version "+str(row["version"]))
    st.text("Approved quote (USD): "+format(row["quote_cents"]/100,",.2f"))
    st.text("Claimed invoice (USD): "+format(row["claimed_cents"]/100,",.2f"))
    st.text("Computed invoice (USD): "+format(row["computed_cents"]/100,",.2f"))
    billing=row.get("billing","full")
    st.text("Billing type: "+billing)
    if billing=="full":
        st.text("Variance vs quote (USD): "+format((row["claimed_cents"]-row["quote_cents"])/100,",.2f"))
    else:
        st.text("Gross allocated on approved quote (USD): "+format(row["gross_allocated_cents"]/100,",.2f"))
        st.text("Remaining authorization (USD): "+format(row["remaining_authorized_cents"]/100,",.2f"))
        if billing=="credit":
            st.caption("Credit applies to exact posted invoice revision: "+str(row["credit_revision"]))
    st.caption("Source SHA256: "+row["document_sha"]+" | Quote revision: "+row["quote_revision"])
    st.caption("Invoice revision: "+revision)
    st.write("Invoice status: "+status.replace("_"," "))
    finance=row.get("finance")
    if finance:
        st.text("Finance classification: "+str(finance.get("category") or finance["status"]))
        if finance["status"] in {"review_required","review_stale"}:
            st.warning("Finance must confirm the current category before simulated posting.")
        if duty=="approve" and billing!="credit" and finance["status"]=="unclassified" and status!="simulated_posted":
            reason=st.text_input("Reason for Finance classification request",key="fin-request-"+revision)
            if st.button("Request independent Finance review",key="fin-request-button-"+revision):
                if len(reason.strip())>=3:
                    _submit(lambda:api.offline_invoice_finance_request(key,dict(revision=revision,confirmed=True,reason=reason.strip())),"Finance review requested. No email sent.")
                else:st.warning("Enter a reason.")
    if status!="hold_evidence":
        for label,source in (("invoice",row["message_id"]),("approved quote",row["quote_message_id"])):
            if st.button("Load exact "+label+" PDF",key="vi_invoice_pdf_"+label+revision):
                try:
                    data=api.offline_vendor_document(source)
                except APIError as exc:st.warning(str(exc))
                else:
                    st.download_button("Download exact "+label+" PDF",data,mime="application/pdf",
                                       file_name="fictional-evidence.pdf",key="vi_dl_"+label+revision)
    if row.get("evidence_reason"):st.warning(row["evidence_reason"])
    if status in {"quote_mismatch","arithmetic_mismatch","near_duplicate","work_order_already_posted","hold_evidence","allocation_exceeds_quote","credit_exceeds_original","credit_target_missing"}:
        st.warning("Invoice is on hold; no simulated posting is allowed.")
    if status=="simulated_posted":
        st.success("Fictional accounting posting recorded once. No payment was made.")
        return
    if duty=="recommend" and status=="pending_review":
        _review(api,row,"recommend","Recommend exact invoice")
    if duty=="approve" and status=="recommended":
        _review(api,row,"approve","Approve exact invoice")
    if duty=="approve" and status in {"arithmetic_mismatch","quote_mismatch","allocation_exceeds_quote","credit_exceeds_original"}:
        _review(api,row,"request_correction","Request internal invoice correction")
    if duty=="approve" and status=="approved_unposted" and (not finance or finance["status"] not in {"review_required","review_stale"}):
        st.info("Invoice approval is separate from simulated accounting posting.")
        with st.form("vi-invoice-post-"+revision):
            reason=st.text_input("Reason for separate simulated posting",max_chars=500)
            confirmed=st.checkbox("Confirm this exact invoice for simulated accounting only. No payment.")
            submit=st.form_submit_button("Record simulated invoice posting")
        if submit:
            if confirmed and len(reason.strip())>=3:
                _submit(lambda:api.offline_invoice_post(key,dict(revision=revision,confirmed=True,reason=reason.strip())),
                        "Simulated posting recorded. Allocation and net totals updated; no payment.")
            else:st.warning("Confirm simulated posting and enter reason.")


def _review(api,row,action,label):
    key,rev=row["invoice_key"],row["revision"]
    with st.form("vi-invoice-"+action+"-"+rev):
        reason=st.text_input("Reason for invoice "+action.replace("_"," "),max_chars=500)
        confirmed=st.checkbox("I reviewed this exact invoice source and current evidence.")
        submit=st.form_submit_button(label)
    if submit:
        if confirmed and len(reason.strip())>=3:
            _submit(lambda:api.offline_invoice_review(key,dict(revision=rev,action=action,confirmed=True,reason=reason.strip())),
                    "Invoice review recorded. No simulated posting or payment.")
        else:st.warning("Confirm exact evidence and enter reason.")


def finance_review_page(api):
    st.header("Independent Finance classification")
    st.caption("Fictional invoices requested for classification only. Finance cannot approve work, post or pay.")
    if message:=st.session_state.pop("vi_invoice_notice",None):st.success(message)
    rows={r["invoice_key"]:r for r in api.offline_finance_queue()}
    if not rows:
        st.info("No current Finance classification requests.")
        return
    key=st.selectbox("Finance invoice request",list(rows),format_func=lambda k:rows[k]["number"]+" | "+rows[k]["ticket_id"])
    row=rows[key]
    st.text(row["vendor_id"]+" | "+row["scope_code"])
    st.text("Claimed USD: "+format(row["claimed_cents"]/100,",.2f")+" | Approved USD: "+format(row["quote_cents"]/100,",.2f"))
    st.caption("Exact source SHA256: "+row["document_sha"])
    for kind in ("invoice","quote"):
        if st.button("Load Finance "+kind+" PDF",key="finance-source-"+kind):
            try:raw=api.offline_finance_source(key,row["revision"],kind)
            except APIError as exc:st.warning(str(exc))
            else:st.download_button("Download Finance "+kind+" PDF",raw,file_name="fictional-evidence.pdf",mime="application/pdf")
    with st.form("finance-classification-"+row["revision"]):
        category=st.selectbox("Finance confirmed category",["CapEx","OpEx"])
        reason=st.text_area("Finance classification reason",max_chars=500)
        confirmed=st.checkbox("I reviewed the exact invoice and quote and confirm this classification.")
        submit=st.form_submit_button("Record Finance category")
    if submit:
        if confirmed and len(reason.strip())>=3:
            _submit(lambda:api.offline_finance_classify(key,dict(revision=row["revision"],category=category,confirmed=True,reason=reason.strip())),"Finance category recorded. No simulated posting or payment.")
        else:st.warning("Confirm the exact evidence and enter a reason.")

def _audit(api,internal,duty):
    st.subheader("Local invoice audit integrity")
    st.caption("Internal hash continuity alone cannot detect a deleted final record. Independently retain a checkpoint, then compare it later; this is not a production audit service.")
    if internal.get("status")=="integrity_failure":
        st.error("Audit integrity failure: "+str(internal.get("reason","History changed.")))
    else:st.text("Internal chain status: "+str(internal.get("status","unverified")))
    if duty!="approve":return
    state=api.offline_invoice_audit()
    if state.get("status")=="integrity_failure":
        st.error("Audit integrity failure. No clean checkpoint available.")
    elif state.get("tail_hash"):
        st.text("Current sequence: "+str(state["sequence"]))
        st.code(state["tail_hash"],language=None)
        st.caption("Retain these values independently before the next integrity check.")
    with st.form("vi-invoice-audit"):
        seq=st.number_input("Previously retained sequence",value=0,min_value=0,step=1)
        tail=st.text_input("Previously retained tail SHA256",max_chars=64)
        submit=st.form_submit_button("Verify against retained checkpoint")
    if submit:
        try:
            result=api.offline_invoice_audit_verify(int(seq),tail.strip().lower())
        except APIError as exc:st.warning(str(exc))
        else:
            if result["status"]=="integrity_failure":
                st.error("Integrity failure: "+result.get("reason","Audit history is not intact."))
            elif result.get("latest_checkpoint_matches"):
                st.success("Exact retained checkpoint matches the current audit tail.")
            else:
                st.info("Retained checkpoint matches the earlier history. Later records exist; independently retain the new tail.")
