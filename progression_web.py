"""Weekly progression inputs, explicit grants and inspectable immutable decisions."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse

from availability_web import reject_constant, unique_object
import fm_snapshots
import progression
import readiness
import workout_templates
from planner_web import call

router = APIRouter()


async def body(request):
    value = bytearray()
    async for chunk in request.stream():
        value.extend(chunk)
        if len(value) > 512 * 1024:
            raise HTTPException(413, "Progression submissions are limited to512KiB.")
    try:
        return json.loads(value, parse_float=Decimal, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Use finite JSON with unique field names.") from None


@router.post("/api/progression/policies/{key}")
async def policy(request: Request, key: str = Path(pattern=r"^[a-zA-Z0-9_-]{1,100}$")):
    return call(progression.save_policy, request.app.state.store, key, await body(request))


@router.post("/api/progression/policies/{key}/approval")
async def approve(request: Request, key: str = Path(pattern=r"^[a-zA-Z0-9_-]{1,100}$")):
    return call(progression.approve_policy, request.app.state.store, key, await body(request))


@router.get("/api/progression/policies")
def policies(request: Request):
    return call(progression.read_policies, request.app.state.store)


@router.get("/api/progression/policies/{key}")
def policy_current(request: Request, key: str):
    return call(progression.read_policies, request.app.state.store, key)


@router.get("/api/progression/policy-versions/{identity}")
def policy_version(request: Request, identity: str = Path(pattern=r"^[a-f0-9]{64}$")):
    value = call(progression.read_policies, request.app.state.store, identity=identity)
    if value is None:
        raise HTTPException(404, "Policy version not found.")
    return value


@router.post("/api/progression/weeks/{week}/proposals")
async def prepare(request: Request, week: str):
    value = call(progression.prepare, request.app.state.store, week, await body(request))
    return {**value, "html_url": "/progression?week=" + week}


@router.get("/api/progression/weeks/{week}")
def current(request: Request, week: str):
    return call(progression.read, request.app.state.store, week)


@router.get("/api/progression/weeks/{week}/versions/{identity}")
def version(request: Request, week: str, identity: str = Path(pattern=r"^[a-f0-9]{64}$")):
    value = call(progression.read, request.app.state.store, week, identity)
    if value is None:
        raise HTTPException(404, "Progression version not found.")
    return value


@router.get("/api/progression/weeks/{week}/versions/{identity}/replay")
def replay(request: Request, week: str, identity: str = Path(pattern=r"^[a-f0-9]{64}$")):
    return call(progression.replay, request.app.state.store, week, identity)


@router.get("/progression", response_class=HTMLResponse)
def page(request: Request, week: str | None = None, version: str | None = None,
         policy: str | None = Query(None, pattern=r"^[a-zA-Z0-9_-]{1,100}$")):
    import progression_views
    today = datetime.now(ZoneInfo("Europe/London")).date()
    week = week or (today - timedelta(days=today.weekday()) + timedelta(weeks=1)).isoformat()
    store = request.app.state.store
    state = call(progression.read, store, week)
    record = call(progression.read, store, week, version) if version else state["current"]
    if version and record is None:
        raise HTTPException(404, "Progression version not found.")
    with store.history() as db:
        library = [workout_templates.read_version(db, r["template_id"], version_id=r["version_id"])
                   for r in workout_templates.index(db)]
        for session in (record or {}).get("submitted", {}).get("sessions", []):
            if session["template_version_id"] not in {r["version_id"] for r in library}:
                library.append(workout_templates.read_version(db, session["template_id"], version_id=session["template_version_id"]))
    return progression_views.page(week, state, record, fm_snapshots.history(store),
                                  call(progression.read_policies, store), readiness.policies(store), library,
                                  policy, historical=bool(version))
