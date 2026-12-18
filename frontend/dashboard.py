"""Render the backend's totals; this module does not calculate them."""
import streamlit as st


def currency(cents):
    if type(cents) is not int:
        return "Not available"
    dollars, fraction = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}${dollars:,}.{fraction:02d}"


def dashboard_page(api):
    totals = api.metrics()
    columns = st.columns(4)
    for column, (label, field) in zip(columns, (
        ("Open tickets", "open_tickets"), ("Awaiting approval", "awaiting_approval"),
        ("Invoices on hold", "invoices_on_hold"), ("Paid (simulated)", "simulated_paid_cents"),
    )):
        value = totals.get(field)
        column.metric(label, currency(value) if field.endswith("_cents") else value)
    st.subheader("Budget")
    budget = totals.get("budget") or {}
    basis = budget.get("basis") or budget.get("status")
    if basis:
        st.caption({"seeded_fictional_snapshot": "Fictional budget snapshot"}.get(basis, str(basis)))
    cells = st.columns(5)
    for cell, (label, key) in zip(cells, (
        ("Actual", "actual_cents"), ("Committed", "committed_cents"),
        ("Forecast", "forecast_cents"), ("CapEx actual", "capex_actual_cents"),
        ("OpEx actual", "opex_actual_cents"),
    )):
        cell.metric(label, currency(budget.get(key)))
