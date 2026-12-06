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


@pytest.mark.parametrize("source,quantum,expected,delta", [
    ("0.5", 1, 1, "0.5"), ("2.5", 1, 3, "0.5"), ("2.4999999999999999999999", 1, 2, "-0.4999999999999999999999"),
    ("48550", 100, 48600, "50"), ("48549.999", 100, 48500, "-49.999"), ("0", 100, 0, "0")])
def test_shared_half_up_boundary_is_exact(source, quantum, expected, delta):
    from planner_numbers import rounded_distance
    result = rounded_distance(source, quantum)
    assert result["source_distance_m"] == source
    assert result["distance_m"] == expected and result["conversion_delta_m"] == delta


async def test_read_only_empty_pages_and_public_strict_input(history, tmp_path):
    async with server() as client:
        for url in ("/planner", "/planner/contract", BASE):
            assert (await client.get(url)).status_code == 200
        assert not (tmp_path / "runs.sqlite3").exists()
        for body in (b'{"action":"REFRESH","action":"APPROVE_TARGET"}', b'{"value":NaN}', b'[]'):
            assert (await client.post(BASE + "/events", content=body)).status_code == 422
        assert (await client.post(BASE + "/events", content=b"0" * (256 * 1024 + 1))).status_code == 413
        assert (await client.post(BASE + "/events", json={}, headers={"Origin": "https://elsewhere.invalid"})).status_code == 403
        assert (await client.get("/planner?week=2026-10-27")).status_code == 422


async def test_unknown_census_and_overrun_not_hidden(history):
    async with server() as client:
        snap = await inputs(client, complete=False)
        pending = await event(client, proposal(snap))
        approved = await approve(client, pending)
        assert approved["known_completed_m"] == 28001 and approved["completed_m"] is None
        assert approved["remaining_m"] is None and approved["overrun_m"] is None
        # END census cannot establish the planner's START accounting.
        raw = coverage(basis="END", lower_utc="2026-10-26T00:00:00Z", upper_utc=T,
                       upper_inclusive=True, observed_through=T, reported_at=T)
        await client.post("/api/workload/import", files={"file": ("end.json", json.dumps(raw), "application/json")})
        end = await capture(client)
        refreshed = await event(client, {"action": "REFRESH", "request_id": "end-only", "expected_revision": approved["version_id"],
                                "actor": "fixture", "reason": "END coverage only", "snapshot_id": end["id"]})
        assert refreshed["completed_m"] is None
        start = {**raw, "basis": "START", "source_id": "start"}
        await client.post("/api/workload/import", files={"file": ("start.json", json.dumps(start), "application/json")})
        complete = await capture(client)
        revised = await event(client, proposal(complete, request_id="lower", expected_revision=refreshed["version_id"],
                               cause_code="RECOVERY_PROPOSAL", options=[{"option_id":"manual", "label":"Lower fixture", "target_m":20000}]))
        assert revised["active_approved_m"] == 80000 and revised["remaining_m"] == 51999
        lower = await approve(client, revised, request_id="approve-lower")
        assert (lower["original_approved_m"], lower["active_approved_m"], lower["remaining_m"], lower["overrun_m"]) == (80000,20000,0,8001)
        assert len(lower["approvals"]) == 2


async def test_reordered_requests_stale_approvals_warning_and_activation_are_separate(history):
    async with server() as client:
        snap = await capture(client)
        initial = await event(client, proposal(snap))
        approval = {"action":"APPROVE_TARGET", "request_id":"approval", "expected_revision":initial["version_id"],
                    "actor":"runner", "reason":"Choose option", "candidate_id":initial["proposal"]["candidate_id"], "option_id":"manual", "confirm":True}
        for value in (False, 1, "true"):
            assert (await client.post(BASE + "/events", json={**approval,"confirm":value})).status_code == 422
        changed = await event(client, {"action":"REFRESH", "request_id":"refresh", "expected_revision":initial["version_id"],
                                      "actor":"runner", "reason":"Calendar updated", "snapshot_id":snap["id"]})
        assert changed["proposal"]["status"] == "SUPERSEDED"
        assert (await client.post(BASE + "/events", json=approval)).status_code == 409
        assert (await client.post(BASE + "/events", json={**approval,"expected_revision":changed["version_id"]})).status_code == 409
        conflict = await client.post(BASE + "/events", json=proposal(snap, reason="different payload"))
        assert conflict.status_code == 409
        warning = changed["uncertainty"]["items"][0]
        ack = await event(client, {"action":"ACKNOWLEDGE_WARNING", "request_id":"ack", "expected_revision":changed["version_id"],
                           "actor":"runner", "reason":"Keep target for review", "warning_id":warning["warning_id"],
                           "option_id":"RETAIN_TARGET_FOR_REVIEW", "confirm":True})
        assert ack["approvals"] == [] and ack["active_approved_m"] is None
        assert ack["acknowledgements"][0]["warning"] == warning
        blocked = await event(client, {"action":"REQUEST_ACTIVATION", "request_id":"activate", "expected_revision":ack["version_id"],
                           "actor":"runner", "reason":"Try activation", "confirm":True})
        assert blocked["activation_status"] == "BLOCKED" and blocked["status"] != "ACTIVE"
        assert blocked["decision"]["result"] == "ACTIVATION_BLOCKED"


async def test_availability_preferences_goal_revisions_and_session_occupancy(history):
    from test_availability import submission, available, window
    async with server() as client:
        snap = await inputs(client)
        body = available(submission(WEEK), 0, [window(WEEK + "T08:00", WEEK + "T12:00"), window(WEEK + "T10:00", WEEK + "T13:00")])
        body["days"][0].update(max_sessions=2, doubles_allowed=True)
        body["days"][1].update(state="UNKNOWN", max_sessions=None)
        response = await client.post("/api/availability/" + WEEK, json=body)
        assert response.status_code == 200, response.text
        calendar = response.json()["record"]
        prefs = (await client.get("/api/runner-settings/preferences")).json()["current"]
        r = await client.post("/api/runner-settings/preferences", json={"action":"SET_PREFERENCES", "request_id":"pref", "expected_revision":prefs["version_id"],
                "actor":"runner", "reason":"One session limit", "max_sessions_per_day":1, "strength_exercise_choices":None, "special_constraints":None})
        assert r.status_code == 200, r.text
        prefs = r.json()["record"]
        initial = await event(client, proposal(snap, preferences_version=prefs["version_id"], availability_version=calendar["version_id"]))
        assert initial["availability"] == calendar
        assert calendar["union_elapsed_seconds"] == 18000
        day = initial["day_occupancy"][0]
        assert (day["completed_session_count"], day["effective_max_sessions"], day["remaining_session_slots"], day["doubles_permitted"]) == (1,1,0,False)
        assert day["actual_intervals"][0]["activity_id"] == 1
        assert len(initial["occupied_intervals"]) == 2
        # General preferences cannot grant doubles or create windows.
        assert initial["day_occupancy"][1]["effective_max_sessions"] is None
        body.update(expected_revision=calendar["version_id"], request_id="calendar-empty")
        for day in body["days"]:
            day.update(state="UNAVAILABLE", windows=[], max_sessions=0, doubles_allowed=False)
        assert (await client.post("/api/availability/" + WEEK, json=body)).status_code == 200
        assert (await client.get(BASE + "/versions/" + initial["version_id"])).json()["availability"] == calendar
        current = await approve(client, initial)
        refreshed = await event(client, {"action":"REFRESH","request_id":"calendar-refresh","expected_revision":current["version_id"],
                                 "actor":"runner","reason":"Calendar only", "snapshot_id":snap["id"]})
        assert refreshed["active_approved_m"] == refreshed["original_approved_m"] == 80000
        assert refreshed["availability"]["state"] == "EMPTY" and refreshed["sessions"] == []


@pytest.mark.parametrize("fault", ["future", "kind", "input_hash", "config", "algorithm", "actual"])
async def test_future_and_invalid_g6_contract_rejected_without_revision(history, fault):
    import app
    import fitness
    async with server() as client:
        snap = await inputs(client, distances=(1000,))
        with app.app.state.store.connect(write=True) as db:
            if fault == "future":
                db.execute("UPDATE fm_snapshots SET created_at='2099-01-01T00:00:00.000000+00:00' WHERE id=?", (snap["id"],))
            elif fault == "kind":
                db.execute("UPDATE fm_snapshots SET kind='INVALID' WHERE id=?", (snap["id"],))
            elif fault == "input_hash":
                db.execute("UPDATE fm_snapshots SET input_hash='bad' WHERE id=?", (snap["id"],))
            elif fault == "config":
                db.execute("UPDATE fm_snapshots SET config_version='unknown-config' WHERE id=?", (snap["id"],))
            else:
                result = fitness.unpack(db.execute("SELECT result FROM fm_snapshots WHERE id=?", (snap["id"],)).fetchone()[0])
                if fault == "algorithm":
                    result["lineage"]["code"]["g6"] = "wrong-hash"
                else:
                    result["planner"]["actuals"][0]["distance_m"] = "99999"
                db.execute("UPDATE fm_snapshots SET result=? WHERE id=?", (fitness.pack(result), snap["id"]))
        r = await client.post(BASE + "/events", json=proposal(snap))
        assert r.status_code == 422 and ("FUTURE" if fault == "future" else "INVALID") in r.text
        assert (await client.get(BASE)).json()["current"] is None


async def test_newer_snapshot_flag_does_not_recompute_or_change_earlier_revision(history, monkeypatch):
    import fm_snapshots
    async with server() as client:
        before = await capture(client)
        initial = await event(client, proposal(before))
        newer = await inputs(client)
        def forbidden(*args, **kwargs):
            raise AssertionError("Planner must not recompute Fitness Model outputs")
        monkeypatch.setattr(fm_snapshots, "calculate", forbidden)
        reused = await event(client, {"action":"REFRESH", "request_id":"stale", "expected_revision":initial["version_id"],
                                      "actor":"runner", "reason":"Retain older evidence", "snapshot_id":before["id"]})
        assert reused["snapshot"]["freshness"]["state"] == "STALE"
        assert reused["snapshot"]["freshness"]["newer_snapshot_id"] == newer["id"]
        assert reused["known_completed_m"] == 0
        assert (await client.get(BASE + "/versions/" + initial["version_id"])).json() == initial


async def test_restart_session_precision_old_links_and_deterministic_replay(history):
    async with server() as client:
        snap = await inputs(client)
        initial = await event(client, proposal(snap))
        session = {"session_id":"overnight", "category":"EASY", "purpose":"Synthetic precision fixture", "distance_m":2000,
                   "start":{"local":"2026-10-28T23:45:00.123456"}, "end":{"local":"2026-10-29T00:15:00.123456"}, "upper_duration_s":1800}
        body = {"action":"EDIT_SESSIONS", "request_id":"sessions", "expected_revision":initial["version_id"],
                "actor":"runner", "reason":"Candidate only", "snapshot_id":snap["id"], "sessions":[session]}
        saved = await event(client, body)
        assert saved["sessions"][0]["start"]["utc"] == "2026-10-28T23:45:00.123456+00:00"
        assert saved["sessions"][0]["submitted"]["start"]["local"] == session["start"]["local"]
        corrected = await event(client, {**body, "request_id":"sessions-note", "expected_revision":saved["version_id"], "reason":"Only note changed"})
        assert corrected["sessions"] == saved["sessions"]
        linked = await event(client, {**body, "request_id":"link", "expected_revision":corrected["version_id"],
            "sessions":[{**session,"actual_activity_id":1}]})
        changed = {**body, "request_id":"move-actual", "expected_revision":linked["version_id"], "sessions":[{**session,"actual_activity_id":1,"distance_m":3}]}
        assert (await client.post(BASE + "/events", json=changed)).status_code == 422
        assert (await client.get(BASE + "/versions/" + linked["version_id"] + "/replay")).json()["status"] == "IDENTICAL"
    # Reopen the same pre-existing SQLite store through normal application startup.
    async with server() as client:
        response = await client.post(BASE + "/events", json=body)
        assert response.json()["replayed"] and response.json()["record"] == saved
        assert (await client.get(BASE)).json()["current"] == linked


async def test_duplicate_fit_and_missing_distance_do_not_become_false_complete_history(history):
    from garmin_fit_sdk import Encoder
    async with server() as client:
        start = convert_datetime_to_timestamp(datetime.fromisoformat("2026-10-28T10:00:00+00:00"))
        raw = steady(0, start=start, distance=10.5, elapsed=300)
        await upload(client, ("first.fit", raw), ("renamed.fit", raw))
        snap = await inputs(client, distances=())
        initial = await event(client, proposal(snap))
        assert initial["completed_m"] == 11 and len(initial["accounting"]["actuals"]) == 1
        encoder = Encoder()
        encoder.on_mesg(0, {"type":4, "manufacturer":1, "product":9876, "serial_number":555, "time_created":start + 7200})
        encoder.on_mesg(18, {"sport":1, "start_time":start + 7200, "timestamp":start + 7800, "total_elapsed_time":600})
        encoder.on_mesg(20, {"timestamp":start + 7200, "heart_rate":130})
        encoder.on_mesg(20, {"timestamp":start + 7800, "heart_rate":140})
        encoder.on_mesg(34, {"timestamp":start + 7800, "num_sessions":1})
        report = await upload(client, ("missing-distance.fit", bytes(encoder.close())))
        assert report["activities"]
        newer = await capture(client)
        refreshed = await event(client, {"action":"REFRESH","request_id":"missing-distance","expected_revision":initial["version_id"],
                                         "actor":"runner","reason":"Incomplete measurement", "snapshot_id":newer["id"]})
        assert refreshed["known_completed_m"] == 11 and refreshed["completed_m"] is None
        assert refreshed["accounting"]["missing_distance_count"] == 1


async def test_cross_week_dst_and_full_week_completeness(history):
    async with server() as client:
        raw = []
        for index, (time, distance, elapsed) in enumerate([
                ("2026-10-25T00:30:00+00:00", 1000.5, 600),
                ("2026-10-25T01:30:00+00:00", 2000.5, 600),
                ("2026-10-25T23:30:00+00:00", 1000, 3600),
                ("2026-10-26T01:00:00+00:00", 749.5, 600)]):
            start = convert_datetime_to_timestamp(datetime.fromisoformat(time))
            raw.append((f"dst-{index}.fit", steady(index, distance=distance, elapsed=elapsed, start=start)))
        await upload(client, *raw)
        for basis in ("START", "END"):
            value = coverage(source_id="dst-" + basis, basis=basis, lower_utc="2026-10-18T23:00:00Z",
                             upper_utc=T, upper_inclusive=True, observed_through=T, reported_at=T)
            assert (await client.post("/api/workload/import", files={"file":("dst.json",json.dumps(value),"application/json")})).status_code == 200
        snap = await capture(client)
        older = await event(client, proposal(snap, request_id="dst"), base="/api/planner/weeks/2026-10-19")
        newer = await event(client, proposal(snap))
        assert older["completed_m"] == 4002 and newer["completed_m"] == 750
        account = older["accounting"]
        assert (datetime.fromisoformat(account["end_exclusive_utc"]) - datetime.fromisoformat(account["start_utc"])).total_seconds() == 169 * 3600
        assert account["closed_week_complete"]
        assert [a["local_start_fold"] for a in account["actuals"][:2]] == [0,1]
        assert account["actuals"][-1]["cross_week"]
        # Cross-week actuals occupy Monday time without acquiring Monday mileage or another session count.
        assert len(newer["occupied_intervals"]) == 2
        assert newer["day_occupancy"][0]["completed_session_count"] == 1


async def test_old_complete_weeks_use_frozen_history_beyond_display_window(history):
    async with server() as client:
        start = convert_datetime_to_timestamp(datetime.fromisoformat("2026-06-03T10:00:00+01:00"))
        await upload(client, ("june.fit", steady(0, distance=10000.5, elapsed=3600, start=start)))
        value = coverage(source_id="june-start", basis="START", lower_utc="2026-05-31T23:00:00Z", upper_utc="2026-06-07T23:00:00Z",
                         observed_through="2026-06-07T23:00:00Z", reported_at="2026-06-08T12:00:00Z")
        assert (await client.post("/api/workload/import", files={"file":("june.json",json.dumps(value),"application/json")})).status_code == 200
        snap = await capture(client, as_of="2026-11-25T12:00:00Z")
        old = await event(client, proposal(snap), base="/api/planner/weeks/2026-06-01")
        assert old["completed_m"] == 10001
        assert old["accounting"]["outside_fm_display_window"] and old["accounting"]["closed_week_complete"]
        assert old["accounting"]["coverage"]["basis"] == "START"
        assert (await client.get(f'/api/planner/snapshots/{snap["id"]}/weeks/2026-06-01')).json() == old["accounting"]
        unknown = await event(client, proposal(snap,request_id="unknown-june"), base="/api/planner/weeks/2026-06-08")
        assert unknown["completed_m"] is None and not unknown["accounting"]["closed_week_complete"]


async def test_uncertainty_revision_identifies_freshness_as_well_as_warning_list(history, monkeypatch):
    from datetime import timedelta
    import availability
    from workload_inputs import stamp
    async with server() as client:
        snap = await capture(client)
        initial = await event(client, proposal(snap))
        before = initial["uncertainty"]
        later = (stamp(initial["created_at"]) + timedelta(hours=1)).isoformat()
        monkeypatch.setattr(availability, "now", lambda: later)
        refreshed = await event(client, {"action":"REFRESH", "request_id":"older-evidence", "expected_revision":initial["version_id"],
                                         "actor":"runner", "reason":"Retain the source with its updated age", "snapshot_id":snap["id"]})
        after = refreshed["uncertainty"]
        assert after["items"] == before["items"]
        assert after["snapshot_freshness"]["age_seconds"] != before["snapshot_freshness"]["age_seconds"]
        assert after["version_id"] != before["version_id"]
        assert (await client.get(BASE + "/versions/" + initial["version_id"])).json()["uncertainty"] == before
