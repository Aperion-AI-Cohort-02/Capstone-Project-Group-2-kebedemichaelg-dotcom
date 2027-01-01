"""Private fictional appointment endpoints; no external calendar integration."""
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

class Proposal(BaseModel):
    model_config=ConfigDict(extra="forbid")
    message_id:str
    expected_revision:int=Field(strict=True,ge=0)
    start_at:str
    scope:str|None=None
    amount_cents:int|None=Field(default=None,strict=True,ge=0,le=1_000_000_000)
    confirmed:bool=Field(strict=True)
    reason:str
class Confirmation(BaseModel):
    model_config=ConfigDict(extra="forbid")
    revision:int=Field(strict=True,ge=1)
    start_at:str
    approval_revision:str|None=None
    confirmed:bool=Field(strict=True)
    reason:str

def register_offline_ticket_visits(router,access,identity,check_json_write,portal_record):
    from ..db.offline_ticket_visits import OfflineTicketVisits
    store=OfflineTicketVisits(access.path)
    def response(value):return JSONResponse(value,headers={"Cache-Control":"no-store"})
    def actionable(ticket,user):
        if user[1]!="manager":raise HTTPException(403,"Only authorized managers may review visits.")
        row=portal_record(ticket,user)
        if row.get("relationship_review_pending") or row.get("linked_report") or row.get("approval_recovery_pending") or row["status"] in {"closed","rejected","completed","work_verified"}:
            raise HTTPException(409,"The ticket requires review or is closed; no booking allowed.")
    @router.get("/api/tickets/{ticket_id}/visits")
    def view(ticket_id:str,user=Depends(identity)):
        if user[1] not in {"employee","manager"}:raise HTTPException(403,"Ticket access required.")
        portal_record(ticket_id,user)
        return response(store.view(ticket_id,user[0],user[1]))
    @router.post("/api/tickets/{ticket_id}/visits/propose")
    def propose(ticket_id:str,payload:Proposal,request:Request,user=Depends(identity)):
        check_json_write(request);actionable(ticket_id,user)
        return response(store.propose(user[0],ticket_id,**payload.model_dump()))
    @router.post("/api/tickets/{ticket_id}/visits/confirm")
    def confirm(ticket_id:str,payload:Confirmation,request:Request,user=Depends(identity)):
        check_json_write(request);actionable(ticket_id,user)
        return response(store.confirm(user[0],ticket_id,**payload.model_dump()))
