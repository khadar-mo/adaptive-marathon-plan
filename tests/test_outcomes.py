"""P7 public ingress/closeout/replay regressions, using only synthetic FITs."""
import json
from datetime import datetime

import pytest

from test_imports import history, server
from test_planner import WEEK, BASE, inputs, proposal, event, approve, capture
from test_workload import coverage
from test_workout_candidates import ingest
from test_fitness import steady
from demo_recordings import convert_datetime_to_timestamp

pytestmark = pytest.mark.anyio
API = "/api/outcomes/weeks/" + WEEK
AUDIT = "/api/audit/weeks/" + WEEK


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def setup(client, complete=True):
    files = [(f"closeout-{index}.fit", steady(index, distance=distance, elapsed=3600,
        start=convert_datetime_to_timestamp(datetime.fromisoformat(f"2026-10-{26 + index}T10:00:00+00:00"))))
        for index, distance in enumerate((7999.5, 2500.5))]
    await ingest(client, *files)
    snapshot = await capture(client)
    plan = await approve(client, await event(client, proposal(snapshot)))
    plan = await event(client, {"action": "EDIT_SESSIONS", "request_id": "sessions", "expected_revision": plan["version_id"],
        "actor": "Synthetic runner", "reason": "Exact original prescriptions", "snapshot_id": snapshot["id"],
        "sessions": [{"session_id": name, "category": "EASY", "purpose": "Synthetic test", "distance_m": distance}
                     for name, distance in (("short", 10000), ("missed", 20000), ("unknown", 39499))]})
    if complete:
        raw = coverage(source_id="closed-start-census", basis="START", lower_utc="2026-10-26T00:00:00Z",
            upper_utc="2026-11-02T00:00:00Z", upper_inclusive=False, observed_through="2026-11-02T00:00:00Z", reported_at="2026-11-02T00:00:00Z")
        response = await client.post("/api/workload/import", files={"file": ("census.json", json.dumps(raw), "application/json")})
        assert response.status_code == 200, response.text
    actual = await capture(client, as_of="2026-11-02T00:00:00Z")
    accepted = (await client.get("/api/snapshots/" + actual["id"] + "/planner")).json()["actuals"]
    first_actual = min(accepted, key=lambda a: a["start_utc"])["activity_id"]
    body = {"request_id": "close", "expected_revision": plan["version_id"], "expected_closeout": None,
        "plan_revision": plan["version_id"], "snapshot_id": actual["id"], "actor": "Synthetic runner",
        "reason": "Explicitly close reported outcomes", "confirm": True,
        "entries": [{"session_id": "short", "outcome": "SHORTENED", "actual_activity_id": first_actual},
                    {"session_id": "missed", "outcome": "MISSED"}], "note": "\nOriginal notes\r\nExact breaks\n"}
    return plan, actual, body


async def test_raw_fit_closeout_unknown_missed_shortened_correction_and_joined_replay(history):
    async with server() as client:
        plan, snapshot, body = await setup(client)
        response = await client.post(API, json=body)
        assert response.status_code == 200, response.text
        result = response.json(); closed = result["record"]; final = result["planner_revision"]
        assert closed["completed_m"] == closed["known_completed_m"] == 10501
        assert closed["sessions"][0]["actual_m"] == 8000
        assert closed["adherence"]["session_counts"] == {"COMPLETED": 0, "SHORTENED": 1, "MISSED": 1, "UNREPORTED": 1}
        assert closed["adherence"]["unlinked_actual_ids"] == [2]
        assert closed["evaluation"]["kind"] == "RETROSPECTIVE_RECONSTRUCTION"
        assert final["status"] == "COMPLETED" and final["original_approved_m"] == final["active_approved_m"] == 80000
        assert (await client.get(BASE + "/versions/" + plan["version_id"])).json() == plan
        assert (await client.get(AUDIT + "/replay")).json()["status"] == "IDENTICAL"
        frozen = (await client.get(AUDIT, params={"version": final["version_id"]})).json()
        assert frozen["closeout"] == closed
        assert frozen["original_computation"]["planner_revisions"][final["version_id"]]["elapsed_ns"] > 0
        corrected_body = {**body, "request_id": "correction", "expected_revision": final["version_id"],
            "expected_closeout": closed["version_id"], "entries": body["entries"] + [{"session_id": "unknown", "outcome": "MISSED"}],
            "reason": "Runner now reports previously unknown session was missed"}
        changed = await client.post(API, json=corrected_body)
        assert changed.status_code == 200, changed.text
        corrected = changed.json()["record"]
        assert corrected["previous_id"] == closed["version_id"] and corrected["revision"] == 2
        assert (await client.get(API + "/versions/" + closed["version_id"])).json() == closed
        assert (await client.get(API + "/versions/" + closed["version_id"] + "/replay")).json()["status"] == "IDENTICAL"
        assert (await client.get(AUDIT, params={"version": final["version_id"]})).json() == frozen
        assert (await client.post(API, json=body)).json()["record"] == closed
        assert (await client.get(BASE)).json()["current"] == changed.json()["planner_revision"]
        assert (await client.get(AUDIT + "/replay")).json()["status"] == "IDENTICAL"


async def test_closed_prescription_guard_idempotent_receipt_and_unknown_totals(history):
    async with server() as client:
        plan, snapshot, body = await setup(client, complete=False)
        response = await client.post(API, json=body); assert response.status_code == 200, response.text
        closed, final = response.json()["record"], response.json()["planner_revision"]
        assert closed["completed_m"] is None and closed["known_completed_m"] == 10501 and closed["shortfall_m"] is None
        for action in ("REFRESH", "EDIT_SESSIONS", "REQUEST_ACTIVATION", "PROPOSE_TARGET", "APPROVE_TARGET", "ACKNOWLEDGE_WARNING"):
            raw = {"action": action, "request_id": "illegal-" + action, "expected_revision": final["version_id"], "actor": "runner", "reason": "Cannot reopen"}
            if action in ("REFRESH", "EDIT_SESSIONS", "PROPOSE_TARGET"):
                raw["snapshot_id"] = snapshot["id"]
            if action == "EDIT_SESSIONS": raw["sessions"] = []
            if action == "REQUEST_ACTIVATION": raw["confirm"] = True
            if action == "PROPOSE_TARGET": raw = {**proposal(snapshot), **raw}
            if action == "APPROVE_TARGET": raw.update(candidate_id="0" * 64, option_id="manual", confirm=True)
            if action == "ACKNOWLEDGE_WARNING": raw.update(warning_id="0" * 64, option_id="RETAIN_TARGET_FOR_REVIEW", confirm=True)
            rejected = await client.post(BASE + "/events", json=raw)
            assert rejected.status_code == 409, rejected.text
        for url in ("/audit?week=" + WEEK, AUDIT, AUDIT + "/export", AUDIT + "/replay"):
            assert (await client.get(url)).status_code == 200
        assert (await client.get(BASE)).json()["current"] == final
        assert (await client.post(BASE + "/events", json=proposal({"id": plan["snapshot_id"]}))).json()["replayed"]


async def test_closeout_rejects_duplicate_links_wrong_prescription_and_premature_snapshot(history):
    async with server() as client:
        plan, snapshot, body = await setup(client)
        bad = {**body, "entries": [{"session_id": "short", "outcome": "SHORTENED", "actual_activity_id": 1},
                                  {"session_id": "unknown", "outcome": "SHORTENED", "actual_activity_id": 1}]}
        for raw, status in ((bad, 422), ({**body, "plan_revision": "0" * 64}, 409),
                            ({**body, "snapshot_id": plan["snapshot_id"]}, 422),
                            ({**body, "confirm": 1}, 422),
                            ({**body, "entries": [{"session_id": "short", "outcome": "COMPLETED", "actual_activity_id": 1}]}, 422)):
            r = await client.post(API, json=raw)
            assert r.status_code == status, r.text
        assert (await client.get(API)).json()["current"] is None
        assert (await client.get(BASE)).json()["current"] == plan
        assert (await client.post(API, json=body)).status_code == 200


async def test_earlier_session_anchor_cannot_restore_superseded_target(history):
    async with server() as client:
        original, snapshot, body = await setup(client)
        pending = await event(client, proposal(snapshot, request_id="revised-target", expected_revision=original["version_id"],
            cause_code="USER_EDIT", options=[{"option_id":"manual", "label":"Explicit lower target", "target_m":30000}]))
        current = await approve(client, pending, request_id="lower-target-consent")
        response = await client.post(API, json={**body, "expected_revision": current["version_id"]})
        assert response.status_code == 200, response.text
        closed = response.json()["record"]
        assert closed["prescription_revision"] == original["version_id"]
        assert closed["current_prescription_revision"] == current["version_id"]
        assert (closed["original_approved_m"], closed["active_approved_m"], closed["shortfall_m"]) == (80000,30000,19499)
        assert response.json()["planner_revision"]["active_approved_m"] == 30000
        assert (await client.get(AUDIT + "/replay")).json()["status"] == "IDENTICAL"
