"""Real abrupt child-process exit and restart against a fictional one-file DB.

No provider calls; only ephemeral demo accounts and an actual LangGraph SqliteSaver.
The recovery process uses the same durable file, never a copied checkpoint.
"""
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

EXIT = {"pending":41, "ambiguous":42, "terminal":43}
PREFIX = "/portal/api/"
DECISION_REASON = "Fictional diagnostic review only."
OPERATOR_REASON = "Independently checked persisted approval checkpoint."

def setup(directory):
    for name in list(os.environ):
        if name.startswith(("FACILITIES_", "GEMINI_", "GOOGLE_", "LANGSMITH_", "LANGCHAIN_", "SMTP_", "OPENAI_")):
            del os.environ[name]
    os.environ.update(FACILITIES_RUNTIME_MODE="demo",FACILITIES_SPLIT_DATA_DIR=str(directory),
        FACILITIES_CLASSROOM_SQLITE=str(directory/"classroom.sqlite"),
        FACILITIES_FRONTEND_KEY="synthetic-recovery-transport-0001",
        FACILITIES_EMPLOYEE_A_PASSWORD="synthetic-recovery-employee-a",
        FACILITIES_EMPLOYEE_B_PASSWORD="synthetic-recovery-employee-b",
        FACILITIES_MANAGER_PASSWORD="synthetic-recovery-manager-1",
        FACILITIES_SECOND_MANAGER_PASSWORD="synthetic-recovery-manager-2",
        FACILITIES_ADMIN_PASSWORD="synthetic-recovery-admin-1",
        FACILITIES_GEMINI_DEMO="0",FACILITIES_ADVISOR_CHAT_GEMINI="0",
        FACILITIES_GMAIL_TEST_INTAKE="0",FACILITIES_GMAIL_AUTO_INTAKE="0",
        LANGSMITH_TRACING="false",LANGCHAIN_TRACING_V2="false")
    from backend.src.facilities.api.split_app import create_app
    from fastapi.testclient import TestClient
    app=create_app()
    from backend.src.facilities.api.application import graph
    headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
    stack=ExitStack()
    stack.callback(graph.checkpointer.conn.close)
    def signin(name,key):
        c=stack.enter_context(TestClient(app,headers=headers))
        res=c.post(PREFIX+"session",json={"username":name,"password":os.environ[key]})
        assert res.status_code==200,(name,res.status_code)
        return c
    owner=signin("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
    other=signin("employee-b","FACILITIES_EMPLOYEE_B_PASSWORD")
    manager=signin("manager","FACILITIES_MANAGER_PASSWORD")
    second=signin("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
    admin=signin("admin","FACILITIES_ADMIN_PASSWORD")
    return stack,graph,owner,other,manager,second,admin

def expect(res, status):
    assert res.status_code==status,(status,res.status_code,res.text[:500])
    return res.json()

def crash_process(directory,mode):
    stack,graph,owner,other,manager,second,admin=setup(directory)
    from backend.src.facilities.rules import approvals
    payload={"building":"a","category":"hvac","location_id":"ahu-204",
             "description":"Fictional Room 204 air handler needs an approved diagnostic visit."}
    ident=expect(owner.post(PREFIX+"tickets",json=payload),201)["id"]
    path=PREFIX+"tickets/"+ident
    review=expect(manager.get(path),200)["review"]
    assert any(a["id"]=="approve" for a in review["actions"])
    rev=review["revision"]
    (directory/"fixture.json").write_text(json.dumps({"ident":ident,"revision":rev}),encoding="utf-8")
    decision={"action":"approve","revision":rev,"reason":DECISION_REASON}
    original=graph.invoke
    def wrapped(*args,**kwargs):
        if mode=="ambiguous": os._exit(EXIT[mode])
        result=original(*args,**kwargs)
        os._exit(EXIT[mode])
        return result
    if mode=="pending":
        with patch.object(approvals,"_resume_intent",side_effect=lambda *a,**kw:os._exit(EXIT[mode])):
            manager.post(path+"/decision",json=decision)
    else:
        with patch.object(graph,"invoke",side_effect=wrapped):
            manager.post(path+"/decision",json=decision)
    raise AssertionError("Expected abrupt child process termination")

def verify_restart(directory, mode):
    stack,graph,owner,other,manager,second,admin=setup(directory)
    with stack:
        item=json.loads((directory/"fixture.json").read_text(encoding="utf-8"))
        ident,rev=item["ident"],item["revision"]; cfg={"configurable":{"thread_id":ident}}
        path=PREFIX+"tickets/"+ident
        decision={"action":"approve","revision":rev,"reason":DECISION_REASON}
        recovery={"action":"reconcile_intent","revision":rev,"reason":OPERATOR_REASON}
        before=graph.get_state(cfg)
        review=expect(second.get(path),200)["review"]
        current=review["approval_recovery"]
        assert current["status"]==("pending" if mode=="pending" else "running"),current
        assert current["revision"]==rev and current["reviewer"]=="manager"
        assert [x["id"] for x in review["actions"]]==(["approve"] if mode=="pending" else ["reconcile_intent"])
        assert expect(owner.get(path),200)["status"]=="paused_for_approval"
        assert "review" not in expect(owner.get(path),200)
        expect(other.get(path),404)
        expect(owner.post(path+"/decision",json=recovery),403)
        expect(admin.post(path+"/decision",json=recovery),403)
        expect(second.post(path+"/decision",json={**recovery,"revision":"stale"}),409)
        expect(second.post(path+"/decision",json={**recovery,"reason":""}),422)
        expect(second.post(path+"/lifecycle",json={"action":"start","revision":0,"confirmed":True,
                     "reason":"Fictional hold verification."}),409)
        if mode=="pending":
            expect(second.post(path+"/decision",json=recovery),409)
            expect(second.post(path+"/decision",json=decision),409)
            expect(manager.post(path+"/decision",json={**decision,"reason":"Changed original scope"}),409)
            expect(manager.post(path+"/decision",json=decision),200)
            expect(manager.post(path+"/decision",json=decision),409)
        else:
            # A recovery call must never invoke LangGraph again; real persisted DB only.
            with patch.object(graph,"invoke",side_effect=AssertionError("Replayed graph")) as blocked:
                expect(manager.post(path+"/decision",json=recovery),403)
                if mode=="ambiguous":
                    expect(second.post(path+"/decision",json=recovery),409)
                    expect(manager.post(path+"/decision",json=decision),409)
                    assert expect(second.get(path),200)["review"]["approval_recovery"]["status"]=="running"
                    assert expect(owner.get(path),200)["status"]=="paused_for_approval"
                else:
                    assert "No action was replayed" in expect(second.post(path+"/decision",json=recovery),200)["message"]
                    expect(second.post(path+"/decision",json=recovery),409)
                    expect(manager.post(path+"/decision",json=decision),409)
                assert not blocked.called
            after=graph.get_state(cfg)
            assert before.config["configurable"]["checkpoint_id"]==after.config["configurable"]["checkpoint_id"]
        if mode!="ambiguous":
            final=graph.get_state(cfg)
            assert not final.next and final.values["approved_revision"]==rev
            assert final.values["review_action_reference"]==current["reference"]
            assert final.values["manager_reviewed_by"]=="manager" and final.values["manager_approved"] is True
            assert expect(second.get(path),200)["review"]["approval_recovery"] is None
            assert expect(owner.get(path),200)["status"]=="approved_diagnosis_pending"
        else:
            assert graph.get_state(cfg).values.get("manager_approved") is not True
        with closing(sqlite3.connect(directory/"classroom.sqlite")) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("SELECT count(*) FROM votes WHERE work_order=? AND revision=?",(ident,rev)).fetchone()==(1,)
            assert db.execute("SELECT status FROM approval_intents WHERE work_order=? AND revision=?",(ident,rev)).fetchone()==(("running" if mode=="ambiguous" else "complete"),)
            events=db.execute("SELECT event,actor,reference FROM approval_intent_events WHERE work_order=? ORDER BY id",(ident,)).fetchall()
            for sql in ("UPDATE approval_intent_events SET note='tampered' WHERE work_order=?",
                        "DELETE FROM approval_intent_events WHERE work_order=?"):
                try:
                    db.execute(sql,(ident,))
                except sqlite3.IntegrityError as exc:
                    assert "append-only" in str(exc)
                    db.rollback()
                else:
                    raise AssertionError("Journal accepted a destructive edit")
            assert events==db.execute("SELECT event,actor,reference FROM approval_intent_events WHERE work_order=? ORDER BY id",(ident,)).fetchall()
        assert [e[0] for e in events]==(["intent_created","resume_claimed"]+
              (["reconciliation_held"] if mode=="ambiguous" else ["operator_reconciled"] if mode=="terminal" else ["checkpoint_confirmed"]))
        assert events[-1][1]==("manager" if mode=="pending" else "manager-2")
        assert all(e[2]==current["reference"] for e in events)
        assert list(directory.glob("*.sqlite"))==[directory/"classroom.sqlite"]
        print(json.dumps({"phase":mode,"restart":"PASS","events":[e[0] for e in events],
                          "one_vote":True,"no_replay":True,"integrity":"ok","distinct_operator":True}),flush=True)

def main():
    if len(sys.argv)==4:
        cmd,mode,directory=sys.argv[1],sys.argv[2],Path(sys.argv[3])
        if cmd=="crash":crash_process(directory,mode)
        elif cmd=="restart":verify_restart(directory,mode)
        else:raise ValueError(cmd)
        return
    env={k:v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT","WINDIR","PATH","PATHEXT","TEMP","TMP","USERPROFILE","APPDATA","LOCALAPPDATA","PYTHONPATH",
        "PYTHONHOME","PYTHONDONTWRITEBYTECODE","COMSPEC","SYSTEMDRIVE","PROGRAMFILES","PROGRAMDATA"}}
    env["PYTHONDONTWRITEBYTECODE"]="1"
    for mode,code in EXIT.items():
        with TemporaryDirectory(prefix="facilities-real-crash-") as tmp:
            cmd=[sys.executable,str(Path(__file__).resolve())]
            crash=subprocess.run(cmd+["crash",mode,tmp],env=env,timeout=100)
            assert crash.returncode==code,(mode,crash.returncode)
            restart=subprocess.run(cmd+["restart",mode,tmp],env=env,timeout=100)
            assert restart.returncode==0,(mode,restart.returncode)
    print("PASS: three actual abrupt process exits and independent restarts. Ambiguous intent held, no replay.")

if __name__=="__main__":main()
