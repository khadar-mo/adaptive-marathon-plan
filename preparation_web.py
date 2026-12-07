"""Public taper, optional planned fueling and goal-evidence interfaces."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from planner_web import call
from scheduling_web import body
import goal_forecast
import planned_fueling
import taper
import preparation_events
import preparation_views

router = APIRouter()


@router.get('/api/taper')
def current(request: Request):
    return call(taper.read, request.app.state.store)


@router.post('/api/taper/policy')
async def policy(request: Request):
    return call(taper.save_policy, request.app.state.store, await body(request))


@router.get('/api/taper/policies/{identity}')
def policy_version(request: Request, identity: str):
    with request.app.state.store.history() as db:
        record = call(taper.policy, db, identity)
    if record is None:
        raise HTTPException(404, 'Taper policy not found.')
    return record


@router.post('/api/taper/proposals')
async def prepare(request: Request):
    return call(taper.prepare, request.app.state.store, await body(request))


@router.post('/api/taper/weeks/{week}/approval')
async def approve(request: Request, week: str):
    return call(taper.approve, request.app.state.store, week, await body(request))


@router.get('/api/taper/versions/{identity}')
def version(request: Request, identity: str):
    record = call(taper.read, request.app.state.store, identity)
    if record is None:
        raise HTTPException(404, 'Taper review not found.')
    return record


@router.get('/api/taper/versions/{identity}/replay')
def replay(request: Request, identity: str):
    return call(taper.replay, request.app.state.store, identity)


@router.get('/api/goal-forecast')
def forecast(request: Request, snapshot_id: str | None = None, goal_version: str | None = None, at: str | None = None):
    return call(goal_forecast.read, request.app.state.store, snapshot_id=snapshot_id, goal_version=goal_version, at=at)


@router.get('/api/planned-fueling/weeks/{week}')
def fueling_week(request: Request, week: str):
    return call(planned_fueling.read, request.app.state.store, week)


@router.post('/api/planned-fueling/weeks/{week}/sessions/{session_id}')
async def fueling_save(request: Request, week: str, session_id: str):
    return call(planned_fueling.save, request.app.state.store, week, session_id, await body(request))


@router.get('/api/planned-fueling/weeks/{week}/versions/{identity}')
def fueling_version(request: Request, week: str, identity: str):
    record = call(planned_fueling.read, request.app.state.store, week, identity)
    if record is None:
        raise HTTPException(404, 'Planned fueling revision not found in this week.')
    return record


@router.get('/api/preparation/receipts/{identity}')
def receipt(request: Request, identity: str):
    with request.app.state.store.history() as db:
        record = preparation_events.receipt(db, identity)
    if record is None:
        raise HTTPException(404, 'Preparation receipt not found.')
    return record


@router.get('/taper', response_class=HTMLResponse)
def taper_page(request: Request, version: str | None = None, policy_version: str | None = None):
    state = current(request)
    record = call(taper.read, request.app.state.store, version) if version else state['current']
    if version and record is None:
        raise HTTPException(404, 'Taper review not found.')
    with request.app.state.store.history() as db:
        chosen = taper.policy(db, policy_version or (record['policy_version'] if version else None))
    if policy_version and chosen is None:
        raise HTTPException(404, 'Taper policy not found.')
    return preparation_views.taper_page(state, None if policy_version else record, chosen, bool(version or policy_version))


@router.get('/goal-forecast', response_class=HTMLResponse)
def forecast_page(request: Request, snapshot_id: str | None = None, goal_version: str | None = None, at: str | None = None):
    record = forecast(request, snapshot_id, goal_version, at)
    with request.app.state.store.history() as db:
        reviews = preparation_events.receipts(db)
    return preparation_views.forecast_page(record, reviews)


@router.get('/planned-fueling', response_class=HTMLResponse)
def fueling_page(request: Request, week: str, version: str | None = None):
    state = fueling_week(request, week)
    record = fueling_version(request, week, version) if version else None
    return preparation_views.fueling_page(state, record)
