"""P1 normal-entry evidence: synthetic FITs → G6 → candidate-bound decisions."""
from datetime import date, datetime, timedelta, timezone
import json

import pytest

import availability
from demo_recordings import convert_datetime_to_timestamp
from test_fit_import import upload
from test_fitness import steady
from test_imports import history, server
from test_workload import coverage

pytestmark = pytest.mark.anyio
WEEK = "2026-11-23"
T = "2026-11-26T12:00:00Z"
BASE = f"/api/baseline/weeks/{WEEK}"
PLAN = f"/api/planner/weeks/{WEEK}"
RECENT = [("2026-10-26", 44000), ("2026-11-02", 48000), ("2026-11-09", 49000), ("2026-11-16", 50000)]
OLDER = [("2026-06-01", 70500), ("2026-06-08", 71000), ("2026-06-15", 71500)]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def census(week):
    _, _, start, end = availability.week_bounds(week)
    return coverage(source_id="start-" + week, basis="START", lower_utc=start.isoformat(),
                    upper_utc=end.isoformat(), observed_through=T, reported_at=T)


async def seed(client, weeks=None, missing=()):
    weeks = OLDER + RECENT if weeks is None else weeks
    files = []
    for i, (week, distance) in enumerate(weeks):
        start = datetime.combine(date.fromisoformat(week) + timedelta(days=1), datetime.min.time(), timezone.utc)
        files.append((f"week-{week}.fit", steady(i, distance=distance, elapsed=300, start=convert_datetime_to_timestamp(start))))
    if files:
        report = await upload(client, *files)
        assert report["state"] == "complete", report
    claims = [census(week) for week, _ in weeks if week not in missing]
    if claims:
        response = await client.post("/api/workload/import", files={"file":("census.json", json.dumps(claims), "application/json")})
        assert response.status_code == 200, response.text
    response = await client.post("/api/snapshots", json={"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})
    assert response.status_code == 200, response.text
    return response.json()


def submission(snapshot, **kw):
    return {"request_id":"baseline-1", "expected_revision":None, "expected_baseline":None,
            "snapshot_id":snapshot["id"], "actor":"Synthetic runner", "reason":"Review frozen history", **kw}


async def prepare(client, snapshot, **kw):
    response = await client.post(BASE + "/proposals", json=submission(snapshot, **kw))
    assert response.status_code == 200, response.text
    return response.json()["record"]


def decision(record, **kw):
    return {"action":"APPROVE_TARGET", "request_id":"choose-1", "expected_revision":record["planner_revision_id"],
            "candidate_id":record["candidate_id"], "option_id":"calculated", "confirm":True,
            "actor":"Synthetic runner", "reason":"Explicitly choose this provisional target", **kw}


async def test_w1_old_june_history_no_default_jump_and_explicit_approval(history):
    async with server() as client:
        snap = await seed(client)
        record = await prepare(client, snap)
        analysis = record["analysis"]
        assert analysis["recent_baseline_m"] == "48500"
        assert analysis["historical_sustained_m"] == 71000
        assert analysis["historical_sustained_windows"] == [{"weeks":[w for w, _ in OLDER],"weekly_m":[70500,71000,71500],"median_m":71000}]
        assert analysis["proposed_m"] == 48500 and record["configuration"]["alpha"] == "0.00"
        assert analysis["consistency"]["fraction"] == "4/4"
        gap = next(row for row in analysis["historical_weeks"] if row["week"] == "2026-06-22")
        assert gap["completed_m"] is None and not gap["closed_week_complete"]
        assert analysis["recent_weeks"][0]["longest_runs"][0]["source_distance_m"] == "44000.0"
        state = (await client.get(BASE)).json()
        assert state["plan"]["active_approved_m"] is None
        assert state["plan"]["status"] == "PENDING_APPROVAL"
        assert (await client.post(BASE + "/proposals", json=submission(snap))).json() == {"record":record,"replayed":True,
            "html_url":f"/baseline?week={WEEK}","version_url":BASE+"/versions/"+record["version_id"],"decision_url":PLAN+"/events"}
        assert (await client.get(BASE)).json() == state
        approved = await client.post(PLAN + "/events", json=decision(record))
        assert approved.status_code == 200, approved.text
        plan = approved.json()["record"]
        assert plan["original_approved_m"] == plan["active_approved_m"] == 48500
        assert plan["status"] != "ACTIVE" and plan["activation_status"] == "BLOCKED"
        assert plan["approvals"][0]["candidate_id"] == record["candidate_id"]
        for path in (BASE + "/versions/" + record["version_id"], PLAN + "/versions/" + plan["version_id"]):
            assert (await client.get(path + "/replay")).json()["status"] == "IDENTICAL"


async def test_three_of_four_complete_no_backfill_and_manual_insufficient_path(history):
    async with server() as client:
        snap = await seed(client, missing=("2026-11-09",))
        record = await prepare(client, snap)
        assert record["analysis"]["proposed_m"] == 48000
        assert record["analysis"]["excluded_recent_weeks"] == ["2026-11-09"]
        assert record["analysis"]["consistency"]["status"] == "PARTIAL"
        # A new earlier T leaves only two of the fixed four calendar weeks closed.
        earlier = await client.post("/api/snapshots", json={"as_of":"2026-11-12T12:00:00Z", "mode":"EVENT_TIME_RECONSTRUCTION"})
        assert earlier.status_code == 200, earlier.text
        insufficient = await prepare(client, earlier.json(), request_id="insufficient", expected_baseline=record["version_id"], expected_revision=record["planner_revision_id"])
        assert insufficient["analysis"]["status"] == "BASELINE_INSUFFICIENT"
        assert insufficient["analysis"]["recent_baseline_m"] is None
        assert insufficient["options"] == [] and insufficient["candidate_id"] is None
        assert (await client.post(PLAN+"/events", json=decision(record,expected_revision=insufficient["planner_revision_id"]))).status_code == 409
        manual = await prepare(client, earlier.json(), request_id="manual", expected_baseline=insufficient["version_id"],
                               expected_revision=insufficient["planner_revision_id"], manual_target_m=32123,
                               manual_target_reason="Runner chooses a starting distance while locating missing files")
        assert manual["analysis"]["status"] == "BASELINE_INSUFFICIENT" and manual["analysis"]["proposed_m"] is None
        approved = await client.post(PLAN+"/events", json=decision(manual, request_id="manual-choice", option_id="manual"))
        assert approved.status_code == 200, approved.text
        assert approved.json()["record"]["active_approved_m"] == 32123
        assert approved.json()["record"]["proposal"]["policy_parameters"]["analysis"]["status"] == "BASELINE_INSUFFICIENT"
