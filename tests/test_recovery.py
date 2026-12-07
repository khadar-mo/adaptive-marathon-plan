"""Public P5 recovery responses and separate exact reduction consent."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json

import pytest

import app
import planner_refresh
import recovery
import schedule_solver
from test_imports import history,server
from test_scheduling import future_setup,request as schedule_request
from test_workout_candidates import post

pytestmark=pytest.mark.anyio


@pytest.fixture
def anyio_backend():return 'asyncio'


@pytest.fixture(autouse=True)
def controlled_refresh(monkeypatch):
    run=planner_refresh.run
    monkeypatch.setattr(planner_refresh,'run',lambda store:run(store,interval=3600))


async def setup(client,*,concern=False):
    week,plan,candidate=await future_setup(client)
    schedule=(await post(client,'/api/scheduling/weeks/'+week+'/reallocate',schedule_request(plan,candidate)))['record']
    await post(client,'/api/context/definitions/scale/recovery-fatigue-v1',{'name':'Synthetic fatigue','minimum':'0','maximum':'10','unit':'rating','description':'Synthetic explicit ranges, not a clinical recommendation.'})
    await post(client,'/api/readiness/policies',{'version':'recovery-readiness-v1','actor':'Synthetic runner','reason':'Explicit test interpretation',
        'config':{'ordinary_basis':'SUBJECTIVE_WITH_LIMITATIONS','report_max_age_days':30,'post_run_lookback_days':120,
            'subjective_rules':[{'id':'fatigue','kind':'post_run','source':'recovery-test','field':'fatigue','scale_version':'recovery-fatigue-v1',
                'ordinary':{'low':'0','high':'2'},'concern':{'low':'7','high':'10'}}]}})
    if concern:
        for activity in (1,2):await report(client,activity,'8')
        await post(client,'/api/snapshots/refresh',{})
        await post(client,'/api/planner/input-refresh',{})
    return week


async def report(client,activity,value,**kw):
    return await post(client,'/api/context/records',{'kind':'post_run','source':'recovery-test','source_id':'fatigue-'+str(activity),'activity_id':activity,
        'reported_at':datetime.now(timezone.utc).isoformat(),'ratings':{'fatigue':{'value':value,'scale_version':'recovery-fatigue-v1'}},**kw})


async def raw(client,week,**kw):
    state=(await client.get('/api/recovery/weeks/'+week)).json()
    cfg={'readiness_policy_version':'recovery-readiness-v1','response':'REARRANGE','lower_target_m':60000,
        'lower_target_reason':'Synthetic runner explicitly proposes a lower target for review.','lambda_sc':'1'}
    return {'request_id':'recovery-first','expected_revision':state['plan']['version_id'],'expected_schedule':state['schedule']['version_id'],
        'expected_recovery':(state['current'] or {}).get('version_id'),'config':cfg,'actor':'Synthetic runner','reason':'Review exact recovery options',**kw}


def approval(record,**kw):
    return {'request_id':'recovery-consent','expected_revision':record['planner_revision_id'],'expected_recovery':record['version_id'],
        'candidate_id':record['result']['proposal']['candidate_id'],'warning_ids':[w['warning_id'] for w in record['result']['warnings']],
        'confirm':True,'actor':'Synthetic runner','reason':'Approve this exact synthetic lower target, not exercise clearance.',**kw}


async def test_persistent_same_volume_first_separate_reduction_approval_and_replay(history):
    async with server() as client:
        week=await setup(client,concern=True);base='/api/recovery/weeks/'+week;planbase='/api/planner/weeks/'+week
        before=(await client.get(planbase)).json()['current']
        body=await raw(client,week)
        first=(await post(client,base+'/apply-feedback',body))['record']
        assert first['readiness']['state']=='PERSISTENT_CONCERN'
        assert first['result']['target_before_m']==first['result']['target_after_m']==80000
        same=(await client.get('/api/scheduling/weeks/'+week+'/versions/'+first['schedule_version_id'])).json()
        assert same['result']['future_m']==80000 and same['result']['lifecycle_status']=='REVIEW'
        pending=(await client.get(planbase)).json()['current']
        assert pending['proposal']['status']=='PENDING_APPROVAL' and pending['active_approved_m']==80000
        assert pending['proposal']['options'][0]['target_m']==60000
        assert (await post(client,base+'/apply-feedback',body))['record']==first
        # Generic P0 approval cannot bypass current recovery warnings/evidence.
        generic={k:v for k,v in approval(first).items() if k not in ('expected_recovery','warning_ids')}
        generic.update(action='APPROVE_TARGET',option_id='recovery-lower')
        assert (await client.post(planbase+'/events',json=generic)).status_code==422
        assert (await client.post(base+'/approval',json=approval(first,warning_ids=[]))).status_code==422
        approved=(await post(client,base+'/approval',approval(first)))['record']
        current=(await client.get(planbase)).json()['current']
        assert current['active_approved_m']==60000 and current['original_approved_m']==80000
        assert current['activation_status']=='BLOCKED' and approved['readiness']['state']=='PERSISTENT_CONCERN'
        assert approved['result']['proposal'] is None
        assert (await post(client,base+'/approval',approval(first)))['record']==approved
        assert (await client.get(planbase)).json()['current']==current
        for record in (first,approved):
            assert (await client.get(base+'/versions/'+record['version_id']+'/replay')).json()['status']=='IDENTICAL'
        assert (await client.get(planbase+'/versions/'+before['version_id'])).json()==before
        assert (await client.get(planbase+'/versions/'+before['version_id']+'/replay')).json()['status']=='IDENTICAL'


async def test_unknown_keeps_target_and_no_inferred_reduction(history):
    async with server() as client:
        week=await setup(client);base='/api/recovery/weeks/'+week
        saved=(await post(client,base+'/apply-feedback',await raw(client,week)))['record']
        assert saved['readiness']['state']=='UNKNOWN'
        assert saved['result']['proposal'] is None and saved['result']['target_after_m']==80000
        assert (await client.get('/recovery?week='+week)).status_code==200


async def test_bad_recovery_paths_are_read_only(history,tmp_path):
    async with server() as client:
        body={'request_id':'x','expected_revision':'0'*64,'expected_recovery':None,'expected_schedule':'0'*64,'actor':'Fixture','reason':'Invalid week','config':{}}
        assert (await client.get('/recovery')).status_code==200
        for week in ('not-a-date','2026-12-08','9999-12-27'):
            assert (await client.post('/api/recovery/weeks/'+week+'/apply-feedback',json=body)).status_code==422
        assert (await client.post('/api/recovery/weeks/2026-12-14/apply-feedback',content='{"config":NaN}')).status_code==422
    assert not (tmp_path/'runs.sqlite3').exists()
