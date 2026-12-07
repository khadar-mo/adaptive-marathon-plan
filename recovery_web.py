"""Recovery response and exact reduction consent on the local application."""
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter,HTTPException,Request
from fastapi.responses import HTMLResponse

from planner_web import call
from scheduling_web import body
import recovery
import recovery_views

router=APIRouter()


@router.post('/api/recovery/weeks/{week}/apply-feedback')
async def apply(request:Request,week:str):
    return call(recovery.apply_feedback,request.app.state.store,week,await body(request))


@router.post('/api/recovery/weeks/{week}/approval')
async def approve(request:Request,week:str):
    return call(recovery.approve,request.app.state.store,week,await body(request))


@router.get('/api/recovery/weeks/{week}')
def current(request:Request,week:str):return call(recovery.read,request.app.state.store,week)


@router.get('/api/recovery/weeks/{week}/versions/{identity}')
def version(request:Request,week:str,identity:str):
    record=call(recovery.read,request.app.state.store,week,identity)
    if record is None:raise HTTPException(404,'Recovery review not found in this week.')
    return record


@router.get('/api/recovery/weeks/{week}/versions/{identity}/replay')
def replay(request:Request,week:str,identity:str):return call(recovery.replay,request.app.state.store,week,identity)


@router.get('/recovery',response_class=HTMLResponse)
def page(request:Request,week:str|None=None,version:str|None=None):
    today=datetime.now(ZoneInfo('Europe/London')).date();week=week or (today-timedelta(days=today.weekday())).isoformat()
    state=call(recovery.read,request.app.state.store,week)
    record=call(recovery.read,request.app.state.store,week,version) if version else state['current']
    if version and record is None:raise HTTPException(404,'Recovery review not found in this week.')
    return recovery_views.page(week,state,record,historical=bool(version))
