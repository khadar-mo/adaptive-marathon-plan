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


async def test_historical_fallback_uses_recent_only_and_preserves_unknown(history):
    async with server() as client:
        snap = await seed(client, weeks=RECENT, missing=("2026-11-09",))
        result = await prepare(client, snap, alpha="1.000000000000000000000")
        analysis = result["analysis"]
        assert analysis["historical_sustained_m"] is None
        assert analysis["historical_windows"] == []
        assert analysis["formula_h_m"] == analysis["recent_baseline_m"] == "48000"
        assert analysis["proposed_m"] == 48000
        assert "HISTORICAL_CAPACITY_UNKNOWN" in analysis["review_reasons"]
        assert result["configuration"]["alpha"] == "1.000000000000000000000"
        assert [o["target_m"] for o in result["options"]] == [48000,48000]


async def test_one_week_manual_choice_rejection_and_no_implicit_approval(history):
    async with server() as client:
        snap = await seed(client, weeks=RECENT[-1:])
        result = await prepare(client, snap)
        assert result["analysis"]["status"] == "BASELINE_INSUFFICIENT" and result["options"] == []
        assert len(result["analysis"]["eligible_recent_weeks"]) == 1
        assert (await client.post(PLAN+"/events",json=decision(result))).status_code == 422
        manual = await prepare(client, snap, request_id="manual-one",expected_revision=result["planner_revision_id"],
                               expected_baseline=result["version_id"],manual_target_m=32123,manual_target_reason="Explicit runner choice with one complete week")
        reject = decision(manual, action="REJECT_TARGET",request_id="reject-one")
        reject.pop("option_id")
        r = await client.post(PLAN+"/events",json=reject)
        assert r.status_code == 200, r.text
        rejected = r.json()["record"]
        assert rejected["active_approved_m"] is None and rejected["approvals"] == []
        assert rejected["proposal"]["status"] == "REJECTED"
        assert rejected["proposal"]["rejection"]["reason"] == reject["reason"]
        assert (await client.post(PLAN+"/events",json=reject)).json()["record"] == rejected
        assert (await client.post(PLAN+"/events",json={**reject,"reason":"Changed reason"})).status_code == 409
        assert (await client.post(PLAN+"/events",json=decision(manual,expected_revision=rejected["version_id"],option_id="manual"))).status_code == 409
        assert (await client.get(PLAN+"/versions/"+rejected["version_id"]+"/replay")).json()["status"] == "IDENTICAL"
        assert (await client.get(BASE+"/versions/"+manual["version_id"])).json() == manual


async def test_exact_alpha_rounding_review_reasons_and_original_target_preserved(history):
    from test_context import enter
    async with server() as client:
        first = await seed(client)
        # Normal context entry, then a real newer G6 snapshot. Context changes reasons, not arithmetic.
        await enter(client,{"kind":"preweek","source":"self-report","source_id":"review","week":WEEK,
                            "reported_at":T,"attention":["illness"],"context":"Synthetic conflicting evidence"})
        snapshot = (await client.post("/api/snapshots",json={"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})).json()
        result = await prepare(client,snapshot,alpha="0.020000000000000000000000000000",review_reason="Recent restart is not representative",
                               manual_target_m=47001,manual_target_reason="Runner-supplied alternative for review")
        analysis = result["analysis"]
        assert analysis["raw_proposed_m"] == "48950.000000000000000000000000000000"
        assert analysis["rounding"]["conversion_delta_m"] == "50.000000000000000000000000000000"
        assert analysis["proposed_m"] == 49000  # exact halfway rounds up
        assert "RECOVERY_REVIEW" in analysis["review_reasons"]
        assert analysis["recovery"]["feedback"][0]["context"] == "Synthetic conflicting evidence"
        assert [(o["option_id"],o["target_m"]) for o in result["options"]] == [("calculated",49000),("recent",48500),("manual",47001)]
        event = decision(result,reason="I choose to reclaim the stated portion of older capacity")
        for value in (False,1,"true"):
            assert (await client.post(PLAN+"/events",json={**event,"confirm":value})).status_code == 422
        assert (await client.post(PLAN+"/events",json={**event,"candidate_id":"0"*64})).status_code == 409
        assert (await client.post(PLAN+"/events",json={**event,"option_id":"invented"})).status_code == 422
        accepted = (await client.post(PLAN+"/events",json=event)).json()["record"]
        assert accepted["active_approved_m"] == 49000
        assert accepted["snapshot_id"] == snapshot["id"] != first["id"]
        assert accepted["proposal"]["policy_parameters"]["configuration"] == result["configuration"]
        assert accepted["proposal"]["policy_parameters"]["option_provenance"]["calculated"]["source"] == "HISTORY_RECLAIM"
        # Editing only the note keeps all exact policy values and the old approval.
        revised = await prepare(client,snapshot,request_id="note-only",expected_revision=accepted["version_id"],expected_baseline=result["version_id"],
                                alpha=result["submitted"]["alpha"],review_reason=result["submitted"]["review_reason"],
                                manual_target_m=47001,manual_target_reason=result["submitted"]["manual_target_reason"],note="Clarified review note")
        assert revised["configuration"] == result["configuration"] and revised["analysis"] == result["analysis"]
        pending = (await client.get(PLAN)).json()["current"]
        assert pending["original_approved_m"] == pending["active_approved_m"] == 49000
        selected = await client.post(PLAN+"/events",json=decision(revised,request_id="choose-manual",option_id="manual",reason="Explicit alternative after review"))
        assert selected.status_code == 200, selected.text
        changed = selected.json()["record"]
        assert changed["original_approved_m"] == 49000 and changed["active_approved_m"] == 47001
        assert len(changed["approvals"]) == 2
        assert (await client.get(BASE+"/versions/"+result["version_id"])).json() == result
        assert (await client.get(BASE+"/versions/"+result["version_id"]+"/replay")).json()["status"] == "IDENTICAL"


async def test_census_zero_unknown_end_basis_and_per_activity_rounding(history):
    async with server() as client:
        snap = await seed(client,weeks=[("2026-10-26",14000.5),("2026-11-02",10000),("2026-11-09",20000)])
        second = convert_datetime_to_timestamp(datetime.fromisoformat("2026-10-28T10:00:00+00:00"))
        await upload(client,("fractional-second.fit",steady(44,distance=13999.5,elapsed=300,start=second)))
        # Explicit empty START week is a known zero; END coverage cannot attest that START week.
        end_only = {**census("2026-11-16"),"source_id":"end-only","basis":"END"}
        assert (await client.post("/api/workload/import",files={"file":("end.json",json.dumps(end_only))})).status_code == 200
        snap = (await client.post("/api/snapshots",json={"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})).json()
        partial = await prepare(client,snap)
        assert [r["completed_m"] for r in partial["analysis"]["recent_weeks"]] == [28001,10000,20000,None]
        assert partial["analysis"]["proposed_m"] == 20000
        assert partial["analysis"]["consistency"]["fraction"] == "3/4"
        assert (await client.post("/api/workload/import",files={"file":("empty.json",json.dumps(census("2026-11-16")))})).status_code == 200
        snap = (await client.post("/api/snapshots",json={"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})).json()
        complete = await prepare(client,snap,request_id="empty-week",expected_baseline=partial["version_id"],expected_revision=partial["planner_revision_id"])
        assert [r["completed_m"] for r in complete["analysis"]["recent_weeks"]] == [28001,10000,20000,0]
        assert complete["analysis"]["recent_baseline_m"] == "15000"
        assert complete["analysis"]["consistency"]["fraction"] == "3/4" and complete["analysis"]["consistency"]["status"] == "COMPLETE"


@pytest.mark.parametrize("change",[
    {"alpha":0.2},{"alpha":"NaN"},{"alpha":"-0.1"},{"alpha":"1.1"},{"alpha":"1e-2"},
    {"consistency_lookback_weeks":True},{"consistency_lookback_weeks":0},{"consistency_lookback_weeks":521},
    {"manual_target_m":1.5},{"manual_target_m":True},{"manual_target_m":30000},
    {"manual_target_reason":"Reason without target"},{"manual_target_m":30000,"manual_target_reason":"   "},
    {"reason":""},{"note":"\x00"},{"unknown_parameter":1}])
async def test_invalid_submission_is_not_a_saved_candidate(history,change):
    async with server() as client:
        response=await client.post(BASE+"/proposals",json=submission({"id":"0"*64},**change))
        assert response.status_code == 422, response.text
        assert (await client.get(BASE)).json()["current"] is None
        assert (await client.get(PLAN)).json()["current"] is None


async def test_stale_baseline_and_plan_edits_rollback_both_ledgers(history):
    async with server() as client:
        snapshot = await seed(client,weeks=RECENT[-1:])
        initial = await prepare(client,snapshot)
        state = (await client.get(BASE)).json()
        stale_cases = [submission(snapshot,request_id="stale-baseline",expected_revision=initial["planner_revision_id"]),
                       submission(snapshot,request_id="stale-plan",expected_baseline=initial["version_id"]),
                       submission(snapshot,note="Changed payload under the original key")]
        for raw in stale_cases:
            assert (await client.post(BASE+"/proposals",json=raw)).status_code == 409
            assert (await client.get(BASE)).json() == state
        assert (await client.get(BASE+"/versions/"+initial["version_id"]+"/replay")).json()["status"] == "IDENTICAL"
        assert (await client.post(BASE+"/proposals",json=submission(snapshot))).json()["record"] == initial


async def test_closed_week_gate_cutoff_and_prior_knowledge_are_not_backfilled(history):
    async with server() as client:
        await seed(client)
        # Last week's run is visible, but the week has not closed at this cutoff.
        earlier = (await client.post("/api/snapshots",json={"as_of":"2026-11-19T12:00:00Z","mode":"EVENT_TIME_RECONSTRUCTION"})).json()
        item = await prepare(client,earlier)
        last = item["analysis"]["recent_weeks"][-1]
        assert last["known_completed_m"] == 50000 and last["week_state"] == "OPEN" and not last["closed_week_complete"]
        # Historical AS_KNOWN evidence cannot contain these newly imported sources.
        prior = await client.post("/api/snapshots",json={"as_of":T,"mode":"AS_KNOWN"})
        assert prior.status_code == 200, prior.text
        item = await prepare(client,prior.json(),request_id="prior-k",expected_revision=item["planner_revision_id"],expected_baseline=item["version_id"])
        assert item["analysis"]["status"] == "BASELINE_INSUFFICIENT"
        assert all(row["actuals"] == [] for row in item["analysis"]["recent_weeks"])


async def test_decimal_below_halfway_and_configured_consistency_do_not_change_gate(history):
    async with server() as client:
        snapshot = await seed(client)
        exact = await prepare(client,snapshot,alpha="0.5",consistency_lookback_weeks=8)
        assert exact["analysis"]["raw_proposed_m"] == "59750.0"
        assert exact["analysis"]["proposed_m"] == 59800
        assert exact["analysis"]["consistency"]["fraction"] == "4/8"
        precise = await prepare(client,snapshot,request_id="below-half",expected_baseline=exact["version_id"],
                                expected_revision=exact["planner_revision_id"],alpha="0.499999999999999999999999999999",consistency_lookback_weeks=8)
        assert precise["analysis"]["proposed_m"] == 59700
        assert precise["analysis"]["recent_baseline_m"] == "48500"
        # A future target still uses its preceding four calendar weeks, including the open week as excluded.
        for target, expected, count in (("2026-11-30",49000,3),("2026-12-07",None,2)):
            response = await client.post(f"/api/baseline/weeks/{target}/proposals",json=submission(snapshot,request_id="week-"+target))
            assert response.status_code == 200, response.text
            analysis = response.json()["record"]["analysis"]
            assert analysis["proposed_m"] == expected
            assert len(analysis["eligible_recent_weeks"]) == count


async def test_two_process_retries_competing_edits_and_restart(history,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import httpx
    from test_health import serve_database

    async with server() as client:
        snapshot = await seed(client,weeks=RECENT[-1:])
    raw = submission(snapshot,manual_target_m=40001,manual_target_reason="Explicit synthetic entry")
    with serve_database(tmp_path/"runs.sqlite3") as port1, serve_database(tmp_path/"runs.sqlite3") as port2:
        urls = [f"http://127.0.0.1:{port}{BASE}/proposals" for port in (port1,port2)]
        def post(pair):
            return httpx.post(pair[0],json=pair[1],timeout=15)
        with ThreadPoolExecutor(max_workers=2) as pool:
            same = list(pool.map(post,[(url,raw) for url in urls]))
        assert [r.status_code for r in same] == [200,200]
        record = same[0].json()["record"]
        assert same[1].json()["record"] == record
        competitors = [{**raw,"request_id":f"competitor-{i}","expected_revision":record["planner_revision_id"],
                        "expected_baseline":record["version_id"],"note":f"Edit {i}"} for i in (1,2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            different = list(pool.map(post,zip(urls,competitors)))
        assert sorted(r.status_code for r in different) == [200,409]
        winner = next(r.json()["record"] for r in different if r.status_code==200)
        for url in urls:
            assert httpx.post(url,json=raw).json()["record"] == record
            state = httpx.get(url.removesuffix("/proposals")).json()
            assert len(state["versions"]) == 2 and state["current"] == winner
            assert state["plan"]["revision"] == 2
    with serve_database(tmp_path/"runs.sqlite3") as port:
        base = f"http://127.0.0.1:{port}"
        assert httpx.post(base+BASE+"/proposals",json=raw).json()["record"] == record
        assert httpx.get(base+BASE+"/versions/"+record["version_id"]+"/replay").json()["status"] == "IDENTICAL"
