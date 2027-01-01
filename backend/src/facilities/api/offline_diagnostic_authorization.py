"""One-file fictional diagnostic authorization eligibility and idempotent simulation.
Never calls a provider, vendor outbox, real calendar, payment or accounting.
"""
import json,sqlite3
from contextlib import closing
from hashlib import sha256
from datetime import datetime,timezone
from fastapi import Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field
from ..db.classroom_sqlite import classroom_path,connect_sqlite
from ..rules.approvals import _required_reviewers
from ..db.offline_vendor_intake import _private_review_text

class Confirm(BaseModel):
    model_config=ConfigDict(extra="forbid")
    revision:str=Field(min_length=1,max_length=128)
    confirmed:bool=Field(strict=True)
    reason:str

def register_diagnostic_authorization(router,access,identity,check_json_write,portal_record,graph,submission_lock):
    @router.post("/api/tickets/{ticket_id}/simulate-diagnostic-authorization")
    def simulate(ticket_id:str,payload:Confirm,request:Request,user=Depends(identity)):
        check_json_write(request)
        if user[1]!="manager":raise HTTPException(403,"Authorized manager required.")
        if not payload.confirmed:raise HTTPException(422,"Confirm the exact simulated action.")
        reason=_private_review_text(payload.reason)
        path=classroom_path()
        if path is None:raise HTTPException(409,"This simulation requires the one-file fictional classroom profile.")
        with submission_lock:
            ticket=portal_record(ticket_id,user)
            if ticket.get("linked_report") or ticket.get("relationship_review_pending") or ticket.get("approval_recovery_pending") or ticket["status"] not in {"approved_diagnosis_pending","in_progress"}:
                raise HTTPException(409,"Work order must have a resolved, current diagnostic approval.")
            state=graph.get_state({"configurable":{"thread_id":ticket_id}}).values
            if state.get("manager_approved") is not True or state.get("manager_review_scope")!="diagnostic_only" or state.get("contract_citation") in (None,"","None") or not state.get("vendor_draft"):
                raise HTTPException(409,"No exact authorized diagnostic scope is available.")
            with closing(connect_sqlite(path,timeout=10)) as db:
                db.row_factory=sqlite3.Row
                db.execute("""CREATE TABLE IF NOT EXISTS portal_diagnostic_simulations(
                    ticket_id TEXT NOT NULL, revision TEXT NOT NULL, action_id TEXT NOT NULL UNIQUE,
                    actor TEXT NOT NULL, reason TEXT NOT NULL, at_utc TEXT NOT NULL,
                    PRIMARY KEY(ticket_id,revision),
                    FOREIGN KEY(ticket_id,revision) REFERENCES approval_intents(work_order,revision))""")
                for action in ("UPDATE","DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS portal_diagnostic_no_{action.lower()} BEFORE {action} ON portal_diagnostic_simulations BEGIN SELECT RAISE(ABORT,'Diagnostic simulation history is immutable'); END")
                db.execute("BEGIN IMMEDIATE")
                with db:
                    current=db.execute("SELECT role,active FROM user_access WHERE username=?",(user[0],)).fetchone()
                    duty=db.execute("SELECT duty FROM contract_draft_duties WHERE username=?",(user[0],)).fetchone()
                    if not current or current["role"]!="manager" or not current["active"] or not duty or duty["duty"]!="approve":
                        raise HTTPException(403,"Active facilities approval authority required.")
                    row=db.execute("SELECT payload,status FROM approval_intents WHERE work_order=? AND revision=?",(ticket_id,payload.revision)).fetchone()
                    if not row or row["status"]!="complete":raise HTTPException(409,"No completed exact approval intent.")
                    audit=json.loads(row["payload"])
                    if audit["approved"] is not True or audit["review_scope"]!="diagnostic_only" or audit["action_reference"]!=state.get("review_action_reference") or audit["approved_revision"]!=payload.revision:
                        raise HTTPException(409,"Saved approval no longer matches the current scope and checkpoint.")
                    votes=db.execute("""SELECT v.reviewer,u.role,u.active FROM votes v
                        LEFT JOIN user_access u ON u.username=v.reviewer WHERE v.work_order=? AND v.revision=? AND v.decision='approve'""",(ticket_id,payload.revision)).fetchall()
                    if len({x["reviewer"] for x in votes if x["role"]=="manager" and x["active"]})<_required_reviewers(state):
                        raise HTTPException(409,"Distinct currently authorized managers have not met the approval threshold.")
                    old=db.execute("SELECT action_id FROM portal_diagnostic_simulations WHERE ticket_id=? AND revision=?",(ticket_id,payload.revision)).fetchone()
                    if old:return JSONResponse({"action_id":old["action_id"],"already_recorded":True,"mode":"fictional_eligibility_simulation","external_actions":False})
                    aid=sha256(("diagnostic:"+audit["action_reference"]).encode()).hexdigest()
                    db.execute("INSERT INTO portal_diagnostic_simulations VALUES(?,?,?,?,?,?)",(ticket_id,payload.revision,aid,user[0],reason,datetime.now(timezone.utc).isoformat()))
                    return JSONResponse({"action_id":aid,"already_recorded":False,"mode":"fictional_eligibility_simulation","external_actions":False})
