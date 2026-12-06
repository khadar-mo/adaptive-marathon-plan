"""Baseline review APIs; reading or preparing a proposal never approves a target."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from availability_web import invalid, reject_constant, unique_object
import baseline
import baseline_views
import fm_snapshots
from planner_web import call

router = APIRouter()


@router.post("/api/baseline/weeks/{week}/proposals")
async def prepare(request: Request, week: str):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 256 * 1024:
            raise HTTPException(413, "Baseline submissions are limited to 256 KiB.")
    try:
        raw = json.loads(body, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Use valid finite JSON with unique field names.") from None
    result = call(baseline.prepare, request.app.state.store, week, raw)
    return {**result, "html_url": f"/baseline?week={week}",
            "version_url": f"/api/baseline/weeks/{week}/versions/{result['record']['version_id']}",
            "decision_url": f"/api/planner/weeks/{week}/events"}


@router.get("/api/baseline/weeks/{week}")
def current(request: Request, week: str):
    return call(baseline.read, request.app.state.store, week)


@router.get("/api/baseline/weeks/{week}/versions/{identity}")
def version(request: Request, week: str, identity: str):
    result = call(baseline.read, request.app.state.store, week, identity)
    if result is None:
        raise HTTPException(404, "Baseline proposal not found in this week.")
    return result


@router.get("/api/baseline/weeks/{week}/versions/{identity}/replay")
def replay(request: Request, week: str, identity: str):
    return call(baseline.replay, request.app.state.store, week, identity)


@router.get("/baseline", response_class=HTMLResponse)
def page(request: Request, week: str | None = None, version: str | None = None):
    today = datetime.now(ZoneInfo("Europe/London")).date()
    week = week or (today - timedelta(days=today.weekday())).isoformat()
    store = request.app.state.store
    state = call(baseline.read, store, week)
    record = call(baseline.read, store, week, version) if version else state["current"]
    if version and record is None:
        raise HTTPException(404, "Baseline proposal not found in this week.")
    return baseline_views.page(week, state, record, fm_snapshots.history(store), historical=bool(version))
