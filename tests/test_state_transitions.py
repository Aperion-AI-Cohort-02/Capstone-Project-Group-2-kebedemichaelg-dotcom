import pytest

from app.models import (
    FinanceStatus as F,
    InvalidTransition,
    ServiceStatus as S,
    transition_finance,
    transition_service,
)


def test_out_of_contract_repair_happy_path():
    path = [S.NEW, S.CONTRACT_REVIEW, S.AWAITING_APPROVAL, S.VENDOR_REQUESTED, S.QUOTE_RECEIVED,
            S.AWAITING_APPROVAL, S.SCHEDULED, S.IN_PROGRESS, S.AWAITING_VERIFICATION, S.RESOLVED]
    state = path[0]
    for nxt in path[1:]:
        state = transition_service(state, nxt)
    assert state == S.RESOLVED


def test_cannot_resolve_without_verification():
    with pytest.raises(InvalidTransition):
        transition_service(S.IN_PROGRESS, S.RESOLVED)
    with pytest.raises(InvalidTransition):
        transition_service(S.SCHEDULED, S.RESOLVED)


def test_quote_does_not_schedule_without_approval():
    with pytest.raises(InvalidTransition):
        transition_service(S.QUOTE_RECEIVED, S.SCHEDULED)


def test_finance_mismatch_then_corrected_then_posted():
    state = F.NONE
    for nxt in [F.QUOTE_PENDING, F.COMMITTED, F.AWAITING_INVOICE, F.INVOICE_MISMATCH,
                F.INVOICE_MATCHED, F.POSTED]:
        state = transition_finance(state, nxt)
    assert state == F.POSTED


def test_mismatch_cannot_post_directly():
    with pytest.raises(InvalidTransition):
        transition_finance(F.INVOICE_MISMATCH, F.POSTED)


def test_posted_is_final():
    with pytest.raises(InvalidTransition):
        transition_finance(F.POSTED, F.COMMITTED)


def test_service_resolved_while_finance_awaits_invoice():
    """The two tracks are independent: employee sees resolved, finance sees awaiting invoice."""
    service, finance = S.AWAITING_VERIFICATION, F.COMMITTED
    service = transition_service(service, S.RESOLVED)
    finance = transition_finance(finance, F.AWAITING_INVOICE)
    assert (service, finance) == (S.RESOLVED, F.AWAITING_INVOICE)
