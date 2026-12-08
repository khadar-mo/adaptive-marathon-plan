"""P7 integration regressions from independent review, through normal public routes."""
import pytest
import planner_refresh
from test_imports import history, server
from test_scheduling import setup as schedule_setup, request as schedule_request
from test_workout_candidates import post, WEEK

@pytest.fixture
def anyio_backend(): return 'asyncio'

@pytest.fixture(autouse=True)
def quiet_timer(monkeypatch):
    run=planner_refresh.run
    monkeypatch.setattr(planner_refresh,'run',lambda store:run(store,interval=3600))

@pytest.mark.anyio
async def test_scheduler_spikes_are_counted_in_audit(history):
    async with server() as client:
        plan,candidate,_=await schedule_setup(client)
        scheduled=(await post(client,'/api/scheduling/weeks/'+WEEK+'/reallocate',schedule_request(plan,candidate)))['record']
        spikes=[w for w in scheduled['result']['warnings'] if w['code']=='SESSION_DISTANCE_REVIEW']
        assert len(spikes)==1 and spikes[0]['source']=='long-1', scheduled['result']['warnings']
        audit=(await client.get('/api/audit/weeks/'+WEEK)).json()
        assert (await client.get('/api/audit/weeks/'+WEEK,params={'version':plan['version_id']})).json()['monitoring']['flagged_session_spikes']==0
        assert audit['monitoring']['flagged_session_spikes']==len(spikes), {'audit_count':audit['monitoring']['flagged_session_spikes'],'saved_warnings':spikes}

@pytest.mark.anyio
@pytest.mark.parametrize('early_acquisition', [False, True])
async def test_joined_audit_prediction_chronology_and_evaluation_integrity(history, monkeypatch, early_acquisition):
    from datetime import datetime, timedelta, timezone
    import app, availability, canonical, context_data, fitness, source_receipts, storage
    import workload_inputs as wi
    from demo_recordings import convert_datetime_to_timestamp
    from test_fit_import import upload
    from test_fitness import steady
    from test_validation import current as capture, whole, label
    from test_planner import proposal
    base=datetime.now(timezone.utc).replace(microsecond=0)+timedelta(seconds=2)
    train,target=base-timedelta(days=1),base+timedelta(days=1)
    week=(target.date()-timedelta(days=target.weekday())).isoformat()
    def clock(value):
        stamp=value.isoformat(timespec='microseconds')
        for module,name in [(wi,'now'),(availability,'now'),(canonical,'knowledge_time'),(storage,'now'),(context_data,'now')]:
            monkeypatch.setattr(module,name,lambda:stamp)
        return stamp
    clock(base)
    async with server() as client:
        await upload(client,('review-train.fit',steady(0,elapsed=300,start=convert_datetime_to_timestamp(train))))
        if early_acquisition:
            await upload(client,('review-outcome.fit',steady(1,elapsed=320,start=convert_datetime_to_timestamp(target))))
        first=await capture(client)
        source=await whole(client,first,1)
        await label(client,source['ref'])
        before=await capture(client)
        source=await whole(client,before,1)
        prediction=await post(client,'/api/validation/predictions',{'snapshot_id':before['id'],'benchmark':'Independent heldout review','scheduled_start':target.isoformat(),'distance_m':'1000','kind':'PROSPECTIVE','riegel_observation_id':source['observation_id']})
        path='/api/planner/weeks/'+week
        pending=(await post(client,path+'/events',proposal(before)))['record']
        await post(client,path+'/events',{'action':'APPROVE_TARGET','request_id':'review-target-consent','expected_revision':pending['version_id'],'candidate_id':pending['proposal']['candidate_id'],'option_id':'manual','confirm':True,'actor':'Synthetic reviewer','reason':'Explicit audit fixture only'})
        evaluated_at=clock(base+timedelta(days=2))
        await upload(client,('review-outcome.fit',steady(1,elapsed=320,start=convert_datetime_to_timestamp(target))))
        snap=await capture(client)
        actual=await whole(client,snap,2)
        await label(client,actual['ref'])
        snap=await capture(client)
        actual=await whole(client,snap,2)
        qualified=await post(client,'/api/validation/predictions/'+prediction['id']+'/outcomes',{'outcome_snapshot_id':snap['id'],'outcome_observation_id':actual['observation_id']})
        assert qualified['status']=='QUALIFIED', qualified
        audit='/api/audit/weeks/'+week
        early=(await client.get(audit+'/export',params={'as_of':evaluated_at})).json()
        assert [e['status'] for e in early['prospective_ledger']['evaluations']]==['QUALIFIED']
        qualification=early['prospective_ledger']['evaluation_audits'][0]
        assert qualification['status']==('EXCLUDED' if early_acquisition else 'QUALIFIED')
        assert ('FORECAST_NOT_FROZEN_BEFORE_OUTCOME_ACQUISITION' in qualification['reasons'])==early_acquisition
        later_at=clock(base+timedelta(days=3))
        # Synthetic source receipt demonstrates a later identity discovery;
        # no original prediction or outcome payload is changed by this step.
        store=app.app.state.store
        with store.connect(write=True,create=True) as db:
            db.execute('INSERT INTO activity_sources VALUES(?,?,?,?,?)',(2,'original',source['ref']['source_sha256'],'fit',later_at))
            source_receipts.observe_group(db,2,later_at,{'basis':'SYNTHETIC_RECORDED_IDENTITY','import_id':None,'issue_id':None,'review_event_ids':[]})
        await post(client,'/api/snapshots/refresh',{})
        latest=(await client.get(audit+'/export')).json()
        evaluations=latest['prospective_ledger']['evaluations']
        assert evaluations[-1]['status']=='EXCLUDED' and evaluations[-1]['reasons']==['LATER_DISCOVERED_WORKOUT_OVERLAP']
        assert (await client.get(audit+'/export',params={'as_of':evaluated_at})).json()==early
        assert latest['prospective_ledger']['predictions']==early['prospective_ledger']['predictions']==[prediction]
        replay=(await client.get(audit+'/replay')).json()
        assert replay['status']=='IDENTICAL',replay
        # Negative control on this isolated synthetic database: joined replay
        # must notice a changed frozen outcome payload with unchanged identity.
        damaged={**evaluations[-1],'observed_seconds':'9999'}
        with store.connect(write=True,create=True) as db:
            db.execute('UPDATE fm_evaluations SET payload=? WHERE id=?',(fitness.pack(damaged),damaged['id']))
        response=(await client.get(audit+'/replay')).json()
        assert response['status']=='MISMATCH',response

@pytest.mark.anyio
async def test_exact_closeout_source_correction_keeps_original_prescription(history):
    from datetime import datetime
    from demo_recordings import convert_datetime_to_timestamp
    from test_fit_import import upload
    from test_fitness import steady
    from test_outcomes import setup as outcome_setup, API, AUDIT
    from test_planner import BASE, proposal, event, approve, capture
    async with server() as client:
        plan,actual,body=await outcome_setup(client)
        # Change only the deliberately approved current target; keep 80,000m
        # original evidence. A new prescription explicitly totals 30,000m.
        pending=await event(client,proposal(actual,request_id='reduce-current',expected_revision=plan['version_id'],cause_code='USER_EDIT',options=[{'option_id':'manual','label':'Explicit current target','target_m':30000}]))
        revised=await approve(client,pending,request_id='approve-current')
        prescribed=await event(client,{'action':'EDIT_SESSIONS','request_id':'current-prescription','expected_revision':revised['version_id'],'snapshot_id':actual['id'],'actor':'Synthetic reviewer','reason':'Explicit current prescription','sessions':[{'session_id':key,'category':'EASY','purpose':'Synthetic outcome proof','distance_m':m} for key,m in [('short',10000),('missed',8000),('unknown',12000)]]})
        first_body={**body,'expected_revision':prescribed['version_id'],'plan_revision':prescribed['version_id']}
        response=await client.post(API,json=first_body)
        assert response.status_code==200,response.text
        first=response.json()['record']; first_plan=response.json()['planner_revision']
        assert (first['original_approved_m'],first['active_approved_m'],first['completed_m'],first['shortfall_m'])==(80000,30000,10501,19499)
        assert first['adherence']['distance_fraction']=={'numerator':10501,'denominator':30000}
        assert first['adherence']['unlinked_actual_ids']==[2]
        assert first['adherence']['session_counts']=={'COMPLETED':0,'SHORTENED':1,'MISSED':1,'UNREPORTED':1}
        old_view=(await client.get(AUDIT,params={'version':first_plan['version_id']})).json()
        start=convert_datetime_to_timestamp(datetime.fromisoformat('2026-10-26T10:00:00+00:00'))
        from test_fit_import import zipped
        from test_imports import add_run, submit
        history.listed=[]
        row=add_run(history,91,'2026-10-26')
        row.update(startTimeLocal='2026-10-26 10:00:00',startTimeGMT='2026-10-26 10:00:00',distance=8000.50,elapsedDuration=3600,duration=3600,movingDuration=3600)
        history.extra_details['91']['summaryDTO'].update(distance=8000.50,elapsedDuration=3600,duration=3600,movingDuration=3600,startTimeLocal='2026-10-26 10:00:00',startTimeGMT='2026-10-26 10:00:00')
        history.original=zipped(steady(0,distance=8000.50,elapsed=3600,start=start))
        imported=await submit(client,{'from':'2026-10-26','to':'2026-10-26'})
        assert imported['state']=='complete', imported
        canonical=(await client.get('/api/activities/1/canonical')).json()
        assert canonical['trace']['header']['distance_m']==8000.50
        current_snapshot=await capture(client,as_of='2026-11-02T00:00:00Z')
        correction={**first_body,'request_id':'correct-measured-source','expected_revision':first_plan['version_id'],'expected_closeout':first['version_id'],'snapshot_id':current_snapshot['id'],'reason':'Corrected canonical measurement; preserve original closeout'}
        response=await client.post(API,json=correction)
        assert response.status_code==200,response.text
        second=response.json()['record']
        assert (second['completed_m'],second['shortfall_m'])==(10502,19498)
        assert second['sessions'][0]['actual_m']==8001
        assert second['sessions'][0]['actual']['canonical_version_id']!=first['sessions'][0]['actual']['canonical_version_id']
        assert second['prescription_revision']==first['prescription_revision'] and second['previous_id']==first['version_id']
        assert (await client.get(AUDIT,params={'version':first_plan['version_id']})).json()==old_view
        assert (await client.get(AUDIT+'/replay')).json()['status']=='IDENTICAL'
