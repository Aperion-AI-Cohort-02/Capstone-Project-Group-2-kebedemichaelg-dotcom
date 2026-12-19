"""Repeatable Room 204 repair-to-invoice walkthrough; temporary DBs, no network."""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import os
import sqlite3
import subprocess
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient


WO = "WO-GEMINI-DEMO-HVAC204"
OVERAGE = "WO-GEMINI-DEMO-REPAIR-OVERAGE"
CORRECTED = "WO-GEMINI-DEMO-REPAIR-CORRECTED"
LEDGER = "/portal/api/invoice-ledger"
DEMO_SETTINGS = {
    "FACILITIES_ROLE_DEMO": "1",
    "FACILITIES_INVOICE_LEDGER_DEMO": "1",
    "FACILITIES_GEMINI_DEMO": "1",
    "FACILITIES_GMAIL_TEST_INTAKE": "0",
    "FACILITIES_GMAIL_AUTO_INTAKE": "0",
    "FACILITIES_DOCUMENT_DB": ":memory:",
}
USERS = {
    "FACILITIES_MANAGER_PASSWORD": "fixture-manager-local-only",
    "FACILITIES_MANAGER_B_PASSWORD": "fixture-manager-b-local-only",
    "FACILITIES_EMPLOYEE_A_PASSWORD": "fixture-employee-a-local-only",
    "FACILITIES_EMPLOYEE_B_PASSWORD": "fixture-employee-b-local-only",
}
MANAGER = ("manager", USERS["FACILITIES_MANAGER_PASSWORD"])


def expect(response, status=200):
    assert response.status_code == status, (response.status_code, response.text)
    return response.json()


def run():
    connection = sqlite3.connect
    with tempfile.TemporaryDirectory(prefix="room204-verification-") as temp:
        ledger_db = Path(temp) / "ledger.sqlite"


        def isolated_connect(database, *args, **kwargs):
            if str(database) == ":memory:" or Path(database).name == "checkpoints.sqlite":
                database = ":memory:"
            else:
                assert Path(database).resolve().is_relative_to(Path(temp).resolve()), database
            return connection(database, *args, **kwargs)

        # Import the application only after both credential and database isolation.
        with (
            patch.dict(os.environ, DEMO_SETTINGS),
            patch("sqlite3.connect", isolated_connect),
            patch("gemini_contract._explain", return_value="Fictional test advisory response."),
            patch("invoice_ledger._ledger_path", return_value=ledger_db),
        ):
            import app as server

            with (patch.object(server, "_load_env", return_value=USERS), patch.object(server, "_approval_store", return_value=Path(temp) / "approval.sqlite")):
                with TestClient(server.app, base_url="http://127.0.0.1",
                                client=("127.0.0.1", 5540)) as client:
                    def start(ticket, text):
                        return expect(client.post("/tickets", json={
                            "work_order_id": ticket, "employee_request": text,
                        }))

                    def import_review(review):
                        return expect(client.post(LEDGER + "/import", auth=MANAGER,
                                                  json={"review_id": review}))

                    def ledger_decision(row, action, *, work=False, status=200):
                        return expect(client.post(
                            LEDGER + f"/{row['id']}/decision", auth=MANAGER,
                            json={"action": action, "revision": row["revision"],
                                  "work_verified_for_demo": work}), status)

                    def totals(params=None):
                        return expect(client.get(LEDGER, auth=MANAGER, params=params))

                    saved = start(WO, "Room 204 is too hot; please check the air handler filter.")
                    assert saved["status"] == "paused_for_approval"
                    state = saved["state"]
                    assert state["ticket_category"] == "maintenance"
                    assert not state.get("manager_approved")
                    assert state["contract_service_id"] == "DEMO-HVAC-2026"
                    assert "C-17 / p. 1" in state["contract_citation"]
                    assert "F-02" in state["contract_pricing"]
                    assert state["contract_labor_estimate"] == "600.00"
                    assert state["contract_material_markup"] == "15%"
                    assert "Billable diagnostics" in state["contract_coverage"]
                    assert state["vendor_draft"]
                    print("PASS intake, cited terms, $600 labor minimum, unsent draft, manager pause.")

                    original = start(OVERAGE, f"Review invoice DEMO-INV-HVAC204 against {WO}.")
                    revised = start(CORRECTED, f"Review invoice DEMO-INV-HVAC204-CORRECTED against {WO}.")
                    assert original["status"] == revised["status"] == "paused_for_approval"
                    assert original["state"]["invoice_work_order_ref"] == revised["state"]["invoice_work_order_ref"] == WO
                    assert original["state"]["invoice_variance"] == "150.00"
                    assert revised["state"]["invoice_variance"] == "0.00"

                    bad, good = import_review(OVERAGE), import_review(CORRECTED)
                    assert bad["status"] == "hold_mismatch" and bad["cents"] == 75000
                    assert good["status"] == "pending_review" and good["cents"] == 60000
                    assert bad["work_order"] == good["work_order"] == WO
                    ledger_decision(bad, "approve", work=True, status=409)
                    ledger_decision(good, "simulate_paid", status=409)
                    blocked = ledger_decision(good, "approve", work=True, status=409)
                    assert "saved manager approval first" in blocked["detail"]
                    payload = {"approved": True, "approval_revision": saved["approval_revision"]}
                    assert payload["approval_revision"]
                    approval = expect(client.post(f"/tickets/{WO}/approve",
                                                   auth=MANAGER, json=payload))
                    if approval["status"] == "paused_for_approval":
                        raise AssertionError("The fictional $600 review should finish its single-approval path.")
                    assert approval["status"] == "finished" and approval["state"]["manager_approved"] is True
                    assert expect(client.get(f"/tickets/{WO}"))["state"]["manager_approved"] is True
                    print("PASS manager decision persisted; draft only, no vendor dispatch.")

                    ledger_decision(good, "approve", status=409)
                    print("PASS $150 overage remains on hold; completion attestation is required.")

                    approved = ledger_decision(good, "approve", work=True)
                    assert approved["status"] == "approved" and totals()["paid_total_cents"] == 0
                    from backend.src.facilities.reporting.metrics import summarize
                    before_payment = summarize([])
                    assert before_payment["approved_unpaid_cents"] == 60000, before_payment
                    assert before_payment["simulated_paid_cents"] == 0, before_payment
                    paid = ledger_decision(approved, "simulate_paid")
                    after_payment = summarize([])
                    assert after_payment["approved_unpaid_cents"] == 0, after_payment
                    assert after_payment["simulated_paid_cents"] == 60000, after_payment
                    assert after_payment["budget"] == before_payment["budget"], after_payment
                    assert paid["status"] == "simulated_paid" and paid["paid_at"]
                    ledger_decision(approved, "simulate_paid", status=409)
                    assert import_review(CORRECTED)["id"] == paid["id"]
                    data = totals()
                    assert len(data["invoices"]) == 2 and data["paid_total_cents"] == 60000
                    assert sum(e["status"] == "simulated_paid" for e in data["history"]) == 1
                    assert any(e["status"] == "approved_demo_work_verified" for e in data["history"])
                    paid_day = date.fromisoformat(paid["paid_at"][:10])
                    assert totals({"start": paid_day.isoformat(), "end": paid_day.isoformat()})["paid_total_cents"] == 60000
                    assert totals({"end": (paid_day - timedelta(days=1)).isoformat()})["paid_total_cents"] == 0
                    print("PASS approved is unpaid; simulated payment counts once and only in its paid-date window.")
                with closing(connection(ledger_db)) as db:
                    assert db.execute("SELECT COUNT(*) FROM invoices WHERE status='simulated_paid'").fetchone()[0] == 1

    base = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    print(f"PASS Room 204 proof; {datetime.now(timezone.utc).isoformat(timespec='seconds')}; "
          f"base {base}, tested current worktree. Fictional records, mock model; no live payment or mail.")


if __name__ == "__main__":
    run()