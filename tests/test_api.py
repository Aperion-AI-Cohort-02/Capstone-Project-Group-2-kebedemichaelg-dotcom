import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.api.main import app, get_engine
from app.data_loader import load_all
from app.graph.engine import SimpleEngine
from app.graph.nodes import Deps
from tests.fake_model import FakeModel
from tests.test_workflow import CLAUSES

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.fixture
def api():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    load_all(conn)
    engine = SimpleEngine(Deps(conn, FakeModel(), CLAUSES))
    app.dependency_overrides[get_engine] = lambda: engine
    yield client, conn
    app.dependency_overrides.clear()
    conn.close()


def test_start_pause_resume_invoice_mismatch(api):
    c, conn = api
    r = c.post("/work-orders/WO-008/start",
               json={"input_type": "invoice", "ref": "V-COOLAIR/INV-2026-1207", "as_of": "2026-12-16"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "awaiting_manager"
    assert body["recommendation"]["situation"] == "invoice_mismatch"
    assert {o["key"] for o in body["recommendation"]["options"]} == {
        "hold", "approve_revised_amount", "reject_excess_post_approved"}

    # starting again is refused; the paused run is kept
    assert c.post("/work-orders/WO-008/start",
                  json={"input_type": "invoice", "ref": "V-COOLAIR/INV-2026-1207"}).status_code == 409

    fp = body["proposals"]["reject_excess_post_approved"]["action_fingerprint"]
    r = c.post("/work-orders/WO-008/resume",
               json={"approver_id": "mgr-1", "option": "reject_excess_post_approved", "action_fingerprint": fp})
    assert r.json()["outcome"]["result"]["disputed"] == "150.00"
    assert c.get("/work-orders/WO-008").json()["status"] == "done"
    assert conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 5


def test_unknown_record_is_404(api):
    c, _ = api
    r = c.post("/work-orders/WO-X/start", json={"input_type": "ticket", "ref": "T-999"})
    assert r.status_code == 404
