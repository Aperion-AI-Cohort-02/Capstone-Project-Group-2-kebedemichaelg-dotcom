"""Private fictional audit screen endpoints."""
import os
from typing import Literal
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from ..db.audit_checkpoint import AuditCheckpoint

class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid")
class Verification(Strict):
    manifest:str=Field(max_length=400000)
    expected_sha:str=Field(pattern=r"^[a-f0-9]{64}$")
class Proposal(Strict):
    revision:int=Field(strict=True,ge=1)
    original_hash:str=Field(pattern=r"^[a-f0-9]{64}$")
    correction:str=Field(max_length=500)
    evidence_ref:str=Field(max_length=500)
    reason:str=Field(max_length=500)
    confirmed:bool=Field(strict=True)
class Decision(Strict):
    proposal_hash:str=Field(pattern=r"^[a-f0-9]{64}$")
    outcome:Literal["annotation_only","rejected"]
    reason:str=Field(max_length=500)
    confirmed:bool=Field(strict=True)

def register_audit_checkpoint(router,access,identity,check_json_write,portal_record):
    store=AuditCheckpoint(os.environ["FACILITIES_APPROVAL_DB"],access.path)
    def respond(value):return JSONResponse(value,headers={"Cache-Control":"no-store"})
    def authorized(user,duty=None):
        if user[1]!="manager" or (duty and access.contract_draft_duty(user[0])!=duty):
            raise HTTPException(403,"Authorized facilities review permission is required.")
    @router.get("/api/audit/checkpoint")
    def checkpoint(user=Depends(identity)):
        authorized(user)
        return respond(store.checkpoint())
    @router.post("/api/audit/verify")
    def verify(payload:Verification,request:Request,user=Depends(identity)):
        check_json_write(request);authorized(user)
        return respond(store.verify(payload.manifest,payload.expected_sha))
    @router.get("/api/audit/tickets/{ticket}")
    def history(ticket:str,user=Depends(identity)):
        authorized(user);portal_record(ticket,user)
        return respond(store.history(ticket)|{"viewer_duty":access.contract_draft_duty(user[0])})
    @router.post("/api/audit/tickets/{ticket}/correction")
    def propose(ticket:str,payload:Proposal,request:Request,user=Depends(identity)):
        check_json_write(request);authorized(user,"recommend");portal_record(ticket,user)
        return respond(store.propose(ticket,actor=user[0],**payload.model_dump()))
    @router.post("/api/audit/tickets/{ticket}/correction/{ident}/decision")
    def decide(ticket:str,ident:str,payload:Decision,request:Request,user=Depends(identity)):
        check_json_write(request);authorized(user,"approve");portal_record(ticket,user)
        return respond(store.decide(ticket,ident,actor=user[0],check_duty=access.contract_draft_duty,**payload.model_dump()))
