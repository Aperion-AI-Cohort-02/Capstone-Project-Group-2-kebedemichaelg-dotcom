"""Offline staging regression: verify ticket alert recovery across process restart and restore."""


def main():
    import os,sys,sqlite3,subprocess,tempfile
    from pathlib import Path
    from contextlib import closing
    if len(sys.argv)==1:
        scratch=tempfile.TemporaryDirectory(prefix="facilities-stage-")
        root=Path(scratch.name)
        original=root/"original"
        restored=root/"restored"
        restored.mkdir()
        def run(phase, data):
            subprocess.run([sys.executable,__file__,phase,str(data)],check=True)
        run("create",original)
        for src in original.glob("*.sqlite"):
            with closing(sqlite3.connect(src)) as a, closing(sqlite3.connect(restored/src.name)) as b:
                a.backup(b)
                assert b.execute("PRAGMA quick_check").fetchone()==("ok",)
        (restored/"ids").write_text((original/"ids").read_text())
        run("restarted",original)
        run("restored",restored)
        run("retry",restored)
        print("PASS: restore and repeat restart in fresh processes",flush=True)
        sys.exit()
    from unittest.mock import patch
    from functools import partial
    from time import monotonic,sleep
    from fastapi.testclient import TestClient
    from backend.src.facilities.db.ticket_notifications import TicketNotifications
    phase=sys.argv[1]
    data=Path(sys.argv[2])
    passwords={"employee-a":"FACILITIES_EMPLOYEE_A_PASSWORD","employee-b":"FACILITIES_EMPLOYEE_B_PASSWORD","manager":"FACILITIES_MANAGER_PASSWORD","manager-2":"FACILITIES_SECOND_MANAGER_PASSWORD"}
    os.environ.update(FACILITIES_RUNTIME_MODE="demo",FACILITIES_SPLIT_DATA_DIR=str(data),FACILITIES_FRONTEND_KEY="synthetic-local-transport-for-staging",FACILITIES_SIMULATED_TICKET_NOTICES="1",FACILITIES_GEMINI_DEMO="0",FACILITIES_ADVISOR_CHAT_GEMINI="0")
    for u,key in passwords.items():
        os.environ[key]="fictional-password-"+u
    from backend.src.facilities.api.split_app import configure, create_app
    configure()
    with patch("backend.src.facilities.db.ticket_notifications.TicketNotifications",partial(TicketNotifications,clock=lambda:1000. if phase=="create" else 2000.)):
        app=create_app()
    headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
    p="/portal/api/"
    def require(r,code):
        assert r.status_code==code,(r.status_code,r.text)
        return r.json()
    def sign_in(u):
        c=TestClient(app,headers=headers)
        require(c.post(p+"session",json={"username":u,"password":os.environ[passwords[u]]}),200)
        return c
    def outbox():
        with closing(sqlite3.connect(data/"ticket-notices.sqlite")) as db:
            return db.execute("SELECT ticket,event,recipient FROM simulated_outbox ORDER BY ticket,event").fetchall()
    with TestClient(app,headers=headers) as engine:
        if phase=="create":
            emp=sign_in("employee-a")
            mgr=sign_in("manager")
            other=sign_in("employee-b")
            req=lambda desc: {"building":"a","category":"hvac","location_id":"ahu-204","description":desc}
            one=require(emp.post(p+"tickets",json=req("The HVAC air handler is sparking and blowing warm air.")),201)["id"]
            with patch.object(TicketNotifications,"observe",side_effect=sqlite3.OperationalError("Fictional outbox unavailable")):
                r=TestClient(app,headers=headers,raise_server_exceptions=False)
                r.cookies.update(emp.cookies)
                result=r.post(p+"tickets",json=req("The HVAC air handler is sparking and making a loud vibration."))
                assert result.status_code==500,result.text
            two=next(row["id"] for row in require(emp.get(p+"tickets"),200)["tickets"] if row["id"]!=one)
            require(other.get(p+"tickets/"+two),404)
            saved=require(mgr.get(p+"tickets/"+two),200)
            payload={"action":"reject","reason":"Fictional staging exercise","revision":saved["review"]["revision"]}
            require(other.post(p+"tickets/"+two+"/decision",json=payload),403)
            require(emp.post(p+"tickets/"+two+"/decision",json=payload),403)
            require(TestClient(app).get(p+"tickets/"+two),403)
            require(mgr.post(p+"tickets/"+one+"/acknowledge-alert",json={}),200)
            assert len(outbox())==2,outbox()
            (data/"ids").write_text(one+"\n"+two)
            print("PASS: access and approval boundaries; snapshot has pending escalation",flush=True)
        else:
            one,two=(data/"ids").read_text().splitlines()
            deadline=monotonic()+16
            while not any(e=="escalated" for _,e,_ in outbox()) and monotonic()<deadline:
                sleep(.2)
            rows=outbox()
            assert len(rows)==5 and [(i,r) for i,e,r in rows if e=="escalated"]==[(two,"manager-2")],rows
            emp=sign_in("employee-a")
            for ident in (one,two):
                require(emp.get(p+"tickets/"+ident),200)
            mgr=sign_in("manager")
            notices=require(mgr.get(p+"ticket-notices"),200)["notices"]
            assert any(n["ticket"]==one and n["acknowledged_by"]=="manager" for n in notices)
            assert not any(n["event"]=="escalated" for n in notices)
            print("PASS:",phase,"ticket data, acknowledgment, owner sign-in, exactly one backup escalation before any portal use",flush=True)


if __name__ == "__main__":
    main()
