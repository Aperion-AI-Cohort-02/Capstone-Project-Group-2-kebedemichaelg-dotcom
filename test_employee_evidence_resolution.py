"""Employee resolution through the real role portal, with isolated fake data."""
import os
from contextlib import ExitStack
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient


def main():
    with TemporaryDirectory() as folder, ExitStack() as cleanup:
        os.environ.update(
            FACILITIES_RUNTIME_MODE="demo",
            FACILITIES_SPLIT_DATA_DIR=folder,
            FACILITIES_FRONTEND_KEY="synthetic-private-transport-42-resolution",
            FACILITIES_ADVISOR_CHAT_GEMINI="0",
            FACILITIES_GEMINI_DEMO="0",
            FACILITIES_EMPLOYEE_A_PASSWORD="synthetic-employee-a",
            FACILITIES_EMPLOYEE_B_PASSWORD="synthetic-employee-b",
            FACILITIES_MANAGER_PASSWORD="synthetic-manager-001",
        )
        from backend.src.facilities.api.split_app import create_app
        from backend.src.facilities.db.seed import main as seed
        api = create_app()
        from backend.src.facilities.api.application import graph
        cleanup.callback(graph.checkpointer.conn.close)
        seed()
        transport = {"X-Facilities-Frontend-Key": os.environ["FACILITIES_FRONTEND_KEY"]}
        prefix = "/portal/api/"
        with (TestClient(api, headers=transport) as a, TestClient(api, headers=transport) as b,
              TestClient(api, headers=transport) as manager):
            for client, name, key in ((a, "employee-a", "A"), (b, "employee-b", "B")):
                login = client.post(prefix + "session", json={
                    "username": name, "password": os.environ[f"FACILITIES_EMPLOYEE_{key}_PASSWORD"]})
                assert login.status_code == 200, login.text

            def draft(client, text):
                result = client.post(prefix + "ticket-drafts", json={"message": text})
                assert result.status_code == 200, result.text
                return result.json()

            wrong = "The thermostat in Room 999 in Building A keeps chirping loudly."
            redacted = draft(a, wrong)
            assert redacted["location_id"] is None and redacted["description"] == wrong, redacted
            issue = redacted["resolution"]
            assert issue["kind"] == "location_mismatch" and issue["blocks"], issue
            assert "Room 999" in issue["summary"] and "Building A" in issue["summary"], issue
            assert all("999" not in row["label"] for row in issue["choices"]), issue
            assert any(row["source"] == "Facilities directory" for row in issue["evidence"]), issue

            clean = wrong.replace("999", "204")
            verified = draft(a, clean)
            assert verified["location_id"] == "ahu-204" and "resolution" not in verified, verified
            payload = {key: verified[key] for key in ("building", "category", "location_id", "description")}
            created = a.post(prefix + "tickets", json=payload)
            assert created.status_code == 201, created.text
            ident = created.json()["id"]
            replay = a.post(prefix + "tickets", json=payload)
            assert replay.status_code == 200 and replay.json()["id"] == ident, replay.text
            assert replay.json()["already_submitted"] is True
            before = a.get(prefix + f"tickets/{ident}").json()
            close = a.post(prefix + f"tickets/{ident}/chat", json={
                "message":"Can we close this ticket even though Room 204 is still too hot?",
                "use_gemini":False})
            assert close.status_code == 200 and "keep the ticket open" in close.json()["reply"], close.text
            assert a.get(prefix + f"tickets/{ident}").json() == before
            duplicate = draft(a, clean)
            choice = duplicate["resolution"]
            assert choice["kind"] == "possible_duplicate" and choice["blocks"], choice
            assert choice["choices"] == [{"id": ident, "label": ident}], choice
            assert a.get(prefix + f"tickets/{ident}").status_code == 200
            b_reply = draft(b, clean)
            assert "resolution" not in b_reply and ident not in str(b_reply), b_reply
            assert b.get(prefix + f"tickets/{ident}").status_code == 404

            second = b.post(prefix + "tickets", json=payload)
            assert second.status_code == 201 and second.json()["id"] != ident, second.text
            assert a.get(prefix + f"tickets/{second.json()['id']}").status_code == 404
            manager_login = manager.post(prefix + "session", json={
                "username":"manager","password":os.environ["FACILITIES_MANAGER_PASSWORD"]})
            manager_login.raise_for_status()
            query = {"message":"Show me all ticket statuses", "use_gemini":False}
            manager_board = manager.post(prefix+"chat", json=query).json()
            matches = {row["work_order"]:row["possible_shared_fault"] for row in manager_board["priorities"]}
            assert matches[ident] == [second.json()["id"]], manager_board
            assert matches[second.json()["id"]] == [ident], manager_board
            assert "Nothing was linked" in manager_board["reply"]
            own_board = a.post(prefix+"chat", json=query).json()
            assert second.json()["id"] not in str(own_board)
            assert "possible_shared_fault" not in str(own_board)
            distinct = draft(a, "The air handler in Room 204 in Building A stopped running after a power outage.")
            assert (distinct.get("resolution") or {}).get("kind") != "possible_duplicate", distinct
            all_a = [row["id"] for row in a.get(prefix + "tickets").json()["tickets"]]
            assert all_a.count(ident) == 1

    print("PASS: catalog mismatch without substitution, owner-only duplicate evidence, and read-only drafts.")


if __name__ == "__main__":
    main()
