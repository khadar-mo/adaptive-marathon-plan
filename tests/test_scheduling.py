"""Public P4 ingress and exact integer scheduling regression oracles."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

import app
import planner_refresh
import scheduling
import schedule_solver
import workout_templates
from test_availability import available, submission as week_input, window
from test_workout_templates import block, pace, submission as template_input
from test_imports import history, server
from test_workout_candidates import seed, submission, post, WEEK, BASE as CANDIDATES, PLAN

pytestmark=pytest.mark.anyio
BASE=f"/api/scheduling/weeks/{WEEK}"


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.fixture(autouse=True)
def controlled_refresh(monkeypatch):
    run=planner_refresh.run
    monkeypatch.setattr(planner_refresh,"run",lambda store:run(store,interval=3600))


def config(**changes):
    return {"weights":{"concentration":"0","spike":"0","hard_adjacency":"0","strength_adjacency":"0","moved":"1"},
        "minimum_session_spacing_s":"0","quality_spacing_s":"0","strength_spacing_s":"0",**changes}


def request(plan,candidate,**changes):
    return {"request_id":"schedule-1","expected_revision":plan["version_id"],"expected_schedule":None,
        "candidates_version":candidate["version_id"],"actor":"Synthetic runner","reason":"Test exact allocation",
        "config":config(),**changes}


async def setup(client,**seed_changes):
    plan,choices,snapshot,templates=await seed(client,**seed_changes)
    candidate=(await post(client,CANDIDATES+"/proposals",submission(plan,choices)))["record"]
    return plan,candidate,templates


@pytest.mark.parametrize("target",[80000,80001])
async def test_w2_exact_public_allocation_and_replay(history,target):
    async with server() as client:
        plan,candidate,templates=await setup(client,target=target)
        raw=request(plan,candidate)
        first=(await post(client,BASE+"/reallocate",raw))["record"]
        r=first["result"]
        assert r["status"]=="FEASIBLE",r
        assert r["target_m"]==r["future_m"]==target
        assert sorted(s["distance_m"] for s in r["sessions"])==[25000+target-80000,27000,28000]
        assert next(s for s in r["sessions"] if s["role"]=="PRIMARY_QUALITY")["accounting"]["work_m"]==6000
        assert r["fixed_calendar_check"]["status"]=="FEASIBLE"
        saved=(await client.get(PLAN)).json()["current"]
        assert saved["active_approved_m"]==target and saved["planned_remaining_m"]==target
        assert saved["activation_status"]=="BLOCKED"
        assert (await post(client,BASE+"/reallocate",raw))["record"]==first
        assert (await client.get(BASE+"/versions/"+first["version_id"]+"/replay")).json()["status"]=="IDENTICAL"
        assert (await client.get(PLAN+"/versions/"+saved["version_id"]+"/replay")).json()["status"]=="IDENTICAL"
        assert (await client.get(PLAN+"/versions/"+plan["version_id"])).json()==plan
        assert (await client.get("/scheduling?week="+WEEK)).status_code==200


async def test_missing_pace_and_zero_budget_are_not_impossibility(history):
    async with server() as client:
        plan,candidate,_=await setup(client,missing_pace=True)
        r=(await post(client,BASE+"/reallocate",request(plan,candidate)))["record"]["result"]
        assert r["status"]=="FEASIBILITY_UNCERTAIN"
        assert r["capacity"]["status"]=="UNKNOWN"
        assert r["future_m"]==0 and r["target_m"]==80000


async def frozen_case(client,**changes):
    plan,candidate,templates=await setup(client,**changes)
    saved=(await post(client,BASE+"/reallocate",request(plan,candidate)))["record"]
    with app.app.state.store.history() as db:
        facts=json.loads(db.execute("SELECT inputs FROM scheduling_versions WHERE id=?",(saved["version_id"],)).fetchone()[0])
    return facts,saved


async def test_frozen_exact_bound_budget_and_determinism(history):
    async with server() as client:
        facts,saved=await frozen_case(client)
        cfg=saved["submitted"]["config"]
        assert schedule_solver.solve(facts,cfg)==schedule_solver.solve(deepcopy(facts),deepcopy(cfg))
        exhausted=schedule_solver.solve(facts,{**cfg,"search_budget":0})
        assert exhausted["status"]=="FEASIBILITY_UNCERTAIN" and exhausted["search"]["exhausted"]
        incumbents=[schedule_solver.solve(facts,{**cfg,"search_budget":n}) for n in range(2,12)]
        assert any(r["status"]=="FEASIBLE" and r["search"]["exhausted"] and r["future_m"]==80000 for r in incumbents)
        # Independent upper bound: duplicate/overlapping source intervals add no
        # time. 3,000 exact seconds at >= .3 s/m allow at most 10,000 metres.
        facts["calendar"]["free_intervals"]=[{"start_utc":"2026-11-23T08:00:00Z","end_utc":"2026-11-23T08:30:00Z"},
            {"start_utc":"2026-11-23T08:20:00Z","end_utc":"2026-11-23T08:50:00Z"}]*2
        bound=schedule_solver.solve(facts,cfg)
        assert bound["status"]=="IMPOSSIBLE" and bound["capacity"]["upper_m"]==10000
        assert bound["capacity"]["deficit_at_least_m"]==70000


async def test_conservative_failure_is_not_fastest_bound_proof(history):
    async with server() as client:
        facts,saved=await frozen_case(client)
        for t in facts["workouts"]["templates"]:
            for b in t["blocks"]: b["pace"]["lower"]="100"
        facts["calendar"]["free_intervals"]=[{"start_utc":"2026-11-23T08:00:00Z","end_utc":"2026-11-23T11:00:00Z"}]
        r=schedule_solver.solve(facts,saved["submitted"]["config"])
        assert r["capacity"]["upper_m"]==108000
        assert r["status"]=="FEASIBILITY_UNCERTAIN"


async def small_case(client,target=10001,*,limit=2,split=False,seconds=1801):
    plan,_,snapshot,_=await seed(client,target=target)
    doc=week_input(WEEK,request_id="small-calendar")
    current=(await client.get("/api/availability/"+WEEK)).json()["current"]
    doc["expected_revision"]=current["version_id"]
    available(doc,0,[window(WEEK+"T08:00",WEEK+"T08:20"),window(WEEK+"T10:00",(datetime.fromisoformat(WEEK+"T10:00")+timedelta(seconds=seconds)).isoformat())],max_sessions=limit,doubles_allowed=limit>1)
    calendar=(await post(client,"/api/availability/"+WEEK,doc))["record"]
    plan=(await post(client,PLAN+"/events",{"action":"REFRESH","request_id":"small-refresh","expected_revision":plan["version_id"],
        "snapshot_id":snapshot["id"],"availability_version":calendar["version_id"],"actor":"Synthetic runner","reason":"Two real disconnected windows"}))["record"]
    choices=[]
    for key,lo,hi in (("a",2000,4000),("b",3000,6001)):
        temp=(await post(client,"/api/workout-templates/"+key,template_input(request_id="small-"+key,primary="EASY_AEROBIC",role="EASY",
            blocks=[block("easy","EASY_VOLUME",lo,min_m=lo,max_m=hi,allow_split=split,pace=pace(low="300",high="300"))])))["record"]
        choices.append({"template_id":key,"template_version_id":temp["version_id"],"dates":[WEEK]})
    candidate=(await post(client,CANDIDATES+"/proposals",submission(plan,choices,long_run=None)))["record"]
    return plan,candidate


@pytest.mark.parametrize(("target","limit","expected"),[(10001,2,"FEASIBLE"),(10002,2,"FEASIBILITY_UNCERTAIN"),(10001,1,"FEASIBILITY_UNCERTAIN")])
async def test_integer_intervals_disconnected_windows_and_explicit_doubles(history,target,limit,expected):
    async with server() as client:
        plan,candidate=await small_case(client,target,limit=limit)
        saved=(await post(client,BASE+"/reallocate",request(plan,candidate)))["record"]
        assert saved["result"]["status"]==expected
        if expected=="FEASIBLE":
            assert [s["distance_m"] for s in saved["result"]["sessions"]]==[4000,6001]
            assert saved["result"]["future_m"]==10001
            assert saved["result"]["score"]["lost_primary_objectives"]==[1,1]
            assert any(w["code"]=="PRIMARY_OBJECTIVE_LOST" for w in saved["result"]["warnings"])
            assert saved["result"]["lifecycle_status"]!="ACTIVE"


async def test_exact_round_once_and_fixed_start_never_borrow_other_date(history):
    async with server() as client:
        facts,saved=await frozen_case(client)
        template=deepcopy(facts["workouts"]["templates"][-1])
        template["blocks"]=[workout_templates.Block.model_validate(block(str(i),"EASY_VOLUME",1,pace=pace(low="300",high="300"),rest_after_s="0.2" if i==0 else "0")).model_dump(mode="json") for i in range(3)]
        assert schedule_solver.duration(template,3)==2  # 0.3+0.3+0.3+0.2=1.1, ceil once.
        cfg={**saved["submitted"]["config"],"fixed_starts":{"long":"2026-11-29T08:00:00Z"}}
        r=schedule_solver.solve(facts,cfg)
        # A Sunday fixed start cannot certify this Monday-only long-run choice.
        assert not any(s["role"]=="LONG_RUN" for s in r["sessions"])
        assert r["status"]!="FEASIBLE" or r["score"]["lost_primary_objectives"][0]==1


async def future_setup(client,*,target=80000,weeks_ahead=1):
    plan,choices,snapshot,templates=await seed(client,target=target)
    today=datetime.now(timezone.utc).astimezone(schedule_solver.LONDON).date()
    week=(today-timedelta(days=today.weekday())+timedelta(weeks=weeks_ahead)).isoformat()
    doc=week_input(week,request_id="future-calendar")
    for i in (0,2,6):
        d=doc["days"][i]["date"]; available(doc,i,[window(d+"T08:00",d+"T12:00")])
    await post(client,"/api/availability/"+week,doc)
    publication=await post(client,"/api/snapshots/refresh",{})
    snapshot_id=publication["snapshot_id"]
    path="/api/planner/weeks/"+week
    initial=(await post(client,path+"/events",{"action":"PROPOSE_TARGET","request_id":"future-target","expected_revision":None,
        "snapshot_id":snapshot_id,"actor":"Synthetic runner","reason":"Future exact target","cause_code":"BASELINE_INITIAL",
        "policy_version":"synthetic-manual-v1","options":[{"option_id":"exact","label":"Explicit target","target_m":target}],
        "evidence":[{"reference":"fixture","tier":"RUNNER_DECISION","explanation":"Test arithmetic"}]}))["record"]
    plan=(await post(client,path+"/events",{"action":"APPROVE_TARGET","request_id":"future-approve","expected_revision":initial["version_id"],
        "candidate_id":initial["proposal"]["candidate_id"],"option_id":"exact","confirm":True,"actor":"Synthetic runner","reason":"Explicit future target"}))["record"]
    shift=datetime.fromisoformat(week)-datetime.fromisoformat(WEEK)
    for c in choices: c["dates"]=[(datetime.fromisoformat(d)+shift).date().isoformat() for d in c["dates"]]
    candidate=(await post(client,"/api/workout-candidates/weeks/"+week+"/proposals",submission(plan,choices,request_id="future-choices")))["record"]
    return week,plan,candidate


async def test_specific_approval_idempotency_and_stale_warning_binding(history):
    async with server() as client:
        week,plan,candidate=await future_setup(client)
        base="/api/scheduling/weeks/"+week
        first=(await post(client,base+"/reallocate",request(plan,candidate)))["record"]
        assert first["result"]["lifecycle_status"]=="PENDING_APPROVAL",first["result"]["activation_blockers"]
        raw={"request_id":"specific-approval","expected_revision":first["planner_revision_id"],"expected_schedule":first["version_id"],
            "candidate_id":first["result"]["candidate_id"],"actor":"Synthetic runner","reason":"Reviewed this exact warning set","confirm":True,
            "warning_ids":[w["warning_id"] for w in first["result"]["warnings"]]}
        assert (await client.post(base+"/approval",json={**raw,"warning_ids":[]})).status_code==422
        approved=(await post(client,base+"/approval",raw))["record"]
        assert approved["result"]["lifecycle_status"]=="ACTIVE"
        assert (await post(client,base+"/approval",raw))["record"]==approved
        assert (await client.post(base+"/approval",json={**raw,"request_id":"old-again"})).status_code==409
        assert (await client.get(base+"/versions/"+approved["version_id"]+"/replay")).json()["status"]=="IDENTICAL"
        assert (await client.get("/api/planner/weeks/"+week+"/versions/"+approved["planner_revision_id"]+"/replay")).json()["status"]=="IDENTICAL"


async def test_unrelated_edit_exact_policy_new_p3_and_old_revision(history):
    async with server() as client:
        plan,candidate,_=await setup(client)
        cfg=config();cfg["weights"]["spike"]="0.000000000000000000000000000001"
        original=(await post(client,BASE+"/reallocate",request(plan,candidate,config=cfg,note="\nOriginal\r\nnotes\n")))["record"]
        raw={**original["submitted"],"request_id":"note-edit","expected_revision":original["planner_revision_id"],"expected_schedule":original["version_id"],"note":"Edited note"}
        revised=(await post(client,BASE+"/reallocate",raw))["record"]
        assert revised["result"]["configuration"]==original["result"]["configuration"]
        assert revised["candidate_version_id"]!=original["candidate_version_id"]
        assert revised["result"]["future_m"]==80000
        assert (await client.get(BASE+"/versions/"+original["version_id"])).json()==original
        assert (await client.get(BASE+"/versions/"+original["version_id"]+"/replay")).json()["status"]=="IDENTICAL"


async def test_fixed_start_strength_gap_final_witness_regression(history):
    async with server() as client:
        plan,candidate,_=await setup(client,target=60000)
        cfg=config(strength_spacing_s="3600",fixed_starts={"long":WEEK+"T09:00:00Z"},
            strength_sessions=[{"id":"declared-strength","kind":"NON_RUNNING","start_utc":WEEK+"T12:00:00Z","end_utc":WEEK+"T13:00:00Z"}])
        r=(await post(client,BASE+"/reallocate",request(plan,candidate,config=cfg)))["record"]["result"]
        assert not any(s["role"]=="LONG_RUN" for s in r["sessions"])
        if r["status"]=="FEASIBLE":
            assert r["score"]["lost_primary_objectives"][0]==1
            assert r["future_m"]==60000


async def test_structural_budget_bounds_identical_split_orders(history,monkeypatch):
    async with server() as client:
        facts,saved=await frozen_case(client)
        template=deepcopy(facts["workouts"]["templates"][-1])
        template["blocks"][0].update(distance_m=10,min_m=1,max_m=30,allow_split=True)
        template["accounting"]=workout_templates.account(template["blocks"])
        facts["plan"].update(active_approved_m=30,remaining_m=30)
        facts["workouts"]["templates"]=[template]
        facts["candidate"]["submitted"].update(long_run=None,templates=[{"template_id":template["template_id"],"template_version_id":template["version_id"],"dates":[WEEK]}])
        facts["calendar"]["start_day_limits"][0]["remaining_starts"]=10
        facts["calendar"]["free_intervals"]=[{"start_utc":WEEK+"T08:00:00Z","end_utc":WEEK+"T09:00:00Z"}]
        count=0;original=schedule_solver.unique_orders
        def counted(items):
            nonlocal count
            for order in original(items):
                count+=1
                assert count<=20,"Structural work escaped the configured budget"
                yield order
        monkeypatch.setattr(schedule_solver,"unique_orders",counted)
        r=schedule_solver.solve(facts,{**saved["submitted"]["config"],"maximum_easy_sessions":10,"search_budget":20})
        assert r["search"]["nodes"]<=20 and r["search"]["exhausted"]
        assert r["status"]=="FEASIBLE" and r["future_m"]==30


async def test_overage_and_moved_date_l30_preserve_frozen_actuals(history):
    async with server() as client:
        facts,saved=await frozen_case(client)
        original=deepcopy(facts["workouts"]["snapshot"])
        facts["plan"].update(completed_m=85000,remaining_m=0,overrun_m=5000)
        r=schedule_solver.solve(facts,saved["submitted"]["config"])
        assert r["future_m"]==0 and r["overage_m"]==5000 and not r["sessions"]
        assert facts["workouts"]["snapshot"]==original
        facts["plan"].update(active_approved_m=28000,completed_m=0,remaining_m=28000,overrun_m=0)
        facts["candidate"]["submitted"]["templates"][0]["dates"]=[WEEK,"2026-11-29"]
        facts["calendar"]["free_intervals"]=[w for w in facts["calendar"]["free_intervals"] if w["start_utc"].startswith("2026-11-29")]
        r=schedule_solver.solve(facts,saved["submitted"]["config"])
        assert r["status"]=="FEASIBLE"
        long=next(s for s in r["sessions"] if s["role"]=="LONG_RUN")
        assert long["date"]=="2026-11-29" and long["history"]["status"]=="INCOMPLETE_HISTORY"
        assert long["history"]["date"]==long["date"] and long["exposure"]["ratio"] is None


async def test_unpublished_pain_cannot_be_bypassed_by_specific_consent(history):
    async with server() as client:
        week,plan,candidate=await future_setup(client)
        base="/api/scheduling/weeks/"+week
        first=(await post(client,base+"/reallocate",request(plan,candidate)))["record"]
        await post(client,"/api/context/records",{"kind":"preweek","source":"self-report","source_id":"pain-after-schedule",
            "week":week,"reported_at":datetime.now(timezone.utc).isoformat(),"attention":["distinct_pain"]})
        raw={"request_id":"blocked-pain-approval","expected_revision":first["planner_revision_id"],"expected_schedule":first["version_id"],
            "candidate_id":first["result"]["candidate_id"],"actor":"Synthetic runner","reason":"Cannot bypass newly committed evidence","confirm":True,
            "warning_ids":[w["warning_id"] for w in first["result"]["warnings"]]}
        assert (await client.post(base+"/approval",json=raw)).status_code==409
        await post(client,"/api/planner/input-refresh",{})
        current=(await client.get(base)).json()["current"]
        assert current["result"]["lifecycle_status"]=="REVIEW"
        assert "H0_REVIEW_REQUIRED" in current["result"]["activation_blockers"]
        assert current["result"]["future_m"]==80000
        assert (await client.get(base+"/versions/"+first["version_id"])).json()==first


async def test_primary_loss_exact_fallback_requires_its_specific_approval(history):
    async with server() as client:
        week,plan,candidate=await future_setup(client,target=60000)
        base="/api/scheduling/weeks/"+week
        cfg=config(strength_spacing_s="3600",fixed_starts={"long":week+"T09:00:00Z"},
            strength_sessions=[{"id":"strength","kind":"NON_RUNNING","start_utc":week+"T12:00:00Z","end_utc":week+"T13:00:00Z"}])
        first=(await post(client,base+"/reallocate",request(plan,candidate,config=cfg)))["record"]
        assert first["result"]["future_m"]==60000
        assert first["result"]["score"]["lost_primary_objectives"]==[1,0]
        assert first["result"]["lifecycle_status"]=="PENDING_APPROVAL"
        warning=next(w for w in first["result"]["warnings"] if w["code"]=="PRIMARY_OBJECTIVE_LOST")
        raw={"request_id":"approve-primary-loss","expected_revision":first["planner_revision_id"],"expected_schedule":first["version_id"],
            "candidate_id":first["result"]["candidate_id"],"actor":"Synthetic runner","reason":"Accept the exact fallback after review","confirm":True,
            "warning_ids":[w["warning_id"] for w in first["result"]["warnings"] if w!=warning]}
        assert (await client.post(base+"/approval",json=raw)).status_code==422
        raw["warning_ids"].append(warning["warning_id"])
        approved=(await post(client,base+"/approval",raw))["record"]
        assert approved["result"]["lifecycle_status"]=="ACTIVE" and approved["result"]["target_m"]==60000


async def test_scheduling_empty_invalid_requests_are_read_only(history,tmp_path):
    async with server() as client:
        assert (await client.get(BASE)).json()["current"] is None
        assert (await client.get("/scheduling?week="+WEEK)).status_code==200
        for raw in ({},[],{"config":{"weights":{"spike":-1}}}):
            assert (await client.post(BASE+"/reallocate",json=raw)).status_code==422
        assert (await client.post(BASE+"/reallocate",content=b'{"a":1,"a":2}')).status_code==422
        assert (await client.post(BASE+"/reallocate",json={},headers={"Origin":"https://elsewhere.invalid"})).status_code==403
    assert not (tmp_path/"runs.sqlite3").exists()


async def test_generic_activation_cannot_reuse_allocation_consent(history):
    async with server() as client:
        week,plan,candidate=await future_setup(client)
        base="/api/scheduling/weeks/"+week
        saved=(await post(client,base+"/reallocate",request(plan,candidate)))["record"]
        assert saved["result"]["lifecycle_status"]=="PENDING_APPROVAL"
        requested=(await post(client,"/api/planner/weeks/"+week+"/events",{"action":"REQUEST_ACTIVATION","request_id":"generic-activation",
            "expected_revision":saved["planner_revision_id"],"actor":"Synthetic runner","reason":"Generic activation is not candidate consent","confirm":True}))["record"]
        assert requested["activation_status"]=="BLOCKED"
        state=(await client.get(base)).json()
        assert not state["current_plan_matches"]
        assert "This saved allocation no longer applies" in (await client.get("/scheduling?week="+week)).text
