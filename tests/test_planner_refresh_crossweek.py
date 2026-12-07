"""Prior context is candidate evidence, without selecting a coaching lookback."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from test_imports import history, server
from test_fit_import import upload
from test_planner_refresh_scope import fit
from test_planner_refresh import process
from test_context import enter, report, wellness
from test_readiness import policy

pytestmark=pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.mark.parametrize('kind',['post_run','wellness','strength'])
async def test_prior_context_refreshes_pending_baseline_and_preserves_approved_target(history,kind):
    today=datetime.now(ZoneInfo('Europe/London')).date()
    monday=today+timedelta(days=(-today.weekday())%7)
    week=str(monday); base='/api/baseline/weeks/'+week; plan='/api/planner/weeks/'+week
    run_day=str(today-timedelta(days=7))
    async with server() as client:
        if kind=='post_run':
            await upload(client,('prior-run.fit',fit(run_day)))
            await policy(client,{'post_run_lookback_days':14,'report_max_age_days':30},'explicit-crossweek')
            body=report(activity_id=1,source_id='prior-run-report',reported_at=run_day+'T11:00:00Z',ratings={},attention=['distinct_pain'])
        elif kind=='wellness':
            await enter(client,[wellness(source_id='day-'+str(n),local_date=str(today-timedelta(days=n)),value='48') for n in range(14)])
            body=wellness(source_id='fourteenth-baseline-day',local_date=str(today-timedelta(days=14)),value='48')
        else:
            body={'kind':'strength','source':'self-report','source_id':'prior-strength','local_date':str(today-timedelta(days=1)),
                  'duration_s':'1800.12345678901234567890','status':'completed','lower_body_emphasis':'yes'}
        snapshot=(await client.post('/api/snapshots',json={})).json()
        before=(await client.get('/api/snapshots/'+snapshot['id'])).json()
        if kind=='post_run':
            result=await client.get('/api/snapshots/'+snapshot['id']+'/readiness',params={'week':week,'policy_version':'explicit-crossweek'})
            assert result.json()['state']=='UNKNOWN'
        elif kind=='wellness':
            stream=before['fitness']['recovery']['wellness']['resting_hr']['streams'][0]
            assert stream['observed_days']==13 and stream['baseline_status']=='BASELINE_UNKNOWN'
        request={'request_id':'crossweek-baseline','expected_revision':None,'expected_baseline':None,'snapshot_id':snapshot['id'],
                 'actor':'Synthetic runner','reason':'Explicit review fixture','manual_target_m':45000,
                 'manual_target_reason':'Manual option while history is incomplete'}
        prepared=await client.post(base+'/proposals',json=request)
        assert prepared.status_code==200,prepared.text
        baseline=prepared.json()['record']
        await process(client)
        pending=(await client.get(plan)).json()['current']
        assert pending['proposal']['status']=='PENDING_APPROVAL'
        saved=(await enter(client,body))['records'][0]
        handled=await process(client)
        handling=next(r for r in handled['handlings'] if r['week']==week)
        compared=(await client.get('/api/snapshots/'+handling['compared_snapshot_id'])).json()
        if kind=='post_run':
            result=await client.get('/api/snapshots/'+handling['compared_snapshot_id']+'/readiness',params={'week':week,'policy_version':'explicit-crossweek'})
            assert result.json()['state']=='PAIN_OR_ILLNESS_REVIEW'
        elif kind=='wellness':
            stream=compared['fitness']['recovery']['wellness']['resting_hr']['streams'][0]
            assert stream['observed_days']==14 and stream['baseline_status']=='AVAILABLE'
            assert stream['latest_observed_local_date']==str(today)
        else:
            assert compared['fitness']['recovery']['strength'][0]['duration_s']==body['duration_s']
        current=(await client.get(plan)).json()['current']
        assert handling['material_change'] and 'context' in handling['changed_components']
        assert current['proposal']['status']=='SUPERSEDED' and current['active_approved_m'] is None
        stale={'action':'APPROVE_TARGET','request_id':'stale','expected_revision':current['version_id'],
               'candidate_id':baseline['candidate_id'],'option_id':'manual','confirm':True,'actor':'Synthetic runner','reason':'Earlier option'}
        assert (await client.post(plan+'/events',json=stale)).status_code==409
        old=base+'/versions/'+baseline['version_id']
        assert (await client.get(old)).json()==baseline
        assert (await client.get(old+'/replay')).json()['status']=='IDENTICAL'
        fresh=await client.post(base+'/proposals',json={**request,'request_id':'new-review','snapshot_id':current['snapshot_id'],
            'expected_revision':current['version_id'],'expected_baseline':baseline['version_id']})
        assert fresh.status_code==200,fresh.text
        new=fresh.json()['record']
        response=await client.post(plan+'/events',json={**stale,'request_id':'explicit-current-choice',
            'expected_revision':new['planner_revision_id'],'candidate_id':new['candidate_id']})
        assert response.status_code==200,response.text
        approved=response.json()['record']
        change={**body,'supersedes':saved['version_id'],'correction_reason':'Later recorded correction',
                **({'value':'49'} if kind=='wellness' else {'notes':'Runner supplied more context'})}
        await enter(client,change)
        await process(client)
        after=(await client.get(plan)).json()['current']
        assert after['active_approved_m']==45000 and after['approvals']==approved['approvals']
        assert after['activation_status']=='BLOCKED'
