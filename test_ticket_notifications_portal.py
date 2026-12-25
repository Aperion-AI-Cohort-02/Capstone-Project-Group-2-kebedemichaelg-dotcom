"""Step 2 through the real portal API, with synthetic accounts and no email."""
from contextlib import ExitStack
from functools import partial
import os
import sqlite3
from time import monotonic, sleep
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.src.facilities.db.ticket_notifications import TicketNotifications

def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        os.environ.update(FACILITIES_RUNTIME_MODE="demo", FACILITIES_SPLIT_DATA_DIR=data,
            FACILITIES_FRONTEND_KEY="synthetic-local-transport-for-step-two",
            FACILITIES_SIMULATED_TICKET_NOTICES="1", FACILITIES_GEMINI_DEMO="0",
            FACILITIES_ADVISOR_CHAT_GEMINI="0", FACILITIES_EMPLOYEE_A_PASSWORD="synthetic-employee-a",
            FACILITIES_EMPLOYEE_B_PASSWORD="synthetic-employee-b",
            FACILITIES_MANAGER_PASSWORD="synthetic-manager-001",
            FACILITIES_SECOND_MANAGER_PASSWORD="synthetic-manager-002")
        from backend.src.facilities.api.split_app import configure, create_app
        configure()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close)
        at = [1000.]
        with patch("backend.src.facilities.db.ticket_notifications.TicketNotifications",
                   partial(TicketNotifications, clock=lambda: at[0])):
            app = create_app()
        shared = {"X-Facilities-Frontend-Key": os.environ["FACILITIES_FRONTEND_KEY"]}
        # Give one managed client context ownership of the application lifespan.
        stack.enter_context(TestClient(app, headers=shared))
        def sign_in(name, key):
            client = TestClient(app, headers=shared)
            stack.callback(client.close)
            r = client.post("/portal/api/session", json={"username": name, "password": os.environ[key]})
            assert r.status_code == 200, r.text
            return client
        employee = sign_in("employee-a", "FACILITIES_EMPLOYEE_A_PASSWORD")
        other = sign_in("employee-b", "FACILITIES_EMPLOYEE_B_PASSWORD")
        manager = sign_in("manager", "FACILITIES_MANAGER_PASSWORD")
        backup = sign_in("manager-2", "FACILITIES_SECOND_MANAGER_PASSWORD")
        p = "/portal/api/"
        def inbox(client):
            response = client.get(p+"ticket-notices")
            assert response.status_code == 200, response.text
            assert response.json()["delivery"] == "simulated"
            return response.json()["notices"]
        def submit(text):
            payload = {"building": "a", "category": "hvac", "location_id": "ahu-204", "description": text}
            response = employee.post(p+"tickets", json=payload)
            assert response.status_code == 201, response.text
            ident = response.json()["id"]
            repeat = employee.post(p+"tickets", json=payload)
            assert repeat.status_code == 200 and repeat.json()["id"] == ident
            return ident
        def ack(client, ident):
            return client.post(p+"tickets/"+ident+"/acknowledge-alert", json={})
        first = submit("The HVAC air handler is sparking and blowing warm air.")
        assert manager.get(p+"session").json()["simulated_ticket_notices"]
        assert [n["event"] for n in inbox(manager)] == ["urgent"]
        assert [n["event"] for n in inbox(employee)] == ["status:0"]
        assert not inbox(other) and not inbox(backup)
        assert ack(employee,first).status_code == 403
        assert ack(backup,first).status_code == 409
        old = manager.get(p+"tickets/"+first).json()
        r = ack(manager,first)
        assert r.status_code == 200 and r.json()["ticket_status"] == old["status"], r.text
        at[0] += 901
        assert not inbox(backup)
        review = manager.get(p+"tickets/"+first).json()["review"]
        result = manager.post(p+"tickets/"+first+"/decision", json={
            "action":"reject", "reason":"Fictional exercise only.", "revision":review["revision"]})
        assert result.status_code == 200, result.text
        assert [n["status"] for n in inbox(employee)] == ["rejected", old["status"]]
        assert not inbox(other)
        second = submit("The HVAC air handler is sparking and making a loud vibration.")
        at[0] += 901
        # Observe the database, not the inbox route, so this checks the background tick.
        deadline = monotonic() + 18
        while True:
            with sqlite3.connect(Path(data, "ticket-notices.sqlite")) as db:
                escalations = db.execute("SELECT ticket FROM simulated_outbox WHERE event='escalated'").fetchall()
            db.close()
            if escalations or monotonic() >= deadline:
                break
            sleep(0.2)
        assert escalations == [(second,)], escalations
        for _ in range(3):
            assert [(n["ticket"],n["event"]) for n in inbox(backup)] == [(second,"escalated")]
        assert ack(backup,second).status_code == 200
        assert inbox(backup)[0]["acknowledged_by"] == "manager-2"
        assert Path(data,"ticket-notices.sqlite").exists()
        print("PASS: portal submission, retry, urgent alert, acknowledgment, status change, owner-only notice, and backup escalation.")

if __name__ == "__main__":
    main()
