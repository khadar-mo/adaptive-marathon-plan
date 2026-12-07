"""Strict local planner APIs and inspectable runner decisions."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from availability_web import invalid, reject_constant, unique_object
import planner
import planner_views
import planner_snapshot
import availability
import fm_snapshots
import views

router = APIRouter()


def call(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except planner.Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    except (KeyError, LookupError) as exc:
        raise HTTPException(404, str(exc)) from None
    except (ValueError, OverflowError) as exc:
        invalid(exc)


@router.post("/api/planner/weeks/{week}/events")
async def submit(request: Request, week: str):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 256 * 1024:
            raise HTTPException(413, "Planner submissions are limited to 256 KiB.")
    try:
        raw = json.loads(body, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Use valid finite JSON with unique field names.") from None
    result = call(planner.save, request.app.state.store, week, raw)
    return {**result, "html_url": f"/planner?week={week}",
            "version_url": f"/api/planner/weeks/{week}/versions/{result['record']['version_id']}"}


@router.get("/api/planner/weeks/{week}")
def current(request: Request, week: str):
    return call(planner.read, request.app.state.store, week)


@router.get("/api/planner/snapshots/{identity}/weeks/{week}")
def snapshot_week(request: Request, identity: str, week: str):
    with request.app.state.store.history() as db:
        snapshot = call(planner_snapshot.accepted, db, identity, availability.now())
    return call(planner_snapshot.week_accounting, snapshot, week)


@router.get("/api/planner/weeks/{week}/versions/{identity}")
def version(request: Request, week: str, identity: str):
    result = call(planner.read, request.app.state.store, week, identity)
    if result is None:
        raise HTTPException(404, "Planner revision not found in this week.")
    return result


@router.get("/api/planner/weeks/{week}/versions/{identity}/replay")
def replay(request: Request, week: str, identity: str):
    return call(planner.replay, request.app.state.store, week, identity)


@router.get("/planner", response_class=HTMLResponse)
def page(request: Request, week: str | None = None, version: str | None = None, saved: str | None = None):
    import planner_refresh
    import planner_refresh_web
    today = datetime.now(ZoneInfo("Europe/London")).date()
    week = week or (today - timedelta(days=today.weekday())).isoformat()
    store = request.app.state.store
    state = call(planner.read, store, week)
    record = call(planner.read, store, week, version) if version else state["current"]
    if version and record is None:
        raise HTTPException(404, "Planner revision not found in this week.")
    handling = planner_refresh_web.panel(planner_refresh.status(store,week),week) if not version else ''
    return planner_views.page(week, state, record, fm_snapshots.history(store), historical=bool(version), saved=saved,input_handling=handling)


@router.get("/planner/contract", response_class=HTMLResponse)
def contract():
    return views.page("Planner contract", '<p>Planner foundation v1 consumes immutable G6 FitnessSnapshots and exact runner-owned input revisions. It does not recalculate critical speed, prescribe a dose, or activate an unvalidated schedule.</p>'
        '<p>Actuals: completed by T, evidence known by K, artifact created at C, with T ≤ K ≤ C ≤ decision time. As-known snapshots require K = T; later-knowledge reconstructions remain labelled. Whole runs belong to their Europe/London Monday start week. Fitness Model windows use the end.</p>'
        '<p>Distance: preserve the original decimal source; ROUND_HALF_UP each activity to one metre, retain its signed delta, then sum. Future weeks have zero completed distance by T; incomplete observed weeks retain a known subtotal and unknown authoritative remainder. Closed-week completeness is separate from current-week completeness to T.</p>'
        '<p>Explicit event order, expected revision and request identity protect decisions. Reusing a request with different content conflicts; retrying the same request returns the original result. Viewing is read only. Approving a target and acknowledging a warning are separate acts. A future scheduler must prove hard priorities before activation.</p>'
        + planner_views.detail("Versioned foundation configuration", planner.CONFIG) + '<p><a href="/planner">Open weekly planner</a> · <a href="/docs">Local API schemas</a></p>')
