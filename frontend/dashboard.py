
"""Display verified queue counts, ledger figures, and a separate fictional budget."""
from html import escape

import streamlit as st


def currency(cents):
    if type(cents) is not int:
        return "Not available"
    dollars, fraction = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}${dollars:,}.{fraction:02d}"


def _queue(total, awaiting):
    if type(total) is not int or type(awaiting) is not int or not 0 <= awaiting <= total:
        st.info("The open-ticket breakdown is unavailable.")
        return
    if not total:
        st.html('<section class="dash-block"><h4>Open work queue</h4>'
                '<p>No open tickets.</p></section>')
        return
    other = total - awaiting
    share = awaiting / total
    display = []
    for color, name, n, pct in [
        ("amber", "Awaiting approval", awaiting, share),
        ("blue", "Other open tickets", other, 1-share),
    ]:
        display.append(f'<div><span class="dash-dot {color}" aria-hidden="true"></span>'
                       f'<span>{name}</span><strong>{n} <small>({pct:.0%})</small></strong></div>')
    st.html(f'<section class="dash-block"><h4>Open work queue <span>{total} open</span></h4>'
            '<p>The full bar is all open tickets, not percent complete.</p>'
            f'<div class="dash-stack" aria-hidden="true"><span class="amber" style="width:{share:.3%}"></span>'
            f'<span class="blue" style="width:{1-share:.3%}"></span></div>'
            f'<div class="dash-key">{"".join(display)}</div></section>')


def _ledger(totals):
    hold = totals.get("invoices_on_hold")
    hold_text = str(hold) if type(hold) is int and hold >= 0 else "Not available"
    paid = currency(totals.get("simulated_paid_cents"))
    unpaid = currency(totals.get("approved_unpaid_cents"))
    conflicts = totals.get("conflicting_approved_work_orders")
    excluded = " Conflicting approvals need review and are excluded." if type(conflicts) is int and conflicts > 0 else ""
    start = totals.get("paid_period_start")
    period = f"Since {escape(str(start))} (UTC). " if start else ""
    st.html('<section class="dash-ledger" aria-label="Invoice ledger summary">'
            '<article class="dash-card hold"><span>Invoices on hold</span>'
            f'<strong>{hold_text}</strong><p>Not paid. Review the ledger for the reason.</p></article>'
            '<article class="dash-card paid"><span>Paid this month (simulated)</span>'
            f'<strong>{escape(paid)}</strong><p>{period}Recorded demo payments only.</p></article>'
            '<article class="dash-card approved"><span>Approved, not yet paid</span>'
            f'<strong>{escape(unpaid)}</strong><p>Current approved invoices, excluding paid work orders.{excluded}</p>'
            '</article></section>')


def _axis_max(maximum):
    """Round the comparison axis up to an easily read value, not a budget target."""
    step = 100
    while maximum > 10 * step:
        step *= 10
    return next(n * step for n in (2, 4, 6, 8, 10) if n * step >= maximum)


def _tick(value):
    return currency(value).removesuffix(".00")


def _budget(budget):
    fields = (
        ("Recorded actuals", "Incurred costs in this snapshot", "ink", budget.get("actual_cents")),
        ("Committed", "Costs already committed", "blue", budget.get("committed_cents")),
        ("Sample forecast", "Illustrative future estimate", "purple", budget.get("forecast_cents")),
    )
    known = [value for _, _, _, value in fields if type(value) is int and value >= 0]
    if not known:
        st.caption("No budget snapshot is available.")
        return
    axis = _axis_max(max(known))
    rows = []
    for label, meaning, color, value in fields:
        valid = type(value) is int and value >= 0
        width = value / axis if valid else 0
        bar = f'<span class="{color}" style="width:{width:.3%}"></span>' if valid else ""
        rows.append(f'<div class="dash-budget-row"><div><strong>{label}</strong>'
                    f'<strong>{escape(currency(value) if valid else "Not available")}</strong></div>'
                    f'<small>{meaning}</small><div class="dash-money-track" aria-hidden="true">{bar}</div></div>')
    capex, opex = (budget.get("capex_actual_cents"), budget.get("opex_actual_cents"))
    breakdown = ""
    if type(capex) is int and type(opex) is int and capex >= 0 and opex >= 0 and capex+opex==budget.get("actual_cents"):
        breakdown = f'<p class="dash-budget-note">Actuals break down to {currency(capex)} capital and {currency(opex)} operating.</p>'
    st.html('<section class="dash-block dash-budget"><h4>Budget snapshot</h4>'
            '<p>Fictional, undated figures. Do not add these to the ledger totals.</p>'
            '<p>Bar lengths compare dollars on the same scale. The end is not a spending limit or a goal.</p>'
            f'{"".join(rows)}<div class="dash-axis" aria-hidden="true">'
            f'<span>{_tick(0)}</span><span>{_tick(axis//2)}</span><span>{_tick(axis)}</span></div>'
            f'{breakdown}</section>')


def dashboard_page(api):
    totals = api.metrics()
    _queue(totals.get("open_tickets"), totals.get("awaiting_approval"))
    _ledger(totals)
    _budget(totals.get("budget") or {})
