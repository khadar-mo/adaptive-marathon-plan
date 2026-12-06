"""P3 public ingress, independent arithmetic and immutable workflow checks."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
import json

import pytest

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


async def post(client, path, body):
    r = await client.post(path, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def policy(**changes):
    return {"minimum_m":28000,"maximum_m":28200,"fraction_reference":"0.30",
            "weights":{"fraction":"1","history":"2","time":"0.25","spike":"3"},
            "normalization":{"fraction":"0.1","history":"1","time":"2","spike":"0.2"},
            "duration_reference_s":"10000","duration_pressure_power":2,"recent_lookback_days":60,**changes}


async def seed(client, *, census=True, target=80000, missing_pace=False):
    for i, (day, distance) in enumerate((("2026-11-18",24000),("2026-11-20",21000))):
        start = convert_datetime_to_timestamp(datetime.fromisoformat(day+"T08:00:00+00:00"))
        await upload(client,(f"history-{i}.fit",steady(i,distance=distance,elapsed=7200,start=start)))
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
        "candidate_id":base["candidate_id"],"option_id":"manual","confirm":True,"actor":"Fixture runner","reason":"Explicit synthetic approval"}))["record"]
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
