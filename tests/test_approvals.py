"""General behaviour of the decision catalog and the approval guard.

Case-specific controls are in test_control_cases.py.
"""

from collections import Counter

import pytest

from app.guards.approvals import ApprovalError, Decision, ProposedAction, execute_once, record_decision
from app.guards.decisions import SITUATIONS, Effect
from tests.helpers import WO, approve, vendor_request


def test_catalog_covers_all_45_cases_with_three_fitting_options():
    assert len(SITUATIONS) == 45
    assert all(len(s.options) == 3 for s in SITUATIONS.values())
    numbers = Counter(s.case for s in SITUATIONS.values())
    # The source list reuses 8 and 9 and skips 22 and 31 (flagged for group review).
    assert numbers[8] == 2 and numbers[9] == 2
    assert 22 not in numbers and 31 not in numbers
    branches = Counter(s.branch for s in SITUATIONS.values())
    assert branches == {"operations": 11, "contract_ai": 4, "security": 12, "financial": 11, "reliability": 7}


def test_options_are_not_just_approve_reject():
    for s in SITUATIONS.values():
        keys = {o.key for o in s.options}
        assert keys != {"approve", "reject"}, s.key


def test_decision_option_must_fit_the_situation():
    with pytest.raises(KeyError):
        Decision("mgr-1", WO, "invoice_mismatch", "approve")  # generic option does not fit


def test_proceed_decision_must_name_the_exact_action():
    with pytest.raises(ValueError):
        Decision("mgr-1", WO, "invoice_mismatch", "approve_revised_amount")


def test_non_proceed_options_cannot_carry_actions():
    with pytest.raises(ValueError):
        vendor_request(situation="invoice_mismatch", option="hold")


@pytest.mark.parametrize("option", ["hold", "send_finance"])
def test_hold_or_route_decision_runs_nothing(conn, option):
    situation = "totals_dont_add_up" if option == "send_finance" else "invoice_mismatch"
    decision_id = record_decision(conn, Decision("mgr-1", WO, situation, option))
    assert SITUATIONS[situation].option(option).effect is not Effect.PROCEED
    action = vendor_request()
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, action, 3, lambda: {"sent": True})


def test_valid_decision_executes(conn):
    action = vendor_request()
    result = execute_once(conn, approve(conn, action), action, 3, lambda: {"outbox_id": "OUT-1"})
    assert result.result == {"outbox_id": "OUT-1"} and not result.replayed


def test_failed_write_records_nothing_and_can_be_retried(conn):
    action = vendor_request()
    decision_id = approve(conn, action)

    def boom():
        raise RuntimeError("mail server down")

    with pytest.raises(RuntimeError):
        execute_once(conn, decision_id, action, 3, boom)
    assert conn.execute("SELECT COUNT(*) FROM executed_actions").fetchone()[0] == 0
    assert execute_once(conn, decision_id, action, 3, lambda: {"outbox_id": "OUT-1"}).replayed is False


def test_decision_for_another_option_does_not_authorize(conn):
    revised = vendor_request(situation="invoice_mismatch", option="approve_revised_amount",
                             action_type="post_invoice", payload={"amount": "1350.00"})
    partial = ProposedAction("post_invoice", WO, 3, "invoice_mismatch", "reject_excess_post_approved",
                             payload={"amount": "1200.00"})
    decision_id = approve(conn, partial)
    with pytest.raises(ApprovalError):
        execute_once(conn, decision_id, revised, 3, lambda: {"posted": True})
