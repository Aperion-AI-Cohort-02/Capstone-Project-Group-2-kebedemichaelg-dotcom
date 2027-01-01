"""Layout B HTTP surface. Run one worker; backend is not published by Compose."""
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from secrets import compare_digest

from ..config import ROOT
from ..db.classroom_sqlite import initialize

def require_demo_mode():
    mode = os.getenv("FACILITIES_RUNTIME_MODE", "").strip()
    if mode == "production":
        raise RuntimeError(
            "Production startup is disabled: Layout B still depends on demo-only features."
        )
    if mode != "demo":
        raise RuntimeError(
            "Layout B requires explicit FACILITIES_RUNTIME_MODE=demo. "
            "Use only fictional data in a dedicated demo data directory."
        )


def configure(data_dir=None):
    require_demo_mode()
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
    classroom = initialize(target)
    os.environ.update({key: str(classroom or (target / value)) for key, value in paths.items()})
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
    from fastapi.exceptions import RequestValidationError

    @api.exception_handler(RequestValidationError)
    async def private_validation_error(request, exc):
        # Default validation responses can echo submitted values or unexpected field names.
        # The browser and access logs must never receive those submitted secrets.
        return JSONResponse({"detail": "Invalid request fields. Check the form and try again."},
                            status_code=422, headers={"Cache-Control": "no-store"})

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

    from ..db.demo_accounts import provision_demo_access

    load_settings = settings or shared._load_env
    access = provision_demo_access(os.environ["FACILITIES_USER_ACCESS_DB"], load_settings())
    register_role_portal(api,shared.graph,shared._status_of,shared.sanitize_request,
        load_settings,review_details=shared._portal_review_detail,
        review_decision=shared._portal_decision,service_transport=require_frontend,access_store=access)
    return api
