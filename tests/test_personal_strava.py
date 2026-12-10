"""Personal Strava view tests use synthetic provider responses only."""
import json

import pytest

import personal_strava
from test_imports import server


pytestmark = pytest.mark.anyio


@pytest.fixture
def local_app(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DB_PATH", str(tmp_path / "runs.sqlite3"))
    monkeypatch.setenv("RUNS_ARCHIVE_PATH", str(tmp_path / "archive"))
    return tmp_path


ACTIVITIES = [
    {
        "id": 42,
        "name": "Morning <run>",
        "start_date_local": "2026-12-10T07:15:00Z",
        "distance": 5123.4,
        "elapsed_time": 1800,
        "type": "Run",
    }
]


async def test_personal_view_is_request_scoped_and_does_not_write_history(local_app, monkeypatch):
    calls = []

    def fetch(settings, limit):
        calls.append((settings, limit))
        return ACTIVITIES

    monkeypatch.setattr(personal_strava.runs, "load_settings", lambda: {"STRAVA_CLIENT_ID": "local-only"})
    monkeypatch.setattr(personal_strava.runs, "strava_runs", fetch)
    monkeypatch.setattr(personal_strava.runs, "STRAVA", "https://www.strava.com")
    async with server() as client:
        result = await client.get("/api/personal-strava?limit=1")
        assert result.status_code == 200
        body = result.json()
        assert body["state"] == "AVAILABLE"
        assert body["scope"] == "PERSONAL_SINGLE_PLAYER"
        assert body["retention"] == "REQUEST_ONLY"
        assert body["activities"] == [{
            "activity_id": "42", "name": "Morning <run>",
            "start_date_local": "2026-12-10T07:15:00Z", "distance_m": 5123.4,
            "elapsed_seconds": 1800, "source_url": "https://www.strava.com/activities/42",
        }]
        assert calls == [({"STRAVA_CLIENT_ID": "local-only"}, 1)]
        html = (await client.get("/personal-strava?limit=1")).text
        assert "Personal single-player view" in html
        assert "Morning &lt;run&gt;" in html
        assert "https://www.strava.com/activities/42" in html
        assert "Nothing is written to Garmin history" in html
        assert "Personal Strava" in (await client.get("/history")).text
    assert not (local_app / "runs.sqlite3").exists()
    assert not (local_app / "archive").exists()


async def test_personal_view_reports_local_credential_failures_without_leaking_details(local_app, monkeypatch):
    def fail(settings, limit):
        raise personal_strava.runs.ConnectionProblem(
            "Strava credential setup failed. Set STRAVA_CLIENT_ID in .env and retry.", code="AUTH_REQUIRED"
        )

    monkeypatch.setattr(personal_strava.runs, "load_settings", lambda: {})
    monkeypatch.setattr(personal_strava.runs, "strava_runs", fail)
    async with server() as client:
        response = await client.get("/api/personal-strava")
        assert response.status_code == 200
        result = response.json()
        assert result["state"] == "AUTH_REQUIRED"
        assert result["activities"] == []
        assert "PERSONAL_SINGLE_PLAYER" in json.dumps(result)


@pytest.mark.parametrize("query", ["?limit=0", "?limit=11", "?limit=bad"])
async def test_personal_view_rejects_out_of_range_limits(local_app, query):
    async with server() as client:
        assert (await client.get("/api/personal-strava" + query)).status_code == 422
