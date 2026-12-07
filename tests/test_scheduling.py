"""Public P4 ingress and exact integer scheduling regression oracles."""
from copy import deepcopy
import json

import pytest

import app
import planner_refresh
import scheduling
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


async def test_w2_exact_public_allocation_and_replay(history):
    async with server() as client:
        plan,candidate,templates=await setup(client)
        raw=request(plan,candidate)
        first=(await post(client,BASE+"/reallocate",raw))["record"]
        r=first["result"]
        assert r["status"]=="FEASIBLE",r
        assert r["target_m"]==r["future_m"]==80000
        assert sorted(s["distance_m"] for s in r["sessions"])==[25000,27000,28000]
        assert next(s for s in r["sessions"] if s["role"]=="PRIMARY_QUALITY")["accounting"]["work_m"]==6000
        assert r["fixed_calendar_check"]["status"]=="FEASIBLE"
        saved=(await client.get(PLAN)).json()["current"]
        assert saved["active_approved_m"]==80000 and saved["planned_remaining_m"]==80000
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

