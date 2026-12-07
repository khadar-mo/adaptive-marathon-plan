"""Saved workout reviews; browser edits never activate a plan."""
import json
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from availability_web import reject_constant, unique_object
from planner_web import call
import workout_candidates as candidates
import workout_candidate_views
import workout_templates as templates

router = APIRouter()


@router.post("/api/workout-candidates/weeks/{week}/proposals")
async def prepare(request: Request, week: str):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 512 * 1024:
            raise HTTPException(413, "Workout candidate submissions are limited to 512 KiB.")
    try:
        raw = json.loads(body, object_pairs_hook=unique_object, parse_constant=reject_constant, parse_float=Decimal)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Use valid finite JSON with unique field names.") from None
    result = call(candidates.prepare, request.app.state.store, week, raw)
    return {**result, "html_url": f"/workout-candidates?week={week}",
            "version_url": f"/api/workout-candidates/weeks/{week}/versions/{result['record']['version_id']}"}


@router.get("/api/workout-candidates/weeks/{week}")
def current(request: Request, week: str):
    return call(candidates.read, request.app.state.store, week)


@router.get("/api/workout-candidates/weeks/{week}/versions/{identity}")
def version(request: Request, week: str, identity: str):
    result = call(candidates.read, request.app.state.store, week, identity)
    if result is None:
        raise HTTPException(404, "Workout candidate version not found in this week.")
    return result


@router.get("/api/workout-candidates/weeks/{week}/versions/{identity}/replay")
def replay(request: Request, week: str, identity: str):
    return call(candidates.replay, request.app.state.store, week, identity)


@router.get("/api/workout-candidates/weeks/{week}/versions/{identity}/dates/{proposed_date}")
def date_evidence(request: Request, week: str, identity: str, proposed_date: str):
    return call(candidates.date_evidence, request.app.state.store, week, identity, proposed_date)


@router.get("/workout-candidates", response_class=HTMLResponse)
def page(request: Request, week: str | None = None, version: str | None = None):
    today = datetime.now(ZoneInfo("Europe/London")).date()
    week = week or (today - timedelta(days=today.weekday())).isoformat()
    store = request.app.state.store
    state = call(candidates.read, store, week)
    record = call(candidates.read, store, week, version) if version else state["current"]
    if version and record is None:
        raise HTTPException(404, "Workout candidate version not found in this week.")
    with store.history() as db:
        rows = [templates.read_version(db, row["template_id"]) for row in templates.index(db)]
    return workout_candidate_views.page(week, state, record, rows, historical=bool(version))
