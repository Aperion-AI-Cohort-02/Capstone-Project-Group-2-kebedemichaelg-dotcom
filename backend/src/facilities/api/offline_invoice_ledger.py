"""Explicit fictional invoice-ledger and independent checkpoint endpoints."""
from typing import Literal
from fastapi import Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

class Confirmed(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirmed:bool=Field(strict=True)
    reason:str

class ImportInvoice(Confirmed):
    message_id:str
    expected_revision:str|None=None

class ReviewInvoice(Confirmed):
    revision:str
    action:Literal["recommend","approve","request_correction"]

class PostInvoice(Confirmed):
    revision:str

class FinanceDecision(PostInvoice):
    category:Literal["CapEx","OpEx"]

class AuditAnchor(BaseModel):
    model_config=ConfigDict(extra="forbid")
    sequence:int=Field(strict=True,ge=0)
    tail_hash:str=Field(pattern=r"^[0-9a-f]{64}$")

def register_offline_invoice_ledger(router,access,identity,check_json_write,graph):
    from ..db.offline_invoice_ledger import OfflineInvoiceLedger
    store=OfflineInvoiceLedger(access.path,graph)
    no_store={"Cache-Control":"no-store"}

    @router.get("/api/offline-invoices")
    def ledger(user=Depends(identity)):
        return JSONResponse(store.list_invoices(user[0])|{"viewer_duty":access.contract_draft_duty(user[0])},headers=no_store)

    @router.post("/api/offline-invoices/register")
    def register(payload:ImportInvoice,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.register(user[0],**payload.model_dump()),headers=no_store)

    @router.post("/api/offline-invoices/{invoice_key}/review")
    def review(invoice_key:str,payload:ReviewInvoice,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.review(user[0],invoice_key=invoice_key,**payload.model_dump()),headers=no_store)

    @router.post("/api/offline-invoices/{invoice_key}/post")
    def post(invoice_key:str,payload:PostInvoice,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.post(user[0],invoice_key=invoice_key,**payload.model_dump()),headers=no_store)

    @router.get("/api/offline-invoices/forecast")
    def forecast(months:int=3,category:str="all",user=Depends(identity)):
        from ..reporting.forecast import collect_forecast
        return JSONResponse(collect_forecast(store,user[0],months=months,category=category),headers=no_store)

    @router.get("/api/offline-invoices/followups")
    def followups(user=Depends(identity)):
        return JSONResponse(store.followups(user[0]),headers=no_store)

    @router.post("/api/offline-invoices/followups/refresh")
    def refresh_followups(payload:Confirmed,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.refresh_followups(user[0],**payload.model_dump()),headers=no_store)

    @router.post("/api/offline-invoices/{invoice_key}/finance-request")
    def request_finance(invoice_key:str,payload:PostInvoice,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.request_finance(user[0],invoice_key=invoice_key,**payload.model_dump()),headers=no_store)

    @router.get("/api/offline-finance")
    def finance_queue(user=Depends(identity)):
        return JSONResponse(store.finance_queue(user[0]),headers=no_store)

    @router.get("/api/offline-finance/{invoice_key}/source/{source_kind}")
    def finance_source(invoice_key:str,source_kind:Literal["invoice","quote"],revision:str,user=Depends(identity)):
        return Response(store.finance_source(user[0],invoice_key=invoice_key,revision=revision,source_kind=source_kind),
                        media_type="application/pdf",headers={**no_store,"X-Content-Type-Options":"nosniff",
                        "Content-Disposition":'attachment; filename="fictional-classification-evidence.pdf"'})

    @router.post("/api/offline-finance/{invoice_key}/classify")
    def classify(invoice_key:str,payload:FinanceDecision,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.classify_finance(user[0],invoice_key=invoice_key,**payload.model_dump()),headers=no_store)

    @router.get("/api/offline-invoices/audit")
    def checkpoint(user=Depends(identity)):
        return JSONResponse(store.checkpoint(user[0]),headers=no_store)

    @router.post("/api/offline-invoices/audit/verify")
    def verify(payload:AuditAnchor,request:Request,user=Depends(identity)):
        check_json_write(request)
        return JSONResponse(store.checkpoint(user[0],(payload.sequence,payload.tail_hash)),headers=no_store)
    return store
