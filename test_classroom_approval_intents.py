"""Synthetic recovery tests for the one-file approval intent journal."""
import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import sqlite3

from fastapi import HTTPException
from backend.src.facilities.rules import approvals


def main():
    with TemporaryDirectory() as tmp, patch.dict(os.environ, FACILITIES_RUNTIME_MODE="demo", FACILITIES_CLASSROOM_SQLITE=str(Path(tmp)/"approval.sqlite")):
        path = Path(tmp)/"approval.sqlite"
        from backend.src.facilities.db.classroom_sqlite import initialize
        initialize(path.parent)
        class Graph:
            def __init__(self):
                self.values = {"portal_owner":"employee","ticket_category":"contract"}
                self.calls = 0
                self.mode = "normal"
                self.enter, self.release = Event(), Event()
            def get_state(self, cfg):
                return SimpleNamespace(values=self.values, next=() if "approved_revision" in self.values else ("approval_gate",),tasks=())
            def invoke(self, command, cfg):
                self.calls += 1
                if self.mode == "ambiguous":
                    raise RuntimeError("simulated crash during resume")
                if self.mode == "block":
                    self.enter.set()
                    assert self.release.wait(5)
                a=command.resume
                self.values.update(manager_approved=a["approved"],manager_reviewed_by=a["reviewer"],
                                   approved_revision=a["approved_revision"],review_action_reference=a["action_reference"])
                if self.mode=="after":
                    raise RuntimeError("simulated crash after checkpoint")
                return self.values

        def act(graph, ident, rev, manager="manager", approve=True, reason="review"):
            def read(_ident, **kwargs):
                return {"status":"finished" if "approved_revision" in graph.values else "paused_for_approval",
                        "approval_revision":rev,"state":graph.values}
            return approvals.record_review(ident,SimpleNamespace(approved=approve,approval_revision=rev,reason=reason),manager,
                                            portal=True,graph=graph,approval_store=lambda:path,read_ticket=read,
                                            config=lambda x: {},state_out=lambda x:x)

        def denied(fn):
            try: fn()
            except HTTPException as e: assert e.status_code==409
            else: raise AssertionError("Expected conflict")

        def crash(fn):
            try: fn()
            except RuntimeError: pass
            else: raise AssertionError("Expected injected crash")

        g=Graph()
        with patch.object(approvals,"_resume_intent",side_effect=RuntimeError("before claim")):
            crash(lambda:act(g,"WO-PORTAL-BEFORE","r1"))
        assert g.calls==0
        assert act(g,"WO-PORTAL-BEFORE","r1")["status"]=="finished" and g.calls==1
        denied(lambda:act(g,"WO-PORTAL-BEFORE","r1"))
        g=Graph();g.mode="after"
        crash(lambda:act(g,"WO-PORTAL-AFTER","r1"))
        assert act(g,"WO-PORTAL-AFTER","r1")["status"]=="finished" and g.calls==1
        g=Graph();g.mode="ambiguous"
        crash(lambda:act(g,"WO-PORTAL-UNKNOWN","r1"))
        denied(lambda:act(g,"WO-PORTAL-UNKNOWN","r1"))
        assert g.calls==1
        denied(lambda:act(g,"WO-PORTAL-UNKNOWN","r1",manager="other"))
        denied(lambda:act(g,"WO-PORTAL-UNKNOWN","r2",manager="other"))
        assert g.calls==1
        g=Graph();g.mode="block"
        with ThreadPoolExecutor(2) as ex:
            first=ex.submit(act,g,"WO-PORTAL-RACE","r1")
            assert g.enter.wait(5)
            denied(lambda:act(g,"WO-PORTAL-RACE","r1"))
            g.release.set()
            assert first.result()["status"]=="finished" and g.calls==1
        g=Graph();g.values.update(ticket_category="maintenance",contract_labor_estimate="1200",vendor_draft="draft",contract_citation="fixture")
        assert act(g,"WO-PORTAL-QUORUM","r1")["approvals_remaining"]==1 and g.calls==0
        denied(lambda:act(g,"WO-PORTAL-QUORUM","r1"))
        assert act(g,"WO-PORTAL-QUORUM","r1",manager="other")["status"]=="finished" and g.calls==1
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT count(*) FROM approval_intents WHERE status='complete'").fetchone()==(4,)
            assert db.execute("SELECT count(*) FROM approval_intents WHERE status='running'").fetchone()==(1,)
        print("PASS: crash before claim; crash after checkpoint; ambiguous resume held; concurrent duplicate blocked; two-person quorum.")


if __name__=="__main__":
    main()

