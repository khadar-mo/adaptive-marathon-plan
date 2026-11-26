"""P0 proof uses the real FIT ingress, G6 producer and public decision API."""
from datetime import datetime
import json

import pytest
from demo_recordings import convert_datetime_to_timestamp
from test_imports import history, server
from test_fit_import import upload
from test_fitness import steady
from test_workload import coverage

pytestmark = pytest.mark.anyio
WEEK = "2026-10-26"
T = "2026-10-29T12:00:00Z"
BASE = f"/api/planner/weeks/{WEEK}"


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def capture(client, **options):
    r = await client.post("/api/snapshots", json={"as_of": T, "mode": "EVENT_TIME_RECONSTRUCTION", **options})
    assert r.status_code == 200, r.text
    return r.json()


async def inputs(client, distances=(14000.5, 13999.5), complete=True):
    for index, distance in enumerate(distances):
        start = convert_datetime_to_timestamp(datetime.fromisoformat(f"2026-10-{26 + index}T10:00:00+00:00"))
        await upload(client, (f"run-{index}.fit", steady(index, distance=distance, elapsed=3600, start=start)))
    if complete:
        raw = coverage(source_id="planner-start-census", basis="START", lower_utc="2026-10-26T00:00:00Z",
                       upper_utc=T, upper_inclusive=True, observed_through=T, reported_at=T)
        r = await client.post("/api/workload/import", files={"file": ("census.json", json.dumps(raw), "application/json")})
        assert r.status_code == 200, r.text
    return await capture(client)


def proposal(snapshot, **overrides):
    return {"action": "PROPOSE_TARGET", "request_id": "baseline-1", "expected_revision": None,
            "actor": "Synthetic runner", "reason": "Explicit synthetic target fixture", "snapshot_id": snapshot["id"],
            "cause_code": "BASELINE_INITIAL", "policy_version": "synthetic-manual-target-v1",
            "options": [{"option_id": "manual", "label": "Entered target", "target_m": 80000}],
            "evidence": [{"reference": "synthetic-fixture", "tier": "RUNNER_DECISION", "explanation": "No physiological claim"}], **overrides}


async def event(client, body, base=BASE):
    r = await client.post(base + "/events", json=body)
    assert r.status_code == 200, r.text
    return r.json()["record"]


async def approve(client, record, **overrides):
    return await event(client, {"action": "APPROVE_TARGET", "request_id": "approve-1", "actor": "Synthetic runner",
        "reason": "I explicitly choose this weekly target", "expected_revision": record["version_id"],
        "candidate_id": record["proposal"]["candidate_id"], "option_id": "manual", "confirm": True, **overrides})


async def test_real_g6_fractional_fit_target_approval_and_frozen_history(history):
    async with server() as client:
        snap = await inputs(client)
        initial = await event(client, proposal(snap))
        assert initial["active_approved_m"] is None and initial["status"] == "PENDING_APPROVAL"
        assert initial["completed_m"] == initial["known_completed_m"] == 28001
        assert [r["distance_m"] for r in initial["accounting"]["actuals"]] == [14001, 14000]
        assert [r["conversion_delta_m"] for r in initial["accounting"]["actuals"]] == ["0.5", "0.5"]
        assert initial["accounting"]["completeness"] == "COMPLETE_TO_CUTOFF"
        assert not initial["accounting"]["closed_week_complete"]
        saved = await approve(client, initial)
        assert (saved["original_approved_m"], saved["active_approved_m"], saved["remaining_m"], saved["overrun_m"]) == (80000, 80000, 51999, 0)
        assert saved["status"] == "CONFLICT" and saved["activation_status"] == "BLOCKED"
        assert saved["goal"]["target_duration_s"] == 9000
        assert saved["goal"]["race_local_date"] == "2027-03-14" and saved["goal"]["review_date"] == "2027-02-07"
        for row in (initial, saved):
            url = BASE + "/versions/" + row["version_id"]
            assert (await client.get(url)).json() == row
            assert (await client.get(url + "/replay")).json()["status"] == "IDENTICAL"
        # Replayed proposal remains the original pending revision after approval.
        repeated = await client.post(BASE + "/events", json=proposal(snap))
        assert repeated.json()["replayed"] and repeated.json()["record"] == initial
        early = await capture(client, as_of="2026-10-25T12:00:00Z", knowledge_cutoff="2026-10-25T12:00:00Z", mode="AS_KNOWN")
        old = await event(client, {"action": "REFRESH", "request_id": "older-k", "expected_revision": saved["version_id"],
                                  "actor": "Synthetic runner", "reason": "Inspect older knowledge", "snapshot_id": early["id"]})
        assert old["known_completed_m"] == 0 and old["accounting"]["actuals"] == []
        assert old["active_approved_m"] == 80000 and old["completed_m"] == 0 and old["remaining_m"] == 80000
        assert (await client.get(BASE + "/versions/" + saved["version_id"])).json() == saved
