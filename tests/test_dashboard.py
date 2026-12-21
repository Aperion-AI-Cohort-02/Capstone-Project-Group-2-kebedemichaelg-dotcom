"""The dashboard page and its data endpoint."""

from tests.test_api import api, client  # noqa: F401  (pytest fixture and shared client)


def data(c, as_of="2026-12-16"):
    r = c.get("/dashboard/data", params={"as_of": as_of})
    assert r.status_code == 200
    return r.json()


def test_page_is_served():
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "Manager decisions" in r.text
    assert client.get("/", follow_redirects=False).headers["location"] == "/dashboard"


def test_budget_shows_actual_committed_and_planned(api):
    c, _ = api
    lines = {b["category"]: b for b in data(c)["budget"]}
    opex = lines["opex"]
    assert opex["budget"] == "36000.00"
    assert opex["committed"] == "1200.00"  # WO-008 approved, invoice not yet posted
    assert opex["planned"] == "2400.00"  # Q4 preventive maintenance
    total = sum(float(opex[k]) for k in ("actual", "committed", "planned", "remaining"))
    assert total == float(opex["budget"])


def test_invoice_checks_match_the_workflow(api):
    c, _ = api
    rows = {i["invoice_number"]: i for i in data(c)["invoices"]}
    mismatch = rows["INV-2026-1207"]
    assert mismatch["status"] == "needs_review"
    assert "amount_mismatch" in mismatch["issues"]
    assert mismatch["difference"] == "150.00"
    assert rows["INV-2026-0312"]["status"] == "posted"


def test_queue_flow_start_decide_and_audit(api):
    c, conn = api
    before = data(c)
    assert before["counts"]["awaiting_manager"] == 0
    assert any(i["ref"] == "V-COOLAIR/INV-2026-1207" and i["work_order_id"] == "WO-008" for i in before["inputs"])

    started = c.post("/work-orders/WO-008/start",
                     json={"input_type": "invoice", "ref": "V-COOLAIR/INV-2026-1207", "as_of": "2026-12-16"}).json()
    paused = data(c)
    assert paused["counts"]["awaiting_manager"] == 1
    assert paused["runs"][0]["work_order_id"] == "WO-008"
    assert "input" not in paused["runs"][0]  # raw input text is never sent to the page

    fp = started["proposals"]["reject_excess_post_approved"]["action_fingerprint"]
    c.post("/work-orders/WO-008/resume",
           json={"approver_id": "mgr-1", "option": "reject_excess_post_approved", "action_fingerprint": fp})
    after = data(c)
    assert after["counts"]["awaiting_manager"] == 0
    assert after["runs"][0]["outcome"]["executed"] is True
    posted = {i["invoice_number"]: i for i in after["invoices"]}["INV-2026-1207"]
    assert posted["status"] == "posted" and posted["disputed"] == "150.00"
    assert after["audit"], "the decision and posting are in the audit log"


def test_model_key_is_reported_but_never_returned(api, monkeypatch):
    c, _ = api
    monkeypatch.setenv("ANTHROPIC_API_KEY", "AQ.not-an-anthropic-key")
    body = data(c)
    assert body["model"]["key"] == "unrecognized"
    assert "AQ." not in str(body)


def test_unrecognized_key_is_never_sent(monkeypatch):
    import pytest

    from app.llm import ClaudeModel, ModelError

    class Boom:
        class messages:
            @staticmethod
            def create(**_):
                raise AssertionError("a request was sent")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "AQ.not-an-anthropic-key")
    with pytest.raises(ModelError, match="not an Anthropic key"):
        ClaudeModel(client=Boom()).generate_json(task="t", system="s", prompt="p", schema={})
