"""Regressions from independent P4 budget, input and stimulus review."""
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import product as real_product

import pytest

import schedule_solver
import scheduling
import workout_templates as wt
from test_imports import history, server
from test_scheduling import config, request, future_setup, controlled_refresh
from test_workout_candidates import post, policy
from test_workout_candidates import seed, submission, WEEK, BASE as CANDIDATES
from test_workout_templates import block, pace, submission as template_input

pytestmark=pytest.mark.anyio


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.parametrize("budget",[0,20])
async def test_core_products_spend_budget_even_when_no_daily_starts(monkeypatch,budget):
    week="2026-11-23"
    days=[(datetime.fromisoformat(week)+timedelta(days=i)).date().isoformat() for i in range(7)]
    templates=[]
    for i in range(16):
        role="LONG_RUN" if i<8 else "PRIMARY_QUALITY"
        metres=100 if i<8 else 1
        b=wt.Block.model_validate(block("easy","EASY_VOLUME",metres,min_m=metres,max_m=200000 if i<8 else 1,
            pace=pace(low="10",high="10"))).model_dump(mode="json")
        templates.append({"template_id":"template-"+str(i),"version_id":format(i,"064x"),"role":role,
            "primary":"LONG_RUN" if i<8 else "TEMPO_THRESHOLD","name":"Synthetic budget input","tags":[],
            "blocks":[b],"accounting":wt.account([b])})
    facts={"plan":{"active_approved_m":1000,"completed_m":0,"remaining_m":1000,"overrun_m":0,
                    "availability":{"union_windows":[]},"occupied_intervals":[],"sessions":[]},
        "calendar":{"free_intervals":[{"start_utc":week+"T08:00:00Z","end_utc":week+"T16:00:00Z"}],
                    "start_day_limits":[{"date":day,"remaining_starts":0} for day in days]},
        "candidate":{"submitted":{"templates":[{"template_id":t["template_id"],"template_version_id":t["version_id"],"dates":days} for t in templates],
                        "choices":{},"long_run":{"minimum_m":100,"maximum_m":200000}},"result":{"selected":[]}},
        "workouts":{"templates":templates},"strength_intervals":[]}
    products=0
    def counted(*args,**kwargs):
        nonlocal products
        for value in real_product(*args,**kwargs):
            products+=1
            assert products<=budget+8,"Uncharged core product escaped the search budget"
            yield value
    monkeypatch.setattr(schedule_solver,"product",counted)
    cfg={**config(),"search_budget":budget,"fixed_starts":{},"maximum_easy_sessions":7}
    result=schedule_solver.solve(facts,cfg)
    assert result["status"]=="FEASIBILITY_UNCERTAIN"
    assert result["search"]["nodes"]<=budget and result["search"]["exhausted"]


@pytest.mark.parametrize("week",["not-a-date","2026-12-08","9999-12-27"])
async def test_invalid_approval_week_rejects_before_creating_store(history,tmp_path,week):
    async with server() as client:
        raw={"request_id":"invalid-week-approval","expected_revision":"0"*64,"expected_schedule":"0"*64,
            "candidate_id":"0"*64,"warning_ids":[],"actor":"Synthetic runner","reason":"Reject an invalid route before storage","confirm":True}
        response=await client.post("/api/scheduling/weeks/"+week+"/approval",json=raw)
        assert response.status_code==422,response.text
    assert not (tmp_path/"runs.sqlite3").exists()


async def changed_quality_case(client,allow_easy_extension):
    week,plan,first=await future_setup(client,target=83000)
    templates={t["template_id"]:t for t in first["handoff"]["templates"]}
    choices=deepcopy(first["submitted"]["templates"])
    easy=(await post(client,"/api/workout-templates/easy",template_input(request_id="fixed-easy",expected_revision=templates["easy"]["version_id"],
        name="Fixed easy",primary="EASY_AEROBIC",role="EASY",blocks=[block("easy","EASY_VOLUME",25000,min_m=25000,max_m=25000,
        allow_split=False,pace=pace(low="300",high="300"))])))["record"]
    next(t for t in choices if t["template_id"]=="easy")["template_version_id"]=easy["version_id"]
    if not allow_easy_extension:
        blocks=deepcopy(templates["quality"]["blocks"])
        blocks[-1].update(min_m=16000,max_m=16000,allow_split=False)
        quality=(await post(client,"/api/workout-templates/quality",template_input(request_id="fixed-quality",expected_revision=templates["quality"]["version_id"],
            name="Original 6 km work",primary="TEMPO_THRESHOLD",role="PRIMARY_QUALITY",blocks=blocks)))["record"]
        next(t for t in choices if t["template_id"]=="quality")["template_version_id"]=quality["version_id"]
    more=(await post(client,"/api/workout-templates/quality-more-work",template_input(request_id="more-work",name="Alternative 12 km work",
        primary="TEMPO_THRESHOLD",role="PRIMARY_QUALITY",blocks=[block("wu","WARM_UP",5000,pace=pace(low="300",high="300")),
        block("work","WORK",12000,protected=True,pace=pace(low="300",high="300")),
        block("cd","COOL_DOWN",13000,pace=pace(low="300",high="300"))])))["record"]
    day=next(t for t in choices if t["template_id"]=="quality")["dates"][0]
    choices.append({"template_id":more["template_id"],"template_version_id":more["version_id"],"dates":[day]})
    raw={**first["submitted"],"request_id":"quality-alternatives","expected_candidates":first["version_id"],"templates":choices,
        "long_run":policy(minimum_m=28000,maximum_m=28000)}
    candidate=(await post(client,"/api/workout-candidates/weeks/"+week+"/proposals",raw))["record"]
    return week,plan,candidate


async def test_original_quality_work_precedes_disruption_and_easy_residual(history):
    async with server() as client:
        week,plan,candidate=await changed_quality_case(client,True)
        before=next(s for s in candidate["result"]["selected"] if s["role"]=="PRIMARY_QUALITY")
        assert before["distance_m"]==27000 and before["accounting"]["work_m"]==6000
        saved=(await post(client,"/api/scheduling/weeks/"+week+"/reallocate",request(plan,candidate)))["record"]
        result=saved["result"]
        quality=next(s for s in result["sessions"] if s["role"]=="PRIMARY_QUALITY")
        assert result["future_m"]==83000 and quality["distance_m"]==30000
        assert quality["template_version_id"]==before["template_version_id"]
        assert quality["accounting"]["work_m"]==6000 and quality["distances_m"]["cd"]==19000
        assert result["score"]["altered_quality_stimulus"]==0
        assert result["score"]["distance_disruption_m"]==3000


async def test_changed_quality_alternative_is_explained_and_requires_exact_consent(history):
    async with server() as client:
        week,plan,candidate=await changed_quality_case(client,False)
        base="/api/scheduling/weeks/"+week
        first=(await post(client,base+"/reallocate",request(plan,candidate)))["record"]
        result=first["result"]
        quality=next(s for s in result["sessions"] if s["role"]=="PRIMARY_QUALITY")
        assert result["future_m"]==83000 and quality["accounting"]["work_m"]==12000
        assert result["score"]["altered_quality_stimulus"]==1
        change=result["score"]["quality_stimulus_changes"][0]
        assert change["role"]=="PRIMARY_QUALITY" and change["before_work_m"]==6000 and change["after_work_m"]==12000
        warning=next(w for w in result["warnings"] if w["code"]=="QUALITY_STIMULUS_ALTERED")
        assert result["lifecycle_status"]=="PENDING_APPROVAL"
        raw={"request_id":"approve-quality-alternative","expected_revision":first["planner_revision_id"],"expected_schedule":first["version_id"],
            "candidate_id":result["candidate_id"],"actor":"Synthetic runner","reason":"Accept this explicit alternative dose","confirm":True,
            "warning_ids":[w["warning_id"] for w in result["warnings"] if w!=warning]}
        assert (await client.post(base+"/approval",json=raw)).status_code==422
        raw["warning_ids"].append(warning["warning_id"])
        approved=(await post(client,base+"/approval",raw))["record"]
        assert approved["result"]["lifecycle_status"]=="ACTIVE"
        assert (await client.get(base+"/versions/"+first["version_id"]+"/replay")).json()["status"]=="IDENTICAL"


async def test_strength_in_another_timezone_keeps_elapsed_utc_spacing(history):
    async with server() as client:
        await post(client,"/api/context/records",{"kind":"strength","source":"self-report","source_id":"hawaii-strength",
            "local_date":"2026-11-21","timezone":"Pacific/Honolulu","observed_at":"2026-11-22T08:00:00Z","duration_s":"3600","status":"completed"})
        plan,choices,_,_=await seed(client)
        candidate=(await post(client,CANDIDATES+"/proposals",submission(plan,choices)))["record"]
        saved=(await post(client,"/api/scheduling/weeks/"+WEEK+"/reallocate",request(plan,candidate,config=config(strength_spacing_s="86400"))))["record"]
        long=next(s for s in saved["result"]["sessions"] if s["role"]=="LONG_RUN")
        gap=datetime.fromisoformat(long["start_utc"])-datetime.fromisoformat("2026-11-22T09:00:00+00:00")
        assert gap.total_seconds()>=86400
        assert long["start_utc"]=="2026-11-23T09:00:00+00:00"
        assert saved["result"]["future_m"]==80000


async def test_strength_crossing_week_bounds_and_date_only_uncertainty():
    def record(identity,day,zone,start,duration):
        return {"kind":"strength","version_id":identity,"local_date":day,"timezone":zone,
            "observed_at":start,"duration_s":duration,"status":"completed"}
    records=[record("crossing","2026-11-20","UTC","2026-11-20T23:00:00Z","259200"),
        record("next-source-day","2026-11-30","Pacific/Kiritimati","2026-11-29T11:30:00Z","3600"),
        record("unknown-hawaii","2026-11-21","Pacific/Honolulu",None,"3600"),
        record("past-known","2026-11-20","UTC","2026-11-20T08:00:00Z","3600")]
    occupied,unknown=scheduling.strength_occupancy(records,WEEK,"86400")
    assert {r["id"] for r in occupied}=={"strength-crossing","strength-next-source-day"}
    assert next(r for r in occupied if r["id"]=="strength-crossing")["end_utc"]=="2026-11-23T23:00:00+00:00"
    assert unknown==["unknown-hawaii"]
