"""Public P5 recovery responses and separate exact reduction consent."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from zoneinfo import ZoneInfo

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


async def setup(client,*,concern=False,weeks_ahead=1):
    week,plan,candidate=await future_setup(client,weeks_ahead=weeks_ahead)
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


async def test_quality_response_uses_explicit_easy_dates_and_retains_workout_history(history):
    async with server() as client:
        week=await setup(client,concern=True);base='/api/recovery/weeks/'+week;choices='/api/workout-candidates/weeks/'+week
        old=(await client.get(choices)).json()['current'];plan=(await client.get('/api/planner/weeks/'+week)).json()['current']
        body=deepcopy(old['submitted']);body.update(request_id='allow-easy-wednesday',expected_revision=plan['version_id'],expected_candidates=old['version_id'])
        quality=next(t for t in body['templates'] if t['template_id']=='quality')
        easy=next(t for t in body['templates'] if t['template_id']=='easy')
        easy['dates']+=quality['dates']
        await post(client,choices+'/proposals',body)
        value=await raw(client,week);value['config']['response']='EASY_INSTEAD_OF_QUALITY';value['replace_workout_policy']=True
        saved=(await post(client,base+'/apply-feedback',value))['record']
        schedule=(await client.get('/api/scheduling/weeks/'+week)).json()['current']
        assert schedule['result']['future_m']==80000
        assert sum(s['accounting']['work_m'] for s in schedule['result']['sessions'])==0
        assert {s['date'] for s in schedule['result']['sessions']}<=set(easy['dates']+[week])
        assert saved['result']['action']=='QUALITY_TO_EASY' and saved['result']['attempt_outcome']=='CHANGED'
        assert saved['result']['proposal']['status']=='PENDING_APPROVAL'
        assert (await client.get(choices+'/versions/'+old['version_id'])).json()==old
        assert (await client.get(base+'/versions/'+saved['version_id']+'/replay')).json()['status']=='IDENTICAL'


def gym(week,**kw):
    tuesday=(datetime.fromisoformat(week)+timedelta(days=1)).date().isoformat()
    return {'session_id':'gym-1','name':'Runner-owned strength','duration_s':'3600','heavy_lower':'yes',
        'windows':[{'start_utc':week+'T05:00:00Z','end_utc':week+'T06:00:00Z'},
                   {'start_utc':tuesday+'T05:00:00Z','end_utc':tuesday+'T06:00:00Z'}],**kw}


async def test_heavy_strength_alternative_joint_feasibility_exact_weight_and_zero_metres(history):
    async with server() as client:
        week=await setup(client);body=await raw(client,week)
        body['config'].update(lambda_sc='1.123456789012345678901234567890',planned_strength=[gym(week)])
        saved=(await post(client,'/api/recovery/weeks/'+week+'/apply-feedback',body))['record']
        strength=saved['result']['strength'];selected=strength['selected'][0]
        tuesday=(datetime.fromisoformat(week)+timedelta(days=1)).date().isoformat()
        assert selected['start_utc'].startswith(tuesday+'T05:00:00')
        assert {a['proximity_pairs'] for a in strength['alternatives']}=={0,1}
        assert strength['lambda_sc']==body['config']['lambda_sc'] and strength['running_metres']==0
        schedule=(await client.get('/api/scheduling/weeks/'+week)).json()['current']['result']
        assert schedule['future_m']==80000 and schedule['score']['strength_adjacency']==0
        assert saved['result']['joint_status']=='FEASIBLE'
        assert (await client.get('/api/recovery/weeks/'+week+'/versions/'+saved['version_id']+'/replay')).json()['status']=='IDENTICAL'


async def test_missing_strength_slots_cannot_activate_or_delete_required_session(history):
    async with server() as client:
        week=await setup(client);body=await raw(client,week)
        body['config']['planned_strength']=[gym(week,windows=[])]
        saved=(await post(client,'/api/recovery/weeks/'+week+'/apply-feedback',body))['record']
        assert saved['result']['joint_status']=='FEASIBILITY_UNCERTAIN'
        assert saved['result']['strength']['required_planned_ids']==['gym-1']
        schedule=(await client.get('/api/scheduling/weeks/'+week)).json()['current']['result']
        assert schedule['target_m']==80000 and 'STRENGTH_PLACEMENT_UNRESOLVED' in schedule['activation_blockers']


async def test_completed_strength_replaces_plan_and_uses_actual_interval_once(history):
    async with server() as client:
        week=await setup(client,weeks_ahead=0)
        instant=datetime.now(timezone.utc)-timedelta(minutes=2)
        receipt=await post(client,'/api/context/records',{'kind':'strength','source':'recovery-test','source_id':'gym-completed',
            'local_date':instant.date().isoformat(),'timezone':'UTC','observed_at':instant.isoformat(),'duration_s':'60','status':'completed',
            'lower_body_emphasis':'yes','exercises':[{'name':'Runner exercise','sets':2,'load':'42.123456789012345678901','load_unit':'kg'}]})
        await post(client,'/api/snapshots/refresh',{});await post(client,'/api/planner/input-refresh',{})
        link=receipt['records'][0]['record_id'];body=await raw(client,week)
        body['config']['planned_strength']=[gym(week,completed_record_id=link)]
        saved=(await post(client,'/api/recovery/weeks/'+week+'/apply-feedback',body))['record']
        strength=saved['result']['strength'];assert strength['selected']==[] and len(strength['completed_links'])==1
        assert strength['completed_links'][0]['record_id']==link and strength['running_metres']==0
        with app.app.state.store.history() as db:
            facts=json.loads(db.execute('SELECT inputs FROM scheduling_versions WHERE id=?',(saved['schedule_version_id'],)).fetchone()[0])
        assert len(facts['strength_intervals'])==1 and facts['strength_intervals'][0]['id']=='strength-'+receipt['records'][0]['version_id']
        assert all(not o['id'].startswith('planned-strength-') for o in facts['calendar_query']['occupied'])
        assert saved['result']['target_after_m']==80000


async def test_unrelated_old_completion_cannot_remove_this_weeks_planned_session(history):
    async with server() as client:
        record=(await post(client,'/api/context/records',{'kind':'strength','source':'recovery-test','source_id':'old-gym',
            'local_date':'2026-10-01','timezone':'Europe/London','observed_at':'2026-10-01T08:00:00Z','duration_s':'3600','status':'completed'}))['records'][0]
        week=await setup(client);body=await raw(client,week)
        body['config']['planned_strength']=[gym(week,completed_record_id=record['record_id'])]
        base='/api/recovery/weeks/'+week;before=(await client.get(base)).json()
        response=await client.post(base+'/apply-feedback',json=body)
        assert response.status_code==422 and 'overlap' in response.json()['detail']
        assert (await client.get(base)).json()==before


@pytest.mark.parametrize('start,duration,expected',[
    ('2026-12-13T23:30:00Z','3600','OVERLAPS_WEEK'),
    ('2026-12-14T00:30:00+01:00','3600','OVERLAPS_WEEK'),
    ('2026-12-20T23:30:00Z','3600','OVERLAPS_WEEK'),
    ('2026-12-13T23:00:00Z','3600','REJECT'),
    ('2026-12-21T00:00:00Z','3600','REJECT'),
    ('2026-12-14T12:00:00Z','0','REJECT'),
    (None,'3600','UNKNOWN'),
    ('2026-10-01T08:00:00Z',None,'UNKNOWN'),
    ('2026-12-20T23:59:59.999999Z',None,'UNKNOWN'),
    ('2026-12-21T00:00:00Z',None,'REJECT'),
    ('2026-12-22T08:00:00Z',None,'REJECT'),
])
def test_completion_uses_utc_overlap_with_explicit_missing_time(start,duration,expected):
    actual={'observed_at':start,'duration_s':duration}
    if expected=='REJECT':
        with pytest.raises(recovery.ReviewRequired):recovery.completion_timing(actual,'2026-12-14')
    else:assert recovery.completion_timing(actual,'2026-12-14')==expected


async def test_date_only_old_completion_is_rejected_without_revising_plan(history):
    async with server() as client:
        record=(await post(client,'/api/context/records',{'kind':'strength','source':'recovery-test','source_id':'undated-gym',
            'local_date':'2026-10-01','timezone':'Europe/London','duration_s':'3600','status':'completed'}))['records'][0]
        week=await setup(client);body=await raw(client,week)
        body['config']['planned_strength']=[gym(week,completed_record_id=record['record_id'])]
        base='/api/recovery/weeks/'+week;before=(await client.get(base)).json()
        response=await client.post(base+'/apply-feedback',json=body)
        assert response.status_code==422 and 'possible source-date interval' in response.json()['detail']
        assert (await client.get(base)).json()==before


@pytest.mark.parametrize('local_date,zone,duration,expected',[
    ('2026-10-01','Europe/London','3600','REJECT'),
    ('2026-12-12','Europe/London','3600','REJECT'),
    ('2026-12-13','Europe/London','3600','UNKNOWN'),
    ('2026-12-13','Pacific/Honolulu','3600','UNKNOWN'),
    ('2026-12-21','Pacific/Kiritimati','3600','UNKNOWN'),
    ('2026-12-21','Europe/London','3600','REJECT'),
    ('2026-12-21','America/New_York','3600','REJECT'),
    ('2026-10-01','Europe/London',None,'UNKNOWN'),
    ('2026-12-21','Europe/London',None,'REJECT'),
    ('2026-12-21','America/New_York',None,'REJECT'),
    ('2026-12-21','Pacific/Kiritimati',None,'UNKNOWN'),
])
def test_date_only_completion_uses_source_timezone_possible_interval(local_date,zone,duration,expected):
    actual={'local_date':local_date,'timezone':zone,'duration_s':duration,'observed_at':None}
    if expected=='REJECT':
        with pytest.raises(recovery.ReviewRequired):recovery.completion_timing(actual,'2026-12-14')
    else:assert recovery.completion_timing(actual,'2026-12-14')==expected


@pytest.mark.parametrize('timestamped',[True,False])
async def test_completion_starting_after_week_is_rejected_without_duration_or_writes(history,timestamped):
    async with server() as client:
        today=datetime.now(ZoneInfo('Europe/London')).date()
        monday=today-timedelta(days=today.weekday())
        instant=datetime.combine(monday,datetime.min.time(),ZoneInfo('Europe/London'))
        entry={'kind':'strength','source':'recovery-test','source_id':'later-missing-duration-gym',
            'local_date':monday.isoformat(),'timezone':'Europe/London','status':'completed'}
        if timestamped:entry['observed_at']=instant.isoformat()
        record=(await post(client,'/api/context/records',entry))['records'][0]
        week=await setup(client,weeks_ahead=-1);body=await raw(client,week)
        body['config']['planned_strength']=[gym(week,completed_record_id=record['record_id'])]
        base='/api/recovery/weeks/'+week;before=(await client.get(base)).json()
        response=await client.post(base+'/apply-feedback',json=body)
        assert response.status_code==422 and 'starts after' in response.json()['detail']
        assert (await client.get(base)).json()==before


async def test_completion_genuinely_missing_time_retains_review(history):
    async with server() as client:
        record=(await post(client,'/api/context/records',{'kind':'strength','source':'recovery-test','source_id':'today-undated-gym',
            'local_date':datetime.now(timezone.utc).date().isoformat(),'timezone':'UTC','duration_s':'3600','status':'completed'}))['records'][0]
        week=await setup(client,weeks_ahead=0);body=await raw(client,week)
        body['config']['planned_strength']=[gym(week,completed_record_id=record['record_id'])]
        saved=(await post(client,'/api/recovery/weeks/'+week+'/apply-feedback',body))['record']
        assert saved['result']['strength']['completed_links'][0]['timing']=='UNKNOWN'
        assert saved['result']['strength']['unknown_times']==[record['version_id']]
        schedule=(await client.get('/api/scheduling/weeks/'+week)).json()['current']
        assert 'STRENGTH_TIME_UNKNOWN' in schedule['result']['activation_blockers']
        # Elapsed windows can also make this current week infeasible. Neither
        # outcome may activate the plan or treat the unknown time as clearance.
        assert (await client.get('/api/planner/weeks/'+week)).json()['current']['activation_status']=='BLOCKED'


async def test_new_feedback_background_pending_lifetime_stale_consent_and_retry(history):
    async with server() as client:
        week=await setup(client);base='/api/recovery/weeks/'+week
        first=(await post(client,base+'/apply-feedback',await raw(client,week)))['record']
        await report(client,1,'8');await post(client,'/api/planner/input-refresh',{})
        mixed=(await client.get(base)).json()['current'];assert mixed['readiness']['state']=='MIXED' and mixed['result']['proposal'] is None
        await report(client,2,'8');await post(client,'/api/planner/input-refresh',{})
        persistent=(await client.get(base)).json()['current'];assert persistent['readiness']['state']=='PERSISTENT_CONCERN'
        assert persistent['result']['proposal']['status']=='PENDING_APPROVAL'
        state=(await client.get('/api/planner/weeks/'+week)).json()['current'];assert state['active_approved_m']==80000 and state['proposal']['status']=='PENDING_APPROVAL'
        await post(client,'/api/planner/input-refresh',{})
        assert (await client.get(base)).json()['current']==persistent
        await post(client,'/api/context/records',{'kind':'preweek','source':'recovery-test','source_id':'new-pain','week':week,
            'reported_at':datetime.now(timezone.utc).isoformat(),'attention':['distinct_pain']})
        assert (await client.post(base+'/approval',json=approval(persistent))).status_code==409
        await post(client,'/api/planner/input-refresh',{})
        pain=(await client.get(base)).json()['current'];assert pain['readiness']['state']=='PAIN_OR_ILLNESS_REVIEW'
        assert pain['result']['allocation_status']=='REVIEW'
        assert (await post(client,base+'/apply-feedback',first['submitted']))['record']==first
        assert (await client.get(base)).json()['current']==pain
        handling=(await client.get('/api/planner/input-refresh',params={'week':week})).json()['handlings'][0]
        assert handling['handler_inputs']['P5']['status']=='RECOVERY_RESPONSE_RECORDED'
        audit=(await client.get('/api/audit/weeks/'+week)).json()
        assert audit['input_handlings'][-1]=={k:v for k,v in handling.items() if k!='id'}
        replay=(await client.get('/api/audit/weeks/'+week+'/replay')).json()
        assert replay['status']=='IDENTICAL',replay
        assert {'recovery_versions','scheduling_versions','planner_input_handlings'} <= {r['family'] for r in replay['checks']}


async def test_recovery_failure_rolls_back_p0_p3_p4_and_pending_proposal(history,monkeypatch):
    async with server() as client:
        week=await setup(client);base='/api/recovery/weeks/'+week
        first=(await post(client,base+'/apply-feedback',await raw(client,week)))['record']
        before=(await client.get('/api/planner/weeks/'+week)).json()['current']
        await report(client,1,'8')
        original=recovery.calculate
        monkeypatch.setattr(recovery,'calculate',lambda inputs:(_ for _ in ()).throw(RuntimeError('Synthetic recovery interruption')))
        with pytest.raises(RuntimeError,match='Synthetic recovery interruption'):planner_refresh.refresh(app.app.state.store)
        assert (await client.get(base)).json()['current']==first
        assert (await client.get('/api/planner/weeks/'+week)).json()['current']==before
        monkeypatch.setattr(recovery,'calculate',original)
        await post(client,'/api/planner/input-refresh',{})
        assert (await client.get(base)).json()['current']['readiness']['state']=='MIXED'


@pytest.mark.parametrize(('end','start','heavy','threshold','expected'),[
    ('2026-12-14T08:00:00Z','2026-12-15T07:59:59.999999Z','yes','86400',1),
    ('2026-12-14T08:00:00Z','2026-12-15T08:00:00Z','yes','86400',0),
    ('2026-12-14T08:00:00Z','2026-12-15T07:00:00Z','no','86400',0),
    ('2026-12-14T08:00:00Z','2026-12-15T07:00:00Z','unknown','86400',0),
    ('2027-03-27T09:00:00Z','2027-03-28T09:00:00+01:00','yes','86400',1),
    ('2026-12-14T08:00:00Z','2026-12-14T08:00:00Z','yes','0.000000000000000000000001',1),
])
def test_strength_proximity_exact_threshold_and_dst(end,start,heavy,threshold,expected):
    # Freeze a minimal independent score input; no solver calendar search is involved.
    from fractions import Fraction
    import workout_candidates as wc
    session={'role':'PRIMARY_QUALITY','distance_m':1000,'date':start[:10],'original_date':start[:10],'original_m':1000,
        'start_utc':start,'template_id':'q','session_id':'q','history':{'status':'UNKNOWN'}}
    facts={'plan':{'active_approved_m':1000,'sessions':[]},'strength_intervals':[{'id':'gym','end_utc':end}],
        'workouts':{'templates':[]},'candidate':{'result':{'selected':[]}}}
    # Quality change signatures are orthogonal to this arithmetic boundary.
    from unittest.mock import patch
    config={'weights':{k:'0' for k in ('concentration','spike','hard_adjacency','strength_adjacency','moved')},
        'strength_policy':{'heavy_lower':{'gym':heavy},'threshold_s':threshold,'lambda_sc':'1.000000000000000000000000001'}}
    with patch.object(schedule_solver,'quality_changes',return_value=[]):
        _,score=schedule_solver.score([session],facts,config,(0,0))
    assert score['strength_adjacency']==expected
    assert Fraction(int(score['context']['numerator']),int(score['context']['denominator']))==expected*Fraction(1000000000000000000000000001,1000000000000000000000000000)
