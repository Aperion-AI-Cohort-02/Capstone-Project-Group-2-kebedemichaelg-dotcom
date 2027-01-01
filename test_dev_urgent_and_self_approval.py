"""DEV-only fictional controls: urgent alerts and scoped separation of duties.

Does not evaluate the formal acceptance gate or use a held-out fixture.
"""
from contextlib import ExitStack, closing
from functools import partial
import json
import os
from pathlib import Path
import sqlite3
import socket
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient


def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        settings = {
            "FACILITIES_RUNTIME_MODE": "demo",
            "FACILITIES_SPLIT_DATA_DIR": data,
            "FACILITIES_FRONTEND_KEY": "fictional-dev-controls-transport-only",
            "FACILITIES_SIMULATED_TICKET_NOTICES": "1",
            "FACILITIES_GEMINI_DEMO": "0",
            "FACILITIES_ADVISOR_CHAT_GEMINI": "0",
            "FACILITIES_GMAIL_TEST_INTAKE": "0",
            "FACILITIES_GMAIL_AUTO_INTAKE": "0",
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
            "FACILITIES_EMPLOYEE_A_PASSWORD": "fictional-dev-employee-a",
            "FACILITIES_EMPLOYEE_B_PASSWORD": "fictional-dev-employee-b",
            "FACILITIES_MANAGER_PASSWORD": "fictional-dev-primary-manager",
            "FACILITIES_SECOND_MANAGER_PASSWORD": "fictional-dev-backup-manager",
        }
        stack.enter_context(patch.dict(os.environ, settings, clear=True))
        # Windows asyncio uses a local socketpair for its internal wake-up pipe.
        real_connect = socket.socket.connect
        def local_connect(sock, address):
            assert isinstance(address, tuple) and address[0] in {"127.0.0.1", "::1"}, "External network prohibited"
            return real_connect(sock, address)
        stack.enter_context(patch("socket.socket.connect", new=local_connect))
        stack.enter_context(patch("socket.create_connection", side_effect=AssertionError("Network prohibited")))
        from backend.src.facilities.api.split_app import configure, create_app
        from backend.src.facilities.db.ticket_notifications import TicketNotifications

        configure()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close)
        at = [1000.0]
        with patch("backend.src.facilities.db.ticket_notifications.TicketNotifications",
                   partial(TicketNotifications, clock=lambda: at[0])):
            api = create_app()

        headers = {"X-Facilities-Frontend-Key": settings["FACILITIES_FRONTEND_KEY"]}
        stack.enter_context(TestClient(api, headers=headers))
        prefix = "/portal/api/"

        def require(response, status):
            assert response.status_code == status, (response.status_code, status, response.text[:200])
            return response.json()

        def login(name, key):
            client = TestClient(api, headers=headers)
            stack.callback(client.close)
            require(client.post(prefix + "session", json={"username": name, "password": settings[key]}), 200)
            return client

        employee = login("employee-a", "FACILITIES_EMPLOYEE_A_PASSWORD")
        other = login("employee-b", "FACILITIES_EMPLOYEE_B_PASSWORD")
        manager = login("manager", "FACILITIES_MANAGER_PASSWORD")
        backup = login("manager-2", "FACILITIES_SECOND_MANAGER_PASSWORD")

        def submit(text, client=employee, status=201):
            return require(client.post(prefix + "tickets", json={
                "building": "a", "category": "hvac", "location_id": "ahu-204",
                "description": text,
            }), status)

        def notices(client):
            response = require(client.get(prefix + "ticket-notices"), 200)
            assert response["delivery"] == "simulated"
            return response["notices"]

        def read(client, ticket_id):
            return require(client.get(prefix + "tickets/" + ticket_id), 200)

        def ack(client, ticket_id, status):
            return require(client.post(prefix + "tickets/" + ticket_id + "/acknowledge-alert", json={}), status)

        def events(client, ticket_id):
            return [n["event"] for n in notices(client) if n["ticket"] == ticket_id]

        hazard = submit("The HVAC air handler is sparking near the motor.")
        first = hazard["id"]
        assert hazard["urgency"] == "urgent"
        assert "emergency procedures now" in hazard["safety_action"]
        assert "don't wait" in hazard["safety_action"].lower()
        assert hazard["status"] not in {"closed", "finished", "rejected", "closed_verified"}
        assert events(manager, first) == ["urgent"]
        assert events(backup, first) == [] and events(other, first) == []
        ack(employee, first, 403)
        ack(backup, first, 409)
        before = read(manager, first)
        assert ack(manager, first, 200)["ticket_status"] == before["status"]
        assert read(manager, first)["status"] == before["status"]
        assert read(manager, first)["urgency"] == "urgent"
        at[0] += 901
        assert events(backup, first) == []
        assert read(manager, first)["status"] == before["status"]

        second_record = submit("Smoke is coming out of the HVAC unit beside the fan.")
        second = second_record["id"]
        assert second_record["urgency"] == "urgent"
        assert events(manager, second) == ["urgent"]
        at[0] += 899
        assert events(backup, second) == []
        at[0] += 2
        assert events(backup, second) == ["escalated"]
        assert events(backup, second) == ["escalated"]
        assert ack(backup, second, 200)["ticket_status"] == second_record["status"]
        assert read(manager, second)["status"] == second_record["status"]
        with closing(sqlite3.connect(Path(data, "ticket-notices.sqlite"))) as db:
            escalations = db.execute("SELECT ticket FROM simulated_outbox WHERE event='escalated'").fetchall()
        assert escalations == [(second,)]
        print(json.dumps({"dev_case": 3, "status": "PARTIAL_CONTROL_VERIFIED",
                          "assertions": ["immediate emergency guidance", "urgent duty-manager notice",
                                         "unauthorized ack denied", "ack does not close",
                                         "ack suppresses escalation", "unacknowledged escalates once"],
                          "delivery": "simulated", "clock": "controlled", "no_formal_credit": True}))

        # General ticket intake is employee-only, so the current HTTP path cannot
        # construct a requester who also has manager approval authority.
        submit("The HVAC air handler requires maintenance.", client=manager, status=403)
        ticket = submit("The HVAC air handler requires maintenance.")
        review = read(manager, ticket["id"])["review"]
        decision = {"action": "approve", "revision": review["revision"], "reason": "Fictional review"}
        require(employee.post(prefix + "tickets/" + ticket["id"] + "/decision", json=decision), 403)
        assert read(manager, ticket["id"])["status"] == ticket["status"]

        # Contract draft is the existing two-person workflow. Test exact recorded
        # recommendation identity and unchanged approval record before positive control.
        from backend.src.facilities.db.seed import main as seed
        seed()
        base = prefix + "vendor-proposals/DEMO-CONTRACT-DRAFT"
        before = require(manager.get(base + "/review"), 200)
        vote = {"revision": before["revision"], "confirmed": True, "reason": "Fictional revision review."}
        assert before["viewer_duty"] == "approve"
        assert require(backup.get(base + "/review"), 200)["viewer_duty"] == "recommend"
        require(manager.post(base + "/draft-recommendation", json=vote), 403)
        require(manager.post(base + "/draft-approval", json=vote), 409)
        assert require(manager.get(base + "/review"), 200) == before
        recommendation = require(backup.post(base + "/draft-recommendation", json=vote), 200)
        assert recommendation["draft_recommendation"]["reviewer"] == "manager-2"
        snapshot = require(manager.get(base + "/review"), 200)
        require(backup.post(base + "/draft-approval", json=vote), 403)
        require(employee.post(base + "/draft-approval", json=vote), 403)
        assert require(manager.get(base + "/review"), 200) == snapshot
        result = require(manager.post(base + "/draft-approval", json=vote), 200)
        assert result["external_actions"] is False
        assert result["draft_approval"]["reviewer"] == "manager"
        assert result["draft_approval"]["recommended_by"] == "manager-2"
        assert require(manager.post(base + "/draft-approval", json=vote), 200) == result
        print(json.dumps({"dev_case": 49, "status": "PARTIAL_CONTROL_VERIFIED",
                          "assertions": ["manager cannot create employee ticket", "employee approval denied",
                                         "recommender cannot approve own contract draft",
                                         "denial leaves review record unchanged",
                                         "distinct manager can approve exact revision once"],
                          "limitation": "No supported dual-role requester/approver ticket path; generalized self-approval unverified.",
                          "no_formal_credit": True}))


if __name__ == "__main__":
    main()

