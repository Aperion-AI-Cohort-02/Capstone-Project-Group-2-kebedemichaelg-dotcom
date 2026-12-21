"""General ledger and forecast behaviour. Case-specific controls are in test_control_cases.py."""

import pytest

from app.finance.budget import Ledger, LedgerError, PlannedItem, forecast
from app.finance.invoice_matching import IssueCode, MatchContext, match_invoice
from app.models import CostCategory, Invoice, normalize_invoice_number
from tests.helpers import PERIOD, VENDOR, WO, D, match_ctx


def test_posting_requires_manager_approval():
    ledger = Ledger()
    ledger.commit(WO, D("1200"), CostCategory.OPEX, PERIOD)
    inv = Invoice(VENDOR, "INV-2", WO, D("1200"))
    with pytest.raises(LedgerError):
        ledger.post(inv, match_invoice(inv, match_ctx(ledger)), manager_approved=False)
    assert ledger.totals().actual == 0


def test_replayed_commitment_is_idempotent():
    ledger = Ledger()
    ledger.commit(WO, D("1200"), CostCategory.OPEX, PERIOD)
    ledger.commit(WO, D("1200"), CostCategory.OPEX, PERIOD)
    assert ledger.totals().committed == D("1200")
    with pytest.raises(LedgerError):
        ledger.commit(WO, D("999"), CostCategory.OPEX, PERIOD)


def test_wrong_vendor_and_work_order_are_flagged():
    inv = Invoice("V-UNKNOWN", "INV-6", "WO-OTHER", D("1200"))
    issues = match_invoice(inv, match_ctx(Ledger())).issues
    assert IssueCode.WRONG_WORK_ORDER in issues
    assert IssueCode.VENDOR_MISMATCH in issues


def test_partial_acceptance_only_for_amount_only_mismatch():
    ledger = Ledger()
    ledger.commit(WO, D("1200"), CostCategory.OPEX, PERIOD)
    inv = Invoice(VENDOR, "INV-7", WO, D("1350"), remit_to="ACCT-999")  # also changed bank details
    result = match_invoice(inv, match_ctx(ledger))
    with pytest.raises(LedgerError):
        ledger.post(inv, result, manager_approved=True, accept_amount=D("1200"))
    assert ledger.totals().actual == 0


@pytest.mark.parametrize("raw", ["INV-0042", "inv 42", "INV0042", " Inv-42 "])
def test_invoice_number_normalization(raw):
    assert normalize_invoice_number(raw) == "INV42"


def test_normalization_keeps_inner_zeros():
    assert normalize_invoice_number("INV-1002") == "INV1002"


def test_forecast_separates_capex_opex_and_recurring_without_double_count():
    ledger = Ledger()
    ledger.commit("WO-A", D("1200"), CostCategory.OPEX, PERIOD)  # open repair commitment
    ledger.commit("WO-B", D("5000"), CostCategory.CAPEX, PERIOD)
    inv = Invoice(VENDOR, "INV-B", "WO-B", D("5000"))
    b_ctx = MatchContext("WO-B", VENDOR, D("5000"), service_verified=True)
    ledger.post(inv, match_invoice(inv, b_ctx), manager_approved=True)

    planned = [
        PlannedItem("P-MAINT", D("800"), CostCategory.OPEX, PERIOD, recurring=True),
        PlannedItem("P-REPAIR", D("1200"), CostCategory.OPEX, PERIOD, recurring=False, work_order_id="WO-A"),
        PlannedItem("P-UNIT", D("3000"), CostCategory.CAPEX, PERIOD, recurring=False),
        PlannedItem("P-NEXT", D("800"), CostCategory.OPEX, "2027-01", recurring=True),
    ]
    f = forecast(ledger, planned, PERIOD)

    opex = f[CostCategory.OPEX]
    assert (opex.actual, opex.committed, opex.planned_recurring, opex.planned_one_time) == (
        D("0"), D("1200"), D("800"), D("0"),  # P-REPAIR already counted as WO-A commitment
    )
    assert opex.total == D("2000")

    capex = f[CostCategory.CAPEX]
    assert (capex.actual, capex.committed, capex.planned_one_time) == (D("5000"), D("0"), D("3000"))
    assert capex.total == D("8000")
