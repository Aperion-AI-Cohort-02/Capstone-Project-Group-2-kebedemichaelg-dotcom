"""Exercise opt-in demo seeding against a temporary backend and fake accounts."""
import os
from contextlib import ExitStack
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient


def main():
    with TemporaryDirectory() as folder, ExitStack() as cleanup:
        os.environ.update(
            FACILITIES_RUNTIME_MODE="demo",
            FACILITIES_SPLIT_DATA_DIR=folder,
            FACILITIES_FRONTEND_KEY="synthetic-private-transport-42-employee-seed",
            FACILITIES_ADVISOR_CHAT_GEMINI="0", FACILITIES_GEMINI_DEMO="0",
            FACILITIES_EMPLOYEE_A_PASSWORD="synthetic-employee-a",
            FACILITIES_EMPLOYEE_B_PASSWORD="synthetic-employee-b",
            FACILITIES_MANAGER_PASSWORD="synthetic-manager-001",
        )
        from backend.src.facilities.api.split_app import create_app
        from backend.src.facilities.db.seed import main as seed
        from backend.src.facilities.db.seed_employee_chat_demo import FIXTURES, seed_employee_b

        app = create_app()
        from backend.src.facilities.api import application as service
        cleanup.callback(service.graph.checkpointer.conn.close)
        seed()
        prefix = "/portal/api/"
        header = {"X-Facilities-Frontend-Key": os.environ["FACILITIES_FRONTEND_KEY"]}
        with (TestClient(app, headers=header) as a, TestClient(app, headers=header) as b,
              TestClient(app, headers=header) as manager):
            for client, name, key in ((a, "employee-a", "EMPLOYEE_A"),
                                      (b, "employee-b", "EMPLOYEE_B"), (manager, "manager", "MANAGER")):
                result = client.post(prefix + "session", json={
                    "username": name, "password": os.environ[f"FACILITIES_{key}_PASSWORD"]})
                assert result.status_code == 200, result.text
                assert client.get(prefix + "session").json()["username"] == name

            def records(client):
                response = client.get(prefix + "tickets")
                assert response.status_code == 200, response.text
                return {row["id"]:row for row in response.json()["tickets"]}

            before = records(a)
            assert before and not records(b)
            ids = {row[0] for row in FIXTURES}
            assert set(seed_employee_b(service)) == ids
            seeded = records(b)
            assert set(seeded) == ids
            assert all(row["description"].startswith("Fictional Employee B practice:") for row in seeded.values())

            a_owned = next(iter(before))
            assert b.get(prefix + f"tickets/{a_owned}").status_code == 404
            assert all(a.get(prefix + f"tickets/{ident}").status_code == 404 for ident in ids)
            assert ids <= set(records(manager))
            assert seed_employee_b(service) == []
            assert records(a) == before and records(b) == seeded
    print("PASS: separate opt-in Employee B fictional seed, actual session names, ownership, and idempotency.")


if __name__ == "__main__":
    main()
