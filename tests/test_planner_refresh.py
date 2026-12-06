"""Automatic input handling through physical FIT, G6 and the public planner."""
from datetime import datetime
import asyncio
import json
import time

from garmin_fit_sdk import convert_datetime_to_timestamp
import pytest
import httpx

from test_imports import history, server
from test_fit_import import upload
from test_fitness import steady
from test_planner import WEEK, BASE, capture, proposal, event, approve
from test_workload import coverage
from test_health import serve_database

pytestmark=pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


async def process(client):
    response=await client.post('/api/planner/input-refresh')
    assert response.status_code==200,response.text
    return response.json()


async def initial(client):
    # Before this week starts, zero completed distance does not require a census.
    snapshot=await capture(client,as_of='2026-10-25T12:00:00Z')
    return await approve(client,await event(client,proposal(snapshot)))


async def complete_manifest(client):
    # The synthetic corpus is exactly the supplied FITs for this closed interval.
    raw=coverage(source_id='refresh-closed-week',basis='START',lower_utc='2026-10-26T00:00:00Z',
                 upper_utc='2026-11-02T00:00:00Z',observed_through='2026-11-02T00:00:00Z',reported_at='2026-11-02T01:00:00Z')
    response=await client.post('/api/workload/import',files={'file':('manifest.json',json.dumps(raw),'application/json')})
    assert response.status_code==200,response.text


async def test_normal_fit_refresh_once_complete_balance_and_old_replay(history):
    async with server() as client:
        approved=await initial(client)
        assert approved['remaining_m']==80000
        raw=steady(0,distance=5000.5,elapsed=1500,start=convert_datetime_to_timestamp(datetime.fromisoformat('2026-10-26T10:00:00+00:00')))
        await upload(client,('new-run.fit',raw)); await complete_manifest(client)
        handled=await process(client)
        assert handled['status']=='PROCESSED'
        latest=(await client.get(BASE)).json()['current']
        assert latest['revision']==approved['revision']+1
        assert latest['active_approved_m']==latest['original_approved_m']==80000
        assert latest['completed_m']==latest['known_completed_m']==5001
        assert latest['remaining_m']==74999 and latest['activation_status']=='BLOCKED'
        assert latest['approvals']==approved['approvals']
        assert handled['handlings'][0]['material_change']
        assert (await client.get(BASE+'/versions/'+approved['version_id']+'/replay')).json()['status']=='IDENTICAL'
        await upload(client,('duplicate.fit',raw))
        await process(client)
        assert (await client.get(BASE)).json()['current']==latest
        assert (await client.get('/api/planner/input-refresh',params={'week':WEEK})).json()['handlings'][0]['status']=='NO_OP'
    async with server() as client:
        await process(client)
        assert (await client.get(BASE)).json()['current']==latest
        page=await client.get('/planner',params={'week':WEEK})
        assert page.status_code==200 and 'Automatic input handling' in page.text


async def test_empty_history_processing_and_pages_create_no_database_or_plan(history,tmp_path):
    async with server() as client:
        assert (await process(client))['status']=='NO_PLANNING_WEEKS'
        for path in ('/planner','/planner/input-refresh','/api/planner/input-refresh',BASE):
            assert (await client.get(path)).status_code==200
        assert not (tmp_path/'runs.sqlite3').exists()


async def test_real_lifecycle_idle_empty_and_automatic_fit_ingress(tmp_path):
    path=tmp_path/'live.sqlite3'
    with serve_database(path) as port:
        async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}') as client:
            # Exercise the production interval; quick GET checks would miss a delayed write.
            await asyncio.sleep(16)
            for url in ('/history','/planner','/api/planner/input-refresh',BASE):
                assert (await client.get(url)).status_code==200
            assert not path.exists()
            saved=await initial(client)
            raw=steady(0,distance=5000.5,elapsed=1500,start=convert_datetime_to_timestamp(datetime.fromisoformat('2026-10-26T10:00:00+00:00')))
            await upload(client,('background.fit',raw))
            await complete_manifest(client)
            deadline=time.monotonic()+35
            while time.monotonic()<deadline:
                current=(await client.get(BASE)).json()['current']
                if current['revision']>saved['revision']:
                    break
                await asyncio.sleep(.1)
            assert current['revision']==saved['revision']+1
            assert current['active_approved_m']==80000 and current['remaining_m']==74999
            assert current['known_completed_m']==5001
            state=(await client.get('/api/planner/input-refresh')).json()
            assert state['handlings'][0]['material_change']
