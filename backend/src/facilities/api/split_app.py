"""Layout B HTTP surface. Run one worker; backend is not published by Compose."""
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from secrets import compare_digest

from ..config import ROOT

def configure(data_dir=None):
    target=Path(data_dir or os.environ.get("FACILITIES_SPLIT_DATA_DIR", ROOT/".facilities-data/layout-b")).resolve()
    legacy=ROOT/".facilities-data"
    if any(target.is_relative_to(legacy / name) for name in ("advisor-walkthrough","linked-walkthrough","test-foundation")) or target==legacy:
        raise RuntimeError("Layout B needs its own data directory, not the original demo.")
    target.mkdir(parents=True,exist_ok=True)
    paths={
        "FACILITIES_CHECKPOINT_DB":"tickets.sqlite",
        "FACILITIES_APPROVAL_DB":"manager-reviews.sqlite",
        "FACILITIES_INVOICE_DB":"invoice-ledger.sqlite",
        "FACILITIES_INSPECTIONS_DB":"inspections.sqlite",
        "FACILITIES_CATALOG_DB":"catalog.sqlite",
        "FACILITIES_DOCUMENT_DB":"documents.sqlite",
        "FACILITIES_BUDGET_DB":"budget.sqlite",
        "FACILITIES_TICKET_PHOTOS_DB":"ticket-photos.sqlite",
        "FACILITIES_USER_ACCESS_DB":"user-access.sqlite",
        "FACILITIES_CHAT_MEMORY_DB":"employee-chat.sqlite",
    }
    os.environ.update({key:str(target/value) for key,value in paths.items()})
    os.environ.update(FACILITIES_SPLIT_MODE="1",FACILITIES_ROLE_DEMO="1",FACILITIES_PORTAL_FORM_DEMO="1",
        FACILITIES_INVOICE_LEDGER_DEMO="1",FACILITIES_INSPECTION_DEMO="1",FACILITIES_ADVISOR_DEMO="1",
        FACILITIES_GMAIL_TEST_INTAKE="0",FACILITIES_GMAIL_AUTO_INTAKE="0")
    return target

def create_app(settings=None):
    configure()
    key=os.environ.get("FACILITIES_FRONTEND_KEY","")
    if len(key)<24:
        raise RuntimeError("Set a unique FACILITIES_FRONTEND_KEY with at least 24 characters.")
    from . import application as shared
    from .role_portal import register_role_portal
    if shared._BOUND_CHECKPOINT != Path(os.environ['FACILITIES_CHECKPOINT_DB']).resolve():
        raise RuntimeError('Start Layout B in its own backend process.')

    # Reuse the same handlers and graph; publish only the split surface, never the legacy runner.
    api=FastAPI(title="Facilities Layout B Backend", docs_url=None,redoc_url=None,openapi_url=None)

    def require_frontend(request: Request):
        value=request.headers.get("x-facilities-frontend-key","")
        if request.headers.get("origin") or request.headers.get("sec-fetch-site"):
            raise HTTPException(403,"Use the Facilities frontend.")
        if not compare_digest(value.encode(),key.encode()):
            raise HTTPException(403,"Use the Facilities frontend.")

    @api.middleware("http")
    async def private_transport(request, call_next):
        if request.url.path!="/healthz":
            try:
                require_frontend(request)
            except HTTPException as exc:
                return JSONResponse({"detail":exc.detail},status_code=exc.status_code)
        return await call_next(request)

    @api.get("/healthz")
    def health():
        return {"status":"ok"}

    register_role_portal(api,shared.graph,shared._status_of,shared.sanitize_request,
        settings or shared._load_env,review_details=shared._portal_review_detail,
        review_decision=shared._portal_decision,service_transport=require_frontend)
    return api
