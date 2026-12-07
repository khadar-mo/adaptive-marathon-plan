"""P3 public ingress, independent arithmetic and immutable workflow checks."""
from copy import deepcopy
import asyncio
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
import json
import time

import pytest

import availability
import planner_refresh

from demo_recordings import convert_datetime_to_timestamp
from test_availability import available, submission as week_input, window
from test_fit_import import upload
from test_fitness import steady
from test_imports import history, server
from test_workload import coverage
from test_workout_labels import choice as label_choice
from test_workout_templates import block, pace, submission as template_input

pytestmark = pytest.mark.anyio
WEEK = "2026-11-23"
T = "2026-11-23T00:00:00Z"
BASE = f"/api/workout-candidates/weeks/{WEEK}"
PLAN = f"/api/planner/weeks/{WEEK}"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def controlled_refresh_timer(monkeypatch):
    # These API cases choose when to process a newly imported source. Real
    # Uvicorn/browser processes retain the production timer; the integration
    # test below exercises the normal explicit processor endpoint.
    run=planner_refresh.run
    monkeypatch.setattr(planner_refresh,"run",lambda store:run(store,interval=3600))


async def post(client, path, body):
    r = await client.post(path, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def policy(**changes):
    return {"minimum_m":28000,"maximum_m":28200,"fraction_reference":"0.30",
            "weights":{"fraction":"1","history":"2","time":"0.25","spike":"3"},
            "normalization":{"fraction":"0.1","history":"1","time":"2","spike":"0.2"},
            "duration_reference_s":"10000","duration_pressure_power":2,"recent_lookback_days":60,**changes}


async def ingest(client, *files):
    report=await upload(client,*files)
    deadline=time.monotonic()+30
    while report["state"]=="running":
        assert time.monotonic()<deadline,"Synthetic FIT import did not finish"
        await asyncio.sleep(.02)
        report=(await client.get("/api/imports/"+str(report["id"]))).json()
    assert report["state"]=="complete",report
    return report


async def seed(client, *, census=True, target=80000, missing_pace=False, approve=True):
    files=[]
    for i, (day, distance) in enumerate((("2026-11-18",24000),("2026-11-20",21000))):
        start = convert_datetime_to_timestamp(datetime.fromisoformat(day+"T08:00:00+00:00"))
        files.append((f"history-{i}.fit",steady(i,distance=distance,elapsed=7200,start=start)))
    await ingest(client,*files)
    label = (await client.get("/api/activities/2/workout")).json()
    await post(client,"/api/activities/2/workout",label_choice(label,primary="LONG_RUN"))
    if census:
        records = [coverage(source_id="p3-"+basis,basis=basis,lower_utc="2026-10-01T00:00:00Z",
                            upper_utc=T,upper_inclusive=True,observed_through=T,reported_at=T) for basis in ("START","END")]
        response = await client.post("/api/workload/import",files={"file":("coverage.json",json.dumps(records),"application/json")})
        assert response.status_code == 200,response.text
    snapshot = await post(client,"/api/snapshots",{"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})
    availability = week_input(WEEK)
    for offset in (0,2,6):
        day = availability["days"][offset]["date"]
        available(availability,offset,[window(day+"T08:00",day+"T12:00")])
    await post(client,"/api/availability/"+WEEK,availability)
    base = (await post(client,f"/api/baseline/weeks/{WEEK}/proposals",{
        "request_id":"base","expected_revision":None,"expected_baseline":None,"snapshot_id":snapshot["id"],
        "actor":"Fixture runner","reason":"Fixture target only","manual_target_m":target,"manual_target_reason":"W2 arithmetic, not a recommendation"}))["record"]
    plan = (await post(client,PLAN+"/events",{"action":"APPROVE_TARGET","request_id":"approve","expected_revision":base["planner_revision_id"],
        "candidate_id":base["candidate_id"],"option_id":"manual","confirm":True,"actor":"Fixture runner","reason":"Explicit synthetic approval"}))["record"] if approve else (await client.get(PLAN)).json()["current"]
    def piece(key,kind,m,**extra):
        return block(key,kind,m,pace=None if missing_pace else pace(low="300",high="300"),**extra)
    definitions = [
        ("long","LONG_RUN","LONG_RUN","2026-11-23",[piece("easy","EASY_VOLUME",28000,min_m=20000,max_m=40000,allow_split=False)]),
        ("quality","TEMPO_THRESHOLD","PRIMARY_QUALITY","2026-11-25",[piece("wu","WARM_UP",5000),piece("tempo","WORK",6000,protected=True),piece("cd","COOL_DOWN",16000,min_m=1000,max_m=40000,allow_split=True)]),
        ("easy","EASY_AEROBIC","EASY","2026-11-29",[piece("easy","EASY_VOLUME",25000,min_m=1,max_m=60000,allow_split=True)])]
    choices = []
    saved = []
    for key, primary, role, day, blocks in definitions:
        template = (await post(client,"/api/workout-templates/"+key,template_input(request_id="template-"+key,
            name=key,primary=primary,role=role,blocks=blocks,tags=["MARATHON_SPECIFIC"] if key=="long" else [])))["record"]
        choices.append({"template_id":key,"template_version_id":template["version_id"],"dates":[day]})
        saved.append(template)
    return plan,choices,snapshot,saved


def submission(plan, choices, **extra):
    return {"request_id":"candidate-1","expected_revision":plan["version_id"],"expected_candidates":None,
            "actor":"Fixture runner","reason":"Inspect exact source and dose","phase":"BUILD","adaptation_objective":"Synthetic endurance arithmetic",
            "long_run":policy(),"templates":choices,**extra}


async def test_normal_fit_to_w2_candidates_exact_scores_and_replay(history):
    async with server() as client:
        plan, choices, snapshot, templates = await seed(client)
        raw = submission(plan,choices)
        response = await post(client,BASE+"/proposals",raw)
        record = response["record"]; result=record["result"]
        assert result["target_m"] == result["original_approved_m"] == 80000
        assert result["selected_total_m"] == 80000 and result["unallocated_m"] == 0
        assert [(r["role"],r["distance_m"]) for r in result["selected"]] == [("LONG_RUN",28000),("PRIMARY_QUALITY",27000),("EASY",25000)]
        long,quality,easy = result["selected"]
        assert quality["accounting"]["work_m"] == 6000 and quality["accounting"]["easy_m"] == 21000
        assert long["primary"] == "LONG_RUN" and long["tags"] == ["MARATHON_SPECIFIC"]
        assert long["observed_classification"] == "UNKNOWN"
        assert result["recent_long_runs"][WEEK]["selected"]["activity_id"] == 2
        assert result["l30_by_date"][WEEK]["denominator_m"] == "24000.0"
        assert long["exposure"]["warning"] == "SESSION_DISTANCE_REVIEW"
        assert Fraction(Decimal(long["exposure"]["ratio"])) > Fraction(11,10)
        # Independent exact-rational oracle, deliberately asymmetric coefficients.
        score = abs(Fraction(28000,80000)-Fraction(3,10))/Fraction(1,10) + 2*abs(Fraction(28000,21000)-1)
        score += Fraction(1,4)*(Fraction(8400,10000)**2)/2 + 3*(Fraction(28000,24000)-Fraction(11,10))**2/Fraction(1,5)
        actual = long["score"]["total"]
        assert Fraction(int(actual["numerator"]),int(actual["denominator"])) == score
        assert result["long_run_alternative"]["distance_m"] == 28100
        # Future unobserved days are not an authoritative complete L30 census.
        assert quality["exposure"]["status"] == easy["exposure"]["status"] == "INCOMPLETE_HISTORY"
        assert quality["exposure"]["ratio"] is None
        assert result["intensity"]["status"] == "ZONE_UNVERIFIED"
        assert (await client.get(PLAN)).json()["current"] == plan
        assert (await post(client,BASE+"/proposals",raw))["record"] == record
        assert (await client.get(BASE+"/versions/"+record["version_id"]+"/replay")).json()["status"] == "IDENTICAL"
        page = await client.get("/workout-candidates?week="+WEEK)
        assert page.status_code == 200,page.text
        assert "Work blocks: 6,000 m" in page.text and "28000" in page.text


async def test_all_session_exposure_and_immutable_selectable_alternative(history):
    async with server() as client:
        plan,choices,_,_ = await seed(client)
        for c in choices:
            c["dates"] = [WEEK]
        raw = submission(plan,choices)
        first = (await post(client,BASE+"/proposals",raw))["record"]
        exposures = [r["exposure"] for r in first["result"]["selected"]]
        assert [r["warning"] for r in exposures] == ["SESSION_DISTANCE_REVIEW","SESSION_DISTANCE_REVIEW","NO_THRESHOLD_EXCEEDANCE_NOT_CLEARANCE"]
        for row, distance in zip(exposures,(28000,27000,25000)):
            assert abs(Fraction(Decimal(row["ratio"]))-Fraction(distance,24000)) < Fraction(1,10**100)
        alternative = first["result"]["long_run_alternative"]
        updated = (await post(client,BASE+"/proposals",{**raw,"request_id":"choose-alternative","expected_candidates":first["version_id"],
            "choices":{"LONG_RUN":alternative["option_id"]},"note":"Select an explicit ranked alternative"}))["record"]
        assert [r["distance_m"] for r in updated["result"]["selected"]] == [28100,27000,24900]
        assert updated["result"]["long_run_alternative"]["option_id"] != alternative["option_id"]
        assert updated["result"]["scheduling_status"] == "JOINT_PLACEMENT_UNVALIDATED"
        assert (await client.get(PLAN)).json()["current"] == plan
        assert (await client.get(BASE+"/versions/"+first["version_id"])).json()==first
        assert (await client.get(BASE+"/versions/"+first["version_id"]+"/replay")).json()["status"]=="IDENTICAL"


@pytest.mark.parametrize("scenario",["unapproved","incomplete","pace","configuration","phase","zero"])
async def test_missing_evidence_and_zero_target_never_create_approval_or_clearance(history,scenario):
    async with server() as client:
        plan,choices,_,_ = await seed(client,census=scenario!="incomplete",missing_pace=scenario=="pace",approve=scenario!="unapproved",target=0 if scenario=="zero" else 80000)
        raw=submission(plan,choices)
        if scenario=="configuration": raw["long_run"]=None
        if scenario=="phase": raw["phase"]="UNKNOWN"
        result=(await post(client,BASE+"/proposals",raw))["record"]["result"]
        assert result["activation_status"]=="BLOCKED"
        assert (await client.get(PLAN)).json()["current"]==plan
        expected={"unapproved":"APPROVED_TARGET_MISSING","incomplete":"COMPLETED_DISTANCE_UNKNOWN","configuration":"LONG_RUN_SCORING_POLICY_MISSING","phase":"PHASE_OR_OBJECTIVE_MISSING"}
        if scenario in expected: assert expected[scenario] in result["reasons"]
        if scenario in {"unapproved","incomplete","pace","zero"}: assert result["selected"]==[]
        if scenario=="pace":
            assert result["status"]=="REVIEW" and any(r["reason"]=="MISSING_PACE_EVIDENCE" for r in result["rejected"])


async def test_exact_fractional_config_budget_failure_and_target_overage(history):
    from test_fit_import import upload
    async with server() as client:
        plan,choices,_,_ = await seed(client,target=80001)
        config=policy(fraction_reference="0.3000000000000000000000000000000000000001")
        raw=submission(plan,choices,long_run=config)
        first=(await post(client,BASE+"/proposals",raw))["record"]
        assert first["result"]["selected_total_m"]==80001
        assert first["result"]["selected"][-1]["distance_m"]==25001
        assert first["configuration"]["long_run"]["fraction_reference"]==config["fraction_reference"]
        limited=(await post(client,BASE+"/proposals",{**raw,"request_id":"bounded","expected_candidates":first["version_id"],"candidate_budget":1}))["record"]
        assert limited["result"]["reasons"]==["CANDIDATE_BUDGET_EXCEEDED"] and limited["result"]["selected"]==[]
        assert (await client.get(BASE+"/versions/"+limited["version_id"]+"/replay")).json()["status"]=="IDENTICAL"
        # A later current-week source changes only the new planner revision.
        start=convert_datetime_to_timestamp(datetime.fromisoformat("2026-11-23T01:00:00+00:00"))
        await ingest(client,("overage.fit",steady(3,distance=85000,elapsed=18000,start=start)))
        later="2026-11-23T12:00:00Z"
        claim=coverage(source_id="overage-start",basis="START",lower_utc=T,upper_utc=later,upper_inclusive=True,observed_through=later,reported_at=later)
        assert (await client.post("/api/workload/import",files={"file":("new-census.json",json.dumps(claim))})).status_code==200
        snap=await post(client,"/api/snapshots",{"as_of":later,"mode":"EVENT_TIME_RECONSTRUCTION"})
        newer=(await post(client,PLAN+"/events",{"action":"REFRESH","snapshot_id":snap["id"],"request_id":"refresh","expected_revision":plan["version_id"],"actor":"Fixture","reason":"New completed actual"}))["record"]
        over=(await post(client,BASE+"/proposals",{**raw,"expected_revision":newer["version_id"],"expected_candidates":limited["version_id"],"request_id":"overage"}))["record"]
        assert over["result"]["overage_m"]==4999 and over["result"]["remaining_m"]==0 and over["result"]["selected"]==[]
        assert (await client.get(BASE+"/versions/"+first["version_id"])).json()==first


async def test_stale_versions_conflicting_keys_and_atomic_failure_leave_history_unchanged(history):
    async with server() as client:
        plan,choices,_,_ = await seed(client)
        raw=submission(plan,choices)
        first=(await post(client,BASE+"/proposals",raw))["record"]
        state=(await client.get(BASE)).json()
        bad=[{**raw,"request_id":"stale"},{**raw,"note":"Different request content"},
             {**raw,"request_id":"plan-stale","expected_candidates":first["version_id"],"expected_revision":"0"*64}]
        for value in bad:
            assert (await client.post(BASE+"/proposals",json=value)).status_code==409
            assert (await client.get(BASE)).json()==state
        invalid={**raw,"request_id":"invalid-choice","expected_candidates":first["version_id"],"choices":{"LONG_RUN":"0"*64}}
        assert (await client.post(BASE+"/proposals",json=invalid)).status_code==422
        assert (await client.get(BASE)).json()==state
        # An older idempotency key returns its original version, even after edits.
        changed=(await post(client,BASE+"/proposals",{**raw,"request_id":"edit","expected_candidates":first["version_id"],"note":"New note"}))["record"]
        assert (await post(client,BASE+"/proposals",raw))["record"]==first
        assert changed["result"]==first["result"] and changed["previous_id"]==first["version_id"]


@pytest.mark.parametrize("change",[
    {"minimum_m":28001},{"maximum_m":27900},{"fraction_reference":"NaN"},{"fraction_reference":"0"},
    {"fraction_reference":"1.01"},{"duration_reference_s":"0"},{"duration_pressure_power":3},
    {"recent_lookback_days":True},{"weights":{"fraction":"0","history":"0","time":"0","spike":"0"}},
    {"normalization":{"fraction":"0","history":"1","time":"1","spike":"1"}}])
async def test_invalid_policy_does_not_create_records(history,change):
    async with server() as client:
        raw=submission({"version_id":"0"*64},[],long_run=policy(**change))
        assert (await client.post(BASE+"/proposals",json=raw)).status_code==422
        assert (await client.get(BASE)).json()["current"] is None


async def test_empty_page_and_json_failures_remain_read_only(history,tmp_path):
    path=tmp_path/"runs.sqlite3"
    async with server() as client:
        assert (await client.get("/workout-candidates?week="+WEEK)).status_code==200
        assert (await client.get(BASE)).json()["current"] is None
        for body in (b'{"phase":"BUILD","phase":"HOLD"}',b'{"phase":NaN}',b'[]'):
            assert (await client.post(BASE+"/proposals",content=body)).status_code==422
        assert (await client.post(BASE+"/proposals",content=b' '*((512*1024)+1))).status_code==413
        assert (await client.post(BASE+"/proposals",json={},headers={"Origin":"https://elsewhere.invalid"})).status_code==403
        assert (await client.get(BASE+"/versions/"+"0"*64)).status_code==404
        assert (await client.get(BASE+"/versions/"+"0"*64+"/replay")).status_code==404
    assert not path.exists()


async def refresh(client, plan, snapshot, key):
    return (await post(client,PLAN+"/events",{"action":"REFRESH","request_id":key,"expected_revision":plan["version_id"],
        "snapshot_id":snapshot["id"],"actor":"Fixture","reason":"Review changed source inputs"}))["record"]


async def test_london_end_date_boundaries_and_later_classification_do_not_rewrite_snapshot(history):
    async with server() as client:
        plan,choices,old_snapshot,_=await seed(client)
        first=(await post(client,BASE+"/proposals",submission(plan,choices)))["record"]
        # The lower London midnight is 23:00 UTC before the DST change.
        fixtures=[("before-lower","2026-10-23T21:30:00+00:00",1800,70000),
                  ("at-lower","2026-10-23T22:30:00+00:00",1800,40000),
                  ("at-upper","2026-11-22T23:30:00+00:00",1800,60000),
                  ("future","2026-11-23T01:00:00+00:00",1800,90000)]
        await ingest(client,*[(name+".fit",steady(i+10,distance=distance,elapsed=elapsed,start=convert_datetime_to_timestamp(datetime.fromisoformat(start))))
                              for i,(name,start,elapsed,distance) in enumerate(fixtures)])
        label=(await client.get("/api/activities/2/workout")).json()
        await post(client,"/api/activities/2/workout",label_choice(label,primary="RECOVERY_EASY"))
        snapshot=await post(client,"/api/snapshots",{"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})
        newer=await refresh(client,plan,snapshot,"changed-history")
        record=(await post(client,BASE+"/proposals",submission(newer,choices,request_id="late",expected_candidates=first["version_id"])))["record"]
        l30=record["result"]["l30_by_date"][WEEK]
        assert l30["bounds"]["lower_utc"]=="2026-10-23T23:00:00.000000+00:00"
        assert l30["bounds"]["upper_utc"]=="2026-11-23T00:00:00.000000+00:00"
        assert {r["activity_id"] for r in l30["sources"]}=={1,2,4}
        assert l30["denominator_m"]=="40000.0"
        assert record["result"]["recent_long_runs"][WEEK]["selected"] is None
        assert record["result"]["observed_classification"]["2"]["effective"]=="RECOVERY_EASY"
        assert first["result"]["observed_classification"]["2"]["effective"]=="LONG_RUN"
        assert (await client.get(BASE+"/versions/"+first["version_id"]+"/replay")).json()["status"]=="IDENTICAL"
        assert (await client.get("/api/snapshots/"+old_snapshot["id"]+"/replay")).json()["status"]=="IDENTICAL"
        as_known=await post(client,"/api/snapshots",{"as_of":T,"mode":"AS_KNOWN"})
        prior=await refresh(client,newer,as_known,"prior-knowledge")
        historical=(await post(client,BASE+"/proposals",submission(prior,choices,request_id="as-known",expected_candidates=record["version_id"])))["record"]
        assert historical["result"]["l30_by_date"][WEEK]["sources"]==[]
        assert historical["result"]["l30_by_date"][WEEK]["status"]=="INCOMPLETE_HISTORY"


async def test_calibrated_time_distribution_and_unmapped_five_zone_remain_distinct(history):
    async with server() as client:
        plan,choices,_,templates=await seed(client)
        for template,choice in zip(templates,choices):
            blocks=deepcopy(template["blocks"])
            for b in blocks:
                b["zone"]={"method":"Explicit synthetic three-zone","band":"mid" if b["kind"]=="WORK" else "low","calibration":"fixture-calibration-v1"}
            saved=(await post(client,"/api/workout-templates/"+template["template_id"],template_input(
                request_id="zones-"+template["template_id"],expected_revision=template["version_id"],name=template["name"],
                primary=template["primary"],role=template["role"],tags=template["tags"],blocks=blocks)))["record"]
            choice["template_version_id"]=saved["version_id"]
        model={"name":"Synthetic calibrated three-zone","source_ref":"fixture:calibration-01","evidence_known_at":"2026-11-20T00:00:00Z",
               "mappings":[{"method":"Explicit synthetic three-zone","calibration":"fixture-calibration-v1","band":band,"research_band":band} for band in ("low","mid")]}
        first=(await post(client,BASE+"/proposals",submission(plan,choices,intensity_model=model)))["record"]
        i=first["result"]["intensity"]
        assert i["status"]=="CALIBRATED_TIME_BOUNDS"
        assert i["time_seconds"]=={"low":{"lower":"22200","upper":"22200"},"mid":{"lower":"1800","upper":"1800"},"high":{"lower":"0","upper":"0"}}
        assert i["low_time_share"]=={"lower":"0.925","upper":"0.925"} and i["pyramidal_order_established"] is True
        assert i["preference"]["authority"]=="SOFT_PROVISIONAL"
        # Matching names without the exact calibration are never auto-mapped.
        unverified=deepcopy(model);unverified["mappings"][0]["method"]="Garmin five zones"
        record=(await post(client,BASE+"/proposals",submission(plan,choices,request_id="unmapped",expected_candidates=first["version_id"],intensity_model=unverified)))["record"]
        assert record["result"]["intensity"]["status"]=="ZONE_UNVERIFIED"
        assert record["result"]["intensity"]["low_time_share"] is None
        assert (await client.get(PLAN)).json()["current"]==plan


async def test_second_quality_needs_readiness_spacing_and_moves_to_supported_date(history):
    from test_context import enter
    from test_readiness import scale, policy as readiness_policy, preweek
    async with server() as client:
        plan,choices,_,_=await seed(client)
        template=(await post(client,"/api/workout-templates/second",template_input(request_id="second-template",primary="FASTER_INTERVALS",role="SECOND_QUALITY",
            blocks=[block("wu","WARM_UP",1000,pace=pace()),block("one","WORK",1000,protected=True,pace=pace(),rest_after_s="90.125"),
                    block("jog","ACTIVE_RECOVERY",500,pace=pace()),block("two","WORK",1000,protected=True,pace=pace()),
                    block("cd","COOL_DOWN",1500,pace=pace())],tags=["BENCHMARK_TAG"])))["record"]
        choices.append({"template_id":"second","template_version_id":template["version_id"],"dates":[WEEK,"2026-11-29"]})
        raw=submission(plan,choices,second_quality_min_spacing_s="86400")
        first=(await post(client,BASE+"/proposals",raw))["record"]
        assert first["result"]["conditional_quality"]["status"]=="OMITTED_FOR_REVIEW"
        assert "READINESS_NOT_SUPPORTED" in first["result"]["conditional_quality"]["reasons"]
        await scale(client);await readiness_policy(client)
        await enter(client,preweek(week=WEEK,reported_at="2026-11-22T12:00:00Z"))
        snap=await post(client,"/api/snapshots",{"as_of":T,"mode":"EVENT_TIME_RECONSTRUCTION"})
        newer=await refresh(client,plan,snap,"readiness-refresh")
        record=(await post(client,BASE+"/proposals",{**raw,"request_id":"supported-second","expected_revision":newer["version_id"],
            "expected_candidates":first["version_id"],"readiness_policy_version":"fixture-readiness-v1"}))["record"]
        q=record["result"]["conditional_quality"]
        assert q["status"]=="CONDITIONALLY_INCLUDED" and q["selected_date"]=="2026-11-29"
        second=next(s for s in record["result"]["selected"] if s["role"]=="SECOND_QUALITY")
        assert second["primary"]=="FASTER_INTERVALS" and second["benchmark"]["tagged"]
        assert second["benchmark"]["maximality"]=="UNESTABLISHED"
        assert second["accounting"]["work_m"]==2000 and second["accounting"]["rest_s"]=="90.125"
        assert [b["block_id"] for b in second["accounting"]["blocks"]]==["wu","one","jog","two","cd"]
        assert record["result"]["selected_total_m"]==80000
        assert record["result"]["activation_status"]=="BLOCKED"  # Shared Sunday still needs joint scheduling.
        assert (await client.get(BASE+"/versions/"+first["version_id"]+"/replay")).json()["status"]=="IDENTICAL"


async def test_time_conflict_preserves_target_and_zero_denominator_is_not_clearance(history):
    async with server() as client:
        plan,choices,snapshot,templates=await seed(client)
        raw=submission(plan,choices,long_run=policy(minimum_m=50000,maximum_m=50100))
        conflict=(await post(client,BASE+"/proposals",raw))["record"]
        assert conflict["result"]["status"]=="CONFLICT" and conflict["result"]["target_m"]==80000
        assert any(r["reason"]=="TEMPLATE_DISTANCE_BOUNDS" for r in conflict["result"]["rejected"])
        no_time=deepcopy(choices);no_time[0]["dates"]=["2026-11-24"]
        limited=(await post(client,BASE+"/proposals",submission(plan,no_time,request_id="closed-day",expected_candidates=conflict["version_id"])))["record"]
        assert limited["result"]["status"]=="CONFLICT" and limited["result"]["target_m"]==80000
        # A G3 complete empty END census has no positive denominator.
        # Use an earlier snapshot while all runs remain after its event cutoff.
        old=await post(client,"/api/snapshots",{"as_of":"2026-11-01T00:00:00Z","mode":"EVENT_TIME_RECONSTRUCTION"})
        # Date calculation uses only frozen sources; a unit call isolates the
        # no-positive-denominator case without inventing a different plan.
        import planner_snapshot
        import workout_candidates
        with client._transport.app.state.store.history() as db:
            accepted=planner_snapshot.accepted(db,old["id"],availability.now())
        empty=workout_candidates.date_history(accepted,"2026-11-01")
        assert empty["status"]=="NOT_CALCULABLE" and empty["denominator_m"] is None
        assert workout_candidates.exposure(30000,empty)["ratio"] is None


async def test_scheduler_handoff_checks_current_plan_and_frozen_date_evidence(history):
    import planner
    import workout_candidates
    async with server() as client:
        plan,choices,snapshot,_=await seed(client)
        first=(await post(client,BASE+"/proposals",submission(plan,choices)))["record"]
        store=client._transport.app.state.store
        with store.history() as db:
            handoff=workout_candidates.handoff_in_db(db,WEEK,first["version_id"],plan["version_id"])
            assert handoff["record"]==first
            assert handoff["inputs"]["snapshot"]["header"]["id"]==snapshot["id"]
        date_api=BASE+"/versions/"+first["version_id"]+"/dates/"
        current=(await client.get(date_api+WEEK)).json()
        assert current["history"]==first["result"]["l30_by_date"][WEEK]
        assert (await client.get(date_api+"2026-11-30")).status_code==422
        before=(await client.get(PLAN)).json()
        newer=await refresh(client,plan,snapshot,"new-plan-revision")
        assert (await client.get(BASE)).json()["current_plan_matches"] is False
        with store.history() as db:
            with pytest.raises(planner.Conflict):
                workout_candidates.handoff_in_db(db,WEEK,first["version_id"],newer["version_id"])
        assert (await client.get(date_api+WEEK)).json()==current
        assert first["handoff"]["activation_authority"] is False
        assert before["current"]==plan


async def test_two_process_retry_competition_rollback_and_restart(history,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import httpx
    import sqlite3
    from test_health import serve_database
    async with server() as client:
        plan,choices,_,_=await seed(client)
        raw=submission(plan,choices)
    path=tmp_path/"runs.sqlite3"
    with serve_database(path) as port1,serve_database(path) as port2:
        urls=[f"http://127.0.0.1:{port}{BASE}/proposals" for port in (port1,port2)]
        def send(args):
            return httpx.post(args[0],json=args[1],timeout=30)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=list(pool.map(send,[(u,raw) for u in urls]))
        assert [r.status_code for r in replies]==[200,200]
        assert sorted(r.json()["replayed"] for r in replies)==[False,True]
        first=replies[0].json()["record"]
        assert replies[1].json()["record"]==first
        variants=[{**raw,"request_id":"edit-"+str(i),"expected_candidates":first["version_id"],"note":"Editor "+str(i)} for i in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=list(pool.map(send,zip(urls,variants)))
        assert sorted(r.status_code for r in replies)==[200,409]
        winner=next(r.json()["record"] for r in replies if r.status_code==200)
        # Force a real SQLite append failure after the full calculation. No
        # partial decision or request receipt can survive it.
        with sqlite3.connect(path) as db:
            db.execute("CREATE TRIGGER reject_candidate BEFORE INSERT ON workout_candidate_versions BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        retry={**raw,"request_id":"failed-then-retry","expected_candidates":winner["version_id"]}
        failed=httpx.post(urls[0],json=retry,timeout=30)
        assert failed.status_code==503,failed.text
        assert httpx.get(urls[1].removesuffix("/proposals")).json()["current"]==winner
        with sqlite3.connect(path) as db:
            db.execute("DROP TRIGGER reject_candidate")
        recovered=httpx.post(urls[1],json=retry,timeout=30)
        assert recovered.status_code==200,recovered.text
        last=recovered.json()["record"]
    with serve_database(path) as port:
        base=f"http://127.0.0.1:{port}"
        assert httpx.post(base+BASE+"/proposals",json=raw,timeout=30).json()["record"]==first
        assert httpx.get(base+BASE).json()["current"]==last
        assert httpx.get(base+BASE+"/versions/"+first["version_id"]+"/replay").json()["status"]=="IDENTICAL"
        assert httpx.get(base+PLAN).json()["current"]==plan


async def test_oversized_long_run_exposes_share_and_duration_without_changing_target(history):
    async with server() as client:
        plan,choices,_,_=await seed(client,target=20000)
        record=(await post(client,BASE+"/proposals",submission(plan,choices,long_run=policy(minimum_m=30000,maximum_m=30000))))["record"]
        result=record["result"]
        rejected=next(o for o in result["rejected"] if o["role"]=="LONG_RUN")
        assert rejected["reason"]=="EXCEEDS_REMAINING"
        assert rejected["weekly_share"]=="1.5" and rejected["accounting"]["duration_upper_s"]=="9000.000"
        assert result["status"]=="CONFLICT" and result["target_m"]==20000
        html=(await client.get("/workout-candidates?week="+WEEK)).text
        assert "150.00%" in html and "9000.000" in html
        assert (await client.get(PLAN)).json()["current"]==plan


async def test_automatic_input_refresh_invalidates_handoff_without_rewriting_candidates(history):
    import planner
    import workout_candidates
    from test_planner_refresh import process
    async with server() as client:
        plan,choices,_,_=await seed(client)
        first=(await post(client,BASE+"/proposals",submission(plan,choices)))["record"]
        old_calendar=(await client.get("/api/availability/"+WEEK)).json()["current"]
        changed=week_input(WEEK,request_id="changed-calendar",expected_revision=old_calendar["version_id"])
        for offset in (0,2,6):
            day=changed["days"][offset]["date"]
            available(changed,offset,[window(day+"T08:00",day+"T10:00")])
        await post(client,"/api/availability/"+WEEK,changed)
        await process(client)
        current=(await client.get(PLAN)).json()["current"]
        assert current["version_id"]!=plan["version_id"]
        assert current["active_approved_m"]==current["original_approved_m"]==80000
        state=(await client.get(BASE)).json()
        assert state["current"]==first and state["current_plan_matches"] is False
        with client._transport.app.state.store.history() as db:
            with pytest.raises(planner.Conflict):
                workout_candidates.handoff_in_db(db,WEEK,first["version_id"],current["version_id"])
        assert (await client.get(BASE+"/versions/"+first["version_id"]+"/replay")).json()["status"]=="IDENTICAL"
        reviewed=(await post(client,BASE+"/proposals",submission(current,choices,request_id="review-updated-calendar",expected_candidates=first["version_id"])))["record"]
        assert reviewed["plan_revision_id"]==current["version_id"]
        assert reviewed["source_versions"]["availability"]==current["source_versions"]["availability"]
        assert (await client.get(PLAN)).json()["current"]==current


async def test_easy_residual_fits_short_window_even_when_original_template_does_not(history):
    async with server() as client:
        plan,choices,snapshot,_=await seed(client,target=60000)
        first=(await post(client,BASE+"/proposals",submission(plan,choices)))["record"]
        assert [o["distance_m"] for o in first["result"]["selected"]]==[28000,27000,5000]
        calendar=(await client.get("/api/availability/"+WEEK)).json()["current"]
        changed=week_input(WEEK,request_id="short-easy-window",expected_revision=calendar["version_id"])
        for offset in (0,2,6):
            day=changed["days"][offset]["date"]
            available(changed,offset,[window(day+"T08:00",day+("T09:00" if offset==6 else "T12:00"))])
        await post(client,"/api/availability/"+WEEK,changed)
        revised=await refresh(client,plan,snapshot,"short-window-plan")
        record=(await post(client,BASE+"/proposals",submission(revised,choices,request_id="short-window-candidate",expected_candidates=first["version_id"])))["record"]
        result=record["result"]
        assert result["selected_total_m"]==60000 and result["unallocated_m"]==0
        easy=next(o for o in result["selected"] if o["role"]=="EASY")
        assert easy["distance_m"]==5000 and Decimal(easy["accounting"]["duration_upper_s"])==1500
        assert easy["date"]=="2026-11-29" and easy["time_fit"]["end_utc"]=="2026-11-29T08:25:00+00:00"
        assert [o["option_id"] for o in result["alternatives"]["EASY"]]==[easy["option_id"]]
        quality=next(o for o in result["selected"] if o["role"]=="PRIMARY_QUALITY")
        assert quality["accounting"]["work_m"]==6000 and quality["distances_m"]["tempo"]==6000
        assert (await client.get(PLAN)).json()["current"]==revised
        assert (await client.get(BASE+"/versions/"+first["version_id"])).json()==first
        assert (await client.get(BASE+"/versions/"+first["version_id"]+"/replay")).json()["status"]=="IDENTICAL"


async def test_explicit_easy_date_never_silently_moves_when_residual_stops_fitting(history):
    async with server() as client:
        plan,choices,snapshot,_=await seed(client,target=100000)
        choices[-1]["dates"]=["2026-11-25","2026-11-29"]
        first=(await post(client,BASE+"/proposals",submission(plan,choices)))["record"]
        sunday=next(o for o in first["result"]["alternatives"]["EASY"] if o["date"]=="2026-11-29")
        calendar=(await client.get("/api/availability/"+WEEK)).json()["current"]
        changed=week_input(WEEK,request_id="shorten-chosen-date",expected_revision=calendar["version_id"])
        for offset in (0,2,6):
            day=changed["days"][offset]["date"]
            available(changed,offset,[window(day+"T08:00",day+("T11:00" if offset==6 else "T12:00"))])
        await post(client,"/api/availability/"+WEEK,changed)
        revised=await refresh(client,plan,snapshot,"easy-choice-plan")
        raw={**submission(revised,choices,request_id="chosen-easy",expected_candidates=first["version_id"]),"choices":{"EASY":sunday["option_id"]}}
        rejected=await client.post(BASE+"/proposals",json=raw)
        assert rejected.status_code==422,{"status":rejected.status_code,"detail":rejected.json().get("detail")}
        assert (await client.get(BASE)).json()["current"]==first
        record=(await post(client,BASE+"/proposals",{**raw,"request_id":"clear-unavailable-easy","choices":{}}))["record"]
        alternatives=record["result"]["alternatives"]["EASY"]
        assert [(o["date"],o["distance_m"]) for o in alternatives]==[("2026-11-25",45000)]
        chosen=(await post(client,BASE+"/proposals",{**raw,"request_id":"choose-available-easy","expected_candidates":record["version_id"],"choices":{"EASY":alternatives[0]["option_id"]}}))["record"]
        selected=next(o for o in chosen["result"]["selected"] if o["role"]=="EASY")
        assert selected["option_id"]==chosen["submitted"]["choices"]["EASY"]==alternatives[0]["option_id"]
        assert chosen["result"]["selected_total_m"]==100000
        assert (await client.get(PLAN)).json()["current"]==revised
