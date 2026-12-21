"""Small builders shared by tests."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.finance.budget import Ledger
from app.finance.invoice_matching import MatchContext
from app.guards.approvals import Decision, ProposedAction, record_decision

D = Decimal
WO = "WO-001"
VENDOR = "V-COOLAIR"
PERIOD = "2026-12"


def vendor_request(**overrides) -> ProposedAction:
    base = dict(
        action_type="send_vendor_request",
        work_order_id=WO,
        record_version=3,
        situation="no_supporting_clause",
        option="approve_out_of_contract",
        recipient="service@coolair.example",
        payload={"body": "Please quote the compressor repair.", "amount": "1200.00"},
    )
    base.update(overrides)
    return ProposedAction(**base)


def approve(conn, action: ProposedAction, approver: str = "mgr-1",
            expires_at: datetime | None = None) -> int:
    """Record a manager decision choosing the action's PROCEED option."""
    return record_decision(conn, Decision(
        approver_id=approver,
        work_order_id=action.work_order_id,
        situation=action.situation,
        option=action.option,
        action_fingerprint=action.fingerprint(),
        expires_at=expires_at,
    ))


def match_ctx(ledger: Ledger, approved: str = "1200.00", verified: bool = True) -> MatchContext:
    return MatchContext(
        work_order_id=WO,
        approved_vendor_id=VENDOR,
        approved_amount=D(approved),
        service_verified=verified,
        known_remit_to="ACCT-111",
        posted=tuple(ledger.postings.values()),
    )
