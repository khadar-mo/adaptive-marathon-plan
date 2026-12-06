"""Dated inputs, exact decisions and restart boundaries through ordinary routes."""
import asyncio
from datetime import datetime, timedelta, timezone
import json

import pytest

import context_data
import planner_refresh
from storage import Store
from test_imports import history, server
from test_planner import WEEK, BASE, capture, proposal, event, approve
from test_planner_refresh import initial, process, complete_manifest
from test_availability import submission, available, window, save
from test_context import enter, report, wellness
from test_fit_import import upload
from test_fitness import steady
from garmin_fit_sdk import convert_datetime_to_timestamp

pytestmark=pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def fit(day='2026-10-26', distance=5000.5, seed=0):
    return steady(seed,distance=distance,elapsed=1500,start=convert_datetime_to_timestamp(datetime.fromisoformat(day+'T10:00:00+00:00')))


async def latest(client, week=WEEK):
    return (await client.get('/api/planner/weeks/'+week)).json()['current']


async def test_calendar_context_precision_correction_and_handler_history(history):
    async with server() as client:
        approved=await initial(client)
        await process(client)
        calendar=available(submission(WEEK),0,[window(WEEK+'T08:00:00.123456',WEEK+'T09:00:00.123457')])
        saved=(await save(client,WEEK,calendar))['record']
        result=await process(client)
        row=await latest(client)
        assert row['source_versions']['availability']==saved['version_id']
        assert row['active_approved_m']==80000 and row['approvals']==approved['approvals']
        assert row['scheduling_status']=='UNSCHEDULED' and row['activation_status']=='BLOCKED'
        assert row['availability']['union_windows'][0]['start_utc'].endswith('08:00:00.123456+00:00')
        assert result['handlings'][0]['changed_components']==['availability']
        for source in result['handlings'][0]['sources']:
            assert (await client.get(source['url'])).status_code==200

        inputs=[report(kind='preweek',activity_id=None,week=WEEK,source_id='weekly',reported_at='2026-10-25T18:00:00Z',attention=['illness']),
                wellness(local_date=WEEK),
                {'kind':'strength','source':'self-report','source_id':'gym','local_date':WEEK,'duration_s':'1800.12345678901234567890','status':'completed'}]
        saved_context=await enter(client,inputs)
        result=await process(client)
        revised=await latest(client)
        assert revised['active_approved_m']==row['active_approved_m'] and revised['known_completed_m']==0
        assert revised['approvals']==approved['approvals'] and revised['sessions']==row['sessions']
        handling=result['handlings'][0]
        assert 'context' in handling['changed_components']
        hook=(await client.get('/api/planner/input-handlings/'+handling['id'])).json()
        assert hook['expected_revision']==revised['version_id'] and hook['authority']=='NO_APPROVAL_OR_PRESCRIPTION'
        assert hook['inputs']['snapshot']['recovery']['strength'][0]['duration_s']=='1800.12345678901234567890'
        for source in handling['sources']:
            assert (await client.get(source['url'])).status_code==200
            assert (await client.get('/api/planner/input-events/'+source['id'])).status_code==200

        before=saved_context['records'][0]
        await enter(client,{**inputs[0],'attention':[],'supersedes':before['version_id'],'correction_reason':'Correct reported flag'})
        await process(client)
        corrected=await latest(client)
        assert corrected['revision']==revised['revision']+1
        assert (await client.get('/api/planner/input-handlings/'+handling['id'])).json()==hook
        assert (await client.get(BASE+'/versions/'+revised['version_id']+'/replay')).json()['status']=='IDENTICAL'
        assert corrected['approvals']==approved['approvals']


async def test_other_week_and_capture_time_are_noop_future_feedback_is_exact_target(history):
    async with server() as client:
        await initial(client)
        await upload(client,('run.fit',fit()))
        await process(client)
        original=await latest(client)
        assert original['known_completed_m']==5001 and original['completed_m'] is None and original['remaining_m'] is None
        await save(client,'2026-11-02',submission('2026-11-02',request_id='other-week'))
        await enter(client,report(kind='preweek',activity_id=None,week='2027-03-08',source_id='distant',reported_at='2026-10-25T18:00:00Z'))
        await upload(client,('later-run.fit',fit('2026-11-02',seed=1)))
        await enter(client,[wellness(source_id='later-wellness',local_date='2026-11-02'),
            report(activity_id=2,source_id='later-run-report',reported_at='2026-11-02T11:00:00Z'),
            {'kind':'strength','source':'self-report','source_id':'later-strength','local_date':'2026-11-02','duration_s':'1800','status':'completed'}])
        await process(client)
        assert await latest(client)==original
        await client.post('/api/snapshots',json={})
        outcome=await process(client)
        assert all(not h['material_change'] for h in outcome['handlings'])
        assert await latest(client)==original
        await enter(client,report(source_id='run-rating',reported_at='2026-10-26T11:00:00Z'))
        await process(client)
        assert (await latest(client))['revision']==original['revision']+1


async def test_input_before_explicit_new_target_is_not_lost_and_stale_edit_conflicts(history):
    async with server() as client:
        original=await initial(client)
        await process(client)
        await upload(client,('run.fit',fit()))
        await complete_manifest(client)
        pending=await event(client,proposal({'id':original['snapshot_id']},request_id='new-target',expected_revision=original['version_id'],
            cause_code='USER_EDIT',options=[{'option_id':'manual','label':'Explicit choice','target_m':75000}]))
        chosen=await approve(client,pending,request_id='approve-new')
        result=await process(client)
        refreshed=await latest(client)
        assert refreshed['previous_revision_id']==chosen['version_id']
        assert refreshed['active_approved_m']==75000 and refreshed['original_approved_m']==80000
        assert refreshed['completed_m']==5001 and refreshed['remaining_m']==69999
        assert refreshed['approvals']==chosen['approvals'] and len(refreshed['approvals'])==2
        assert result['handlings'][0]['material_change']
        stale=await client.post(BASE+'/events',json={'action':'REFRESH','request_id':'stale','expected_revision':chosen['version_id'],
            'actor':'Synthetic runner','reason':'An earlier open form','snapshot_id':chosen['snapshot_id']})
        assert stale.status_code==409


async def test_settings_only_apply_to_not_closed_week(history):
    today=datetime.now(timezone.utc).date()
    future=(today-timedelta(days=today.weekday())+timedelta(days=14)).isoformat()
    async with server() as client:
        past=await initial(client)
        snapshot=await capture(client)
        base='/api/planner/weeks/'+future
        pending=await event(client,proposal(snapshot,request_id='future-plan'),base)
        # Approval helper is bound to the standard test week; this target uses its own public route.
        future_row=await event(client,{'action':'APPROVE_TARGET','request_id':'future-approve','expected_revision':pending['version_id'],
            'actor':'Synthetic runner','reason':'Choose future target','candidate_id':pending['proposal']['candidate_id'],'option_id':'manual','confirm':True},base)
        await process(client)
        previous=(await client.get('/api/runner-settings/preferences')).json()['current']
        value={'action':'SET_PREFERENCES','request_id':'cap','expected_revision':previous['version_id'],'actor':'Runner','reason':'Revised preference',
            'max_sessions_per_day':1,'strength_exercise_choices':'  Keep my text\r\n','special_constraints':[]}
        response=await client.post('/api/runner-settings/preferences',json=value)
        assert response.status_code==200,response.text
        saved=response.json()['record']
        result=await process(client)
        later=await latest(client,future)
        assert later['source_versions']['preferences']==saved['version_id']
        assert later['active_approved_m']==future_row['active_approved_m'] and later['preferences']['strength_exercise_choices']==value['strength_exercise_choices']
        assert (await latest(client))['source_versions']==past['source_versions']
        relevant=next(r for r in result['handlings'] if r['week']==future)
        source=next(s for s in relevant['sources'] if s['source']=='runner_setting_revisions')
        assert (await client.get(source['url'])).json()==saved


async def test_failed_apply_rolls_back_plan_and_retries_from_committed_sources(history,tmp_path,monkeypatch):
    original_process=planner_refresh.process_in_db
    def interrupted(*args,**kwargs):
        original_process(*args,**kwargs)
        raise ValueError('Synthetic interruption before transaction commit')
    async with server() as client:
        old=await initial(client)
        await upload(client,('run.fit',fit()))
        monkeypatch.setattr(planner_refresh,'process_in_db',interrupted)
        failed=await client.post('/api/planner/input-refresh')
        assert failed.status_code==422
        assert await latest(client)==old
        state=(await client.get('/api/planner/input-refresh')).json()
        assert state['pending']>0 and state['attempts'][0]['status']=='FAILED_RETRYABLE'
        assert state['handlings']==[]
    monkeypatch.setattr(planner_refresh,'process_in_db',original_process)
    async with server() as client:
        results=await asyncio.gather(process(client),process(client))
        now=await latest(client)
        assert now['revision']==old['revision']+1 and now['known_completed_m']==5001
        assert sum(len(r['handlings']) for r in results)==1
        assert (await client.get('/api/planner/input-refresh')).json()['pending']==0
        assert (await client.get(BASE+'/versions/'+old['version_id']+'/replay')).json()['status']=='IDENTICAL'


async def test_ingress_after_publication_defers_without_consuming_sources(history,monkeypatch):
    async with server() as client:
        old=await initial(client)
        await upload(client,('run.fit',fit()))
        original=planner_refresh.discover
        def intervening(db,at):
            original(db,at)
            # Simulate a new committed ingress event at this transaction boundary.
            # No fake FIT or canonical facts: this harmless config row uses the
            # production G6 trigger, forcing the published watermark to lag.
            db.execute("INSERT INTO context_definitions VALUES ('policy','intervening',?,?)",(json.dumps(context_data.DEFAULT_SETTINGS),at))
        monkeypatch.setattr(planner_refresh,'discover',intervening)
        deferred=await process(client)
        assert deferred['status']=='INPUT_PUBLICATION_PENDING'
        assert await latest(client)==old
        assert (await client.get('/api/planner/input-refresh')).json()['pending']>0
        monkeypatch.setattr(planner_refresh,'discover',original)
        assert (await process(client))['status']=='PROCESSED'
        assert (await latest(client))['known_completed_m']==5001


async def test_canonical_correction_moves_actual_week_preserving_linked_session_and_warning(history):
    from test_imports import submit, add_run
    from test_fit_import import zipped
    history.listed=[]
    listed=add_run(history,91,WEEK)
    history.original=zipped(fit())
    async with server() as client:
        old=await initial(client)
        await submit(client,{'from':WEEK,'to':WEEK})
        await process(client)
        first=await latest(client)
        assert first['known_completed_m']==1091
        session={'session_id':'original-run','category':'EASY','purpose':'Retain the completed prescription','distance_m':1091,'actual_activity_id':1}
        linked=await event(client,{'action':'EDIT_SESSIONS','request_id':'link-original','expected_revision':first['version_id'],
            'actor':'Synthetic runner','reason':'Link the completed run','snapshot_id':first['snapshot_id'],'sessions':[session]})
        warning=next(r for r in linked['uncertainty']['items'] if r['code']=='NO_MEDICAL_CLEARANCE')
        acknowledged=await event(client,{'action':'ACKNOWLEDGE_WARNING','request_id':'old-warning','expected_revision':linked['version_id'],
            'actor':'Synthetic runner','reason':'Keep target for later review','warning_id':warning['warning_id'],'option_id':'RETAIN_TARGET_FOR_REVIEW','confirm':True})
        next_week='2026-11-02'; next_base='/api/planner/weeks/'+next_week
        pending=await event(client,proposal({'id':first['snapshot_id']},request_id='second-week'),next_base)
        # Move the provider's accepted start into the next week through its normal import route.
        history.listed=[]
        add_run(history,91,next_week)
        history.extra_details['91']['summaryDTO']['distance']=2000.5
        await submit(client,{'from':next_week,'to':next_week})
        result=await process(client)
        moved=await latest(client)
        destination=await latest(client,next_week)
        assert moved['known_completed_m']==0 and destination['known_completed_m']==2001
        assert moved['sessions']==linked['sessions'] and moved['sessions'][0]['actual_activity_id']==1
        assert moved['active_approved_m']==80000 and moved['approvals']==acknowledged['approvals']
        assert moved['acknowledgements']==acknowledged['acknowledgements']
        assert warning['warning_id'] not in {w['warning_id'] for w in moved['uncertainty']['items']}
        assert destination['active_approved_m'] is None and destination['proposal']['status']=='SUPERSEDED'
        assert {r['week'] for r in result['handlings'] if r['material_change']}=={WEEK,next_week}
        assert (await client.get(BASE+'/versions/'+linked['version_id'])).json()==linked
        assert (await client.get(BASE+'/versions/'+linked['version_id']+'/replay')).json()['status']=='IDENTICAL'


async def test_future_run_and_historical_snapshot_do_not_replace_current_evidence(history):
    async with server() as client:
        await initial(client)
        await upload(client,('ordinary.fit',fit()))
        await process(client)
        current=await latest(client)
        await upload(client,('future.fit',fit('2039-11-01',seed=2)))
        await process(client)
        assert await latest(client)==current
        await capture(client,as_of='2026-10-25T12:00:00Z')
        outcome=await process(client)
        assert await latest(client)==current
        assert any(s['applicability']=='HISTORICAL_SNAPSHOT' for r in outcome['handlings'] for s in r['sources'])


async def test_unchanged_recompute_and_history_without_week_never_create_plan(history,tmp_path):
    async with server() as client:
        await upload(client,('existing.fit',fit()))
        assert (await process(client))['status']=='NO_PLANNING_WEEKS'
        assert await latest(client) is None
        with Store(tmp_path/'runs.sqlite3').history() as db:
            assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='planner_input_sources'").fetchone()
        snap=await capture(client)
        await approve(client,await event(client,proposal(snap)))
        await process(client)
        current=await latest(client)
        response=await client.post('/api/activities/1/canonical/recompute',json={})
        assert response.status_code==200,response.text
        await process(client)
        assert await latest(client)==current


async def test_process_stops_after_discovery_then_new_instance_catches_up(history,tmp_path,monkeypatch):
    from storage import Archive
    class ProcessStopped(BaseException):
        pass
    original=planner_refresh.process_in_db
    def stop(*args,**kwargs):
        raise ProcessStopped()
    async with server() as client:
        old=await initial(client)
        await upload(client,('run.fit',fit()))
        monkeypatch.setattr(planner_refresh,'process_in_db',stop)
        with pytest.raises(ProcessStopped):
            planner_refresh.refresh(Store(tmp_path/'runs.sqlite3',Archive(tmp_path/'archive')))
        state=(await client.get('/api/planner/input-refresh')).json()
        assert state['attempts'][0]['status']=='PENDING' and state['pending']>0
        assert await latest(client)==old
    monkeypatch.setattr(planner_refresh,'process_in_db',original)
    async with server() as client:
        await process(client)
        state=(await client.get('/api/planner/input-refresh')).json()
        assert {a['status'] for a in state['attempts']}=={'COMPLETE','RECOVERED_BY_RETRY'}
        assert (await latest(client))['revision']==old['revision']+1
        assert (await latest(client))['known_completed_m']==5001


async def test_known_source_capture_then_recapture_does_not_invent_fitness_change(history):
    async with server() as client:
        await initial(client)
        await upload(client,('prior-running-evidence.fit',fit('2026-10-19')))
        first=await process(client)
        current=await latest(client)
        assert current['known_completed_m']==0
        assert 'fitness_evidence' in first['handlings'][0]['changed_components']
        await client.post('/api/snapshots',json={})
        result=await process(client)
        assert result['handlings'][0]['status']=='NO_OP'
        assert await latest(client)==current


async def test_context_redelivery_with_new_raw_citation_is_not_a_material_change(history):
    async with server() as client:
        await initial(client)
        raw=fit()
        await upload(client,('first.fit',raw))
        value=report(kind='preweek',activity_id=None,week=WEEK,source_id='same-report',reported_at='2026-10-25T18:00:00Z')
        first=await enter(client,value)
        await process(client)
        current=await latest(client)
        response=await client.post('/api/context/records',content=json.dumps(value,indent=4),headers={'Content-Type':'application/json'})
        assert response.status_code==200,response.text
        second=response.json()
        assert first['records'][0]['version_id']==second['records'][0]['version_id']
        # The second raw export remains provenance, not a new runner decision.
        context=(await client.get('/api/context/records/'+first['records'][0]['record_id'])).json()
        assert len(context['versions'])==1 and len(context['versions'][0]['sources'])==2
        await upload(client,('renamed.fit',raw))
        result=await process(client)
        assert await latest(client)==current
        assert result['handlings'][0]['status']=='NO_OP'


async def test_sources_published_between_discovery_and_apply_are_in_material_handling(history,monkeypatch):
    from contextlib import contextmanager
    import app
    import availability
    import validation_refresh
    async with server() as client:
        await initial(client)
        await process(client)
        a=report(kind='preweek',activity_id=None,week='2027-03-08',source_id='unrelated-A',reported_at='2026-10-25T18:00:00Z')
        await enter(client,a)
        b=report(kind='preweek',activity_id=None,week=WEEK,source_id='relevant-B',reported_at='2026-10-25T18:00:00Z')
        store=app.app.state.store
        connect=store.connect
        injected=False
        @contextmanager
        def interleave(*args,**kwargs):
            nonlocal injected
            with connect(*args,**kwargs) as db:
                yield db
                boundary=(kwargs.get('write') and not injected and
                    db.execute("SELECT 1 FROM planner_refresh_attempts WHERE status='PENDING'").fetchone())
            if boundary:
                injected=True
                # Commit normal ingress and let the ordinary G6 publisher catch
                # up after discovery's commit, before the final planner writer.
                context_data.ingest(store,context_data.encoded(b).encode())
                availability.save(store,WEEK,submission(WEEK,request_id='concurrent-calendar'))
                validation_refresh.refresh(store)
        monkeypatch.setattr(store,'connect',interleave)
        result=await process(client)
        assert injected
        handling=result['handlings'][0]
        assert handling['material_change']
        sources=[(await client.get(s['event_url'])).json() for s in handling['sources']]
        ids={s['payload'].get('original',{}).get('record',{}).get('source_id') for s in sources}
        assert {'unrelated-A','relevant-B'}<=ids
        assert any(s['source']=='availability_revisions' for s in sources)
        hook=(await client.get('/api/planner/input-handlings/'+handling['id'])).json()
        assert {r['source_id'] for r in hook['inputs']['snapshot']['recovery']['feedback']}=={'unrelated-A','relevant-B'}
        assert hook['plan']['availability']['submitted']['request_id']=='concurrent-calendar'
        before=await latest(client)
        assert (await process(client))['status']=='CURRENT'
        assert await latest(client)==before


async def test_new_unassigned_timing_preserves_subtotal_and_removes_false_complete_balance(history):
    from garmin_fit_sdk import Encoder
    async with server() as client:
        await initial(client)
        await upload(client,('known.fit',fit()))
        await complete_manifest(client)
        await process(client)
        before=await latest(client)
        assert before['completed_m']==5001
        start=convert_datetime_to_timestamp(datetime.fromisoformat('2026-10-27T10:00:00+00:00'))
        encoder=Encoder()
        encoder.on_mesg(0,{'type':4,'manufacturer':1,'product':9876,'serial_number':777,'time_created':start})
        encoder.on_mesg(18,{'sport':1,'start_time':start,'timestamp':start+600,'total_distance':3000})
        encoder.on_mesg(20,{'timestamp':start,'distance':0})
        encoder.on_mesg(20,{'timestamp':start+600,'distance':3000})
        encoder.on_mesg(34,{'timestamp':start+600,'num_sessions':1})
        raw=bytes(encoder.close())
        await upload(client,('unknown-end.fit',raw))
        await process(client)
        current=await latest(client)
        assert current['revision']==before['revision']+1
        assert current['known_completed_m']==5001 and current['completed_m'] is None and current['remaining_m'] is None
        assert current['accounting']['unassigned_timing_count']==1
        assert current['active_approved_m']==80000 and current['approvals']==before['approvals']
        await upload(client,('unknown-end-again.fit',raw))
        await process(client)
        assert await latest(client)==current
