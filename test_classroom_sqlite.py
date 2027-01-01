"""Offline one-file seed and actual FastAPI smoke; run in its own process."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import secrets
import sqlite3

from fastapi.testclient import TestClient


def main():
    with TemporaryDirectory(prefix="facilities-classroom-") as temp, patch.dict(os.environ):
        for name in list(os.environ):
            if name.startswith(("FACILITIES_", "GEMINI_", "GOOGLE_", "LANGSMITH_", "LANGCHAIN_", "SMTP_")):
                del os.environ[name]
        path = Path(temp) / "classroom.sqlite"
        frontend_key, manager_password = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        os.environ.update(
            FACILITIES_RUNTIME_MODE="demo",
            FACILITIES_SPLIT_DATA_DIR=temp,
            FACILITIES_CLASSROOM_SQLITE=str(path),
            FACILITIES_FRONTEND_KEY=frontend_key,
            FACILITIES_MANAGER_PASSWORD=manager_password,
            FACILITIES_EMPLOYEE_A_PASSWORD=secrets.token_urlsafe(32),
            FACILITIES_EMPLOYEE_B_PASSWORD=secrets.token_urlsafe(32),
            FACILITIES_ADVISOR_CHAT_GEMINI="0",
            FACILITIES_GEMINI_DEMO="0",
        )
        from backend.src.facilities.api.split_app import create_app
        from backend.src.facilities.db.seed import main as seed

        api = create_app()
        from backend.src.facilities.api.application import graph

        try:
            seed()
            seed()
            with TestClient(api) as guest, TestClient(api, headers={"X-Facilities-Frontend-Key": frontend_key}) as manager:
                assert guest.get("/healthz").status_code == 200
                assert guest.get("/portal/api/tickets").status_code == 403
                assert manager.get("/portal/api/tickets").status_code == 401
                assert manager.post("/portal/api/session", json={"username": "manager", "password": manager_password}).status_code == 200
                assert manager.get("/portal/api/tickets").status_code == 200
            configured_paths = {Path(value).resolve() for name, value in os.environ.items() if name.startswith("FACILITIES_") and name.endswith("_DB")}
            assert configured_paths == {path.resolve()}
            assert list(path.parent.glob("*.sqlite")) == [path]
            with closing(sqlite3.connect(path)) as db:
                assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
                assert not db.execute("PRAGMA foreign_key_check").fetchall()
                count = db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            print(f"PASS: reseed, API health, authentication checks, manager reads, one database ({count} tables), integrity and foreign keys.")
        finally:
            graph.checkpointer.conn.close()


if __name__ == "__main__":
    main()
