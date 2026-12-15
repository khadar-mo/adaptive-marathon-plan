"""Read the runner's own Garmin runs with the personal API key, and accept exported FIT files.

Garmin offers individuals no OAuth sign-in: the key in `.env` is exchanged for a
short-lived bearer token by `runs.GarminClient`.
"""
from datetime import date, datetime, timedelta
import hashlib
import json
import os

import runs
from coach import db as plan_db

RUN_TYPES = {"running", "trail_running", "treadmill_running", "track_running", "virtual_run", "virtual_running",
             "indoor_track_running", "indoor_running", "ultra_run", "obstacle_run", "street_running"}
PAGE_SIZE = 50
FIRST_SYNC_FROM = date(2015, 1, 1)
OVERLAP_DAYS = 30
MAX_PAGES = 400


def configured(settings=None):
    settings = settings or runs.load_settings()
    return bool(settings.get("GARMIN_PERSONAL_API_KEY")) and os.environ.get("RUNS_GARMIN_OFFLINE") != "1"


def _number(value):
    return float(value) if type(value) in (int, float) and value >= 0 else None


def _save(db, item):
    kind = item.get("activityType")
    kind = kind.get("typeKey") if isinstance(kind, dict) else None
    start = item.get("startTimeLocal")
    distance = _number(item.get("distance"))
    if kind not in RUN_TYPES or not isinstance(start, str) or len(start) < 16 or not distance:
        return None
    key = str(item["activityId"])
    existed = db.execute("SELECT 1 FROM garmin_runs WHERE id=?", (key,)).fetchone()
    db.execute("""INSERT OR REPLACE INTO garmin_runs (id, source, name, start_local, local_date, distance_m, moving_s, avg_hr, raw)
                  VALUES (?,?,?,?,?,?,?,?,?)""",
               (key, "garmin", item.get("activityName") if isinstance(item.get("activityName"), str) else None,
                start.replace(" ", "T")[:19], start[:10], distance,
                _number(item.get("movingDuration")) or _number(item.get("duration")), _number(item.get("averageHR")),
                json.dumps(item, separators=(",", ":"))))
    return "updated" if existed else "added"


def sync(path, *, full=False, settings=None, today=None):
    settings = settings or runs.load_settings()
    today = today or datetime.now().date()
    with plan_db.connect(path) as db:
        sync_id = plan_db.start_sync(db, "garmin")
        db.commit()
        added = updated = 0
        try:
            if os.environ.get("RUNS_GARMIN_OFFLINE") == "1":
                raise runs.ConnectionProblem("Garmin is switched off (RUNS_GARMIN_OFFLINE=1).")
            newest = db.execute("SELECT max(local_date) FROM garmin_runs WHERE source='garmin'").fetchone()[0]
            first = FIRST_SYNC_FROM if full or not newest else date.fromisoformat(newest) - timedelta(days=OVERLAP_DAYS)
            client = runs.GarminClient(settings)
            seen, offset = set(), 0
            for _ in range(MAX_PAGES):
                page = runs.validate_page(client.search({"startDate": first.isoformat(), "endDate": (today + timedelta(days=1)).isoformat(),
                                                         "start": offset, "limit": PAGE_SIZE}), "activityId", "Garmin activity search")
                fresh = [item for item in page if item["activityId"] not in seen]
                if not fresh:
                    break
                for item in fresh:
                    seen.add(item["activityId"])
                    outcome = _save(db, item)
                    added += outcome == "added"
                    updated += outcome == "updated"
                db.commit()
                offset += len(page)
            plan_db.finish_sync(db, sync_id, "complete", f"{added} new, {updated} refreshed.", added, updated)
        except runs.ConnectionProblem as problem:
            plan_db.finish_sync(db, sync_id, "failed", str(problem), added, updated)
        except Exception:
            plan_db.finish_sync(db, sync_id, "failed", "Unexpected error while reading Garmin. Try again.", added, updated)
            db.commit()
            raise
        return plan_db.last_sync(db, "garmin")


def import_fit(db, data, filename):
    """Store the summary of one exported FIT activity. Returns a short outcome for the runner."""
    from garmin_fit_sdk import Decoder, Stream
    try:
        messages, errors = Decoder(Stream.from_byte_array(bytearray(data))).read()
    except Exception:
        messages, errors = {}, ["unreadable"]
    session = (messages.get("session_mesgs") or [None])[0]
    if errors or not session:
        return f"{filename}: not a readable FIT activity."
    if session.get("sport") != "running":
        return f"{filename}: not a run ({session.get('sport') or 'unknown sport'}), skipped."
    start, distance = session.get("start_time"), _number(session.get("total_distance"))
    if not isinstance(start, datetime) or not distance:
        return f"{filename}: no start time or distance recorded."
    local = start
    activity = (messages.get("activity_mesgs") or [None])[0]
    if activity and isinstance(activity.get("local_timestamp"), int) and isinstance(activity.get("timestamp"), datetime):
        # local_timestamp is seconds since the FIT epoch in local time; its gap to UTC is the zone offset.
        from garmin_fit_sdk import FIT_EPOCH_S
        offset = activity["local_timestamp"] + FIT_EPOCH_S - activity["timestamp"].timestamp()
        local = start + timedelta(seconds=round(offset / 900) * 900)
    else:
        from zoneinfo import ZoneInfo
        local = start.astimezone(ZoneInfo("Europe/London"))
    key = "fit:" + hashlib.sha256(data).hexdigest()[:20]
    existed = db.execute("SELECT 1 FROM garmin_runs WHERE id=?", (key,)).fetchone()
    stamp = local.replace(tzinfo=None).isoformat(timespec="seconds")
    db.execute("""INSERT OR REPLACE INTO garmin_runs (id, source, name, start_local, local_date, distance_m, moving_s, avg_hr, raw)
                  VALUES (?,?,?,?,?,?,?,?,NULL)""",
               (key, "fit", filename[:80], stamp, stamp[:10], distance,
                _number(session.get("total_timer_time")), _number(session.get("avg_heart_rate"))))
    return f"{filename}: {'already stored' if existed else 'added'} — {distance / 1000:.1f} km on {stamp[:10]}."
