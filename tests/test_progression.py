"""P2 decisions via real FIT, census, context, calendar and approval interfaces."""
from datetime import date, datetime, timedelta, timezone
from copy import deepcopy
import json

import pytest

from demo_recordings import convert_datetime_to_timestamp
from test_availability import available, submission as week_input, window
from test_baseline import census
from test_fit_import import upload
from test_fitness import steady
from test_imports import history, server
from test_readiness import scale, policy as readiness_policy
from test_workout_templates import block, pace, submission as template_input

pytestmark = pytest.mark.anyio
WEEK = "2026-11-30"
PRIOR = "2026-11-16"
T = "2026-11-26T12:00:00Z"
BASE = "/api/progression/weeks/" + WEEK
PLAN = "/api/planner/weeks/" + WEEK
POLICY = "/api/progression/policies/build"
RECENT = [("2026-10-26",44000), ("2026-11-02",48000), ("2026-11-09",49000), (PRIOR,49000)]


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def post(client, url, value):
    response = await client.post(url, json=value)
    assert response.status_code == 200, response.text
    return response.json()


async def seed(client, *, complete=True, readiness="ordinary", prior_target=50000, prior_completed=49000, policy_changes=None):
    weeks = RECENT[:-1] + [(PRIOR,prior_completed)]
    files=[]
    for i,(week,distance) in enumerate(weeks):
        start=datetime.combine(date.fromisoformat(week)+timedelta(days=1),datetime.min.time(),timezone.utc)
        files.append((week+".fit",steady(i,distance=distance,elapsed=300,start=convert_datetime_to_timestamp(start))))
    await upload(client,*files)
    claims=[census(w) for w,d in weeks if complete or w in (PRIOR,"2026-11-09")]
    response=await client.post('/api/workload/import',files={'file':('census.json',json.dumps(claims),'application/json')})
    assert response.status_code==200,response.text
    await scale(client)
    await readiness_policy(client)
    if readiness != "missing":
        report={'kind':'preweek','source':'self-report','source_id':'ready','week':WEEK,'reported_at':'2026-11-25T12:00:00Z',
                'ratings':{'fatigue':{'value':'1' if readiness=='ordinary' else '8','scale_version':'fixture-fatigue-v1'}}}
        if readiness=='pain':report['attention']=['distinct_pain']
        await post(client,'/api/context/records',report)
    doc=week_input(WEEK,request_id='future-calendar')
    for i,row in enumerate(doc['days']):available(doc,i,[window(row['date']+'T06:00',row['date']+'T07:00')])
    calendar=(await post(client,'/api/availability/'+WEEK,doc))['record']
    temp=(await post(client,'/api/workout-templates/easy',template_input(name='Synthetic 7.5km capacity',primary='EASY_AEROBIC',role='EASY',tags=[],
        blocks=[block('easy','EASY_VOLUME',7500,min_m=0,max_m=10000,allow_split=True,pace=pace(low='300',high='300'))])))['record']
    snap=await post(client,'/api/snapshots',{'as_of':T,'mode':'EVENT_TIME_RECONSTRUCTION'})
    prior=(await post(client,'/api/baseline/weeks/'+PRIOR+'/proposals',{'request_id':'source','expected_revision':None,'expected_baseline':None,
        'snapshot_id':snap['id'],'actor':'Synthetic runner','reason':'Historical W1 target','manual_target_m':prior_target,'manual_target_reason':'Synthetic explicit source target'}))['record']
    source=(await post(client,'/api/planner/weeks/'+PRIOR+'/events',{'action':'APPROVE_TARGET','request_id':'source-approve','expected_revision':prior['planner_revision_id'],
        'candidate_id':prior['candidate_id'],'option_id':'manual','confirm':True,'actor':'Synthetic runner','reason':'Explicit initial baseline'}))['record']
    config={'effective_from_week':WEEK,'minimum_session_spacing_s':'72000','auto_build':True,**(policy_changes or {})}
    policy=(await post(client,POLICY,{'request_id':'policy','expected_revision':None,'name':'Synthetic build policy','actor':'Synthetic runner','reason':'Test explicit policy','config':config}))['record']
    sessions=[{'session_id':'easy-'+str(i),'template_id':'easy','template_version_id':temp['version_id']} for i in range(7)]
    return {'snapshot':snap,'source':source,'policy':policy,'sessions':sessions,'calendar':calendar,'template':temp,'baseline':prior}


def proposal(facts, **kw):
    return {'request_id':'prepare','expected_revision':None,'expected_progression':None,'expected_source_revision':facts['source']['version_id'],
            'snapshot_id':facts['snapshot']['id'],'policy_version':facts['policy']['version_id'],'readiness_policy_version':'fixture-readiness-v1',
            'actor':'Synthetic runner','reason':'Review next week','sessions':facts['sessions'],**kw}


async def grant(client,facts,**kw):
    return (await post(client,POLICY+'/approval',{'request_id':'grant','expected_revision':facts['policy']['version_id'],'source_week':PRIOR,
        'source_revision':facts['source']['version_id'],'confirm':True,'actor':'Synthetic runner','reason':'Allow this exact provisional routine policy',**kw}))['record']


async def test_w1_pending_without_policy_grant_then_routine_application_and_replay(history):
    async with server() as client:
        facts=await seed(client)
        first=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        result=first['result']
        assert result['mode']=='BUILD' and result['candidate_m']==52500
        assert result['completion']['ratio']=={'numerator':'49','denominator':'50'}
        assert result['capacity']['status']=='FEASIBLE' and result['capacity']['fixed_total_m']==52500
        current=(await client.get(PLAN)).json()['current']
        assert current['active_approved_m'] is None and current['proposal']['status']=='PENDING_APPROVAL'
        permission=await grant(client,facts)
        second=(await post(client,BASE+'/proposals',proposal(facts,request_id='automatic',expected_revision=current['version_id'],expected_progression=first['version_id'])))['record']
        plan=(await client.get(PLAN)).json()['current']
        assert plan['active_approved_m']==plan['original_approved_m']==52500
        assert plan['remaining_m']==52500 and plan['completed_m']==0 and plan['activation_status']=='BLOCKED'
        approval,=plan['approvals']
        assert approval['action']=='APPLY_APPROVED_POLICY' and approval['policy_grant']==permission
        assert approval['actor']=='Approved progression policy'
        assert plan['progression_lineage']['root_approval_id']==facts['source']['approvals'][0]['approval_id']
        assert (await client.get('/api/planner/weeks/'+PRIOR)).json()['current']==facts['source']
        for path in (BASE+'/versions/'+first['version_id'],BASE+'/versions/'+second['version_id'],PLAN+'/versions/'+plan['version_id'],
                     '/api/planner/weeks/'+PRIOR+'/versions/'+facts['source']['version_id'],
                     '/api/baseline/weeks/'+PRIOR+'/versions/'+facts['baseline']['version_id']):
            assert (await client.get(path+'/replay')).json()['status']=='IDENTICAL'


async def test_public_planner_cannot_forge_progression_or_policy_application(history):
    async with server() as client:
        facts=await seed(client)
        for body in (
            {'action':'APPLY_APPROVED_POLICY','request_id':'forged','expected_revision':None,'actor':'fake','reason':'fake','confirm':True},
            {'action':'PROPOSE_TARGET','request_id':'forged','expected_revision':None,'actor':'fake','reason':'fake','snapshot_id':facts['snapshot']['id'],
             'cause_code':'WEEKLY_PROGRESSION','policy_version':'fake','policy_parameters':{'progression_input_hash':'0'*64},
             'options':[{'option_id':'calculated','label':'fake','target_m':52500}],
             'evidence':[{'reference':'fake','tier':'RUNNER_DECISION','explanation':'fake'}]},
        ):
            assert (await client.post(PLAN+'/events',json=body)).status_code==422
        assert (await client.get(PLAN)).json()['current'] is None
