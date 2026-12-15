"""Getting runs in: Strava OAuth and sync, Garmin sync, FIT upload, and the sync API."""
from datetime import date, datetime, timedelta, timezone
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import runs
from coach import api, db as store, garmin_sync, strava_sync, training_log
from conftest import strava_item
from test_app import HOST, MONDAY, GOAL, ok, refused, server, today    # noqa: F401  (fixtures)

TOKEN = {"access_token": "access-1", "refresh_token": "refresh-1", "expires_at": 4102444800, "athlete": {"id": 42}}


@pytest.fixture
def strava(plan_db, monkeypatch):
    monkeypatch.setenv("STRAVA_CLIENT_ID", "123")
    monkeypatch.setenv("STRAVA_CLIENT_SECRET", "synthetic-secret")
    strava_sync._states.clear()
    return runs.load_settings()


def state_from(url):
    return parse_qs(urlsplit(url).query)["state"][0]


def test_oauth_connect_then_full_history_and_routine_sync(upstream, strava, plan_db, tmp_path):
    assert strava_sync.configured(strava) and not strava_sync.connected(strava)
    url = urlsplit(strava_sync.authorize_url(strava, "http://127.0.0.1:8001/strava/callback"))
    query = parse_qs(url.query)
    assert url.path.endswith("/oauth/authorize") and query["scope"] == ["activity:read_all"]
    assert query["redirect_uri"] == ["http://127.0.0.1:8001/strava/callback"] and query["client_id"] == ["123"]
    state = query["state"][0]
    with pytest.raises(runs.ConnectionProblem, match="expired or did not start here"):
        strava_sync.complete_authorization(strava, state="forged", code="c", scope="activity:read_all")
    upstream.reply(TOKEN)
    strava_sync.complete_authorization(strava, state=state, code="one-time", scope="read,activity:read_all")
    with pytest.raises(runs.ConnectionProblem):                           # a state works once
        strava_sync.complete_authorization(strava, state=state, code="one-time", scope="activity:read_all")
    grant_file = tmp_path / ".config/adaptive-marathon-plan/strava-123.token"
    grant = json.loads(grant_file.read_text())
    assert grant["refresh_token"] == "refresh-1" and grant["athlete_id"] == 42 and grant["scopes"] == ["activity:read_all", "read"]
    assert grant_file.stat().st_mode & 0o777 == 0o600 and strava_sync.connected(strava)
    assert "grant_type=authorization_code" in upstream.calls[0][3] and "code=one-time" in upstream.calls[0][3]

    recent, old = "2026-12-04", "2024-03-02"
    upstream.reply([strava_item(1, recent, 10, 2400, workout_type=1), strava_item(2, old, 4, 1300),
                    {**strava_item(3, recent), "sport_type": "Ride"}, strava_item(4, recent, 0, 0)])
    upstream.reply([])
    upstream.reply({"best_efforts": [{"name": "5K", "distance": 5000, "elapsed_time": 1180},
                                     {"name": "broken", "distance": "x", "elapsed_time": 1}]},
                   headers={"X-ReadRateLimit-Limit": "100,1000", "X-ReadRateLimit-Usage": "3,3"})
    upstream.reply({"best_efforts": []})
    result = strava_sync.sync(plan_db, full=True, settings=strava)
    assert result["state"] == "complete" and (result["added"], result["updated"]) == (2, 0)
    assert plan_db.stat().st_mode & 0o777 == 0o600
    listing = upstream.calls[1]
    assert listing[2] == "Bearer access-1" and "per_page=200" in listing[1] and "after=" not in listing[1]
    assert upstream.calls[3][1].endswith("/api/v3/activities/1")       # the race first, then the rest by speed
    with store.connect(plan_db) as db:
        stored = training_log.strava_runs(db)
        assert [(r.strava_id, r.km, r.is_race) for r in stored] == [(2, 4.0, False), (1, 10.0, True)]
        assert training_log.best_efforts(db) == {1: [("5K", 5000.0, 1180.0)]}

    # A routine sync asks only for the recent overlap and refreshes what changed.
    upstream.reply([strava_item(1, recent, 10.2, 2400, workout_type=1), strava_item(5, "2026-12-14", 6, 1800)])
    upstream.reply([])
    upstream.reply({"best_efforts": []})
    again = strava_sync.sync(plan_db, settings=strava)
    assert (again["added"], again["updated"]) == (1, 1) and "best efforts read for 1 runs" in again["detail"]
    after = int(parse_qs(urlsplit(upstream.calls[5][1]).query)["after"][0])
    assert datetime.fromtimestamp(after, timezone.utc).date() == date(2026, 12, 4) - timedelta(days=30)


def test_best_effort_reading_stops_before_the_rate_limit(upstream, strava, plan_db, monkeypatch):
    monkeypatch.setenv("STRAVA_REFRESH_TOKEN", "seed-refresh")
    settings = runs.load_settings()
    upstream.reply(TOKEN)
    upstream.reply([strava_item(n, "2026-12-01", 6, 1800 + n) for n in range(1, 4)])
    upstream.reply([])
    upstream.reply({"best_efforts": []}, headers={"X-ReadRateLimit-Limit": "100,1000", "X-ReadRateLimit-Usage": "85,85"})
    result = strava_sync.sync(plan_db, settings=settings)
    assert result["state"] == "complete" and "2 more will be read on later syncs" in result["detail"]
    assert len(upstream.calls) == 4


def test_sync_failure_is_recorded_and_a_declined_sign_in_is_explained(upstream, strava, plan_db, monkeypatch):
    monkeypatch.setenv("STRAVA_REFRESH_TOKEN", "seed-refresh")
    settings = runs.load_settings()
    upstream.reply(TOKEN)                                                 # refresh
    upstream.reply({"message": "Rate Limit Exceeded"}, status=429, headers={"Retry-After": "900"})
    result = strava_sync.sync(plan_db, settings=settings)
    assert result["state"] == "failed" and "Rate limit reached" in result["detail"] and "900 seconds" in result["detail"]
    state = state_from(strava_sync.authorize_url(settings, "http://localhost:8001/strava/callback"))
    with pytest.raises(runs.ConnectionProblem, match="declined"):
        strava_sync.complete_authorization(settings, state=state, code="", scope="", error="access_denied")
    state = state_from(strava_sync.authorize_url(settings, "http://localhost:8001/strava/callback"))
    with pytest.raises(runs.ConnectionProblem, match="activity access"):
        strava_sync.complete_authorization(settings, state=state, code="c", scope="read")


def garmin_item(run_id, start, km=8.0, kind="running", **extra):
    return {"activityId": run_id, "activityName": f"Garmin {run_id}", "startTimeLocal": start, "distance": km * 1000,
            "duration": km * 310, "movingDuration": km * 300, "averageHR": 150.0, "activityType": {"typeKey": kind}, **extra}


def test_garmin_sync_reads_every_page_of_runs_and_merges_with_strava(upstream, plan_db, monkeypatch):
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", "synthetic-key")
    assert garmin_sync.configured(runs.load_settings())
    with store.connect(plan_db) as db:
        strava_sync._save_summary(db, strava_item(1, "2026-12-01", 8.02, 2400))
    upstream.reply(b"bearer-1")
    upstream.reply([garmin_item(10, "2026-12-01 07:00:30"), garmin_item(11, "2026-12-03 18:00:00", 5.0),
                    garmin_item(12, "2026-12-04 18:00:00", 30.0, "cycling")])
    upstream.reply([garmin_item(13, "2026-12-05 09:00:00", 12.0, "trail_running")])
    upstream.reply([])
    result = garmin_sync.sync(plan_db, today=date(2026, 12, 14))
    assert result["state"] == "complete" and (result["added"], result["updated"]) == (3, 0)
    token, first, second, third = upstream.calls
    assert token[2] == "ApiKey synthetic-key" and first[2] == "Bearer bearer-1"
    assert "startDate=2015-01-01" in first[1] and "endDate=2026-12-15" in first[1] and "start=0" in first[1]
    assert "start=3" in second[1] and "start=4" in third[1]
    with store.connect(plan_db) as db:
        merged = training_log.load(db)
    assert [(r.source, round(r.km, 1)) for r in merged] == [("strava+garmin", 8.0), ("garmin", 5.0), ("garmin", 12.0)]
    assert merged[1].moving_s == 1500 and merged[0].other_id == "10"

    upstream.reply(b"bearer-2")                                            # routine sync: recent overlap only
    upstream.reply([garmin_item(11, "2026-12-03 18:00:00", 5.1)])
    upstream.reply([])
    again = garmin_sync.sync(plan_db, today=date(2026, 12, 14))
    assert (again["added"], again["updated"]) == (0, 1) and "startDate=2026-11-05" in upstream.calls[-2][1]


def test_garmin_problems_are_reported_in_words(upstream, plan_db, monkeypatch):
    assert not garmin_sync.configured(runs.load_settings())
    assert "GARMIN_PERSONAL_API_KEY" in garmin_sync.sync(plan_db)["detail"]
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", "synthetic-key")
    upstream.reply(b"denied", 401)
    failed = garmin_sync.sync(plan_db)
    assert failed["state"] == "failed" and "HTTP 401" in failed["detail"] and "synthetic-key" not in failed["detail"]
    monkeypatch.setenv("RUNS_GARMIN_OFFLINE", "1")
    assert not garmin_sync.configured(runs.load_settings()) and "switched off" in garmin_sync.sync(plan_db)["detail"]


def fit_activity(start, metres, seconds, sport="running", offset_hours=0):
    from garmin_fit_sdk import Encoder, Profile
    number = Profile["mesg_num"]
    encoder = Encoder()
    encoder.on_mesg(number["FILE_ID"], {"type": "activity", "manufacturer": "development", "product": 0, "serial_number": 7,
                                        "time_created": start})
    encoder.on_mesg(number["SESSION"], {"timestamp": start + timedelta(seconds=seconds), "start_time": start, "sport": sport,
                                        "total_distance": metres, "total_timer_time": seconds, "total_elapsed_time": seconds + 30,
                                        "avg_heart_rate": 151})
    end = start + timedelta(seconds=seconds)
    encoder.on_mesg(number["ACTIVITY"], {"timestamp": end, "num_sessions": 1,
                                         "local_timestamp": int(end.timestamp()) - 631065600 + offset_hours * 3600})
    return bytes(encoder.close())


@pytest.mark.anyio
async def test_fit_files_upload_into_the_run_list(plan_db, today):
    start = datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc)
    run = fit_activity(start, 8050.0, 2415.0, offset_hours=1)
    files = [("files", ("evening.fit", run, "application/octet-stream")),
             ("files", ("ride.fit", fit_activity(start, 30000.0, 3600.0, "cycling"), "application/octet-stream")),
             ("files", ("notes.fit", b"not a fit file", "application/octet-stream"))]
    async with server() as client:
        reply = await client.post("/api/upload/fit", files=files)
        assert reply.status_code == 200
        first, second, third = reply.json()["outcomes"]
        assert first == "evening.fit: added — 8.1 km on 2026-12-10." and "not a run (cycling)" in second and "not a readable FIT" in third
        again = await client.post("/api/upload/fit", files=files[:1])
        assert "already stored" in again.json()["outcomes"][0]
        listed = (await client.get("/api/runs")).json()
        status = (await client.get("/api/sync")).json()
    assert listed["count"] == 1 and listed["runs"][0]["source"] == "fit" and listed["runs"][0]["km"] == 8.05
    assert listed["runs"][0]["date"] == "2026-12-10" and listed["runs"][0]["pace"] == "5:00/km"
    assert status["files"] == 1 and status["combined"] == 1
    with store.connect(plan_db) as db:
        assert training_log.load(db)[0].start == datetime(2026, 12, 10, 19, 30)        # local time from the file's own offset


@pytest.mark.anyio
async def test_sync_api_reports_status_and_runs_in_the_background(upstream, strava, plan_db, today, monkeypatch):
    async with server() as client:
        status = (await client.get("/api/sync")).json()
        assert status["strava"] == {"count": 0, "first": None, "last": None, "configured": True, "connected": False,
                                    "running": False, "last_sync": None}
        assert not status["garmin"]["configured"]
        await refused(client.post("/api/sync", json={}), "Nothing to sync", 409)
        assert (await client.post("/api/sync", json={"auto": True})).json() == {"started": []}
        away = (await client.get("/strava/connect")).headers["location"]
        assert "/oauth/authorize?" in away and "strava%2Fcallback" in away
        back = await client.get("/strava/callback?state=forged&code=x&scope=activity:read_all")
        assert back.status_code == 303 and back.headers["location"].startswith("/#/settings?error=") and "expired" in back.headers["location"]

        ran = []
        monkeypatch.setattr(api, "_run_sync", lambda source, path, full: ran.append((source, full)))
        upstream.reply(TOKEN)
        good = await client.get(f"/strava/callback?state={state_from(away)}&code=abc&scope=read,activity:read_all")
        assert good.headers["location"].startswith("/#/settings?message=Strava%20connected")
        started = (await client.post("/api/sync", json={"source": "strava", "full": True})).json()
        assert started == {"started": ["strava"]}
        for _ in range(100):
            if len(ran) == 2:
                break
            import asyncio
            await asyncio.sleep(0.01)
        assert ran == [("strava", True), ("strava", True)]
        assert (await client.get("/api/sync")).json()["strava"]["connected"]
        # An automatic sync is skipped while the last one is fresh, and when switched off.
        with store.connect(plan_db) as db:
            store.finish_sync(db, store.start_sync(db, "strava"), "complete", "ok")
        assert (await client.post("/api/sync", json={"auto": True})).json() == {"started": []}
