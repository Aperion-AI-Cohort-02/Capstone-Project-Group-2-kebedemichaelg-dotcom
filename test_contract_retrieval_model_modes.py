"""Compare deterministic fictional contract retrieval; the provider is always mocked."""
import json
import os
from contextlib import ExitStack
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

ID = "DEMO-HVAC-2026"
CLAUSE = (1, "C-17", "Building A air-handler filters must be replaced every 90 days.")
PREFIX = "/portal/api/"


def main():
    with TemporaryDirectory() as temporary, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "FACILITIES_RUNTIME_MODE": "demo", "FACILITIES_SPLIT_DATA_DIR": temporary,
            "FACILITIES_FRONTEND_KEY": "synthetic-contract-comparison-private",
            "FACILITIES_ADVISOR_CHAT_GEMINI": "1", "FACILITIES_GEMINI_DEMO": "0",
            "FACILITIES_EMPLOYEE_A_PASSWORD": "synthetic-contract-employee-a",
            "FACILITIES_EMPLOYEE_B_PASSWORD": "synthetic-contract-employee-b",
            "FACILITIES_MANAGER_PASSWORD": "synthetic-contract-test-manager",
        }))
        from backend.src.facilities.api.split_app import create_app
        from backend.src.facilities.agents import contract_workspace, gemini_contract
        from planned_contracts import find_planned_clauses, seed_planned_contracts

        calls = []
        def simulated_provider(payload, **_):
            try:
                parsed = json.loads(payload)
            except (ValueError, TypeError):
                parsed = {}
            if parsed.get("operation") == "contract_lookup":
                assert set(parsed) == {"operation", "templates"}
                assert ID not in payload and "Building A" not in payload
                calls.append("static_template_choice")
                return "1"
            calls.append("other_route_mocked")
            raise RuntimeError("No external model calls allowed in this test")
        stack.enter_context(patch.object(gemini_contract, "_explain", side_effect=simulated_provider))
        clock = stack.enter_context(patch.object(contract_workspace, "date"))
        clock.today.return_value = date(2026, 12, 25)
        app = create_app()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close)
        seed_planned_contracts()
        client = stack.enter_context(TestClient(app, headers={
            "X-Facilities-Frontend-Key": os.environ["FACILITIES_FRONTEND_KEY"]}))
        response = client.post(PREFIX + "session", json={
            "username": "manager", "password": os.environ["FACILITIES_MANAGER_PASSWORD"]})
        assert response.status_code == 200

        def fetch(building, use_gemini):
            before = len(calls)
            result = client.post(PREFIX + "chat", json={
                "message": "Do we have an HVAC contract for Building " + building + "?",
                "use_gemini": use_gemini})
            assert result.status_code == 200, result.status_code
            pdf = client.get("/portal/contract-source/" + ID)
            assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
            clause = find_planned_clauses(ID, {"C-17"})
            assert CLAUSE in clause
            return result.json(), sha256(pdf.content).hexdigest(), calls[before:]

        off, pdf_off, calls_off = fetch("A", False)
        on, pdf_on, calls_on = fetch("A", True)
        for field in ("contracts", "evidence", "links", "lookup_outcome", "workspace_view"):
            assert off[field] == on[field], field
        assert off["lookup_outcome"] == "match" and pdf_off == pdf_on
        selected, = off["contracts"]
        assert (selected["document_id"], selected["site"], selected["asset_id"]) == (ID, "Building A", "AHU-204")
        assert "site-specific" in off["reply"] and "does not establish nationwide coverage" in off["reply"]
        assert off["source"] == "records" and on["source"] == "gemini", (off["source"], on["source"], calls)
        assert on["presentation"] == "verified_records" and on["reply"].endswith(off["reply"])
        assert not calls_off and calls_on.count("static_template_choice") == 1

        miss_off, _, miss_off_calls = fetch("Z", False)
        miss_on, _, miss_on_calls = fetch("Z", True)
        assert miss_off == miss_on
        assert miss_off["lookup_outcome"] == "missing"
        assert "couldn't verify" in miss_off["reply"] and "Building Z" in miss_off["reply"]
        assert not miss_off["contracts"] and not miss_off["evidence"] and not miss_off["links"]
        assert "static_template_choice" not in miss_off_calls + miss_on_calls
        print(json.dumps({
            "check": "contract_retrieval_on_off",
            "passed": True, "external_model_calls": 0,
            "provider_enabled_mode": "simulated constant-template selection",
            "agreement": ID, "site": selected["site"], "asset": selected["asset_id"],
            "clause": CLAUSE[1], "page": CLAUSE[0], "exact_clause_text": CLAUSE[2],
            "pdf_sha256": pdf_off, "coverage": "site-specific, not proof of nationwide coverage",
            "positive_evidence_identical": True, "negative_result_identical": True,
            "negative_site": "Building Z", "negative_outcome": miss_off["lookup_outcome"],
        }, indent=2))


if __name__ == "__main__":
    main()
