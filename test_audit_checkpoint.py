"""Synthetic audit integrity and independent correction checks through actual HTTP."""
import json, os, sqlite3
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient

def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ,{
            "FACILITIES_RUNTIME_MODE":"demo","FACILITIES_SPLIT_DATA_DIR":data,
            "FACILITIES_FRONTEND_KEY":"synthetic-audit-transport-only","FACILITIES_SIMULATED_TICKET_NOTICES":"1",
            "FACILITIES_GEMINI_DEMO":"0","FACILITIES_ADVISOR_CHAT_GEMINI":"0",
            "FACILITIES_GMAIL_TEST_INTAKE":"0","FACILITIES_GMAIL_AUTO_INTAKE":"0",
            "FACILITIES_EMPLOYEE_A_PASSWORD":"synthetic-audit-employee-a",
            "FACILITIES_EMPLOYEE_B_PASSWORD":"synthetic-audit-employee-b",
            "FACILITIES_MANAGER_PASSWORD":"synthetic-audit-manager",
            "FACILITIES_SECOND_MANAGER_PASSWORD":"synthetic-audit-reviewer",
            "FACILITIES_ADMIN_PASSWORD":"synthetic-audit-admin",
            "LANGSMITH_TRACING":"false","LANGCHAIN_TRACING_V2":"false",
        },clear=True))
        from test_fixtures.classroom_mode import enable, verify
        enable(data)
        from backend.src.facilities.api.split_app import configure,create_app
        configure()
        from backend.src.facilities.api.application import graph
        from backend.src.facilities.db.audit_checkpoint import AuditCheckpoint
        stack.callback(graph.checkpointer.conn.close)
        app=create_app()
        headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        p="/portal/api/";q=p+"audit"
        stack.enter_context(TestClient(app,headers=headers))
        def req(r,code):
            assert r.status_code==code,(r.status_code,code,r.text[:300])
            return r.json()
        def sign(n,key):
            c=TestClient(app,headers=headers);stack.callback(c.close)
            req(c.post(p+"session",json={"username":n,"password":os.environ[key]}),200)
            return c
        owner=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
        mgr=sign("manager","FACILITIES_MANAGER_PASSWORD")
        assistant=sign("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
        admin=sign("admin","FACILITIES_ADMIN_PASSWORD")
        ident=req(owner.post(p+"tickets",json={"building":"a","category":"hvac","location_id":"ahu-204",
                    "description":"Fictional Room 204 air handler needs an approved diagnostic visit."}),201)["id"]
        path=p+"tickets/"+ident; audit=q+"/tickets/"+ident
        rev=req(mgr.get(path),200)["review"]["revision"]
        req(mgr.post(path+"/decision",json={"action":"approve","revision":rev,"reason":"Fictional diagnostic only."}),200)
        req(mgr.post(path+"/lifecycle",json={"action":"start","revision":0,"confirmed":True,"reason":"Fictional original start."}),200)
        original=req(mgr.get(audit),200)["events"][0]
        for c in (owner,admin):
            req(c.get(audit),403);req(c.get(q+"/checkpoint"),403)
        base=req(mgr.get(q+"/checkpoint"),200)
        assert base["status"]=="unanchored_snapshot" and base["table_count"]>=20
        assert "Fictional original start" not in base["manifest"] and ident not in base["manifest"]
        retain={"manifest":base["manifest"],"expected_sha":base["sha256"]}
        assert req(mgr.post(q+"/verify",json=retain),200)["status"]=="retained_rows_verified"
        req(mgr.post(q+"/verify",json=retain|{"expected_sha":"0"*64}),422)
        req(mgr.post(q+"/verify",json=retain|{"manifest":base["manifest"]+" "}),422)
        proposal=dict(revision=1,original_hash=original["original_hash"],correction="Fictional observation clarifies that the initial visit was diagnostic.",
                      evidence_ref="FICT-CORRECTION-01",reason="Retain original start and attach clarification.",confirmed=True)
        req(mgr.post(audit+"/correction",json=proposal),403)
        req(assistant.post(audit+"/correction",json=proposal|{"original_hash":"0"*64}),409)
        req(assistant.post(audit+"/correction",json=proposal|{"confirmed":False}),422)
        corr=req(assistant.post(audit+"/correction",json=proposal),200)["id"]
        assert req(assistant.post(audit+"/correction",json=proposal),200)["id"]==corr
        info=req(mgr.get(audit),200);assert len(info["corrections"])==1 and info["events"]==[original]
        assert info["corrections"][0]["outcome"] is None
        decision=dict(proposal_hash=info["corrections"][0]["proposal_hash"],outcome="annotation_only",
                      reason="Reviewed original and fictional evidence.",confirmed=True)
        dpath=audit+"/correction/"+corr+"/decision"
        req(assistant.post(dpath,json=decision),403)
        req(mgr.post(dpath,json=decision|{"proposal_hash":"0"*64}),409)
        result=req(mgr.post(dpath,json=decision),200);assert not result["business_record_changed"]
        req(mgr.post(dpath,json=decision),200)
        req(mgr.post(dpath,json=decision|{"outcome":"rejected"}),409)
        info=req(mgr.get(audit),200)
        assert info["events"]==[original] and info["corrections"][0]["approved_by"]=="manager"
        assert info["corrections"][0]["outcome"]=="annotation_only"
        assert req(owner.get(path),200)["status"]=="in_progress"
        assert req(mgr.post(q+"/verify",json=retain),200)["status"]=="retained_rows_verified"
        with closing(sqlite3.connect(os.environ["FACILITIES_APPROVAL_DB"])) as db:
            for statement in ("UPDATE portal_ticket_lifecycle_events SET details='{}'","DELETE FROM audit_ticket_corrections","DELETE FROM audit_ticket_correction_decisions"):
                try:
                    with db:db.execute(statement)
                except sqlite3.IntegrityError:pass
                else:raise AssertionError("Historical row changed")
        # A real fictional admin action creates an audit event in a separate database.
        req(admin.post(p+"admin/vendor-intake-access",json=dict(vendor_id="DEMO-MECHANICAL",
            email="audit-vendor@example.invalid",active=True,revision=0,verified_ref="FICT-AUDIT-REF",
            reason="Independent fictional vendor approval.")),200)
        later=req(mgr.get(q+"/checkpoint"),200)
        anchor={"manifest":later["manifest"],"expected_sha":later["sha256"]}
        # Restore snapshots to two separate disposable directories; test deletion and alteration only on copies.
        source=AuditCheckpoint(os.environ["FACILITIES_APPROVAL_DB"],os.environ["FACILITIES_USER_ACCESS_DB"])
        def copy(label):
            dest=Path(data,label);dest.mkdir()
            for _,f in source.paths.items():
                with closing(sqlite3.connect(f)) as src,closing(sqlite3.connect(dest/f.name)) as target:
                    src.backup(target)
            return AuditCheckpoint(dest/source.reviews.name,dest/source.paths["access"].name)
        changed=copy("tampered-copy")
        assert changed.verify(anchor["manifest"],anchor["expected_sha"])["status"]=="retained_rows_verified"
        with closing(sqlite3.connect(changed.reviews)) as db,db:
            db.execute("DROP TRIGGER portal_lifecycle_no_update")
            db.execute("UPDATE portal_ticket_lifecycle_events SET details='{}' WHERE ticket=? AND revision=1",(ident,))
        fails=changed.verify(anchor["manifest"],anchor["expected_sha"])
        assert fails["status"]=="integrity_failure" and any(t["table"]=="reviews.portal_ticket_lifecycle_events" for t in fails["discrepancies"])
        missing=copy("missing-tail-copy")
        with closing(sqlite3.connect(missing.reviews)) as db,db:
            db.execute("DROP TRIGGER audit_ticket_correction_decisions_no_delete")
            db.execute("DELETE FROM audit_ticket_correction_decisions")
        fail=missing.verify(anchor["manifest"],anchor["expected_sha"])
        assert fail["status"]=="integrity_failure" and any(t["table"]=="reviews.audit_ticket_correction_decisions" for t in fail["discrepancies"])
        vendor_deleted=copy("vendor-missing-tail-copy")
        with closing(sqlite3.connect(vendor_deleted.paths["access"])) as db,db:
            assert db.execute("DELETE FROM vi_audit WHERE id=(SELECT MAX(id) FROM vi_audit)").rowcount==1
        failure=vendor_deleted.verify(anchor["manifest"],anchor["expected_sha"])
        assert failure["status"]=="integrity_failure" and any(t["table"]=="access.vi_audit" for t in failure["discrepancies"])
        assert req(mgr.post(q+"/verify",json=anchor),200)["status"]=="retained_rows_verified"
        assert req(mgr.get(audit),200)==info
        verify(data)
        print("PASS: original event immutable; exact correction proposed and independently approved; retries idempotent; status unchanged; retained hashes survive restore; altered historical row and deleted tail on copies rejected; role boundary; no external action.")

if __name__=="__main__":main()
