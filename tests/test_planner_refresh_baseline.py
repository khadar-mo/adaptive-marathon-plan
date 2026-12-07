"""Automatic input handling respects P1's exact baseline candidate decisions."""
import json
import pytest

from test_imports import history, server
from test_baseline import WEEK, BASE, PLAN, RECENT, census, seed, prepare, decision
from test_context import enter, report
from test_planner_refresh import process

pytestmark=pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


async def test_pending_baseline_refresh_supersedes_exact_approval_then_new_review(history):
    async with server() as client:
        snap=await seed(client)
        baseline=await prepare(client,snap)
        original_plan=(await client.get(PLAN)).json()['current']
        assert original_plan['proposal']['status']=='PENDING_APPROVAL'
        body=report(kind='preweek',activity_id=None,week=WEEK,source_id='targeted-report',reported_at='2026-11-22T18:00:00Z')
        supplied=await enter(client,body)
        result=await process(client)
        current=(await client.get(PLAN)).json()['current']
        assert current['previous_revision_id']==baseline['planner_revision_id']
        assert current['proposal']['status']=='SUPERSEDED'
        assert current['active_approved_m'] is None and current['approvals']==[]
        assert result['handlings'][0]['material_change']
        old_url=BASE+'/versions/'+baseline['version_id']
        assert (await client.get(old_url)).json()==baseline
        assert (await client.get(old_url+'/replay')).json()['status']=='IDENTICAL'
        assert (await client.post(PLAN+'/events',json=decision(baseline))).status_code==409
        assert (await client.post(PLAN+'/events',json=decision(baseline,expected_revision=current['version_id']))).status_code==409
        page=await client.get('/baseline',params={'week':WEEK})
        assert page.status_code==200 and 'SUPERSEDED' in page.text

        reviewed=await prepare(client,{'id':current['snapshot_id']},request_id='new-review',
            expected_revision=current['version_id'],expected_baseline=baseline['version_id'])
        assert reviewed['candidate_id']!=baseline['candidate_id']
        response=await client.post(PLAN+'/events',json=decision(reviewed,request_id='new-explicit-choice'))
        assert response.status_code==200,response.text
        approved=response.json()['record']
        assert approved['active_approved_m']==48500 and approved['original_approved_m']==48500
        changed={**body,'ratings':{'rpe':{'value':'5','scale_version':'rpe-0-10-v1'}},
            'supersedes':supplied['records'][0]['version_id'],'correction_reason':'Corrected subjective rating'}
        await enter(client,changed)
        await process(client)
        after=(await client.get(PLAN)).json()['current']
        assert after['active_approved_m']==48500 and after['approvals']==approved['approvals']
        assert after['activation_status']=='BLOCKED'
        assert (await client.get(old_url)).json()==baseline
        assert (await client.get(BASE+'/versions/'+reviewed['version_id']+'/replay')).json()['status']=='IDENTICAL'


async def test_prior_complete_census_supersedes_pending_baseline_even_with_unchanged_runs(history):
    async with server() as client:
        snap=await seed(client,weeks=RECENT,missing=('2026-11-02','2026-11-09'))
        baseline=await prepare(client,snap,manual_target_m=32123,manual_target_reason='Explicit choice while locating census evidence')
        assert baseline['analysis']['status']=='BASELINE_INSUFFICIENT'
        await process(client)
        before=(await client.get(PLAN)).json()['current']
        closed_before=(await client.get('/api/planner/snapshots/'+before['snapshot_id']+'/weeks/2026-11-02')).json()
        assert closed_before['known_completed_m']==48000 and not closed_before['closed_week_complete']
        response=await client.post('/api/workload/import',files={'file':('complete-prior-week.json',json.dumps(census('2026-11-02')),'application/json')})
        assert response.status_code==200,response.text
        result=await process(client)
        after=(await client.get(PLAN)).json()['current']
        assert after['revision']==before['revision']+1
        assert after['proposal']['status']=='SUPERSEDED' and after['active_approved_m'] is None
        assert result['handlings'][0]['material_change']
        closed_after=(await client.get('/api/planner/snapshots/'+after['snapshot_id']+'/weeks/2026-11-02')).json()
        assert closed_after['closed_week_complete'] and closed_after['completed_m']==48000
        assert closed_after['actuals'][0]['canonical_version_id']==closed_before['actuals'][0]['canonical_version_id']
        assert (await client.post(PLAN+'/events',json=decision(baseline,option_id='manual',expected_revision=after['version_id']))).status_code==409
        old_url=BASE+'/versions/'+baseline['version_id']
        assert (await client.get(old_url)).json()==baseline
        assert (await client.get(old_url+'/replay')).json()['status']=='IDENTICAL'
        reviewed=await prepare(client,{'id':after['snapshot_id']},request_id='review-new-completeness',expected_revision=after['version_id'],
            expected_baseline=baseline['version_id'])
        assert reviewed['analysis']['proposed_m']==48000
        assert len(reviewed['analysis']['eligible_recent_weeks'])==3
