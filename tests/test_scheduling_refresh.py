"""Real ingress, durable scheduling retry, duplicate delivery and restart."""
import asyncio
from datetime import datetime
import json
import time

import httpx
import pytest

import app
import scheduling
from demo_recordings import convert_datetime_to_timestamp
from test_fitness import steady
from test_fit_import import upload
from test_health import serve_database
from test_imports import history,server
from test_scheduling import setup,request,BASE,PLAN,WEEK
from test_workload import coverage
from test_workout_candidates import ingest

pytestmark=pytest.mark.anyio


@pytest.fixture
def anyio_backend():return "asyncio"


async def new_run(client):
    raw=steady(11,distance=5000.5,elapsed=1500,start=convert_datetime_to_timestamp(datetime.fromisoformat("2026-11-24T10:00:00+00:00")))
    await ingest(client,("schedule-actual.fit",raw))
    census=coverage(source_id="schedule-complete",basis="START",lower_utc="2026-11-23T00:00:00Z",upper_utc="2026-11-30T00:00:00Z",
        observed_through="2026-11-30T00:00:00Z",reported_at="2026-11-30T01:00:00Z")
    response=await client.post("/api/workload/import",files={"file":("census.json",json.dumps(census),"application/json")})
    assert response.status_code==200,response.text
    return raw


async def test_normal_background_actual_reallocation_restart_and_noop(tmp_path):
    database=tmp_path/"actual-reallocation.sqlite3"
    with serve_database(database) as port:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}",timeout=60,trust_env=False) as client:
            plan,candidate,_=await setup(client)
            response=await client.post(BASE+"/reallocate",json=request(plan,candidate))
            assert response.status_code==200,response.text
            old=response.json()["record"]
            raw=await new_run(client)
            deadline=time.monotonic()+40
            while time.monotonic()<deadline:
                current=(await client.get(BASE)).json()["current"]
                if current["version_id"]!=old["version_id"]:break
                await asyncio.sleep(.2)
            assert current["version_id"]!=old["version_id"]
            r=current["result"]
            assert r["target_m"]==80000 and r["completed_m"]==5001 and r["remaining_m"]==74999
            # The now-closed week's remaining windows are past. It is a visible
            # conflict, never a fabricated future placement or a 5,001 m target.
            assert r["status"]=="IMPOSSIBLE" and r["capacity"]["upper_m"]==0
            handling=(await client.get("/api/planner/input-refresh",params={"week":WEEK})).json()["handlings"][0]
            assert handling["handler_inputs"]["P4"]["status"]=="REALLOCATED"
            assert current["candidate_version_id"]!=old["candidate_version_id"]
            assert (await client.get(BASE+"/versions/"+old["version_id"]+"/replay")).json()["status"]=="IDENTICAL"
            assert (await client.get(PLAN+"/versions/"+plan["version_id"])).json()==plan
            await upload(client,("duplicate-actual.fit",raw))
            response=await client.post("/api/planner/input-refresh")
            assert response.status_code==200,response.text
            assert (await client.get(BASE)).json()["current"]==current
    with serve_database(database) as port:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}",timeout=60,trust_env=False) as client:
            assert (await client.post("/api/planner/input-refresh")).status_code==200
            assert (await client.get(BASE)).json()["current"]==current
            assert (await client.get(BASE+"/versions/"+current["version_id"]+"/replay")).json()["status"]=="IDENTICAL"


async def test_refresh_rolls_back_new_p0_p3_and_retries_as_one_transaction(history,monkeypatch):
    async with server() as client:
        plan,candidate,_=await setup(client)
        first=(await client.post(BASE+"/reallocate",json=request(plan,candidate))).json()["record"]
        await new_run(client)
        original=scheduling.prepare_in_db
        def fail(*args,**kwargs):
            raise ValueError("Injected interruption after P0/P3 refresh, before P4 persistence")
        monkeypatch.setattr(scheduling,"prepare_in_db",fail)
        with pytest.raises(ValueError,match="Injected interruption"):
            import planner_refresh
            planner_refresh.refresh(app.app.state.store)
        assert (await client.get(PLAN)).json()["current"]["version_id"]==first["planner_revision_id"]
        assert (await client.get(BASE)).json()["current"]==first
        state=(await client.get("/api/planner/input-refresh")).json()
        assert state["attempts"][0]["status"]=="FAILED_RETRYABLE" and state["pending"]>0
        monkeypatch.setattr(scheduling,"prepare_in_db",original)
        response=await client.post("/api/planner/input-refresh")
        assert response.status_code==200,response.text
        current=(await client.get(BASE)).json()["current"]
        assert current["result"]["completed_m"]==5001 and current["result"]["remaining_m"]==74999
        assert len((await client.get(BASE)).json()["versions"])==2
