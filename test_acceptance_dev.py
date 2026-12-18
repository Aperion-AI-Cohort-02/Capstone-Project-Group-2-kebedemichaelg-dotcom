
"""Public development checks only; never feed these results into formal acceptance."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from unittest.mock import patch

from acceptance_gate import fingerprint

ROOT = Path(__file__).resolve().parent
fixtures = json.loads((ROOT / "docs" / "acceptance-dev-fixtures.json").read_text(encoding="utf-8"))
os.environ.update(FACILITIES_GEMINI_DEMO="1", FACILITIES_GMAIL_AUTO_INTAKE="0", FACILITIES_GMAIL_TEST_INTAKE="0", FACILITIES_DOCUMENT_DB=":memory:")
real_connect = sqlite3.connect
def isolated(db, *args, **kwargs):
    assert str(db) in {"checkpoints.sqlite", ":memory:"}, "Unexpected database access in this isolated test."
    return real_connect(":memory:", *args, **kwargs)

results=[]
with patch("sqlite3.connect", isolated), patch("gemini_contract._explain", return_value="Deterministic development stub"):
    from graph import build_graph
    graph = build_graph()
    for case in fixtures:
        cfg={"configurable":{"thread_id":case["id"]}}
        result=graph.invoke({"work_order_id":case["id"],"employee_request":case["request"]},cfg)
        state=graph.get_state(cfg).values
        assert "__interrupt__" in result and not state.get("manager_approved"), case["case"]
        for field,expect in case["eq"].items():
            assert str(state.get(field)) == expect, (case["case"],field,state.get(field),expect)
        for field,fragment in case.get("contains",{}).items():
            assert fragment in state[field], (case["case"],field)
        for field,fragment in case.get("not_contains",{}).items():
            assert fragment not in state[field], (case["case"],field)
        for field in case.get("absent",[]):
            assert field not in state, (case["case"],field)
        results.append({"case":case["case"],"DEV_subcheck":"PASS","formal_case":"NOT_RUN"})
print(json.dumps({"utc":datetime.now(timezone.utc).isoformat(),"build_sha256":fingerprint(),"model":"stub","results":results},indent=2))
