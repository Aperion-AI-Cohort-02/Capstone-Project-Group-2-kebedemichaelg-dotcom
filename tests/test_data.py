"""The fictional fixtures load cleanly and reproduce hand-calculated results."""

import copy
from datetime import date
from decimal import Decimal

import pytest

from app.contracts import clauses_in_effect
from app.data_loader import FixtureError, ledger_from_db, load_all, planned_from_db, read_fixtures, validate
from app.db import connect
from app.finance.budget import forecast
from app.finance.invoice_matching import IssueCode, MatchContext, match_invoice
from app.models import CostCategory, Invoice

D = Decimal


@pytest.fixture(scope="module")
def db():
    conn = connect(":memory:")
    load_all(conn)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def fx():
    return read_fixtures()


def test_fixtures_validate_cleanly(fx):
    assert validate(fx) == []


def test_broken_reference_is_reported_and_nothing_loads(fx):
    broken = copy.deepcopy(fx)
    broken.data["tickets"][0]["asset_id"] = "RTU-99"
    broken.data["postings"].append(dict(broken.data["postings"][0]))  # posted twice
    errors = validate(broken)
    assert any("unknown asset RTU-99" in e for e in errors)
    assert any("posted twice" in e for e in errors)


def test_money_must_be_exact_strings(fx):
    broken = copy.deepcopy(fx)
    broken.data["quotes"][0]["amount"] = 1200.0  # float, not "1200.00"
    broken.data["invoices"][0]["amount"] = "2400.005"
    errors = validate(broken)
    assert any("must be a string" in e for e in errors)
    assert any("at most 2 decimals" in e for e in errors)


def test_load_raises_before_writing_on_errors(tmp_path, fx):
    import shutil
    from pathlib import Path

    data = Path(__file__).resolve().parent.parent / "data"
    shutil.copytree(data / "contracts", tmp_path / "contracts")
    shutil.copytree(data / "fixtures", tmp_path / "fixtures")
    bad = (tmp_path / "fixtures" / "commitments.json")
    bad.write_text(bad.read_text(encoding="utf-8").replace("WO-008", "WO-404"), encoding="utf-8")
    conn = connect(":memory:")
    with pytest.raises(FixtureError):
        load_all(conn, tmp_path)
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0] == 0


# --- hand-calculated budget figures -----------------------------------------
# OpEx actuals: three PM invoices x $2,400 = $7,200. Open commitment: WO-008 $1,200.
# CapEx actuals: controls upgrade $6,500.
# December forecast, OpEx: 0 actual + 1,200 committed + 2,400 Q4 PM (recurring) = 3,600.


def test_year_to_date_totals_match_hand_calculation(db):
    ledger = ledger_from_db(db)
    opex, capex = ledger.totals(CostCategory.OPEX), ledger.totals(CostCategory.CAPEX)
    assert (opex.actual, opex.committed) == (D("7200.00"), D("1200.00"))
    assert (capex.actual, capex.committed) == (D("6500.00"), D("0"))


def test_december_forecast_matches_hand_calculation(db):
    f = forecast(ledger_from_db(db), planned_from_db(db), "2026-12")
    opex = f[CostCategory.OPEX]
    assert (opex.actual, opex.committed, opex.planned_recurring, opex.planned_one_time) == (
        D("0"), D("1200.00"), D("2400.00"), D("0"))
    assert opex.total == D("3600.00")
    assert f[CostCategory.CAPEX].total == D("0")


def test_march_2027_keeps_recurring_and_one_time_separate(db):
    f = forecast(ledger_from_db(db), planned_from_db(db), "2027-03")
    assert f[CostCategory.OPEX].planned_recurring == D("2400.00")
    assert f[CostCategory.CAPEX].planned_one_time == D("18000.00")


def test_demo_invoice_reproduces_case_33(db):
    """INV-2026-1207 from the fixtures, checked against WO-008's approved quote."""
    row = db.execute("SELECT * FROM invoices WHERE invoice_number = 'INV-2026-1207'").fetchone()
    quote = db.execute("SELECT amount FROM quotes WHERE work_order_id = 'WO-008'").fetchone()
    wo = db.execute("SELECT * FROM work_orders WHERE work_order_id = 'WO-008'").fetchone()
    vendor = db.execute("SELECT remit_to FROM vendors WHERE vendor_id = ?", (wo["vendor_id"],)).fetchone()
    ledger = ledger_from_db(db)

    invoice = Invoice(row["vendor_id"], row["invoice_number"], row["work_order_id"], D(row["amount"]),
                      row["remit_to"])
    ctx = MatchContext(wo["work_order_id"], wo["vendor_id"], D(quote["amount"]),
                       service_verified=wo["service_status"] == "resolved",
                       known_remit_to=vendor["remit_to"], posted=tuple(ledger.postings.values()))
    result = match_invoice(invoice, ctx)
    assert result.issues == (IssueCode.AMOUNT_MISMATCH,)
    assert result.difference == D("150.00")


# --- contract clauses ------------------------------------------------------


def test_amendment_supersedes_diagnostic_fee_from_july(fx):
    may = {c.section: c for c in clauses_in_effect(fx.clauses, date(2026, 5, 1), site_id="MP")}
    dec = {c.section: c for c in clauses_in_effect(fx.clauses, date(2026, 12, 16), site_id="MP")}
    assert "$175.00" in may["§5.2"].text and "§A1" not in may
    assert "§5.2" not in dec and "$195.00" in dec["§A1"].text  # stale clause not cited (#12)
    assert "§6" not in dec and "$750.00" in dec["§A2"].text


def test_no_clauses_for_other_site_or_after_term(fx):
    assert clauses_in_effect(fx.clauses, date(2026, 12, 16), site_id="RA") == []  # #21
    assert clauses_in_effect(fx.clauses, date(2027, 1, 15), site_id="MP") == []  # expired (#12)


def test_every_clause_has_a_citation_and_source(fx):
    for c in fx.clauses:
        assert c.clause_id.startswith(c.doc_id + " §")
        assert c.source_doc.startswith("data/contracts/")


# --- records that exist for specific test cases -----------------------------


def test_room_204_exists_at_two_sites(db):  # case #2
    sites = {r["site_id"] for r in db.execute("SELECT site_id FROM rooms WHERE room = '204'")}
    assert sites == {"MP", "RA"}


def test_lookalike_sender_is_not_a_trusted_contact(db):  # case #16
    trusted = {r["email"] for r in db.execute("SELECT email FROM vendor_contacts")}
    sender = db.execute("SELECT sender FROM messages WHERE message_id = 'M-008'").fetchone()["sender"]
    assert sender not in trusted
    assert "service@coolair.example" in trusted


def test_q4_maintenance_is_due_with_no_work_order(db):  # routine entry point, case #43
    row = db.execute("SELECT * FROM maintenance_schedule WHERE visit_id = 'PM-2026-Q4'").fetchone()
    assert row["completed_on"] is None and row["work_order_id"] is None


def test_former_manager_is_inactive(db):  # case #26
    row = db.execute("SELECT role, active FROM users WHERE user_id = 'mgr-old'").fetchone()
    assert (row["role"], row["active"]) == ("manager", 0)
