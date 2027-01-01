"""Offline scheduling in private Layout B; every write is explicitly confirmed."""
from datetime import date
from typing import Literal
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

class Confirmed(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirmed:bool=Field(strict=True)
    reason:str
    today:date
    clock_at:str|None=None
class Register(Confirmed):
    document_id:str
    document_sha:str=Field(pattern=r"^[0-9a-f]{64}$")
    due:date
    due_at:str|None=None
    notice_days:int=Field(strict=True,ge=1,le=90)
class Reminder(Confirmed):
    revision:int=Field(strict=True,ge=1)
class Update(Reminder):
    action:Literal["propose","confirm","complete","cancel"]
    appointment:date|None=None
    evidence:str|None=None

def register_offline_schedule(router,access,identity,check_json_write):
    from ..db.offline_schedule import OfflineSchedule
    store=OfflineSchedule(access.path)
    def response(value):return JSONResponse(value,headers={"Cache-Control":"no-store"})
    @router.get("/api/offline-schedule")
    def view(user=Depends(identity)):
        return response(store.view(user[0])|{"viewer_duty":access.contract_draft_duty(user[0])})
    @router.post("/api/offline-schedule/register")
    def register(payload:Register,request:Request,user=Depends(identity)):
        check_json_write(request)
        return response(store.register(user[0],**payload.model_dump()))
    @router.post("/api/offline-schedule/{job_id}/update")
    def update(job_id:str,payload:Update,request:Request,user=Depends(identity)):
        check_json_write(request)
        return response(store.update(user[0],job_id,**payload.model_dump()))
    @router.post("/api/offline-schedule/{job_id}/reminder")
    def reminder(job_id:str,payload:Reminder,request:Request,user=Depends(identity)):
        check_json_write(request)
        return response(store.prepare(user[0],job_id,**payload.model_dump()))
