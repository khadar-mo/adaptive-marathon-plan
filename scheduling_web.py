"""Inspect exact allocations and deliberately approve their bound warnings."""
import json
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from availability_web import reject_constant, unique_object
from planner_web import call
import scheduling
import scheduling_views

router=APIRouter()


async def body(request):
    data=bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data)>512*1024: raise HTTPException(413,"Scheduling submissions are limited to 512 KiB.")
    try: return json.loads(data,object_pairs_hook=unique_object,parse_constant=reject_constant,parse_float=Decimal)
    except (ValueError,RecursionError): raise HTTPException(422,"Use finite JSON with unique field names.") from None


@router.post("/api/scheduling/weeks/{week}/reallocate")
async def reallocate(request:Request,week:str):
    return call(scheduling.reallocate_week,request.app.state.store,week,await body(request))


@router.post("/api/scheduling/weeks/{week}/approval")
async def approve(request:Request,week:str):
    return call(scheduling.approve,request.app.state.store,week,await body(request))


@router.get("/api/scheduling/weeks/{week}")
def current(request:Request,week:str):
    return call(scheduling.read,request.app.state.store,week)


@router.get("/api/scheduling/weeks/{week}/versions/{identity}")
def version(request:Request,week:str,identity:str):
    record=call(scheduling.read,request.app.state.store,week,identity)
    if record is None: raise HTTPException(404,"Allocation not found in this week.")
    return record


@router.get("/api/scheduling/weeks/{week}/versions/{identity}/replay")
def replay(request:Request,week:str,identity:str):
    return call(scheduling.replay,request.app.state.store,week,identity)


@router.get("/scheduling",response_class=HTMLResponse)
def page(request:Request,week:str|None=None,version:str|None=None):
    today=datetime.now(ZoneInfo("Europe/London")).date()
    week=week or (today-timedelta(days=today.weekday())).isoformat()
    state=call(scheduling.read,request.app.state.store,week)
    record=call(scheduling.read,request.app.state.store,week,version) if version else state["current"]
    if version and record is None: raise HTTPException(404,"Allocation not found in this week.")
    return scheduling_views.page(week,state,record,historical=bool(version))
