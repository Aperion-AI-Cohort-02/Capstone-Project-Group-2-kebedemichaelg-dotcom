"""Read-only Room 204 portal preview; separate from the 8022 walkthrough."""
from contextlib import closing
from html import escape
from pathlib import Path
import os
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from backend.src.facilities.db.demo_accounts import DEMO_USERS
from role_portal import register_role_portal
from build_access_and_reports import add_report
from build_quote_approvals import JOB, check
from build_verified_work import open_copy
from show_completed_room204 import WALKTHROUGH, money

DB = WALKTHROUGH.with_name("room204_portal_preview.sqlite")
STYLE = """
body{font:16px system-ui;margin:0;background:#f2f5f7;color:#1c2f38}
header{background:#123a42;color:white;padding:1rem 5%;display:flex;align-items:center;justify-content:space-between}
main{max-width:1050px;margin:2rem auto;padding:0 1rem} h1{margin-bottom:.25rem}
p{line-height:1.5} .muted{color:#47616a}.status{display:inline-block;border-radius:1rem;background:#e2f0e9;padding:.3rem .7rem}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem}
.card{padding:1rem;background:white;border:1px solid #dce5e7;border-radius:.7rem;overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse} th,td{text-align:left;padding:.65rem .4rem;border-bottom:1px solid #dce5e7}
button{background:white;color:#123a42;border:0;border-radius:.4rem;padding:.55rem .8rem;font:inherit;cursor:pointer}
@media(max-width:700px){.grid{grid-template-columns:1fr} main{margin-top:1rem}}
"""


def settings():
    allowed={key for _,key in DEMO_USERS.values()}|{"FACILITIES_SECOND_MANAGER_PASSWORD"}
    path=ROOT/".env"
    if not path.is_file():
        return {}
    result={}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name,sep,value=line.partition("=")
        if sep and name.strip() in allowed:
            result[name.strip()]=value.strip().strip('"').strip("'")
    return result


def build_preview():
    if DB.exists():
        return
    with closing(sqlite3.connect(":memory:")) as db:
        open_copy(WALKTHROUGH,db)
        add_report(db,"employee-a",JOB,"room204-portal-preview","Room 204 is too warm.")
        check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Broken preview database links")
        DB.touch(exist_ok=False)
        with closing(sqlite3.connect(DB)) as saved:
            db.backup(saved)


def layout(title, role, cards):
    return ("<!doctype html><html lang='en'><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>"+escape(title)+"</title><style>"+STYLE+"</style>"
            "<header><strong>Facilities Assistant · Preview</strong><button id='logout'>Sign out</button></header>"
            "<main><p class='muted'>"+escape(role)+" · Fictional data · Read only</p>"
            "<h1>"+escape(title)+"</h1>"
            "<p>Saved Room 204 walkthrough. No vendor was contacted and no money moved.</p>"
            "<div class='grid'>"+cards+"</div><p id='feedback' role='status'></p></main>"
            "<script>document.getElementById('logout').onclick=async()=>{try{const r=await fetch("
            "'/portal/api/session/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});"
            "if(!r.ok)throw Error();location.assign('/portal/login');}catch{document.getElementById('feedback')."
            "textContent='Could not sign out. Refresh and try again.';}};</script></html>")


def card(title, content):
    return "<section class='card'><h2>"+escape(title)+"</h2>"+content+"</section>"


def paragraph(value):
    return "<p>"+escape(str(value))+"</p>"


def preview(user):
    account,role=user
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
        if role=="employee":
            own=db.execute("""SELECT r.description,b.name,l.room_number,
                              EXISTS(SELECT 1 FROM visits v JOIN service_reports s ON s.visit_id=v.id
                                     WHERE v.work_order_id=w.id AND s.verified_at IS NOT NULL)
                FROM ticket_reports r JOIN work_orders w ON w.id=r.work_order_id
                JOIN locations l ON l.id=w.location_id JOIN buildings b ON b.id=l.building_id
                WHERE r.requester_id=? AND w.id=?""",(account,JOB)).fetchone()
            content=paragraph("No requests for this account in the preview.")
            if own:
                content=(paragraph(own[0])+paragraph(f"{own[1]} · Room {own[2]}")+
                         "<p class='status'>"+("Work verified" if own[3] else "Awaiting verification")+"</p>")
            return HTMLResponse(layout("My requests","Employee",card("Request status",content)))

        manager={"manager":"manager-a","manager-2":"manager-b"}.get(account)
        order=db.execute("""SELECT w.id,b.name,l.room_number
            FROM work_orders w JOIN locations l ON l.id=w.location_id JOIN buildings b ON b.id=l.building_id
            JOIN manager_buildings mb ON mb.building_id=b.id JOIN users u ON u.id=mb.user_id AND u.active=1
            JOIN user_roles r ON r.user_id=u.id AND r.role_id='manager'
            WHERE mb.user_id=? AND w.id=?""",(manager,JOB)).fetchone()
        if not order:
            raise HTTPException(403,"No work order in your assigned building.")
        report=db.execute("""SELECT s.id,s.verified_by FROM visits v JOIN service_reports s ON s.visit_id=v.id
            WHERE v.work_order_id=? AND s.verified_at IS NOT NULL ORDER BY s.verified_at DESC LIMIT 1""",(JOB,)).fetchone()
        evidence=db.execute("""SELECT d.id,c.code,c.page,c.excerpt FROM specialist_findings f
            JOIN contract_clauses c ON c.version_id=f.clause_version_id AND c.code=f.clause_code
            JOIN contract_versions v ON v.id=c.version_id JOIN documents d ON d.id=v.document_id
            WHERE f.work_order_id=? AND f.specialist='contract' ORDER BY f.id DESC LIMIT 1""",(JOB,)).fetchone()
        invoices=db.execute("""SELECT i.invoice_number,i.total_cents,parent.invoice_number,
            EXISTS(SELECT 1 FROM budget_entries e WHERE e.invoice_id=i.id AND e.kind='simulated_spend')
            FROM invoices i LEFT JOIN invoices parent ON parent.id=i.corrects_id
            WHERE i.work_order_id=? ORDER BY i.corrects_id IS NOT NULL,i.id""",(JOB,)).fetchall()
        totals=db.execute("""SELECT
          coalesce(sum(CASE kind WHEN 'commitment' THEN amount_cents WHEN 'release' THEN -amount_cents ELSE 0 END),0),
          coalesce(sum(CASE WHEN kind='simulated_spend' THEN amount_cents ELSE 0 END),0)
          FROM budget_entries WHERE work_order_id=?""",(JOB,)).fetchone()
        details=card("Work order",paragraph(f"{order[1]} · Room {order[2]}")+
                     paragraph(f"Service report {report[0]} verified by {report[1]}" if report else "Work not verified"))
        details+=card("Contract evidence",paragraph(f"{evidence[0]} · {evidence[1]} · page {evidence[2]}")+
                      paragraph(evidence[3]) if evidence else paragraph("No evidence on file."))
        rows="".join("<tr><td>"+escape(number)+"</td><td>"+money(cents)+"</td><td>"+
                     ("Simulated spend recorded" if posted else "Original invoice")+
                     (f" (corrects {escape(original)})" if original else "")+"</td></tr>"
                     for number,cents,original,posted in invoices)
        details+=card("Invoice history","<table><thead><tr><th>Invoice</th><th>Amount</th><th>Status</th></tr>"
                      "</thead><tbody>"+rows+"</tbody></table>")
        details+=card("Simulated budget",paragraph(f"Open commitment: {money(totals[0])}")+
                      paragraph(f"Simulated spend: {money(totals[1])}"))
        return HTMLResponse(layout(f"Work order {order[0]}","Manager",details))


def create_app(load_env=settings):
    os.environ.update(FACILITIES_ROLE_DEMO="1",FACILITIES_PORTAL_FORM_DEMO="1")
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    register_role_portal(app,None,None,None,load_env,preview_page=preview)
    return app


def verify():
    from fastapi.testclient import TestClient
    values={key:f"fixture-password-{i}-test" for i,(_,key) in enumerate(DEMO_USERS.values())}
    with TestClient(create_app(lambda:values),base_url="http://127.0.0.1:8023",client=("127.0.0.1",50000)) as c:
        check(c.get("/portal",follow_redirects=False).status_code==303,"Anonymous view should redirect")
        for username,marker,forbidden in (
            ("employee-a","Work verified",("$1,200","HV-204","Contract evidence")),
            ("employee-b","No requests for this account",("Room 204 is too warm","HV-204")),
            ("manager","Simulated budget",()),
        ):
            role,key=DEMO_USERS[username]
            response=c.post("/portal/api/session",json={"username":username,"role":role,"password":values[key]},
                            headers={"Origin":"http://127.0.0.1:8023"})
            check(response.status_code==200,"Preview sign-in failed")
            page=c.get("/portal")
            check(page.status_code==200 and marker in page.text,"Expected role view missing")
            check(not any(value in page.text for value in forbidden),"Restricted role data escaped")
            if role=="manager":
                check(all(v in page.text for v in ("F-02","HV-204-R1","$1,200.00","$1,350.00","$0.00")),
                      "Missing saved evidence, invoice, or budget")
            check(c.get("/portal/api/tickets").status_code==404,"Preview must not expose normal ticket mutation routes")
    print("PASS: actual sign-in and role pages; employee ownership; manager evidence, invoices and budget.")


if __name__=="__main__":
    build_preview()
    if "--serve" in sys.argv:
        import uvicorn
        uvicorn.run(create_app(),host="127.0.0.1",port=8023)
    else:
        verify()
