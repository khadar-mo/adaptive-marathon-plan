"""P7 atomicity and snapshot-proven identity correction regressions."""
import asyncio,json,sqlite3
import pytest
import audit_provenance,planner_refresh
from test_imports import history,server,submit
from test_fit_import import upload,resolve,zipped
from test_canonical import trace_fit
from fit_fixture import START
from runs import ConnectionProblem
from test_workout_candidates import post
from test_outcomes import setup,API as OUTCOME,BASE as PLAN

pytestmark=pytest.mark.anyio
@pytest.fixture
def anyio_backend():return 'asyncio'
@pytest.fixture(autouse=True)
def controlled(monkeypatch):
    run=planner_refresh.run;monkeypatch.setattr(planner_refresh,'run',lambda store:run(store,interval=3600))

async def test_closeout_and_provenance_rollback_then_concurrent_retry(history,tmp_path,monkeypatch):
    async with server() as c:
        plan,snap,body=await setup(c)
        def counts():
            with sqlite3.connect(tmp_path/'runs.sqlite3') as db:
                return {t:db.execute('select count(*) from '+t).fetchone()[0] if db.execute('select 1 from sqlite_master where name=?',(t,)).fetchone() else None for t in ['planner_events','planner_revisions','outcome_closeouts','computation_provenance']}
        before=counts();original=audit_provenance.finish
        def fail(db,start):
            original(db,start)
            raise RuntimeError('review interruption after closeout/provenance writes')
        monkeypatch.setattr(audit_provenance,'finish',fail)
        with pytest.raises(RuntimeError,match='review interruption'):
            await c.post(OUTCOME,json=body)
        assert counts()==before
        assert (await c.get(PLAN)).json()['current']==plan
        monkeypatch.setattr(audit_provenance,'finish',original)
        outputs=await asyncio.gather(c.post(OUTCOME,json=body),c.post(OUTCOME,json=body))
        assert [r.status_code for r in outputs]==[200,200]
        assert sorted(r.json()['replayed'] for r in outputs)==[False,True]
        assert outputs[0].json()['record']==outputs[1].json()['record']
        assert (await c.get('/api/audit/weeks/2026-10-26/replay')).json()['status']=='IDENTICAL'
        after=counts();assert after['outcome_closeouts']==1 and after['planner_revisions']==before['planner_revisions']+1

async def test_linked_original_remains_correctable_after_public_donor_merge(history):
    history.original_error=ConnectionProblem('Synthetic unavailable original')
    week='2024-02-26';base='/api/planner/weeks/'+week;api='/api/outcomes/weeks/'+week
    async with server() as c:
        await submit(c)
        snap=await post(c,'/api/snapshots',{'as_of':'2024-03-04T00:00:00Z','mode':'EVENT_TIME_RECONSTRUCTION'})
        pending=(await post(c,base+'/events',{'action':'PROPOSE_TARGET','request_id':'target','expected_revision':None,'snapshot_id':snap['id'],'actor':'Synthetic','reason':'Original linked session','cause_code':'BASELINE_INITIAL','policy_version':'synthetic-manual','options':[{'option_id':'manual','label':'Explicit target','target_m':10000}],'evidence':[{'reference':'fixture','tier':'RUNNER_DECISION','explanation':'Synthetic fixture'}]}))['record']
        plan=(await post(c,base+'/events',{'action':'APPROVE_TARGET','request_id':'target-consent','expected_revision':pending['version_id'],'candidate_id':pending['proposal']['candidate_id'],'option_id':'manual','confirm':True,'actor':'Synthetic','reason':'Explicit target'}))['record']
        plan=(await post(c,base+'/events',{'action':'EDIT_SESSIONS','request_id':'linked-original','expected_revision':plan['version_id'],'snapshot_id':snap['id'],'actor':'Synthetic','reason':'Preserve already linked session','sessions':[{'session_id':'original-run','category':'EASY','purpose':'Original prescription','distance_m':10000,'actual_activity_id':1}]}))['record']
        body={'request_id':'close','expected_revision':plan['version_id'],'expected_closeout':None,'plan_revision':plan['version_id'],'snapshot_id':snap['id'],'actor':'Synthetic','reason':'Record shortened run','confirm':True,'entries':[{'session_id':'original-run','outcome':'SHORTENED','actual_activity_id':1}]}
        saved=await post(c,api,body)
        raw=trace_fit(start=START+300)
        await upload(c,('manual.fit',raw))
        history.original_error=None;history.original=zipped(raw)
        imported=await submit(c)
        r=await resolve(c,imported,{'action':'link','activity_id':2});assert r.status_code==200,r.text
        newer=await post(c,'/api/snapshots',{'as_of':'2024-03-04T00:00:00Z','mode':'EVENT_TIME_RECONSTRUCTION'})
        account=(await c.get('/api/planner/snapshots/'+newer['id']+'/weeks/'+week)).json()
        actual=account['actuals'][0]
        assert actual['activity_id']==2 and 1 in actual['identity']['member_ids']
        outcomes=[]
        for aid in [1,2]:
            correction={**body,'request_id':'correct-'+str(aid),'expected_revision':saved['planner_revision']['version_id'],'expected_closeout':saved['record']['version_id'],'snapshot_id':newer['id'],'entries':[{'session_id':'original-run','outcome':'SHORTENED','actual_activity_id':aid}],'reason':'Correct latest measured evidence after explicit duplicate resolution'}
            r=await c.post(api,json=correction)
            outcomes.append({'submitted_id':aid,'status':r.status_code,'response':r.json().get('detail','accepted')})
        print(json.dumps({'current_owner':actual['activity_id'],'frozen_members':actual['identity']['member_ids'],'outcomes':outcomes}))
        assert any(x['status']==200 for x in outcomes),'Neither original identity nor proven current snapshot owner can correct a linked closeout'
