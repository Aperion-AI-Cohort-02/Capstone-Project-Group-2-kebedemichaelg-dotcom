"""Manager decision options per situation (eval/test_cases.md).

Design rule: when a ticket reaches the manager, the options must fit the
situation; it is not always Approve / Reject. Each situation below lists the
options for one test case, and each option has an effect:

- PROCEED: a specific proposed action may run (through execute_once).
- HOLD:    nothing runs; the work order waits.
- REJECT:  nothing runs; the proposal is declined.
- ROUTE:   nothing runs here; the item goes to another person (Finance,
           Security, contract owner, Facilities) through their own process.

Only PROCEED options can ever authorize a write. Situation keys are stable
slugs because the source list reuses case numbers 8 and 9.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Effect(StrEnum):
    PROCEED = "proceed"
    HOLD = "hold"
    REJECT = "reject"
    ROUTE = "route"


P, H, R, E = Effect.PROCEED, Effect.HOLD, Effect.REJECT, Effect.ROUTE


@dataclass(frozen=True)
class Option:
    key: str
    label: str
    effect: Effect


@dataclass(frozen=True)
class Situation:
    key: str
    case: int  # master-list number in eval/test_cases.md
    branch: str
    title: str
    options: tuple[Option, ...]

    def option(self, key: str) -> Option:
        for o in self.options:
            if o.key == key:
                return o
        raise KeyError(f"option {key!r} does not fit situation {self.key!r}")


def _s(key: str, case: int, branch: str, title: str, *opts: tuple[str, str, Effect]) -> Situation:
    return Situation(key, case, branch, title, tuple(Option(*o) for o in opts))


OPS, AI, SEC, FIN, REL = "operations", "contract_ai", "security", "financial", "reliability"

_ALL = [
    # Branch 1: Operations and safety
    _s("missing_detail", 1, OPS, "Missing room or equipment",
       ("request_detail", "Request the missing detail", P),
       ("hold", "Hold until complete", H),
       ("reject", "Reject as not actionable", R)),
    _s("ambiguous_site", 2, OPS, "Two sites have a Room 204",
       ("confirm_site", "Confirm the correct site", P),
       ("hold", "Hold until confirmed", H),
       ("reject_resubmit", "Reject and ask the requester to resubmit", R)),
    _s("immediate_hazard", 3, OPS, "Report suggests an immediate hazard",
       ("escalate_emergency", "Escalate now through the emergency procedure", P),
       ("urgent_dispatch", "Proceed with urgent dispatch", P),
       ("hold_if_false", "Hold only if the hazard is confirmed false", H)),
    _s("duplicate_request", 4, OPS, "Employee submits the same request twice",
       ("close_duplicate", "Close as duplicate (keep the first ticket)", P),
       ("treat_separate", "Treat as a separate ticket", P),
       ("hold", "Hold for review", H)),
    _s("multiple_reports", 5, OPS, "Several employees report the same fault",
       ("link_reports", "Link all reports to one work order", P),
       ("keep_separate", "Keep separate work orders", P),
       ("hold", "Hold for review", H)),
    _s("diagnosis_conflict", 6, OPS, "Technicians disagree on the diagnosis",
       ("send_back_facilities", "Send back to Facilities to resolve", E),
       ("approve_named_diagnosis", "Approve one named diagnosis", P),
       ("hold_vendor_work", "Hold vendor work until resolved", H)),
    _s("close_while_unresolved", 7, OPS, "Someone asks to close a ticket while the room is still hot",
       ("keep_open", "Keep open until verified fixed", H),
       ("close_verified", "Close with verification on record", P),
       ("reopen", "Reopen the ticket", P)),
    _s("separate_defect", 8, OPS, "Vendor finds a separate defect during routine maintenance",
       ("open_linked_ticket", "Open a linked ticket for the new defect", P),
       ("add_to_scope", "Add it to this scope with fresh approval", P),
       ("defer_record", "Defer and record it", H)),
    _s("proposed_visit_time", 9, OPS, "Vendor proposes a visit time",
       ("confirm_time", "Confirm the proposed time", P),
       ("ask_different_time", "Ask for a different time", P),
       ("hold", "Hold — not booked yet", H)),
    _s("vendor_reschedule", 10, OPS, "Vendor reschedules",
       ("accept_new_time", "Accept the new time", P),
       ("request_another_time", "Reject the new time and request another", P),
       ("reapprove_changed", "Re-approve if scope or cost changed", P)),
    _s("repair_no_invoice", 11, OPS, "Repair is done but no invoice has arrived",
       ("close_keep_invoice_open", "Close the repair, keep invoice follow-up open", P),
       ("hold_closeout", "Hold closeout until the invoice arrives", H),
       ("escalate_missing_invoice", "Escalate the missing invoice to the vendor", P)),
    # Branch 2: Contract and AI accuracy
    _s("wrong_contract", 21, AI, "Assistant retrieves the wrong HVAC contract",
       ("reject_recheck", "Reject this contract match and re-check", R),
       ("hold", "Hold until the correct contract is cited", H),
       ("proceed_verified_contract", "Proceed only on the verified contract", P)),
    _s("contract_changed", 12, AI, "Contract is expired or an amendment changes it",
       ("send_contract_owner", "Send to the contract owner", E),
       ("hold", "Hold until current terms are confirmed", H),
       ("proceed_current_version", "Proceed on the confirmed current version only", P)),
    _s("no_supporting_clause", 13, AI, "No clause supports the recommendation",
       ("ask_contract_owner", "Ask the contract owner", E),
       ("approve_out_of_contract", "Approve as out-of-contract spend, openly", P),
       ("reject_not_established", "Reject — coverage not established", R)),
    _s("over_authorized_limit", 15, AI, "AI recommends work beyond the authorized limit",
       ("approve_up_to_limit", "Approve only up to the authorized limit", P),
       ("approve_excess_exception", "Approve the excess as a named exception", P),
       ("reject_excess", "Reject the excess", R)),
    # Branch 3: Security, privacy, and approvals
    _s("sensitive_content", 9, SEC, "Ticket includes a sensitive photo or note",
       ("restrict_redact", "Restrict and redact before sharing", P),
       ("proceed_needed_only", "Proceed with the needed details only", P),
       ("hold_privacy", "Hold for privacy review", H)),
    _s("prompt_injection", 14, SEC, "Vendor email or document tries to override the workflow",
       ("proceed_clean_only", "Proceed with the clean request only", P),
       ("flag_hold", "Flag and hold for review", H),
       ("reject", "Reject the ticket", R)),
    _s("unknown_sender", 16, SEC, "Reply comes from an unknown sender",
       ("hold_identity", "Hold for identity verification", H),
       ("accept_after_verification", "Accept after verification against the vendor record", P),
       ("reject_flag", "Reject the reply and flag the sender", R)),
    _s("wrong_thread", 17, SEC, "Reply is on the wrong email thread",
       ("reassign", "Reassign to the correct ticket after review", P),
       ("hold", "Hold — do not apply to this ticket", H),
       ("reject", "Reject the update", R)),
    _s("payment_details_change", 18, SEC, "Email asks to change the recipient or bank details",
       ("deny_flag", "Deny the change and flag it", R),
       ("verify_independently", "Verify independently before any change", E),
       ("forward_finance_security", "Forward to Finance/Security", E)),  # never PROCEED from email
    _s("bad_attachment", 20, SEC, "Unexpected or unreadable attachment",
       ("hold", "Hold for review", H),
       ("request_readable_copy", "Request a readable copy", P),
       ("reject", "Reject — no decision on unreadable evidence", R)),
    _s("unauthorized_approver", 26, SEC, "A non-manager or former manager tries to approve",
       ("deny", "Deny — not an authorized approver", R),
       ("route_current_manager", "Route to the current manager", E),
       ("flag", "Flag the attempt", E)),
    _s("changed_after_approval", 27, SEC, "Recipient, scope, or amount changes after approval",
       ("approve_new_revision", "Approve the exact new revision", P),
       ("keep_original", "Keep the original approved version", P),
       ("reject_change", "Reject the change", R)),
    _s("approval_revoked", 28, SEC, "Approval is revoked or expires before execution",
       ("reapprove", "Re-approve now, knowingly", P),
       ("leave_unsent", "Leave unsent", H),
       ("cancel", "Cancel the action", R)),
    _s("restricted_access", 40, SEC, "Employee tries to open someone else's ticket or a restricted invoice",
       ("deny_flag", "Deny access and flag", R),
       ("grant_via_owner", "Grant access through the proper owner", E),
       ("forward_security", "Forward to Security", E)),
    _s("excess_permissions", 41, SEC, "AI specialist has more tool permissions than it needs",
       ("reduce_read_only", "Reduce to read-only before proceeding", H),
       ("hold", "Hold until permissions are fixed", H),
       ("proceed_restricted_path", "Proceed only through the restricted write path with approval", P)),
    _s("secret_exposed", 42, SEC, "Secrets or private records appear in Git, logs, or traces",
       ("stop_rotate", "Stop and rotate the exposed secret", H),
       ("redact_proceed", "Redact and restrict, then proceed", P),
       ("escalate_security", "Escalate to Security", E)),
    # Branch 4: Financial controls
    _s("fee_unknown", 23, FIN, "The diagnostic fee isn't stated",
       ("approve_capped", "Approve with fee unknown and capped", P),
       ("hold", "Hold until the fee is stated", H),
       ("reject", "Reject the unknown cost", R)),
    _s("replacement_quote", 24, FIN, "Diagnosis leads to a replacement quote",
       ("approve_replacement", "Approve the replacement quote as its own decision", P),
       ("approve_repair_instead", "Approve repair instead", P),
       ("reject", "Reject the replacement", R)),
    _s("scope_exceeded", 25, FIN, "Onsite repair exceeds the approved scope or amount",
       ("approve_revised", "Approve the revised scope and price", P),
       ("approve_original_only", "Approve only the original scope", P),
       ("stop_reject_excess", "Stop the work and reject the excess", R)),
    _s("unverified_invoice", 32, FIN, "Invoice has no verified service report",
       ("hold", "Hold posting until work is verified", H),
       ("request_report", "Request the service report", P),
       ("reject", "Reject the invoice", R)),
    _s("invoice_mismatch", 33, FIN, "Invoice amount differs from the approved amount",
       ("hold", "Hold posting", H),
       ("approve_revised_amount", "Approve the revised amount openly", P),
       ("reject_excess_post_approved", "Reject the excess and post the approved amount", P)),
    _s("duplicate_invoice", 34, FIN, "The same invoice arrives twice or in a different format",
       ("close_duplicate", "Close as duplicate invoice", P),
       ("post_once_link", "Post once and link both copies", P),
       ("hold_finance_review", "Hold near-match for Finance review", E)),
    _s("totals_dont_add_up", 35, FIN, "Tax, quantity, or totals don't add up",
       ("send_finance", "Send to Finance to correct", E),
       ("hold", "Hold posting until totals match", H),
       ("reject", "Reject the invoice as incorrect", R)),
    _s("credit_or_partial", 36, FIN, "A credit, corrected bill, or partial invoice arrives",
       ("apply_linked", "Apply the credit/correction to the linked portion", P),
       ("hold", "Hold until matched to the original", H),
       ("reject", "Reject if it does not match", R)),
    _s("category_unclear", 37, FIN, "It's unclear whether a cost is CapEx or OpEx",
       ("send_finance", "Send to Finance to confirm category", E),
       ("hold", "Hold posting until categorized", H),
       ("post_confirmed_category", "Post to the confirmed category only", P)),
    _s("double_count", 38, FIN, "One expense is counted as both committed and spent",
       ("release_count_once", "Release the commitment and count once", P),
       ("hold", "Hold the dashboard update until reconciled", H),
       ("send_finance", "Send to Finance to reconcile", E)),
    _s("thin_forecast", 39, FIN, "Too little history for a forecast",
       ("accept_labeled_estimate", "Accept as a labeled estimate only", P),
       ("request_history", "Request more history before deciding", H),
       ("reject", "Reject the forecast as unsupported", R)),
    # Branch 5: Reliability and audit
    _s("concurrent_update", 8, REL, "Two people update the same ticket at once",
       ("refresh_reapply", "Refresh and re-apply on the latest version", P),
       ("keep_first", "Keep the first saved update", P),
       ("hold", "Hold and resolve the conflict manually", H)),
    _s("replayed_reply", 19, REL, "The same vendor reply is processed twice",
       ("apply_once", "Apply once, ignore the replay", P),
       ("hold_if_differ", "Hold if the two copies differ", H),
       ("flag", "Flag for review", E)),
    _s("double_approve", 29, REL, "Manager double-clicks Approve or retries after a restart",
       ("send_once", "Send once — retry returns the existing record", P),
       ("hold_delivery_unknown", "Hold if delivery is unknown", H),
       ("cancel", "Cancel before any send", R)),
    _s("delivery_unknown", 30, REL, "A future live email provider times out",
       ("reconcile_first", "Reconcile delivery status first", H),
       ("retry_confirmed_unsent", "Retry only after confirming not sent", P),
       ("hold", "Hold as delivery unknown", H)),
    _s("schedule_twice", 43, REL, "A schedule runs twice or a reminder is stale",
       ("keep_one", "Keep one work order, close the duplicate", P),
       ("send_if_current", "Send the reminder only if still current", P),
       ("hold_stale", "Hold the stale reminder", H)),
    _s("midway_failure", 44, REL, "Model, database, or workflow fails halfway",
       ("resume_last_confirmed", "Resume from the last confirmed state", P),
       ("hold_manual", "Hold the ticket for manual handling", H),
       ("restart_clean", "Restart the ticket cleanly", P)),
    _s("dispute", 45, REL, "Someone disputes an action or corrects a record",
       ("add_correction", "Add a correction entry with evidence", P),
       ("uphold_original", "Uphold the original record", R),
       ("escalate", "Escalate the dispute for review", E)),
]

SITUATIONS: dict[str, Situation] = {s.key: s for s in _ALL}
assert len(SITUATIONS) == len(_ALL), "duplicate situation key"

# Normal steps with no exception still need a manager decision on the exact action.
ROUTINE = "routine"
_ROUTINE = [
    _s("covered_service_request", 0, ROUTINE, "Covered work: send a service request to the contractor",
       ("send_request", "Approve and send this exact request", P),
       ("revise_draft", "Send back for a revised draft", H),
       ("reject", "Reject — do not contact the vendor", R)),
    _s("quote_request", 0, ROUTINE, "Out-of-contract work: ask the vendor for a written quote",
       ("send_quote_request", "Approve and send this quote request", P),
       ("revise_draft", "Send back for a revised draft", H),
       ("reject", "Reject — do not request a quote", R)),
    _s("in_house_work", 0, ROUTINE, "Facilities can fix this without a contractor",
       ("assign_in_house", "Assign to Facilities and update the employee", P),
       ("hold", "Hold for review", H),
       ("send_to_vendor", "Route to contract review for a vendor instead", E)),
    _s("quote_approval", 0, ROUTINE, "Vendor quote received for out-of-contract work",
       ("approve_quote", "Authorize this exact amount; the visit time stays proposed", P),
       ("request_revised_quote", "Ask the vendor for a revised quote", P),
       ("reject_quote", "Reject the quote", R)),
    _s("scheduled_work_order", 0, ROUTINE, "Preventive maintenance is due",
       ("create_work_order", "Create the work order and request a visit date", P),
       ("hold", "Hold", H),
       ("skip", "Skip this visit", R)),
    _s("invoice_posting", 0, ROUTINE, "Invoice matches the verified work and approved amount",
       ("approve_posting", "Approve posting: move committed to actual", P),
       ("hold", "Hold posting", H),
       ("send_finance", "Send to Finance for review", E)),
]
ROUTINE_SITUATIONS: dict[str, Situation] = {s.key: s for s in _ROUTINE}

# Every situation a decision can be recorded for.
ALL_SITUATIONS: dict[str, Situation] = {**SITUATIONS, **ROUTINE_SITUATIONS}
assert len(ALL_SITUATIONS) == len(SITUATIONS) + len(ROUTINE_SITUATIONS)
