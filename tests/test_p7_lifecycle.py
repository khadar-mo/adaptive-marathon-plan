"""An ACTIVE prescription remains reportable after actual-driven reallocation."""
import json
from datetime import datetime,timedelta,timezone
import pytest
import availability,workload_inputs as wi,canonical,storage,context_data,planner_refresh
from test_imports import history,server
from test_scheduling import future_setup,request
from test_workout_candidates import post
from test_fit_import import upload
from test_fitness import steady
from demo_recordings import convert_datetime_to_timestamp
from test_workload import coverage

pytestmark=pytest.mark.anyio
@pytest.fixture
def anyio_backend():return 'asyncio'
@pytest.fixture(autouse=True)
def controlled(monkeypatch):
    run=planner_refresh.run;monkeypatch.setattr(planner_refresh,'run',lambda store:run(store,interval=3600))
def clock(monkeypatch,at):
    for module,name in [(availability,'now'),(wi,'now'),(canonical,'knowledge_time'),(storage,'now'),(context_data,'now')]:monkeypatch.setattr(module,name,lambda:at)

async def test_original_prescription_after_normal_actual_refresh(history,monkeypatch):
    async with server() as c:
        week,plan,candidates=await future_setup(c)
        schedule=(await post(c,'/api/scheduling/weeks/'+week+'/reallocate',request(plan,candidates)))['record']
        plan=(await c.get('/api/planner/weeks/'+week)).json()['current']
        approved=(await post(c,'/api/scheduling/weeks/'+week+'/approval',{'request_id':'review-initial-schedule','expected_revision':plan['version_id'],'expected_schedule':schedule['version_id'],'candidate_id':schedule['result']['candidate_id'],'warning_ids':[w['warning_id'] for w in schedule['result']['warnings']],'confirm':True,'actor':'Synthetic reviewer','reason':'Publish original prescription'}))['record']
        original=(await c.get('/api/planner/weeks/'+week)).json()['current']
        assert original['status']=='ACTIVE'
        first=sorted(original['sessions'],key=lambda s:s['start']['utc'])[0]
        at=week+'T11:00:00+00:00';clock(monkeypatch,at)
        start=convert_datetime_to_timestamp(datetime.fromisoformat(first['start']['utc']))
        report=await upload(c,('shortened-planned-session.fit',steady(88,distance=8000,elapsed=3600,start=start)))
        actual_id=report['activities'][0]['id']
        census=coverage(source_id='current-week-census',basis='START',lower_utc=week+'T00:00:00Z',upper_utc=at,upper_inclusive=True,observed_through=at,reported_at=at)
        r=await c.post('/api/workload/import',files={'file':('census.json',json.dumps(census),'application/json')});assert r.status_code==200,r.text
        refresh=await post(c,'/api/planner/input-refresh',{})
        current=(await c.get('/api/planner/weeks/'+week)).json()['current']
        assert current['version_id']!=original['version_id']
        end=(datetime.fromisoformat(week)+timedelta(days=7)).replace(tzinfo=timezone.utc).isoformat();clock(monkeypatch,end)
        snapshot=await post(c,'/api/snapshots',{})
        body={'request_id':'close-original-prescription','expected_revision':current['version_id'],'expected_closeout':None,'plan_revision':original['version_id'],'snapshot_id':snapshot['id'],'actor':'Synthetic reviewer','reason':'Record actual shortening of the published session','confirm':True,'entries':[{'session_id':first['session_id'],'outcome':'SHORTENED','actual_activity_id':actual_id},{'session_id':next(s['session_id'] for s in original['sessions'] if s['session_id']!=first['session_id']),'outcome':'MISSED'}]}
        old=await c.post('/api/outcomes/weeks/'+week,json=body)
        assert old.status_code==200,old.text
        closed=old.json()['record']
        assert closed['prescription_revision']==original['version_id']
        assert closed['current_prescription_revision']==current['version_id']
        assert closed['active_approved_m']==current['active_approved_m']==80000
        assert closed['sessions'][0]['plan_revision']==original['version_id']
        assert sum(s['outcome']=='SHORTENED' for s in closed['sessions'])==1
        assert sum(s['outcome']=='MISSED' for s in closed['sessions'])==1
        assert sum(s['outcome']=='UNREPORTED' for s in closed['sessions'])==1
        audit=(await c.get('/api/audit/weeks/'+week)).json()
        assert audit['acknowledgements'] and audit['acknowledgements'][-1]['decision']['warning_ids']
        replayed=(await c.get('/api/audit/weeks/'+week+'/replay')).json()
        assert replayed['status']=='IDENTICAL',[r for r in replayed['checks'] if r['status']!='IDENTICAL']
