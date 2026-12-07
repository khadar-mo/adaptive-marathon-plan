"""P2 decisions via real FIT, census, context, calendar and approval interfaces."""
from datetime import date, datetime, timedelta, timezone
from copy import deepcopy
import asyncio
import json
import sqlite3

import httpx
import pytest

from demo_recordings import convert_datetime_to_timestamp
from test_availability import available, submission as week_input, window
from test_baseline import census
from test_fit_import import upload
from test_fitness import steady
from test_imports import history, server
from test_readiness import scale, policy as readiness_policy
from test_workout_templates import block, pace, submission as template_input
from test_health import serve_database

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


async def seed(client, *, complete=True, readiness="ordinary", prior_target=50000, prior_completed=49000, policy_changes=None, reported_at='2026-11-25T12:00:00Z'):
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
        report={'kind':'preweek','source':'self-report','source_id':'ready','week':WEEK,'reported_at':reported_at,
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
    await post(client,'/api/planner/input-refresh',None)
    source=(await client.get('/api/planner/weeks/'+PRIOR)).json()['current']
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
        page=await client.get('/progression',params={'week':WEEK})
        assert page.status_code==200 and 'Prepare progression review' in page.text,page.text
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


@pytest.mark.parametrize('chosen_m',[80000,40000])
@pytest.mark.parametrize('phase',['BUILD','HOLD','UNKNOWN_READINESS'])
async def test_note_only_review_preserves_deliberate_destination_target(history,chosen_m,phase):
    from test_planner import proposal as manual_proposal
    async with server() as client:
        facts=await seed(client)
        await grant(client,facts)
        initial=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        current=(await client.get(PLAN)).json()['current']
        change=manual_proposal(facts['snapshot'],request_id='explicit-new-target',expected_revision=current['version_id'],
            cause_code='USER_EDIT',options=[{'option_id':'manual','label':'Runner chosen replacement','target_m':chosen_m}])
        pending=(await post(client,PLAN+'/events',change))['record']
        chosen=(await post(client,PLAN+'/events',{'action':'APPROVE_TARGET','request_id':'approve-replacement','expected_revision':pending['version_id'],
            'candidate_id':pending['proposal']['candidate_id'],'option_id':'manual','confirm':True,'actor':'Synthetic runner','reason':'Deliberate replacement'}))['record']
        body=proposal(facts,request_id='note-only-new-review',expected_revision=chosen['version_id'],expected_progression=initial['version_id'],
            note='Additional review note',phase='BUILD' if phase=='UNKNOWN_READINESS' else phase,
            readiness_policy_version='readiness-unconfigured-v1' if phase=='UNKNOWN_READINESS' else 'fixture-readiness-v1')
        review=(await post(client,BASE+'/proposals',body))['record']
        current=(await client.get(PLAN)).json()['current']
        assert current['active_approved_m']==chosen_m
        assert current['original_approved_m']==52500 and current['approvals']==chosen['approvals']
        assert current['proposal']['status']=='PENDING_APPROVAL'
        assert review['result']['automatic_authorization'] is None
        assert review['result']['destination_approval']['version_id']==chosen['version_id']
        assert review['result']['destination_approval']['latest_approval']==chosen['approvals'][-1]
        if phase=='BUILD':
            assert review['result']['candidate_m']==52500
            assert next(o for o in review['result']['options'] if o['option_id']=='hold')['target_m']==chosen_m
        else:
            assert review['result']['candidate_m']==chosen_m
        assert (await post(client,BASE+'/proposals',body))['record']==review
        assert (await client.get(PLAN+'/versions/'+chosen['version_id'])).json()==chosen
        assert (await client.get(PLAN+'/versions/'+chosen['version_id']+'/replay')).json()['status']=='IDENTICAL'
        assert (await client.get(BASE+'/versions/'+initial['version_id']+'/replay')).json()['status']=='IDENTICAL'
        if phase=='BUILD':
            approved=(await post(client,PLAN+'/events',{'action':'APPROVE_TARGET','request_id':'choose-new-progression','expected_revision':current['version_id'],
                'candidate_id':review['candidate_id'],'option_id':'calculated','confirm':True,'actor':'Synthetic runner','reason':'Explicitly supersede my chosen target'}))['record']
            assert approved['active_approved_m']==52500 and approved['approvals'][-1]['action']=='APPROVE_TARGET'


@pytest.mark.parametrize(('settings','changes','mode','reason'),[
    ({'readiness':'missing'},{},'HOLD','READINESS_UNSUPPORTED'),
    ({'readiness':'mixed'},{},'HOLD','READINESS_UNSUPPORTED'),
    ({'readiness':'pain'},{},'RECOVERY_REVIEW','READINESS_UNSUPPORTED'),
    ({'complete':False},{},'INSUFFICIENT','COVERAGE_UNSUPPORTED'),
    ({'prior_completed':44999},{},'HOLD','COMPLETION_UNSUPPORTED'),
    ({'policy_changes':{'minimum_session_spacing_s':None}},{},'HOLD','SPACING_UNSUPPORTED'),
    ({},{'sessions':[]},'HOLD','CAPACITY_UNSUPPORTED'),
    ({},{'phase':'HOLD'},'HOLD','BUILD_PHASE_UNSUPPORTED'),
    ({},{'phase':'TAPER'},'TAPER','TAPER_REQUIRES_SEPARATE_POLICY'),
    ({},{'phase':'PLANNED_EASIER'},'HOLD','EASIER_POLICY_UNCONFIGURED'),
])
async def test_missing_mixed_threshold_phase_and_capacity_never_auto_increase(history,settings,changes,mode,reason):
    async with server() as client:
        facts=await seed(client,**settings)
        await grant(client,facts)
        record=(await post(client,BASE+'/proposals',proposal(facts,**changes)))['record']
        assert record['result']['mode']==mode
        assert record['result']['candidate_m']==50000
        assert reason in record['result']['reasons']
        assert record['result']['automatic_authorization'] is None
        assert (await client.get(PLAN)).json()['current']['active_approved_m'] is None


@pytest.mark.parametrize(('relative','last_distance','expected'),[
    ('0.000999999999999999999999999999',5000,50000),
    ('0.001000000000000000000000000000',5100,50100),
    ('0.500000000000000000000000000001',10000,55000),
])
async def test_exact_rounding_and_absolute_cap(history,relative,last_distance,expected):
    async with server() as client:
        facts=await seed(client,policy_changes={'step_relative':relative},prior_completed=45000)
        facts['sessions'][-1]['distances_m']={'easy':last_distance}
        await grant(client,facts)
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        assert record['result']['mode']=='BUILD' and record['result']['candidate_m']==expected
        assert record['result']['completion']['ratio']=={'numerator':'9','denominator':'10'}
        assert (await client.get(PLAN)).json()['current']['active_approved_m']==expected


async def test_declared_spacing_includes_latest_completed_end(history):
    async with server() as client:
        facts=await seed(client,policy_changes={'minimum_session_spacing_s':'82800'})
        start=convert_datetime_to_timestamp(datetime(2026,11,29,21,59,tzinfo=timezone.utc))
        await upload(client,('late-sunday.fit',steady(91,distance=1000,elapsed=60,start=start)))
        facts['snapshot']=await post(client,'/api/snapshots',{'as_of':'2026-11-29T23:00:00Z','mode':'EVENT_TIME_RECONSTRUCTION'})
        await grant(client,facts)
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        r=record['result']
        assert r['capacity']['status']=='FEASIBLE'
        assert r['spacing']['gaps'][0]['seconds']=={'numerator':'28800','denominator':'1'}
        assert r['spacing']['gaps'][1]['seconds']=={'numerator':'84150','denominator':'1'}
        assert not r['spacing']['supported'] and r['mode']=='HOLD' and r['candidate_m']==50000
        assert r['automatic_authorization'] is None


async def test_planned_easier_is_deliberate_and_explicit_and_schedule_refresh_preserves_it(history):
    async with server() as client:
        facts=await seed(client,policy_changes={'easier_fraction':'0.20','easier_reference_m':50000,'easier_weeks':[WEEK]})
        await grant(client,facts)
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        result=record['result'];assert result['mode']=='PLANNED_EASIER' and result['candidate_m']==40000
        plan=(await client.get(PLAN)).json()['current']
        assert plan['cause_code']=='EASIER_WEEK' and plan['active_approved_m'] is None
        approved=(await post(client,PLAN+'/events',{'action':'APPROVE_TARGET','request_id':'choose-easier','expected_revision':plan['version_id'],
            'candidate_id':record['candidate_id'],'option_id':'calculated','confirm':True,'actor':'Synthetic runner','reason':'Deliberately choose configured easier week'}))['record']
        changed=(await post(client,PLAN+'/events',{'action':'REFRESH','request_id':'calendar-only','expected_revision':approved['version_id'],
            'snapshot_id':facts['snapshot']['id'],'actor':'Synthetic runner','reason':'Schedule-only review','cause_code':'SCHEDULE_ONLY'}))['record']
        assert changed['original_approved_m']==changed['active_approved_m']==40000
        assert changed['approvals']==approved['approvals'] and changed['activation_status']=='BLOCKED'


async def test_new_policy_version_needs_new_grant_and_exact_values_replay(history):
    exact='0.050000000000000000000000000001'
    async with server() as client:
        facts=await seed(client,policy_changes={'step_relative':exact})
        permission=await grant(client,facts)
        old=facts['policy']
        saved=(await post(client,POLICY,{**old['submitted'],'request_id':'note-change','expected_revision':old['version_id'],'note':'Only note changes'}))['record']
        assert saved['config']==old['config'] and saved['config']['step_relative']==exact
        assert (await client.get('/api/progression/policy-versions/'+old['version_id'])).json()==old
        # A deliberately selected superseded policy can be inspected, never automatically reused.
        first=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        assert first['result']['candidate_m']==52500 and first['result']['automatic_authorization'] is None
        plan=(await client.get(PLAN)).json()['current']
        facts['policy']=saved
        second=(await post(client,BASE+'/proposals',proposal(facts,request_id='latest-policy',expected_revision=plan['version_id'],expected_progression=first['version_id'])))['record']
        assert second['result']['automatic_authorization'] is None
        assert (await client.get(POLICY)).json()['grants']==[permission]


async def test_manual_recovery_option_requires_exact_approval_and_current_versions(history):
    async with server() as client:
        facts=await seed(client,readiness='pain')
        await grant(client,facts)
        record=(await post(client,BASE+'/proposals',proposal(facts,manual_target_m=32123,manual_target_reason='Synthetic deliberate recovery alternative')))['record']
        plan=(await client.get(PLAN)).json()['current']
        assert record['result']['mode']=='RECOVERY_REVIEW' and plan['cause_code']=='RECOVERY_PROPOSAL'
        assert plan['active_approved_m'] is None
        body={'action':'APPROVE_TARGET','request_id':'recovery-choice','expected_revision':plan['version_id'],'candidate_id':record['candidate_id'],
              'option_id':'manual','confirm':True,'actor':'Synthetic runner','reason':'Explicitly choose exact32123metres'}
        assert (await client.post(PLAN+'/events',json={**body,'confirm':'true'})).status_code==422
        approved=(await post(client,PLAN+'/events',body))['record']
        assert approved['active_approved_m']==32123 and approved['activation_status']=='BLOCKED'
        assert (await post(client,PLAN+'/events',body))['replayed']
        assert (await client.post(BASE+'/proposals',json=proposal(facts,request_id='stale'))).status_code==409


async def test_atomic_progression_failure_rolls_back_target_and_allows_same_key_retry(history,tmp_path):
    async with server() as client:
        facts=await seed(client)
        await grant(client,facts)
        with sqlite3.connect(tmp_path/'runs.sqlite3') as db:
            db.execute("CREATE TRIGGER fail_progression BEFORE INSERT ON progression_proposals BEGIN SELECT RAISE(ABORT,'injected storage failure'); END")
        response=await client.post(BASE+'/proposals',json=proposal(facts))
        assert response.status_code==503,response.text
        assert (await client.get(PLAN)).json()['current'] is None
        assert (await client.get(BASE)).json()['current'] is None
        with sqlite3.connect(tmp_path/'runs.sqlite3') as db:db.execute('DROP TRIGGER fail_progression')
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        assert (await client.get(PLAN)).json()['current']['active_approved_m']==52500
        assert (await post(client,BASE+'/proposals',proposal(facts)))['record']==record


@pytest.mark.parametrize('automatic',[False,True])
async def test_automatic_relevant_refresh_supersedes_pending_but_preserves_applied_policy_target(history,automatic):
    async with server() as client:
        facts=await seed(client)
        if automatic:await grant(client,facts)
        first=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        original=(await client.get(PLAN)).json()['current']
        report={'kind':'preweek','source':'separate-self-report','source_id':'new-report','week':WEEK,'reported_at':'2026-11-25T13:00:00Z','attention':['illness']}
        await post(client,'/api/context/records',report)
        await post(client,'/api/planner/input-refresh',None)
        changed=(await client.get(PLAN)).json()['current']
        assert changed['version_id']!=original['version_id']
        assert changed['active_approved_m']==changed['original_approved_m']==(52500 if automatic else None)
        assert changed['approvals']==original['approvals'] and changed['progression_lineage']==original['progression_lineage']
        if not automatic:assert changed['proposal']['status']=='SUPERSEDED'
        assert (await client.get(BASE+'/versions/'+first['version_id']+'/replay')).json()['status']=='IDENTICAL'
        assert (await client.get(PLAN+'/versions/'+original['version_id']+'/replay')).json()['status']=='IDENTICAL'
        stale={'action':'APPROVE_TARGET','request_id':'stale-approval','expected_revision':changed['version_id'],'candidate_id':first['candidate_id'],'option_id':'calculated',
               'confirm':True,'actor':'Synthetic runner','reason':'Rejected stale candidate'}
        assert (await client.post(PLAN+'/events',json=stale)).status_code==409


async def test_read_only_empty_and_malformed_configuration(history,tmp_path):
    async with server() as client:
        for path in ('/progression?week='+WEEK,BASE,'/api/progression/policies'):
            assert (await client.get(path)).status_code==200
        assert not (tmp_path/'runs.sqlite3').exists()
        assert (await client.get('/progression',params={'policy':'</script><script>alert(1)</script>'})).status_code==422
        for config in ({'completion_gate':'NaN'},{'step_relative':'-1'},{'easier_fraction':'0.2'}, {'step_absolute_m':True}):
            response=await client.post(POLICY,json={'request_id':'invalid','expected_revision':None,'name':'Bad','actor':'Synthetic','reason':'Invalid fixture',
                'config':{'effective_from_week':WEEK,**config}})
            assert response.status_code==422,response.text
        assert not (tmp_path/'runs.sqlite3').exists()


async def test_increment_rounding_preserves_exact_nonrounded_approved_target(history):
    async with server() as client:
        facts=await seed(client,prior_target=50001)
        facts['sessions'][-1]['distances_m']={'easy':7501}
        await grant(client,facts)
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        assert record['result']['candidate_m']==52501
        assert record['result']['build_increment']['rounded_m']==2500
        assert (await client.get(PLAN)).json()['current']['active_approved_m']==52501


async def test_completion_uses_latest_eligible_prescribed_week_not_newer_open_week(history):
    async with server() as client:
        facts=await seed(client)
        recent='2026-11-23'
        baseline=(await post(client,'/api/baseline/weeks/'+recent+'/proposals',{'request_id':'newer-target','expected_revision':None,'expected_baseline':None,
            'snapshot_id':facts['snapshot']['id'],'actor':'Synthetic runner','reason':'Newer approved target with incomplete week',
            'manual_target_m':53000,'manual_target_reason':'Explicit target'}))['record']
        facts['source']=(await post(client,'/api/planner/weeks/'+recent+'/events',{'action':'APPROVE_TARGET','request_id':'approve-newer',
            'expected_revision':baseline['planner_revision_id'],'candidate_id':baseline['candidate_id'],'option_id':'manual','confirm':True,
            'actor':'Synthetic runner','reason':'Approve precise newer target'}))['record']
        for i,row in enumerate(facts['sessions']):row['distances_m']={'easy':8000 if i<4 else 7900}
        await grant(client,facts,source_week=recent)
        review=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        assert review['result']['source_week']==recent and review['result']['source_approved_m']==53000
        assert review['result']['completion']['week']==PRIOR and review['result']['completion']['ratio']=={'numerator':'49','denominator':'50'}
        assert review['result']['candidate_m']==55700 and review['result']['mode']=='BUILD'


async def test_relevant_distance_disagreement_holds_without_changing_completed_sources(history):
    from demo_recordings import example
    async with server() as client:
        facts=await seed(client)
        start=convert_datetime_to_timestamp(datetime(2026,11,25,tzinfo=timezone.utc))
        raw=example(start,records=[{'timestamp':start,'distance':0},{'timestamp':start+300,'distance':2000}],
                    events=[],laps=[],distance=3000,timer=300,elapsed=300)
        await upload(client,('distance-disagreement.fit',raw))
        facts['snapshot']=await post(client,'/api/snapshots',{'as_of':T,'mode':'EVENT_TIME_RECONSTRUCTION'})
        await grant(client,facts)
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        result=record['result']
        assert result['discrepancies'] and not result['gates']['distance_evidence']
        assert result['mode']=='HOLD' and result['candidate_m']==50000
        assert result['automatic_authorization'] is None


@pytest.mark.parametrize('missing',['pace','calendar','initial'])
async def test_missing_proof_never_invents_capacity_or_initial_target(history,missing):
    async with server() as client:
        facts=await seed(client)
        await grant(client,facts)
        if missing=='pace':
            raw=template_input(request_id='unpaced-template',name='No pace evidence',primary='EASY_AEROBIC',role='EASY',tags=[],blocks=[block('easy','EASY_VOLUME',52500)])
            template=(await post(client,'/api/workout-templates/unpaced',raw))['record']
            facts['sessions']=[{'session_id':'unpaced','template_id':'unpaced','template_version_id':template['version_id']}]
        elif missing=='calendar':
            await post(client,'/api/availability/'+WEEK,week_input(WEEK,request_id='empty-calendar',expected_revision=facts['calendar']['version_id']))
        else:
            # A week before the first approved target cannot borrow a future approval.
            body=proposal(facts,expected_source_revision=None,manual_target_m=32123,manual_target_reason='Must use baseline instead')
            record=(await post(client,'/api/progression/weeks/2026-10-19/proposals',body))['record']
            assert record['result']['mode']=='INSUFFICIENT' and not record['result']['options']
            assert record['candidate_id'] is None
            plan=(await client.get('/api/planner/weeks/2026-10-19')).json()['current']
            assert plan['active_approved_m'] is None and not plan['approvals']
            return
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        assert not record['result']['gates']['capacity']
        assert record['result']['mode']=='HOLD' and record['result']['candidate_m']==50000
        assert record['result']['automatic_authorization'] is None


async def test_completed_overage_is_deduplicated_and_never_rewritten_by_schedule_changes(history):
    async with server() as client:
        facts=await seed(client)
        review=(await post(client,BASE+'/proposals',proposal(facts,manual_target_m=80000,manual_target_reason='Explicit synthetic target')) )['record']
        approved=(await post(client,PLAN+'/events',{'action':'APPROVE_TARGET','request_id':'overage-approve','expected_revision':review['planner_revision_id'],
            'candidate_id':review['candidate_id'],'option_id':'manual','confirm':True,'actor':'Synthetic runner','reason':'Choose 80km explicitly'}))['record']
        raw=steady(92,distance=85000,elapsed=300,start=convert_datetime_to_timestamp(datetime(2026,12,1,tzinfo=timezone.utc)))
        await upload(client,('85km.fit',raw),('duplicate.fit',raw))
        claim={**census(WEEK),'observed_through':'2026-12-07T00:00:00Z','reported_at':'2026-12-07T00:00:00Z'}
        response=await client.post('/api/workload/import',files={'file':('target-census.json',json.dumps(claim),'application/json')})
        assert response.status_code==200,response.text
        snapshot=await post(client,'/api/snapshots',{'as_of':'2026-12-07T00:00:00Z','mode':'EVENT_TIME_RECONSTRUCTION'})
        before=(await client.get('/api/snapshots/'+snapshot['id'])).json()
        changed=(await post(client,PLAN+'/events',{'action':'REFRESH','request_id':'completed-refresh','expected_revision':approved['version_id'],
            'snapshot_id':snapshot['id'],'actor':'Synthetic runner','reason':'Schedule-only accounting update','cause_code':'SCHEDULE_ONLY'}))['record']
        assert (changed['original_approved_m'],changed['active_approved_m'],changed['completed_m'],changed['remaining_m'],changed['overrun_m'])==(80000,80000,85000,0,5000)
        assert len(changed['accounting']['actuals'])==1
        assert (await client.get('/api/snapshots/'+snapshot['id'])).json()==before
        assert (await client.get(PLAN+'/versions/'+approved['version_id'])).json()==approved
        assert (await client.get(PLAN+'/versions/'+approved['version_id']+'/replay')).json()['status']=='IDENTICAL'


async def test_two_real_processes_retry_race_and_stale_source_grant(tmp_path):
    path=tmp_path/'concurrent.sqlite3'
    with serve_database(path) as a,serve_database(path) as b:
        async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{a}',timeout=30) as first,httpx.AsyncClient(base_url=f'http://127.0.0.1:{b}',timeout=30) as second:
            facts=await seed(first)
            # Drain normal ingestion before racing planner transactions.
            await first.post('/api/planner/input-refresh')
            old_source=facts['source']
            facts['source']=(await first.get('/api/planner/weeks/'+PRIOR)).json()['current']
            if old_source['version_id']!=facts['source']['version_id']:
                stale=await first.post(POLICY+'/approval',json={'request_id':'old-grant','expected_revision':facts['policy']['version_id'],
                    'source_week':PRIOR,'source_revision':old_source['version_id'],'confirm':True,'actor':'Synthetic','reason':'Stale source'})
                assert stale.status_code==409
            await grant(first,facts)
            body=proposal(facts)
            outputs=await asyncio.gather(first.post(BASE+'/proposals',json=body),second.post(BASE+'/proposals',json=body))
            assert all(r.status_code==200 for r in outputs),[r.text for r in outputs]
            assert sorted(r.json()['replayed'] for r in outputs)==[False,True]
            saved=outputs[0].json()['record']
            assert outputs[1].json()['record']==saved
            plan=(await first.get(PLAN)).json()['current']
            bodies=[proposal(facts,request_id='compete-'+str(i),expected_progression=saved['version_id'],expected_revision=plan['version_id']) for i in range(2)]
            outputs=await asyncio.gather(first.post(BASE+'/proposals',json=bodies[0]),second.post(BASE+'/proposals',json=bodies[1]))
            assert sorted(r.status_code for r in outputs)==[200,409]
            assert (await first.get(BASE+'/versions/'+saved['version_id']+'/replay')).json()['status']=='IDENTICAL'
    # Restart is a public read; neither ledger is process-local state.
    with serve_database(path) as port:
        async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}') as client:
            assert len((await client.get(BASE)).json()['versions'])==2
            assert (await client.get(PLAN)).json()['current']['active_approved_m']==52500


@pytest.mark.parametrize('recapture',[False,True])
async def test_real_current_pain_supersedes_old_review_but_identical_recapture_does_not(tmp_path,monkeypatch,recapture):
    import sys
    from zoneinfo import ZoneInfo
    import test_baseline
    now=datetime.now(timezone.utc)
    today=now.astimezone(ZoneInfo('Europe/London')).date()
    next_week=today-timedelta(days=today.weekday())+timedelta(weeks=1)
    shift=next_week-date.fromisoformat(WEEK)
    module=sys.modules[__name__]
    original_recent=list(RECENT)
    shifted_prior=(date.fromisoformat(PRIOR)+shift).isoformat()
    for key,value in {'WEEK':next_week.isoformat(),'PRIOR':shifted_prior,'T':now.isoformat(),
                      'RECENT':[((date.fromisoformat(day)+shift).isoformat(),metres) for day,metres in original_recent],
                      'BASE':'/api/progression/weeks/'+next_week.isoformat(),'PLAN':'/api/planner/weeks/'+next_week.isoformat()}.items():
        monkeypatch.setattr(module,key,value)
    monkeypatch.setattr(test_baseline,'T',now.isoformat())
    with serve_database(tmp_path/'current-pain.sqlite3') as port:
        async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}',timeout=30) as client:
            facts=await seed(client,reported_at=(now-timedelta(seconds=10)).isoformat())
            await client.post('/api/planner/input-refresh')
            facts['source']=(await client.get('/api/planner/weeks/'+PRIOR)).json()['current']
            facts['snapshot']=await post(client,'/api/snapshots',{})
            initial=(await post(client,BASE+'/proposals',proposal(facts)))['record']
            assert initial['result']['mode']=='BUILD'
            await grant(client,facts)
            pending=initial
            if recapture:
                # Recapture alone carries no changed source evidence or approval restriction.
                await post(client,'/api/snapshots',{})
                current=(await client.get(PLAN)).json()['current']
                identical=(await post(client,BASE+'/proposals',proposal(facts,request_id='same-evidence-recapture',
                    expected_revision=current['version_id'],expected_progression=initial['version_id'])))['record']
                assert identical['result']['automatic_authorization'] is not None
                current=(await client.get(PLAN)).json()['current']
                raw=proposal(facts,request_id='pending-before-pain',expected_revision=current['version_id'],expected_progression=identical['version_id'],review_reason='Review before decision')
                pending=(await post(client,BASE+'/proposals',raw))['record']
            original=next(row for row in (await client.get('/api/context')).json()['records'] if row['source_id']=='ready')
            await post(client,'/api/context/records',{'kind':'preweek','source':'self-report','source_id':'ready','week':WEEK,
                'reported_at':datetime.now(timezone.utc).isoformat(),'attention':['distinct_pain'],'supersedes':original['version_id'],
                'correction_reason':'New runner report of pain'})
            await client.post('/api/planner/input-refresh')
            current=(await client.get(PLAN)).json()['current']
            assert current['proposal']['status']=='SUPERSEDED'
            latest=(await client.get('/api/snapshots/'+current['snapshot_id']+'/readiness',params={'week':WEEK,'policy_version':'fixture-readiness-v1'})).json()
            assert latest['state']=='PAIN_OR_ILLNESS_REVIEW'
            facts['source']=(await client.get('/api/planner/weeks/'+PRIOR)).json()['current']
            review=(await post(client,BASE+'/proposals',proposal(facts,request_id='old-default-snapshot-note',
                expected_revision=current['version_id'],expected_progression=pending['version_id'],note='Add a note to saved review')))['record']
            revised=(await client.get(PLAN)).json()['current']
            assert review['result']['automatic_authorization'] is None
            assert revised['approvals']==current['approvals']
            assert review['result']['mode'] in ('HOLD','RECOVERY_REVIEW')
            assert review['result']['input_authority']['state']=='SUPERSEDED_INPUTS'
            assert review['result']['input_authority']['current_readiness']['state']=='PAIN_OR_ILLNESS_REVIEW'
            assert revised['active_approved_m']==(52500 if recapture else None)
            page=await client.get('/progression',params={'week':WEEK})
            assert 'Latest published readiness:' in page.text and 'PAIN_OR_ILLNESS_REVIEW' in page.text
            assert (await client.get(BASE+'/versions/'+initial['version_id']+'/replay')).json()['status']=='IDENTICAL'


async def test_unpublished_committed_inputs_cannot_authorize_routine_target(history):
    async with server() as client:
        facts=await seed(client)
        await grant(client,facts)
        await post(client,'/api/context/records',{'kind':'preweek','source':'additional-self-report','source_id':'new-concern','week':WEEK,
            'reported_at':'2026-11-25T14:00:00Z','attention':['distinct_pain']})
        record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
        assert record['result']['input_authority']['state']=='INPUT_PUBLICATION_PENDING'
        assert not record['result']['gates']['current_inputs']
        assert record['result']['mode']=='HOLD' and record['result']['automatic_authorization'] is None
        assert (await client.get(PLAN)).json()['current']['active_approved_m'] is None
