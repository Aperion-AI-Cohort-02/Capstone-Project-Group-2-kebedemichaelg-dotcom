"""Private Layout B offline vendor review endpoints. No provider intake HTTP endpoint."""
from typing import Literal
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field


class ContactChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vendor_id: str
    email: str
    active: bool = Field(strict=True)
    revision: int = Field(strict=True, ge=0)
    verified_ref: str
    reason: str


class PaymentReferenceReview(BaseModel):
    model_config=ConfigDict(extra="forbid")
    vendor_id:str
    reference_label:str
    expected_revision:int=Field(strict=True,ge=0)
    verified_ref:str
    reason:str
    confirmed:bool=Field(strict=True)

class ThreadBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: str
    ticket_id: str
    vendor_id: str
    email: str
    reason: str


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: str | None
    scope: str
    recipient: str
    amount_cents: int = Field(strict=True, ge=0, le=1_000_000_000)
    reason: str


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str
    action: Literal["recommend", "approve"]
    confirmed: bool = Field(strict=True)
    reason: str



class ActionConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str
    confirmed: bool = Field(strict=True)
    reason: str


class Attempt(ActionConfirmation):
    expected_attempt: int = Field(strict=True, ge=0)
    outcome: Literal["success", "timeout_delivered", "timeout_not_delivered"]


class Reconcile(ActionConfirmation):
    expected_attempt: int = Field(strict=True, ge=1)


def register_offline_vendor_intake(router, access, identity, check_json_write, portal_record):
    from ..db.offline_vendor_outbox import OfflineVendorOutbox
    store=OfflineVendorOutbox(access.path)
    no_store={"Cache-Control":"no-store"}

    @router.get("/api/admin/vendor-intake-access")
    def contacts(user=Depends(identity)):
        return JSONResponse({"contacts":store.contacts(user[0]),"mode":"offline_fictional"},headers=no_store)

    @router.post("/api/admin/vendor-intake-access")
    def change(payload:ContactChange,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.enroll(user[0],**payload.model_dump()),headers=no_store)

    @router.get("/api/admin/vendor-payment-references")
    def payment_references(user=Depends(identity)):
        return JSONResponse({"references":store.payment_references(user[0]),"mode":"offline_fictional"},headers=no_store)

    @router.post("/api/admin/vendor-payment-references")
    def verify_reference(payload:PaymentReferenceReview,request:Request,user=Depends(identity)):
        check_json_write(request)
        if user[1]!="admin":raise HTTPException(403,"Only administrators may verify fictional payment references.")
        return JSONResponse(store.verify_payment_reference(user[0],**payload.model_dump()),headers=no_store)

    @router.post("/api/vendor-intake/threads")
    def bind(payload:ThreadBinding,request:Request,user=Depends(identity)):
        check_json_write(request)
        if user[1]!="manager":
            raise HTTPException(403,"Only authorized facilities staff can bind an existing ticket.")
        ticket=portal_record(payload.ticket_id,user)
        if ticket.get("linked_report") or ticket.get("relationship_review_pending"):
            raise HTTPException(409,"Resolve the ticket relationship before binding vendor work.")
        return JSONResponse(store.bind_thread(user[0],**payload.model_dump()),headers=no_store)

    @router.get("/api/vendor-intake")
    def queue(user=Depends(identity)):
        return JSONResponse({"messages":store.queue(user[0]),"mode":"offline_fictional","viewer_duty":access.contract_draft_duty(user[0]),
                             "external_actions":False},headers=no_store)

    @router.get("/api/vendor-intake/{message_id}/document")
    def document(message_id:str,user=Depends(identity)):
        data=store.document(user[0],message_id)
        return Response(data,media_type="application/pdf",
                        headers={**no_store,"X-Content-Type-Options":"nosniff",
                                 "Content-Disposition":'attachment; filename="fictional-vendor-evidence.pdf"'})

    @router.post("/api/vendor-intake/{message_id}/draft")
    def draft(message_id:str,payload:Draft,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.create_draft(user[0],message_id=message_id,**payload.model_dump()),headers=no_store)

    @router.post("/api/vendor-intake/{message_id}/decision")
    def decision(message_id:str,payload:Decision,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.decide(user[0],message_id=message_id,**payload.model_dump()),headers=no_store)


    @router.get("/api/vendor-intake/bind-options")
    def bind_options(user=Depends(identity)):
        return JSONResponse({"contacts":store.bind_options(user[0])},headers=no_store)

    @router.post("/api/vendor-intake/{message_id}/queue-action")
    def queue_action(message_id:str,payload:ActionConfirmation,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.queue_action(user[0],message_id=message_id,**payload.model_dump()),headers=no_store)

    @router.post("/api/vendor-intake/{message_id}/revoke")
    def revoke(message_id:str,payload:ActionConfirmation,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.revoke(user[0],message_id=message_id,**payload.model_dump()),headers=no_store)

    @router.get("/api/vendor-intake/outbox")
    def outbox(user=Depends(identity)):
        return JSONResponse({"actions":store.outbox(user[0]),"delivery":"simulated","external_actions":False},headers=no_store)

    @router.post("/api/vendor-intake/outbox/{action_id}/simulate")
    def simulate(action_id:str,payload:Attempt,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.simulate(user[0],action_id=action_id,**payload.model_dump()),headers=no_store)

    @router.post("/api/vendor-intake/outbox/{action_id}/reconcile")
    def reconcile(action_id:str,payload:Reconcile,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.reconcile(user[0],action_id=action_id,**payload.model_dump()),headers=no_store)
