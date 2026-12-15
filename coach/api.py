"""JSON API for the plan. The page is one screen that calls these and redraws in place."""
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
import asyncio
import threading
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

import runs as provider
from coach import auth, db as store, engine, garmin_sync, live, planner, strava_sync, training_log, workout_fit

router = APIRouter()
STATIC = Path(__file__).with_name("static")
AUTOSYNC_HOURS = 3            # fetch runs when the last sync is older than this
SCHEDULE_CHECK_MINUTES = 15   # how often the server asks itself that question
MAX_FIT_BYTES = 20 * 1024 * 1024
_running = {"strava": threading.Lock(), "garmin": threading.Lock()}


def today():
    return datetime.now(ZoneInfo("Europe/London")).date()


def path_of(request):
    return request.app.state.plan_db


def fail(message, status=422):
    raise HTTPException(status, message)


def as_date(value, what="date"):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        fail(f"Enter the {what} as a calendar date.")


def as_number(value, what, *, whole=False, optional=False):
    if value in (None, "") and optional:
        return None
    try:
        number = float(value)
        if isinstance(value, bool) or number != number or (whole and number != int(number)):
            raise ValueError
    except (TypeError, ValueError):
        fail(f"{what} must be a number.")
    return int(number) if whole else number


def as_seconds(text, what):
    match = re.fullmatch(r"\s*(\d{1,2}):([0-5]\d)(?::([0-5]\d))?\s*", text or "")
    if not match:
        fail(f"Enter {what} as hours:minutes:seconds, for example 3:15:00.")
    return int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3] or 0)


def change(request, action):
    """Run one change in a transaction; anything the runner got wrong comes back as a readable 422."""
    with store.connect(path_of(request)) as db:
        try:
            action(db)
        except planner.Problem as problem:
            fail(str(problem))
    return {"ok": True}


# ---------------------------------------------------------------- signing in (only when hosted with a password)

_attempts = auth.Attempts()


@router.get("/api/session")
def session_status(request: Request):
    if not auth.enabled():
        return {"enabled": False, "signed_in": True}
    with store.connect(path_of(request)) as db:
        return {"enabled": True, "signed_in": auth.valid_session(db, request.cookies.get(auth.COOKIE))}


@router.post("/api/session")
def sign_in(request: Request, body: dict = Body(...)):
    if not auth.enabled():
        return {"ok": True}
    address = request.client.host if request.client else "unknown"
    wait = _attempts.wait_seconds(address)
    if wait:
        fail(f"Too many attempts. Try again in {max(1, round(wait / 60))} minutes.", 429)
    password = body.get("password")
    if not isinstance(password, str) or not auth.verify_password(password[:1024], auth.password_hash_setting()):
        _attempts.failed(address)
        fail("That password is not right.", 401)
    _attempts.succeeded(address)
    with store.connect(path_of(request)) as db:
        token = auth.create_session(db)
    return JSONResponse({"ok": True}, headers={"Set-Cookie": auth.cookie_header(token)})


@router.delete("/api/session")
def sign_out(request: Request):
    if auth.enabled():
        with store.connect(path_of(request)) as db:
            auth.end_session(db, request.cookies.get(auth.COOKIE))
    return JSONResponse({"ok": True}, headers={"Set-Cookie": auth.cookie_header("", clear=True)})


# ---------------------------------------------------------------- reading

@router.get("/api/state")
def state(request: Request, week: str | None = None):
    with store.connect(path_of(request)) as db:
        version = live.current()["version"]      # read before the state, so a change made meanwhile is not missed
        return {**planner.state(db, today(), week), "sync": sync_status(db), "auth": {"enabled": auth.enabled()},
                "live_version": version}


@router.get("/api/progress")
def progress(request: Request):
    with store.connect(path_of(request)) as db:
        return planner.progress(db, today())


@router.get("/api/runs")
def recent_runs(request: Request):
    with store.connect(path_of(request)) as db:
        runs = training_log.load(db)
    return {"count": len(runs), "runs": [{"date": run.day.isoformat(), **planner._run_view(run)} for run in reversed(runs[-60:])]}


# ---------------------------------------------------------------- the week

@router.put("/api/weeks/{start}/input")
def week_input(request: Request, start: str, body: dict = Body(...)):
    days = body.get("days")
    if days is not None and (not isinstance(days, list) or any(d not in range(7) for d in days)):
        fail("Days must be numbers from 0 (Monday) to 6 (Sunday).")
    runs = as_number(body.get("runs"), "Runs this week", whole=True, optional=True)
    total = as_number(body.get("total_km"), "Total for the week", optional=True)
    return change(request, lambda db: planner.set_week_input(db, today(), as_date(start), days, runs, total))


@router.delete("/api/weeks/{start}/input")
def week_reset(request: Request, start: str):
    return change(request, lambda db: planner.reset_week(db, today(), as_date(start)))


@router.post("/api/sessions")
def session_add(request: Request, body: dict = Body(...)):
    return change(request, lambda db: planner.add_session(db, today(), as_date(body.get("date")), body.get("kind"),
                                                          as_number(body.get("km"), "Distance")))


@router.post("/api/sessions/{session_id}/move")
def session_move(request: Request, session_id: str, body: dict = Body(...)):
    return change(request, lambda db: planner.move_session(db, today(), session_id, as_date(body.get("date"))))


@router.patch("/api/sessions/{session_id}")
def session_edit(request: Request, session_id: str, body: dict = Body(...)):
    return change(request, lambda db: planner.edit_session(db, today(), session_id, body.get("kind"),
                                                           as_number(body.get("km"), "Distance")))


@router.delete("/api/sessions/{session_id}")
def session_remove(request: Request, session_id: str):
    return change(request, lambda db: planner.remove_session(db, today(), session_id))


@router.post("/api/sessions/{session_id}/status")
def session_status(request: Request, session_id: str, body: dict = Body(...)):
    return change(request, lambda db: planner.set_status(db, today(), session_id, body.get("status"), body.get("feel"),
                                                         body.get("note")))


@router.get("/api/sessions/{session_id}/workout.fit")
def session_workout(request: Request, session_id: str):
    with store.connect(path_of(request)) as db:
        ctx = planner.load(db, today())
        session = None
        if ctx and session_id.startswith("v:"):
            parts = session_id.split(":")
            week = planner.plan_week(ctx, as_date(parts[1])) if len(parts) == 4 else None
            if week and parts[2] in list("0123456"):
                session = next((s for s in week["days"][int(parts[2])]["sessions"] if s["sport"] == "run"), None)
        elif ctx and session_id[1:].isdigit():
            session = store.get_session(db, int(session_id[1:]))
        if not session or session["sport"] != "run":
            fail("No run to export.", 404)
        data = workout_fit.encode(session, ctx.fit["paces"])
    # Watches remember file names, so every download gets its own.
    stamp = datetime.now().strftime("%m%d-%H%M%S")
    name = re.sub(r"[^a-z0-9]+", "-", f"{session['title']} {session['km']:g}km {stamp}".lower()).strip("-")
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}.fit"'})


# ---------------------------------------------------------------- check-ins, tune-up races, goals

@router.post("/api/checkins")
def checkin_add(request: Request, body: dict = Body(...)):
    first = as_date(body.get("from"), "start date")
    last = as_date(body.get("to") or body.get("from"), "end date")
    return change(request, lambda db: planner.add_checkin(db, today(), body.get("kind"), first, last, body.get("note")))


@router.delete("/api/checkins/{checkin_id}")
def checkin_remove(request: Request, checkin_id: int):
    return change(request, lambda db: planner.remove_checkin(db, today(), checkin_id))


def _event(request, event_id, body):
    result = as_seconds(body["result"], "the result") if body.get("result") else None
    return change(request, lambda db: planner.save_event(
        db, today(), event_id, str(body.get("name") or ""), as_date(body.get("date"), "race date"),
        as_number(body.get("distance_km"), "Distance"), result))


@router.post("/api/events")
def event_add(request: Request, body: dict = Body(...)):
    return _event(request, None, body)


@router.put("/api/events/{event_id}")
def event_update(request: Request, event_id: int, body: dict = Body(...)):
    return _event(request, event_id, body)


@router.delete("/api/events/{event_id}")
def event_remove(request: Request, event_id: int):
    return change(request, lambda db: planner.remove_event(db, today(), event_id))


def _race_values(body):
    name = str(body.get("name") or "").strip()[:80]
    if not name:
        fail("Give the race a name.")
    race_date = as_date(body.get("race_date"), "race date")
    if race_date < today():
        fail("The race date is in the past. Choose a future date.")
    goal_s = as_seconds(body.get("goal"), "the goal time")
    if not 2 * 3600 <= goal_s <= 8 * 3600:
        fail("Enter a marathon goal between 2:00:00 and 8:00:00.")
    approach = body.get("approach") or "standard"
    if approach not in engine.APPROACHES:
        fail("Choose an approach.")
    max_days = as_number(body.get("max_days", 6), "Running days", whole=True)
    long_run_day = as_number(body.get("long_run_day", 6), "Long run day", whole=True)
    strength = as_number(body.get("strength_per_week", 2), "Strength sessions", whole=True)
    peak = as_number(body.get("peak_km"), "Biggest week", optional=True)
    if not 3 <= max_days <= 7 or long_run_day not in range(7) or not 0 <= strength <= 3:
        fail("Running days must be 3–7 and strength sessions 0–3.")
    if peak is not None and not 20 <= peak <= 300:
        fail("Biggest week must be between 20 and 300 km.")
    return {"name": name, "race_date": race_date, "goal_s": goal_s, "long_run_day": long_run_day, "peak_km": peak,
            "approach": approach, "max_days": max_days, "strength_per_week": strength}


def _race(request, race_id, body):
    values = _race_values(body)

    def save(db):
        if race_id is not None and not store.get_race(db, race_id):
            raise planner.Problem("That race no longer exists.")
        store.save_race(db, race_id, values, plan_start=today())
        planner.settings_changed(db, today())
    return change(request, save)


@router.post("/api/races")
def race_add(request: Request, body: dict = Body(...)):
    return _race(request, None, body)


@router.put("/api/races/{race_id}")
def race_update(request: Request, race_id: int, body: dict = Body(...)):
    return _race(request, race_id, body)


@router.post("/api/races/{race_id}/activate")
def race_activate(request: Request, race_id: int):
    return change(request, lambda db: store.activate_race(db, race_id))


@router.delete("/api/races/{race_id}")
def race_remove(request: Request, race_id: int):
    def remove(db):
        if len(store.races(db)) < 2:
            raise planner.Problem("Add another marathon before removing this one.")
        store.delete_race(db, race_id)
    return change(request, remove)


# ---------------------------------------------------------------- sync

def sync_status(db):
    def span(table, where="1"):
        row = db.execute(f"SELECT count(*) n, min(local_date) first, max(local_date) last FROM {table} WHERE {where}").fetchone()
        return {"count": row["n"], "first": row["first"], "last": row["last"]}

    def last(source):
        row = store.last_sync(db, source)
        return {"state": row["state"], "detail": row["detail"], "at": row["finished_at"] or row["started_at"]} if row else None

    return {
        "strava": {**span("strava_runs"), "configured": strava_sync.configured(), "connected": strava_sync.connected(),
                   "running": _running["strava"].locked(), "last_sync": last("strava")},
        "garmin": {**span("garmin_runs", "source='garmin'"), "configured": garmin_sync.configured(),
                   "running": _running["garmin"].locked(), "last_sync": last("garmin")},
        "files": span("garmin_runs", "source='fit'")["count"], "combined": len(training_log.load(db)),
    }


def _run_sync(source, path, full):
    lock = _running[source]
    if not lock.acquire(blocking=False):
        return
    result = None
    try:
        live.changed("sync-started", source)
        result = (strava_sync if source == "strava" else garmin_sync).sync(path, full=full)
    finally:
        lock.release()
        added = (result or {}).get("added") or 0
        name = "Strava" if source == "strava" else "Garmin"
        if result and result.get("state") == "complete":
            detail = f"{added} new run{'s' if added != 1 else ''} from {name}" + (": your plan is updated." if added else ".")
        else:
            detail = f"{name} sync failed: {(result or {}).get('detail') or 'try again later.'}"
        live.changed("synced", detail, added)


def sync_if_due(path):
    """Fetch runs from each connected source whose last sync is older than AUTOSYNC_HOURS. Returns what ran."""
    if os.environ.get("COACH_AUTOSYNC", "1") == "0":
        return []
    with store.connect(path) as db:
        due = [source for source in ("strava", "garmin")
               if (strava_sync.connected() if source == "strava" else garmin_sync.configured())
               and not _running[source].locked() and _stale(db, source)]
    for source in due:
        _run_sync(source, path, False)
    return due


async def sync_on_schedule(path, every_s=SCHEDULE_CHECK_MINUTES * 60):
    """Runs for as long as the server does: keeps your runs current even when the app is closed."""
    while True:
        try:
            await asyncio.to_thread(sync_if_due, path)
        except Exception:      # one failed round must not stop the schedule; the sync log has the detail
            pass
        await asyncio.sleep(every_s)


def _stale(db, source):
    row = store.last_sync(db, source)
    if not row:
        return True
    stamp = datetime.fromisoformat(row["finished_at"] or row["started_at"])
    return datetime.now(stamp.tzinfo) - stamp >= timedelta(hours=AUTOSYNC_HOURS)


@router.get("/api/events")
async def events(request: Request):
    """Live updates for an open page (Server-Sent Events)."""
    return StreamingResponse(live.stream(request.is_disconnected), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/api/sync")
def sync_get(request: Request):
    with store.connect(path_of(request)) as db:
        return sync_status(db)


@router.post("/api/sync")
def sync_start(request: Request, body: dict = Body(default={})):
    wanted = [body["source"]] if body.get("source") in _running else ["strava", "garmin"]
    auto = bool(body.get("auto"))
    if auto and os.environ.get("COACH_AUTOSYNC", "1") == "0":
        return {"started": []}
    started = []
    with store.connect(path_of(request)) as db:
        for source in wanted:
            ready = strava_sync.connected() if source == "strava" else garmin_sync.configured()
            if not ready or _running[source].locked() or (auto and not _stale(db, source)):
                continue
            started.append(source)
    for source in started:
        threading.Thread(target=_run_sync, args=(source, path_of(request), bool(body.get("full"))), daemon=True).start()
    if not started and not auto:
        fail("Nothing to sync: connect Strava or add a Garmin key first.", 409)
    return {"started": started}


@router.post("/api/upload/fit")
async def upload_fit(request: Request, files: list[UploadFile]):
    outcomes = []
    with store.connect(path_of(request)) as db:
        for upload in files[:50]:
            data = await upload.read(MAX_FIT_BYTES + 1)
            name = (upload.filename or "file.fit")[-80:]
            outcomes.append(f"{name}: larger than 20 MB, skipped." if len(data) > MAX_FIT_BYTES
                            else garmin_sync.import_fit(db, data, name))
    return {"outcomes": outcomes}


@router.get("/strava/connect", include_in_schema=False)
def strava_connect(request: Request):
    try:
        base = os.environ.get("COACH_PUBLIC_URL", "").rstrip("/") or str(request.base_url).rstrip("/")
        url = strava_sync.authorize_url(provider.load_settings(), base + "/strava/callback")
    except provider.ConnectionProblem as problem:
        return RedirectResponse("/#/settings?error=" + quote(str(problem)), status_code=303)
    return RedirectResponse(url, status_code=303)


@router.get("/strava/callback", include_in_schema=False)
def strava_callback(request: Request, state: str = "", code: str = "", scope: str = "", error: str | None = None):
    try:
        strava_sync.complete_authorization(provider.load_settings(), state=state, code=code, scope=scope, error=error)
    except provider.ConnectionProblem as problem:
        return RedirectResponse("/#/settings?error=" + quote(str(problem)), status_code=303)
    except OSError:
        return RedirectResponse("/#/settings?error=" + quote("Could not save the Strava sign-in on this computer."), status_code=303)
    threading.Thread(target=_run_sync, args=("strava", path_of(request), True), daemon=True).start()
    return RedirectResponse("/#/settings?message=" + quote("Strava connected. Reading your run history now."), status_code=303)


@router.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
