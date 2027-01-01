"""Fictional staff workflow regression: fresh temporary databases; no external services."""
import json
import os
import sqlite3
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

P = "/portal/api/"
PASSWORD = "fictional-long-password-for-tests"
NEW = "fictional-replacement-password"

def main():
    from backend.src.facilities.db.user_access import UserAccess
    outcomes = []
    gaps = []
    def check(name, condition):
        outcomes.append((name, bool(condition)))
        print(("PASS " if condition else "FAIL ") + name, flush=True)
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"FACILITIES_RUNTIME_MODE":"demo",
            "FACILITIES_SPLIT_DATA_DIR":tmp,"FACILITIES_FRONTEND_KEY":"synthetic-private-staff-workflow",
            "FACILITIES_ADVISOR_CHAT_GEMINI":"0","FACILITIES_GEMINI_DEMO":"0"}))
        from backend.src.facilities.agents import gemini_contract
        stack.enter_context(patch.object(gemini_contract, "_explain", side_effect=AssertionError("No external calls allowed")))
        from test_fixtures.classroom_mode import enable, verify
        db = enable(tmp) or Path(tmp)/"user-access.sqlite"
        fixture_dir=Path(tmp)/"independent-access-fixtures"
        fixture_dir.mkdir()
        access = UserAccess(db)
        access.bootstrap({"manager":("manager",PASSWORD),"manager-2":("manager",PASSWORD),
                          "hr-reviewer":("hr",PASSWORD),"admin":("admin",PASSWORD),
                          "employee-a":("employee",PASSWORD)})
        from backend.src.facilities.api.split_app import create_app
        app=create_app()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close)
        def client():
            return stack.enter_context(TestClient(app, headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}))
        def login(c, name, password=PASSWORD):
            return c.post(P+"session",json={"username":name,"password":password})
        manager, other, hr, admin, staff, fresh = [client() for _ in range(6)]
        for c,name in [(manager,"manager"),(other,"manager-2"),(hr,"hr-reviewer"),(admin,"admin"),(staff,"employee-a")]:
            assert login(c,name).status_code==200, "Synthetic sign-in fixture"
        request=lambda c,name,action="onboard",role="employee":c.post(P+"access-requests",json={"username":name,"action":action,"role":role,"reason":"Fictional staffing review"})
        decide=lambda c,i,stage,approve=True:c.post(P+f"access-requests/{i}/{stage}",json={"approve":approve,"reason":"Fictional approval verification"})
        revision=lambda name:access.access_revisions()[name]
        recover=lambda c,code,pw=NEW:c.post(P+"session/recover",json={"code":code,"password":pw})
        activate=lambda c,code,pw=NEW:c.post(P+"session/activate",json={"code":code,"password":pw})
        issue=lambda c,name,rev:c.post(P+"admin/recovery",json={"username":name,"revision":rev,"reason":"Fictional identity verified"})
        def request_id(name,action="onboard",role="employee"):
            response=request(manager,name,action,role)
            assert response.status_code==201,(action,response.status_code)
            return response.json()["id"]
        def approve(i):
            assert decide(hr,i,"hr").status_code==200
            return decide(admin,i,"admin")
        check("employee denied staffing queue", staff.get(P+"access-requests").status_code==403)
        check("HR denied admin accounts", hr.get(P+"admin/user-access").status_code==403)
        check("HR denied operational tickets", hr.get(P+"tickets").status_code==403)
        check("admin denied operational tickets", admin.get(P+"tickets").status_code==403)
        check("manager denied audit", manager.get(P+"admin/access-audit").status_code==403)
        check("admin direct onboarding bypass denied", admin.post(P+"admin/staff-invites",json={"username":"bypass","role":"employee","reason":"Synthetic"}).status_code==409)
        check("admin direct revoke bypass denied", admin.post(P+"admin/user-access",json={"username":"employee-a","active":False,"revision":revision("employee-a"),"reason":"Synthetic"}).status_code==409)
        check("manager cannot self-request", request(manager,"manager","offboard",None).status_code==409)
        check("manager cannot offboard HR", request(manager,"hr-reviewer","offboard",None).status_code==409)
        i=request_id("new-staff")
        check("manager creates pending HR request", any(r["id"]==i and r["state"]=="pending_hr" for r in manager.get(P+"access-requests").json()["requests"]))
        check("manager sees only own requests", not other.get(P+"access-requests").json()["requests"])
        check("duplicate pending request denied", request(manager,"new-staff").status_code==409)
        check("admin cannot bypass HR", decide(admin,i,"admin").status_code==409)
        check("manager cannot provide HR approval", decide(manager,i,"hr").status_code==403)
        check("HR approves to pending admin", decide(hr,i,"hr").json().get("state")=="pending_admin")
        check("HR cannot execute approved request", decide(hr,i,"admin").status_code==403)
        issued=decide(admin,i,"admin")
        check("admin executes only after HR", issued.status_code==200 and issued.json().get("state")=="completed")
        code=issued.json()["setup_code"]
        check("admin decision cannot replay", decide(admin,i,"admin").status_code==409)
        check("pending invitation cannot authenticate", login(fresh,"new-staff").status_code==401)
        check("weak activation refused", activate(fresh,code,"weak").status_code==400)
        check("valid activation succeeds", activate(fresh,code).status_code==200)
        check("activation single-use", activate(fresh,code).status_code==400)
        check("activated account authenticates employee role", login(fresh,"new-staff",NEW).json().get("role")=="employee")
        check("duplicate established username refused", request(manager,"new-staff").status_code==409)
        expired=approve(request_id("expired-staff")).json()["setup_code"]
        with closing(sqlite3.connect(db)) as d,d:
            d.execute("UPDATE staff_invites SET expires_at=0 WHERE username='expired-staff'")
        check("expired activation denied", activate(fresh,expired).status_code==400)
        j=request_id("employee-a","change_role","manager")
        code_stale=issue(admin,"employee-a",revision("employee-a")).json()["code"]
        access.seed_finance_reviewer("employee-a")
        check("role change executes with approval", approve(j).status_code==200)
        check("role change invalidates old session", staff.get(P+"session").status_code==401)
        check("old recovery code stale after role change", recover(fresh,code_stale).status_code==400)
        check("role change removes special finance grant", not access.finance_review_enabled("employee-a"))
        check("new role requires fresh login", login(staff,"employee-a").json().get("role")=="manager")
        check("HR cannot issue recovery", issue(hr,"employee-a",revision("employee-a")).status_code==403)
        check("admin recovery rejects stale revision", issue(admin,"employee-a",0).status_code==409)
        expired_recovery=issue(admin,"employee-a",revision("employee-a")).json()["code"]
        with closing(sqlite3.connect(db)) as d,d:
            d.execute("UPDATE credential_recovery SET expires_at=0 WHERE username='employee-a'")
        check("expired recovery is denied", recover(fresh,expired_recovery).status_code==400)
        code2=issue(admin,"employee-a",revision("employee-a")).json()["code"]
        check("new recovery invalidates previous code", recover(fresh,expired_recovery).status_code==400)
        check("weak recovery rejected", recover(fresh,code2,"weak").status_code==400)
        check("recovery succeeds", recover(fresh,code2).status_code==200)
        check("recovery single-use", recover(fresh,code2).status_code==400)
        check("recovery invalidates existing session", staff.get(P+"session").status_code==401)
        check("replacement credential creates session", login(staff,"employee-a",NEW).status_code==200)
        code3=issue(admin,"employee-a",revision("employee-a")).json()["code"]
        check("offboard approved request", approve(request_id("employee-a","offboard",None)).status_code==200)
        check("offboard invalidates existing session", staff.get(P+"session").status_code==401)
        check("offboard blocks pending recovery code", recover(fresh,code3).status_code==400)
        check("offboard blocks new recovery", issue(admin,"employee-a",revision("employee-a")).status_code==409)
        check("restore through approved request", approve(request_id("employee-a","restore",None)).status_code==200)
        check("restore does not revive old session", staff.get(P+"session").status_code==401)
        check("restored account needs new login", login(staff,"employee-a",NEW).status_code==200)
        reject=request_id("rejected-staff")
        check("HR rejection ends workflow", decide(hr,reject,"hr",False).json().get("state")=="rejected" and decide(admin,reject,"admin").status_code==409)
        events=admin.get(P+"admin/access-audit").json()["events"]
        serialized=json.dumps(events)
        check("audit history contains access and recovery events", any(x["action"]=="request_onboard_completed" for x in events) and any(x["action"]=="recovery_redeemed" for x in events))
        check("audit contains no generated secrets", all(x not in serialized for x in (PASSWORD,NEW,code,expired,code2,code3)))
        with closing(sqlite3.connect(db)) as d:
            salt,digest=d.execute("SELECT password_salt,password_hash FROM user_access WHERE username='new-staff'").fetchone()
            check("stored credential is salted digest not plaintext", isinstance(salt,bytes) and len(salt)==16 and isinstance(digest,bytes) and len(digest)==32 and digest!=NEW.encode())
        throttle=client()
        for _ in range(5):
            assert login(throttle,"unknown-staff").status_code==401
        check("persistent login throttle blocks sixth failure", login(throttle,"unknown-staff").status_code==429 and not UserAccess(db).login_allowed("unknown-staff"))
        with closing(sqlite3.connect(db)) as d,d:
            d.execute("UPDATE login_failures SET expires_at=0 WHERE username='unknown-staff'")
        check("expired throttle allows new attempt", UserAccess(db).login_allowed("unknown-staff"))
        legacy=fixture_dir/"legacy.sqlite"
        with closing(sqlite3.connect(legacy)) as d,d:
            d.execute("CREATE TABLE user_access(username TEXT PRIMARY KEY, role TEXT CHECK(role IN ('employee','manager','admin')), active INTEGER, password_salt BLOB, password_hash BLOB)")
            d.execute("INSERT INTO user_access VALUES ('legacy','manager',1,?,?)",(bytes(16),bytes(32)))
            d.execute("CREATE TABLE contract_draft_duties(username TEXT PRIMARY KEY REFERENCES user_access(username), duty TEXT)")
            d.execute("INSERT INTO contract_draft_duties VALUES ('legacy','approve')")
            d.execute("INSERT INTO user_access VALUES ('legacy-finance','employee',1,?,?)",(bytes(16),bytes(32)))
            d.execute("CREATE TABLE finance_reviewers(username TEXT PRIMARY KEY REFERENCES user_access(username))")
            d.execute("INSERT INTO finance_reviewers VALUES ('legacy-finance')")
        upgraded=UserAccess(legacy)
        check("old schema migration preserves account row and grants", upgraded.list_access()==[{"username":"legacy","role":"manager","active":True},{"username":"legacy-finance","role":"employee","active":True}] and upgraded.finance_review_enabled("legacy-finance") and upgraded.contract_draft_duty("legacy")=="approve")
        upgraded.bootstrap({"hr-new":("hr",PASSWORD)})
        check("migrated schema accepts HR role", any(x["role"]=="hr" for x in upgraded.list_access()))
        # First HR setup on a separate fresh store. Existing authorization is unchanged.
        provision=UserAccess(fixture_dir/"first-hr.sqlite")
        check("initial HR refused before administrator", not provision.create_initial_hr("hr-first",PASSWORD))
        check("offline first admin creation", provision.create_initial_admin("admin-first",PASSWORD))
        check("initial HR rejects weak password", not provision.create_initial_hr("hr-first","weak"))
        check("initial HR created after administrator", provision.create_initial_hr("hr-first",PASSWORD))
        check("initial HR cannot overwrite or add a second HR", not provision.create_initial_hr("hr-first",NEW) and not provision.create_initial_hr("hr-second",NEW))
        account=provision.account("hr-first")
        check("initial HR has HR role and original credential", account[0]=="hr" and provision.authenticate(PASSWORD,account) and not provision.authenticate(NEW,account))
        check("initial HR credential persisted as salted digest", isinstance(account[1],bytes) and len(account[1])==16 and isinstance(account[2],bytes) and len(account[2])==32)
        check("initial HR records one audit event without secrets", sum(row["action"]=="initial_hr_created" for row in provision.audit_history())==1 and PASSWORD not in json.dumps(provision.audit_history()))

        # A pending role request is stale after another approved security operation changes revision.
        pending=request_id("new-staff","change_role","manager")
        check("role request gets HR review before recovery", decide(hr,pending,"hr").status_code==200)
        stale_code=issue(admin,"new-staff",revision("new-staff")).json()["code"]
        check("recovery changes expected role request revision", recover(fresh,stale_code).status_code==200)
        check("stale approved role request is refused", decide(admin,pending,"admin").status_code==409)
        # Expiry applies to both awaiting HR and already-reviewed requests.
        aged=request_id("aged-staff")
        aged_approved=request_id("aged-approved")
        assert decide(hr,aged_approved,"hr").status_code==200
        with closing(sqlite3.connect(db)) as connection,connection:
            connection.execute("UPDATE staff_access_requests SET created_at='2000-01-01', updated_at='2000-01-01' WHERE id IN (?,?)", (aged,aged_approved))
        queue=admin.get(P+"access-requests").json()["requests"]
        check("read-only queue marks both aged pending requests expired", all(any(row["id"]==i and row["state"]=="expired" for row in queue) for i in (aged,aged_approved)))
        check("aged HR review refused", decide(hr,aged,"hr").status_code==409)
        check("aged preapproved admin execution refused", decide(admin,aged_approved,"admin").status_code==409)
        check("manager can re-request after age expiry", request(manager,"aged-staff").status_code==201 and request(manager,"aged-approved").status_code==201)
        events=admin.get(P+"admin/access-audit").json()["events"]
        check("expiry creates audit record for each affected request", all(any(row["username"]==name and row["action"]=="access_request_expired" for row in events) for name in ("aged-staff","aged-approved")))

        # SQLite backup demonstration, never a live restoration. Export current revocations from the
        # authoritative store after backup, and require a separately reconciled restored store before reopening.
        before=fixture_dir/"before-offboard.sqlite"
        backup_store=UserAccess(fixture_dir/"backup-source.sqlite")
        backup_store.bootstrap({"admin-backup":("admin",PASSWORD),"staff-backup":("employee",PASSWORD)})
        with closing(sqlite3.connect(backup_store.path)) as src,closing(sqlite3.connect(before)) as dst:
            src.backup(dst)
        check("authority revokes staff after backup", backup_store.set_active("admin-backup","staff-backup",False,0,"Fictional post-backup offboard"))
        authoritative={r["username"]:r for r in backup_store.list_access()}
        restored=UserAccess(before)
        if restored.account("staff-backup"):
            gaps.append("Pre-offboard backup reopens revoked credential unless external reconciliation is enforced.")
            print("GAP "+gaps[-1],flush=True)
        else:
            check("raw backup already preserves post-backup revocation", restored.account("staff-backup") is None)
        expected={name for name,row in authoritative.items() if not row["active"]}
        def reconciled():
            return all(restored.account(name) is None for name in expected)
        check("isolated recovery checklist blocks reopen before reconciliation", not reconciled())
        for name in expected:
            if restored.account(name):
                assert restored.set_active("admin-backup",name,False,restored.access_revisions()[name],"Fictional restore reconciliation")
        check("isolated checklist allows reopen only after revocation reapplied", reconciled())

        verify(tmp)
    print("RESULT: %d/%d passed" % (sum(ok for _,ok in outcomes),len(outcomes)),flush=True)
    print("DEMONSTRATED GAPS: %d (not implementation passes)" % len(gaps),flush=True)
    return 0 if all(ok for _,ok in outcomes) else 1

if __name__=="__main__":
    raise SystemExit(main())
