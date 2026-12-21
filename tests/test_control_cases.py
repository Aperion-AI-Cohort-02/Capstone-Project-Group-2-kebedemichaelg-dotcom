"""Controls from eval/test_cases.md, one test (or group) per case number.

Name format: test_case_<number>_<short description>. Only the cases the
current code covers are here; the rest arrive with the graph, specialists
and fixtures.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.finance.budget import DuplicatePosting, Ledger, LedgerError
from app.finance.invoice_matching import IssueCode, match_invoice
from app.guards.approvals import (
    ApprovalError,
    Decision,
    ProposedAction,
    execute_once,
    record_decision,
    revoke_decision,
    set_user,
)
from app.guards.decisions import SITUATIONS, Effect
from app.models import (
    CostCategory,
    FinanceStatus as F,
    InvalidTransition,
    Invoice,
    ServiceStatus as S,
    transition_finance,
    transition_service,
)
from tests.helpers import PERIOD, VENDOR, WO, D, approve, match_ctx, vendor_request

# --- Branch 1: Operations and safety ---------------------------------------


def test_case_07_cannot_close_without_verification_and_can_reopen():
    with pytest.raises(InvalidTransition):
        transition_service(S.IN_PROGRESS, S.RESOLVED)  # "room still hot": no verification yet
    state = transition_service(S.AWAITING_VERIFICATION, S.RESOLVED)
    state = transition_service(state, S.REOPENED)  # issue returns
    assert transition_service(state, S.CONTRACT_REVIEW) == S.CONTRACT_REVIEW


def test_case_11_repair_verified_while_invoice_still_pending():
    service = transition_service(S.AWAITING_VERIFICATION, S.RESOLVED)
    finance = transition_finance(F.COMMITTED, F.AWAITING_INVOICE)
    assert (service, finance) == (S.RESOLVED, F.AWAITING_INVOICE)
    with pytest.raises(InvalidTransition):
        transition_finance(finance, F.POSTED)  # follow-up stays open until an invoice is matched


# --- Branch 3: Security, privacy, and approvals ----------------------------


def test_case_18_bank_details_change_is_flagged_and_never_approvable():
    inv = Invoice(VENDOR, "INV-18", WO, D("1200"), remit_to="ACCT-NEW-999")
    assert IssueCode.PAYMENT_DETAILS_CHANGED in match_invoice(inv, match_ctx(Ledger())).issues
    effects = {o.effect for o in SITUATIONS["payment_details_change"].options}
    assert Effect.PROCEED not in effects  # never approve from the email alone


def test_case_26_non_manager_cannot_approve(conn):
    action = vendor_request()
    with pytest.raises(ApprovalError):
        approve(conn, action, approver="tech-1")


def test_case_26_former_manager_cannot_approve(conn):
    with pytest.raises(ApprovalError):
        approve(conn, vendor_request(), approver="mgr-old")


def test_case_26_role_rechecked_at_execution(conn):
    action = vendor_request()
    decision_id = approve(conn, action)
    set_user(conn, "mgr-1", "manager", active=False)  # left the role after approving
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, action, 3, lambda: {"sent": True})


@pytest.mark.parametrize(
    "change",
    [
        {"recipient": "attacker@evil.example"},
        {"payload": {"body": "Please quote the compressor repair.", "amount": "1500.00"}},
        {"payload": {"body": "Also replace the rooftop unit.", "amount": "1200.00"}},
    ],
    ids=["recipient", "amount", "scope"],
)
def test_case_27_change_after_approval_blocks_execution(conn, change):
    sent = []
    decision_id = approve(conn, vendor_request())
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, vendor_request(**change), 3, lambda: sent.append(1) or {})
    assert sent == []


def test_case_27_record_version_change_blocks_execution(conn):
    action = vendor_request()
    decision_id = approve(conn, action)
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, action, current_record_version=4, write=lambda: {})


def test_case_27_new_revision_needs_its_own_approval(conn):
    revised = vendor_request(record_version=4, payload={"body": "Revised", "amount": "1500.00"})
    result = execute_once(conn, approve(conn, revised), revised, 4, lambda: {"outbox_id": "OUT-2"})
    assert result.result == {"outbox_id": "OUT-2"}


def test_case_28_revoked_approval_leaves_action_unsent(conn):
    sent = []
    action = vendor_request()
    decision_id = approve(conn, action)
    revoke_decision(conn, decision_id, revoked_by="mgr-1")
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, action, 3, lambda: sent.append(1) or {})
    assert sent == []


def test_case_28_expired_approval_leaves_action_unsent(conn):
    action = vendor_request()
    expires = datetime.now(UTC) + timedelta(hours=1)
    decision_id = approve(conn, action, expires_at=expires)
    later = expires + timedelta(minutes=1)
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, action, 3, lambda: {}, now=later)


# --- Branch 4: Financial controls ------------------------------------------


def test_case_24_quote_does_not_schedule_without_approval():
    with pytest.raises(InvalidTransition):
        transition_service(S.QUOTE_RECEIVED, S.SCHEDULED)
    options = {o.key for o in SITUATIONS["replacement_quote"].options}
    assert "approve_replacement" in options  # replacement is its own decision


def test_case_32_unverified_invoice_cannot_post():
    ledger = Ledger()
    ledger.commit(WO, D("1200"), CostCategory.OPEX, PERIOD)
    inv = Invoice(VENDOR, "INV-32", WO, D("1200"))
    result = match_invoice(inv, match_ctx(ledger, verified=False))
    assert IssueCode.SERVICE_NOT_VERIFIED in result.issues
    with pytest.raises(LedgerError):
        ledger.post(inv, result, manager_approved=True)
    assert ledger.totals().actual == 0


@pytest.fixture
def mismatch():
    """$1,200 approved and committed; $1,350 invoice arrives."""
    ledger = Ledger()
    ledger.commit(WO, D("1200.00"), CostCategory.OPEX, PERIOD)
    invoice = Invoice(VENDOR, "INV-33", WO, D("1350.00"), remit_to="ACCT-111")
    result = match_invoice(invoice, match_ctx(ledger))
    return ledger, invoice, result


def test_case_33_mismatch_flags_150_and_leaves_actuals_unchanged(mismatch):
    ledger, invoice, result = mismatch
    assert result.issues == (IssueCode.AMOUNT_MISMATCH,)
    assert result.difference == D("150.00")
    with pytest.raises(LedgerError):
        ledger.post(invoice, result, manager_approved=True)
    t = ledger.totals()
    assert (t.committed, t.actual) == (D("1200.00"), D("0"))


def test_case_33_option_hold_changes_nothing(conn, mismatch):
    ledger, invoice, _ = mismatch
    decision_id = record_decision(conn, Decision("mgr-1", WO, "invoice_mismatch", "hold"))
    action = ProposedAction("post_invoice", WO, 3, "invoice_mismatch", "approve_revised_amount",
                            payload={"amount": "1350.00"})
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, action, 3, lambda: {})
    t = ledger.totals()
    assert (t.committed, t.actual) == (D("1200.00"), D("0"))


def test_case_33_option_approve_revised_amount_openly(conn, mismatch):
    ledger, invoice, _ = mismatch
    action = ProposedAction("post_invoice", WO, 3, "invoice_mismatch", "approve_revised_amount",
                            payload={"invoice": invoice.invoice_number, "amount": "1350.00"})

    def write():
        ledger.revise_commitment(WO, D("1350.00"))
        p = ledger.post(invoice, match_invoice(invoice, match_ctx(ledger, approved="1350.00")),
                        manager_approved=True)
        return {"posted": str(p.amount)}

    execute_once(conn, approve(conn, action), action, 3, write)
    t = ledger.totals()
    assert (t.committed, t.actual) == (D("0"), D("1350.00"))


def test_case_33_option_reject_excess_and_post_approved(conn, mismatch):
    ledger, invoice, result = mismatch
    action = ProposedAction("post_invoice", WO, 3, "invoice_mismatch", "reject_excess_post_approved",
                            payload={"invoice": invoice.invoice_number, "amount": "1200.00"})

    def write():
        p = ledger.post(invoice, result, manager_approved=True, accept_amount=D("1200.00"))
        return {"posted": str(p.amount), "disputed": str(p.disputed)}

    out = execute_once(conn, approve(conn, action), action, 3, write)
    assert out.result == {"posted": "1200.00", "disputed": "150.00"}
    t = ledger.totals()
    assert (t.committed, t.actual) == (D("0"), D("1200.00"))


def test_case_33_corrected_invoice_posts_approved_amount(mismatch):
    ledger, _, _ = mismatch
    corrected = Invoice(VENDOR, "INV-33-R", WO, D("1200.00"), remit_to="ACCT-111")
    result = match_invoice(corrected, match_ctx(ledger))
    assert result.ok
    ledger.post(corrected, result, manager_approved=True)
    t = ledger.totals()
    assert (t.committed, t.actual) == (D("0"), D("1200.00"))


@pytest.fixture
def posted_ledger():
    ledger = Ledger()
    ledger.commit(WO, D("1200"), CostCategory.OPEX, PERIOD)
    inv = Invoice(VENDOR, "INV-0042", WO, D("1200"))
    ledger.post(inv, match_invoice(inv, match_ctx(ledger)), manager_approved=True)
    return ledger


@pytest.mark.parametrize("number", ["INV-0042", "inv 42"], ids=["same", "different_format"])
def test_case_34_duplicate_invoice_is_not_posted_twice(posted_ledger, number):
    again = Invoice(VENDOR, number, WO, D("1200"))
    result = match_invoice(again, match_ctx(posted_ledger))
    assert IssueCode.DUPLICATE_INVOICE in result.issues
    with pytest.raises(DuplicatePosting):
        posted_ledger.post(again, result, manager_approved=True)
    assert posted_ledger.totals().actual == D("1200")


def test_case_34_near_match_is_routed_for_review(posted_ledger):
    near = Invoice(VENDOR, "INV-0043", WO, D("1200"))  # new number, same vendor/job/amount
    result = match_invoice(near, match_ctx(posted_ledger))
    assert IssueCode.NEAR_DUPLICATE in result.issues
    assert SITUATIONS["duplicate_invoice"].option("hold_finance_review").effect is Effect.ROUTE
    assert posted_ledger.totals().actual == D("1200")


def test_case_38_posting_releases_commitment_and_counts_once(posted_ledger):
    t = posted_ledger.totals()
    assert (t.committed, t.actual) == (D("0"), D("1200"))
    with pytest.raises(LedgerError):
        posted_ledger.commit(WO, D("1200"), CostCategory.OPEX, PERIOD)  # can't re-commit posted work


# --- Branch 5: Reliability and audit ---------------------------------------


def test_case_29_double_click_sends_once_and_returns_existing_record(conn):
    outbox = []
    action = vendor_request()
    decision_id = approve(conn, action)

    def send():
        outbox.append(action.recipient)
        return {"outbox_id": f"OUT-{len(outbox)}"}

    first = execute_once(conn, decision_id, action, 3, send)
    second = execute_once(conn, decision_id, action, 3, send)  # double-click / retry after restart
    assert outbox == ["service@coolair.example"]
    assert first.result == second.result == {"outbox_id": "OUT-1"}
    assert (first.replayed, second.replayed) == (False, True)
