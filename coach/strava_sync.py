"""Pull the runner's own Strava runs over OAuth into the local plan database.

Reuses the token storage and refresh-rotation in `runs.py`, so the terminal
`runs.py strava --connect` grant and the in-app Connect button are interchangeable.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import secrets
import time
from urllib.parse import urlencode

import runs
from coach import db as plan_db

RUN_SPORTS = ("Run", "TrailRun", "VirtualRun")
PAGE_SIZE = 200          # Strava's maximum
OVERLAP_DAYS = 30        # re-read this much on a routine sync to pick up edits
DETAIL_BUDGET = 60       # detailed-activity calls per sync (default read limit is 100 per 15 min)
STATE_TTL = 600
_states = {}             # one-time OAuth state → expiry; process-local on purpose


def configured(settings=None):
    settings = settings or runs.load_settings()
    return bool(settings.get("STRAVA_CLIENT_ID") and settings.get("STRAVA_CLIENT_SECRET"))


def _grant_path(settings):
    client_id = runs.required(settings, "STRAVA_CLIENT_ID")
    return runs.token_dir() / f"strava-{client_id}.token"


def connected(settings=None):
    settings = settings or runs.load_settings()
    try:
        return bool(configured(settings) and (runs.read_grant(_grant_path(settings)).get("refresh_token")
                                              or settings.get("STRAVA_REFRESH_TOKEN")))
    except (runs.ConnectionProblem, OSError):
        return False


# ---------------------------------------------------------------- OAuth (authorization code)

def authorize_url(settings, redirect_uri):
    now = time.time()
    for key in [k for k, expiry in _states.items() if expiry < now]:
        del _states[key]
    state = secrets.token_urlsafe(32)
    _states[state] = now + STATE_TTL
    return runs.STRAVA + "/oauth/authorize?" + urlencode({
        "client_id": runs.required(settings, "STRAVA_CLIENT_ID"), "redirect_uri": redirect_uri,
        "response_type": "code", "approval_prompt": "auto", "scope": "activity:read_all", "state": state})


def complete_authorization(settings, *, state, code, scope, error=None):
    """Exchange the one-time code for tokens and save them where runs.py expects."""
    import fcntl
    if _states.pop(state, 0) < time.time():
        raise runs.ConnectionProblem("Strava sign-in expired or did not start here. Press Connect Strava again.")
    scopes = sorted(set((scope or "").replace(",", " ").split()))
    if error or not code:
        raise runs.ConnectionProblem("Strava sign-in was declined. Press Connect Strava again to grant access.")
    if not {"activity:read", "activity:read_all"}.intersection(scopes):
        raise runs.ConnectionProblem("Strava sign-in: tick the activity access box and try again.")
    path = _grant_path(settings)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (path.parent / (path.stem + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        reply = runs.request(runs.STRAVA + "/oauth/token", step="Strava sign-in token exchange",
                             reconnect="Press Connect Strava again.", form={
                                 "client_id": runs.required(settings, "STRAVA_CLIENT_ID"),
                                 "client_secret": runs.required(settings, "STRAVA_CLIENT_SECRET"),
                                 "grant_type": "authorization_code", "code": code})
        if (not isinstance(reply, dict) or not runs.valid_token(reply.get("access_token"))
                or not isinstance(reply.get("refresh_token"), str) or type(reply.get("expires_at")) is not int):
            raise runs.ConnectionProblem("Strava sign-in: unexpected token response. Press Connect Strava again.")
        athlete = reply.get("athlete")
        # runs.strava_token prefers .env tokens unless the saved grant carries their fingerprint.
        seed = settings.get("STRAVA_REFRESH_TOKEN") or settings.get("STRAVA_ACCESS_TOKEN")
        runs.save_grant(path, {
            "access_token": reply["access_token"], "refresh_token": reply["refresh_token"],
            "expires_at": reply["expires_at"], "scopes": scopes,
            "athlete_id": athlete["id"] if isinstance(athlete, dict) and type(athlete.get("id")) is int else None,
            "seed": hashlib.sha256(seed.encode()).hexdigest() if seed else None})
        path.chmod(0o600)


# ---------------------------------------------------------------- sync

class _Client:
    def __init__(self, settings):
        self.settings = settings
        self.token = runs.strava_token(settings)
        self.limits = {}

    def get(self, path, params=None, *, step):
        url = runs.STRAVA + "/api/v3" + path + ("?" + urlencode(params) if params else "")
        for attempt in (0, 1):
            try:
                return runs.request(url, headers={"Authorization": "Bearer " + self.token}, step=step,
                                    reconnect="Open Sync and press Connect Strava.", response_metadata=self.limits)
            except runs.ProviderError as err:
                if err.status != 401 or attempt:
                    raise
                self.token = runs.strava_token(self.settings, rejected=self.token)

    def near_limit(self):
        """True when the 15-minute read allowance is nearly spent (headers are 'short,daily')."""
        try:
            limit = self.limits.get("X-ReadRateLimit-Limit") or self.limits.get("X-RateLimit-Limit")
            usage = self.limits.get("X-ReadRateLimit-Usage") or self.limits.get("X-RateLimit-Usage")
            return int(usage.split(",")[0]) >= 0.8 * int(limit.split(",")[0])
        except (AttributeError, ValueError, IndexError):
            return False


def _number(value):
    return float(value) if type(value) in (int, float) and value >= 0 else None


def _save_summary(db, item):
    start_local = item.get("start_date_local")
    distance = _number(item.get("distance"))
    if not isinstance(start_local, str) or len(start_local) < 10 or not distance:
        return None
    existed = db.execute("SELECT 1 FROM strava_runs WHERE id=?", (int(item["id"]),)).fetchone()
    db.execute("""INSERT INTO strava_runs (id, name, sport_type, start_utc, start_local, local_date, distance_m,
                                           moving_s, elapsed_s, elevation_m, avg_hr, is_race, raw)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET name=excluded.name, sport_type=excluded.sport_type,
                      start_utc=excluded.start_utc, start_local=excluded.start_local, local_date=excluded.local_date,
                      distance_m=excluded.distance_m, moving_s=excluded.moving_s, elapsed_s=excluded.elapsed_s,
                      elevation_m=excluded.elevation_m, avg_hr=excluded.avg_hr, is_race=excluded.is_race, raw=excluded.raw""",
               (int(item["id"]), item.get("name") if isinstance(item.get("name"), str) else None,
                item.get("sport_type") or item.get("type"), item.get("start_date"), start_local, start_local[:10],
                distance, _number(item.get("moving_time")), _number(item.get("elapsed_time")),
                _number(item.get("total_elevation_gain")), _number(item.get("average_heartrate")),
                1 if item.get("workout_type") == 1 else 0, json.dumps(item, separators=(",", ":"))))
    return "updated" if existed else "added"


def _fetch_details(db, client):
    """Best efforts (fastest 1k, 5k, 10k … inside a run) need one call per run, so take the fastest runs first."""
    rows = db.execute("""SELECT id FROM strava_runs WHERE detail_at IS NULL AND distance_m >= 1000 AND moving_s > 0
                         ORDER BY is_race DESC, distance_m / moving_s DESC LIMIT ?""", (DETAIL_BUDGET,)).fetchall()
    fetched = 0
    for row in rows:
        if client.near_limit():
            break
        try:
            detail = client.get(f"/activities/{row['id']}", step="Strava activity detail")
        except runs.ProviderError as err:
            if err.status == 429:
                break
            if err.status != 404:
                raise
            detail = {}
        efforts = detail.get("best_efforts") if isinstance(detail, dict) else None
        for effort in efforts if isinstance(efforts, list) else ():
            if (isinstance(effort, dict) and isinstance(effort.get("name"), str)
                    and _number(effort.get("distance")) and _number(effort.get("elapsed_time"))):
                db.execute("INSERT OR REPLACE INTO strava_best_efforts VALUES (?,?,?,?)",
                           (row["id"], effort["name"], effort["distance"], effort["elapsed_time"]))
        db.execute("UPDATE strava_runs SET detail_at=? WHERE id=?", (plan_db.now(), row["id"]))
        db.commit()
        fetched += 1
    return fetched


def sync(path, *, full=False, settings=None):
    """Read every run (first time) or the recent overlap, then top up best efforts. Returns the log row."""
    settings = settings or runs.load_settings()
    with plan_db.connect(path) as db:
        sync_id = plan_db.start_sync(db, "strava")
        db.commit()
        added = updated = 0
        try:
            client = _Client(settings)
            newest = db.execute("SELECT max(start_utc) FROM strava_runs").fetchone()[0]
            params = {"per_page": PAGE_SIZE}
            if newest and not full:
                after = datetime.fromisoformat(newest.replace("Z", "+00:00")) - timedelta(days=OVERLAP_DAYS)
                params["after"] = int(after.astimezone(timezone.utc).timestamp())
            page = 1
            while True:
                items = runs.validate_page(client.get("/athlete/activities", {**params, "page": page},
                                                      step="Strava activity list"), "id", "Strava activity list")
                if not items:
                    break
                for item in items:
                    if (item.get("sport_type") or item.get("type")) in RUN_SPORTS:
                        outcome = _save_summary(db, item)
                        added += outcome == "added"
                        updated += outcome == "updated"
                db.commit()
                page += 1
            details = _fetch_details(db, client)
            waiting = db.execute("SELECT count(*) FROM strava_runs WHERE detail_at IS NULL AND distance_m >= 1000 AND moving_s > 0").fetchone()[0]
            detail = f"{added} new, {updated} refreshed; best efforts read for {details} runs"
            if waiting:
                detail += f" ({waiting} more will be read on later syncs to stay inside Strava's rate limit)"
            plan_db.finish_sync(db, sync_id, "complete", detail + ".", added, updated)
        except runs.ConnectionProblem as problem:
            plan_db.finish_sync(db, sync_id, "failed", str(problem), added, updated)
        except Exception:
            plan_db.finish_sync(db, sync_id, "failed", "Unexpected error while reading Strava. Try again.", added, updated)
            db.commit()
            raise
        return plan_db.last_sync(db, "strava")
