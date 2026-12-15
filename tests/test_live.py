"""Live updates: the server's background schedule and the push to open pages."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from coach import api, db as store, live
from test_app import GOAL, MONDAY, ok, server, today      # noqa: F401  (fixtures)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def collect(gen, limit):
    """Everything the stream sends, up to `limit` items (the stream must end by itself or reach the limit)."""
    async def run():
        out = []
        async for item in gen:
            out.append(item)
            if len(out) >= limit:
                break
        return out
    return asyncio.run(run())


def fake_time(monkeypatch, on_wait=None):
    """A clock that only moves when the stream waits: each wait is one second."""
    clock = Clock()

    async def wait(_):
        clock.now += 1.0
        if on_wait:
            on_wait(clock.now)
    monkeypatch.setattr(live.asyncio, "sleep", wait)
    return clock


async def connected():
    return False


async def gone():
    return True


def test_stream_says_hello_then_reports_changes_and_keeps_the_line_open(monkeypatch):
    start = live.current()["version"]
    clock = fake_time(monkeypatch, lambda now: now == 2.0 and live.changed("synced", "2 new runs from Strava: your plan is updated.", 2))
    items = collect(live.stream(connected, heartbeat=5, max_age=13, clock=clock), 50)
    assert items[0] == "retry: 5000\n\n"
    assert items[1] == f'event: hello\ndata: {{"version": {start}}}\n\n'
    assert items[2].startswith("event: changed\n") and '"added": 2' in items[2] and '"reason": "synced"' in items[2]
    assert items[3:] == [": still here\n\n", ": still here\n\n"]          # heartbeats while quiet, then it ends


def test_stream_ends_when_the_page_goes_away_or_after_half_an_hour(monkeypatch):
    clock = fake_time(monkeypatch)
    assert len(collect(live.stream(gone, clock=clock), 50)) == 2            # retry + hello only
    clock.now = 0.0
    items = collect(live.stream(connected, heartbeat=1e9, max_age=10, clock=clock), 50)
    assert len(items) == 2 and clock.now >= 10


@pytest.mark.anyio
async def test_edits_tell_other_pages_but_reading_does_not(plan_db, today):
    async with server() as client:
        before = live.current()["version"]
        await client.get("/api/state")
        await client.get("/api/session")
        assert live.current()["version"] == before
        await ok(client.post("/api/races", json=GOAL))
        after = live.current()
        assert after["version"] == before + 1 and after["reason"] == "edit"
        state = (await client.get("/api/state")).json()
        assert state["live_version"] == after["version"]                      # the page knows it is up to date
        await client.post("/api/races", json={**GOAL, "goal": "nonsense"})      # refused: nothing to tell
        assert live.current()["version"] == after["version"]


def stamp(db, source, hours_ago):
    sync_id = store.start_sync(db, source)
    store.finish_sync(db, sync_id, "complete", "ok")
    when = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
    db.execute("UPDATE sync_log SET started_at=?, finished_at=? WHERE id=?", (when, when, sync_id))


def test_the_schedule_syncs_only_what_is_connected_and_due(plan_db, monkeypatch):
    ran = []
    monkeypatch.setattr(api, "_run_sync", lambda source, path, full: ran.append(source))
    monkeypatch.setattr(api.strava_sync, "connected", lambda: True)
    monkeypatch.setattr(api.garmin_sync, "configured", lambda: False)
    monkeypatch.setenv("COACH_AUTOSYNC", "1")
    assert api.sync_if_due(plan_db) == ["strava"] and ran == ["strava"]        # never synced: due
    with store.connect(plan_db) as db:
        stamp(db, "strava", 1)
    assert api.sync_if_due(plan_db) == []                                       # synced an hour ago
    with store.connect(plan_db) as db:
        stamp(db, "strava", api.AUTOSYNC_HOURS + 0.1)
    assert api.sync_if_due(plan_db) == ["strava"]
    monkeypatch.setenv("COACH_AUTOSYNC", "0")
    assert api.sync_if_due(plan_db) == []


def test_a_finished_sync_tells_open_pages_what_arrived(plan_db, monkeypatch):
    monkeypatch.setattr(api.strava_sync, "sync", lambda path, full: {"state": "complete", "added": 2, "detail": "x"})
    api._run_sync("strava", plan_db, False)
    assert live.current()["reason"] == "synced" and live.current()["detail"] == "2 new runs from Strava: your plan is updated."
    monkeypatch.setattr(api.garmin_sync, "sync", lambda path, full: {"state": "failed", "added": 0, "detail": "HTTP 401."})
    api._run_sync("garmin", plan_db, False)
    assert live.current()["detail"] == "Garmin sync failed: HTTP 401."


def test_the_schedule_keeps_going_after_a_failed_round(plan_db, monkeypatch):
    calls = []

    def boom(path):
        calls.append(path)
        raise RuntimeError("network down")

    monkeypatch.setattr(api, "sync_if_due", boom)

    async def run():
        task = asyncio.create_task(api.sync_on_schedule(plan_db, every_s=0.01))
        await asyncio.sleep(0.1)
        task.cancel()
    asyncio.run(run())
    assert len(calls) >= 2
