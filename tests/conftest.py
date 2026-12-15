from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

import runs

os.environ["COACH_AUTOSYNC"] = "0"   # never start a real Strava sync from a test


@pytest.fixture
def cli(monkeypatch, tmp_path, capsys):
    # Exercise argument parsing, settings and token rotation without reading
    # the developer's .env, environment credentials or saved Strava grants.
    monkeypatch.setattr(runs, "__file__", str(tmp_path / "runs.py"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for name in tuple(runs.os.environ):
        if name.startswith(("STRAVA_", "GARMIN_")):
            monkeypatch.delenv(name)

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["runs.py", *args])
        code = runs.main()
        output = capsys.readouterr()
        return code, output.out, output.err

    return invoke


@pytest.fixture
def upstream(monkeypatch):
    """Serve scripted responses and retain the requests made by a probe."""
    replies = deque()
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append((self.command, self.path, self.headers.get("Authorization"), body.decode()))
            status, payload, headers = replies.popleft() if replies else (599, b"Unexpected request", {})
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = respond

        def log_message(self, *args):
            pass

    def reply(payload, status=200, headers=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        replies.append((status, body, headers or {}))

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(runs, "GARMIN", url + "/garmin")
        monkeypatch.setattr(runs, "STRAVA", url + "/strava")
        try:
            yield SimpleNamespace(reply=reply, calls=calls, url=url, port=server.server_port)
        finally:
            server.shutdown()
            thread.join()


# ---------------------------------------------------------------- the plan app

from datetime import date, datetime, time, timedelta     # noqa: E402


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def plan_db(tmp_path, monkeypatch):
    """A private plan database with no provider credentials or saved grants in reach."""
    monkeypatch.setenv("PLAN_DB_PATH", str(tmp_path / "plan.sqlite3"))
    monkeypatch.setattr(runs, "__file__", str(tmp_path / "runs.py"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for name in tuple(os.environ):
        if name.startswith(("STRAVA_", "GARMIN_", "RUNS_")):
            monkeypatch.delenv(name)
    return tmp_path / "plan.sqlite3"


def strava_item(run_id, day, km=10.0, seconds=None, **extra):
    """A Strava activity summary as the API returns it."""
    seconds = seconds or km * 300
    return {"id": run_id, "name": f"Run {run_id}", "sport_type": "Run", "start_date": f"{day}T07:00:00Z",
            "start_date_local": f"{day}T07:00:00Z", "distance": km * 1000, "moving_time": seconds,
            "elapsed_time": seconds + 60, "total_elevation_gain": 50, **extra}


def seed_weeks(path, today, weeks=8, shape=((1, 10), (3, 10), (5, 8), (6, 18)), pace=300):
    """Complete weeks of running before `today`'s week: (weekday, km) pairs."""
    from coach import db as store, strava_sync
    start = today - timedelta(days=today.weekday())
    with store.connect(path) as db:
        number = db.execute("SELECT coalesce(max(id), 0) FROM strava_runs").fetchone()[0]
        for back in range(1, weeks + 1):
            for offset, km in shape:
                number += 1
                strava_sync._save_summary(db, strava_item(number, start - timedelta(weeks=back) + timedelta(days=offset), km, km * pace))


def add_run(path, run_id, day, km, seconds=None, efforts=()):
    from coach import db as store, strava_sync
    with store.connect(path) as db:
        strava_sync._save_summary(db, strava_item(run_id, day, km, seconds))
        for name, metres, elapsed in efforts:
            db.execute("INSERT OR REPLACE INTO strava_best_efforts VALUES (?,?,?,?)", (run_id, name, metres, elapsed))
