"""Normal timer-based feedback delivery, duplicate receipt and server restart."""
import asyncio
from datetime import datetime,timezone
import time

import httpx
import pytest

from test_health import serve_database
from test_recovery import setup,raw
from test_workout_candidates import post


@pytest.mark.anyio
async def test_normal_feedback_timer_and_restart_preserve_pending_reduction(tmp_path):
    database=tmp_path/'background-recovery.sqlite3'
    with serve_database(database) as port:
        async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}',timeout=60,trust_env=False) as client:
            week=await setup(client);base='/api/recovery/weeks/'+week
            first=(await post(client,base+'/apply-feedback',await raw(client,week)))['record']
            bodies=[{'kind':'post_run','source':'recovery-test','source_id':'fatigue-'+str(activity),'activity_id':activity,
                'reported_at':datetime.now(timezone.utc).isoformat(),'ratings':{'fatigue':{'value':'8','scale_version':'recovery-fatigue-v1'}}} for activity in (1,2)]
            await post(client,'/api/context/records',bodies)
            deadline=time.monotonic()+40
            while time.monotonic()<deadline:
                record=(await client.get(base)).json()['current']
                if record['version_id']!=first['version_id']:break
                await asyncio.sleep(.2)
            assert record['readiness']['state']=='PERSISTENT_CONCERN'
            assert record['result']['proposal']['status']=='PENDING_APPROVAL'
            plan=(await client.get('/api/planner/weeks/'+week)).json()['current']
            assert plan['active_approved_m']==80000 and plan['proposal']['status']=='PENDING_APPROVAL'
            await post(client,'/api/context/records',bodies)
            await post(client,'/api/planner/input-refresh',{})
            assert (await client.get(base)).json()['current']==record
    with serve_database(database) as port:
        async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}',timeout=60,trust_env=False) as client:
            await post(client,'/api/planner/input-refresh',{})
            assert (await client.get(base)).json()['current']==record
            assert (await client.get(base+'/versions/'+first['version_id']+'/replay')).json()['status']=='IDENTICAL'
            assert (await client.get(base+'/versions/'+record['version_id']+'/replay')).json()['status']=='IDENTICAL'
