"""Role-scoped daily queue brief. Priorities are fixed from records, not model output."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from .advisor_chat import SENSITIVE
from .ticket_priority import CLOSED_STATUSES, SAFETY_ACTION, SAFETY_EVIDENCE, hazard_signal, urgency
_LABELS = {
    "paused_for_approval": "Decision waiting",
    "quote_received": "Quote needs review",
    "new_request": "New request",
    "diagnosis_to_schedule": "Diagnosis to schedule",
    "approved_diagnosis_pending": "Approved diagnosis to arrange",
    "approved_followup_pending": "Approved work still open",
    "awaiting_quote": "Quote still pending",
}


def tidy(value, limit=108):
    value = " ".join(str(value or "").split())[:limit]
    return "" if SENSITIVE.search(value) else value


def variance_label(raw):
    try:
        amount = abs(Decimal(str(raw)))
        if not amount.is_finite():
            return ""
        return f" Amount difference: ${amount:,.2f}."
    except (InvalidOperation, ValueError):
        return ""


def possible_shared_faults(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["status"] in CLOSED_STATUSES | {"completed", "canceled", "cancelled"}:
            continue
        text = " ".join(str(row.get("description") or "").casefold().split())
        location, category, owner = (row.get(k) for k in ("location", "category", "owner"))
        if text and not SENSITIVE.search(text) and location and category and owner:
            groups[(location, category, text)].append((row["id"], owner))
    return {ticket: sorted(other for other, other_owner in group if other_owner != owner)
            for group in groups.values() if len({owner for _, owner in group}) > 1
            for ticket, owner in group}


def manager_worklist(rows, review_for, *, include_all=False):
    related = possible_shared_faults(rows)
    candidates, partial = [], False
    for row in rows:
        ident, status = row["id"], row["status"]
        place = tidy(row.get("location")) or "Location not recorded"
        headline = tidy(row.get("description")) or "Facilities work order"
        try:
            review = (review_for(ident) or {}) if status not in CLOSED_STATUSES else {}
        except Exception:
            review, partial = {}, True
        findings = {item["label"]: item["value"] for item in review.get("findings", [])}
        linked = review.get("invoice_links") or []
        invoice_hold = next((inv for inv in linked if inv.get("status") in
                            {"hold_mismatch", "hold_work_verification", "correction_requested"}), None)
        sources = []
        if urgency(status, row.get("description")) == "urgent":
            rank, label = 0, "Reported safety risk"
            next_step = SAFETY_ACTION
            sources.append(("Maintenance", SAFETY_EVIDENCE))
        elif hazard_signal(row.get("description")) == "reported_resolved" and status not in CLOSED_STATUSES:
            rank, label = 5, "Reported hazard needs verification"
            next_step = "Verify the reported resolution with onsite Facilities and record the outcome."
            sources.append(("Maintenance", "The report says the hazard stopped; resolution is not independently verified."))
        elif review.get("hold") and status not in CLOSED_STATUSES:
            rank, label = 10, "Manager hold needs follow-up"
            next_step = "Review the saved hold reason and check what evidence is still needed before clearing it."
            hold = review["hold"]
            reason = hold.get("reason") if isinstance(hold, dict) else hold if isinstance(hold, str) else None
            sources.append(("Maintenance", tidy(reason, 230) or "A manager hold is recorded."))
        elif invoice_hold is not None:
            rank, label = 20, "Invoice on hold"
            next_step = "Keep it on hold and reconcile the billed amount or missing work verification before invoice approval."
            sources.append(("Invoice & Budget", tidy(invoice_hold.get("id")) + ":" + variance_label(invoice_hold.get("variance"))))
        elif status in _LABELS:
            rank, label = (30 if status in {"paused_for_approval","quote_received"} else
                           40 if status in {"new_request","diagnosis_to_schedule","approved_diagnosis_pending"} else 50), _LABELS[status]
            next_step = {
                "paused_for_approval": "Review the work scope and evidence before making a decision.",
                "quote_received": "Compare the proposed scope and cost before approving work.",
                "new_request": "Confirm the problem and who should assess it.",
                "diagnosis_to_schedule": "Confirm the diagnostic scope and arrange a visit if authorized.",
                "approved_diagnosis_pending": "Arrange only the approved diagnostic visit.",
                "approved_followup_pending": "Check progress on the approved work and ask for completion evidence when ready.",
                "awaiting_quote": "Follow up for the itemized quote; work is not authorized by this status.",
            }[status]
            sources.append(("Maintenance", "Saved work status: " + label + "."))
        elif include_all:
            rank = 90 if status in CLOSED_STATUSES else 60
            label = "Closed or completed" if rank == 90 else "Other open work"
            next_step = ""
        else:
            continue
        citation = tidy(findings.get("Contract source"))
        if citation and citation.lower() != "none":
            sources.append(("Contract", "Verified source in the review: " + citation))
        elif rank in {0, 30, 40} and status != "approved_diagnosis_pending":
            sources.append(("Contract", "No verified contract clause is recorded in this review."))
        candidates.append((rank, ident, label, place, headline, next_step, sources, status))
    ordered = sorted(candidates, key=lambda item: (item[0], item[1]))
    chosen = ordered if include_all else ordered[:4]
    priorities = [
        {"work_order": ident, "priority": label, "status": status, "location": place,
         "title": headline, "urgency": ("urgent" if rank == 0 else "attention" if rank <= 30
                                       else "none" if rank == 90 else "routine"),
         "next_action": step, "possible_shared_fault": related.get(ident, []),
         "evidence": [{"specialist": specialist, "value": value}
                                          for specialist, value in sources]}
        for rank, ident, label, place, headline, step, sources, status in chosen
    ]
    if not chosen:
        reply = ("I didn't find any saved tickets to show." if include_all else
                 "I didn't find any items to prioritize in the records I checked.")
    elif include_all:
        count = len(chosen)
        reply = f"I found {count} {'ticket' if count == 1 else 'tickets'} and put the statuses beside our chat, ranked by urgency."
    else:
        count = len(chosen)
        reply = (f"I put the top {count} priorities beside our chat." if count > 1 else
                 "I put the first priority beside our chat.")
    if chosen and chosen[0][0] == 0:
        reply += " Start with the reported safety risk."
    if any(item["possible_shared_fault"] for item in priorities):
        reply += " I flagged matching reports from different employees for review. Nothing was linked."
    if partial:
        reply += " Some supporting reviews were unavailable."
    return {"agent": "Facilities Coordinator", "source": "records",
            "workspace_view": "ticket_status_board" if include_all else "worklist",
            "reply": reply, "priorities": priorities}
