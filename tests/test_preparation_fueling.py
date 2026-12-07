"""Optional planned practice with exact prescription and actual-source lineage."""
from copy import deepcopy
from datetime import datetime
import json

import pytest

import availability
import canonical
import context_data
import planner_refresh
import storage
import workload_inputs as wi
from demo_recordings import convert_datetime_to_timestamp
from test_availability import available, submission as calendar_input, window
from test_fit_import import upload
from test_fitness import steady
from test_imports import history, server
from test_planner import proposal as manual_proposal
from test_scheduling import future_setup, request as allocation_request
from test_taper import configure
from test_workload import coverage
from test_workout_candidates import post

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture(autouse=True)
def controlled_refresh(monkeypatch):
    run = planner_refresh.run
    monkeypatch.setattr(planner_refresh, 'run', lambda store: run(store, interval=3600))


async def future_offer(client):
    week, plan, candidate = await future_setup(client)
    await post(client, '/api/scheduling/weeks/' + week + '/reallocate', allocation_request(plan, candidate))
    state = (await client.get('/api/planned-fueling/weeks/' + week)).json()
    offer = state['offers'][0]
    raw = {'request_id': 'planned-fuel', 'expected_revision': None, 'plan_revision': offer['plan_revision'],
           'practice_status': 'PLANNED', 'actor': 'Synthetic runner', 'reason': 'Optional user-owned practice',
           'user_strategy': '\nMy own 60.123456789012345678901 g/h note\r\nNot a generated dose.\n', 'notes': ''}
    return week, offer, raw


async def test_planned_statuses_precise_text_no_readiness_effect_and_versioned_anchor(history):
    async with server() as client:
        week, offer, raw = await future_offer(client)
        api = '/api/planned-fueling/weeks/' + week
        endpoint = api + '/sessions/' + offer['session_id']
        assert offer['practice_status'] == 'OFFERED' and offer['research_status'] == 'RESEARCH_PENDING'
        before = (await client.get('/api/planner/weeks/' + week)).json()['current']
        saved = (await post(client, endpoint, raw))['record']
        assert saved['user_strategy'] == raw['user_strategy'] and saved['notes'] == ''
        assert saved['research_status'] == 'RESEARCH_PENDING' and saved['completion'] is None
        assert (await post(client, endpoint, raw))['record'] == saved
        previous = saved
        for state in ('NOT_PLANNED', 'UNKNOWN', 'OFFERED'):
            body = {**raw, 'request_id': 'status-' + state, 'expected_revision': previous['version_id'], 'practice_status': state}
            previous = (await post(client, endpoint, body))['record']
            assert previous['practice_status'] == state and previous['user_strategy'] == raw['user_strategy']
        bad = {**raw, 'request_id': 'no-fabricated-completion', 'expected_revision': previous['version_id'], 'practice_status': 'COMPLETED'}
        assert (await client.post(endpoint, json=bad)).status_code == 422
        old_report = (await post(client, '/api/activities/1/fueling', {'kind': 'fueling', 'source': 'synthetic', 'source_id': 'old-practice',
            'activity_id': 1, 'actor': 'Synthetic runner', 'reported_at': availability.now(), 'practice_status': 'COMPLETED'}))['records'][0]
        unrelated = {**bad, 'completed_report_version': old_report['version_id'], 'actual_snapshot_id': before['snapshot_id'], 'actual_activity_id': 1}
        assert (await client.post(endpoint, json=unrelated)).status_code == 422
        assert (await client.get('/api/planner/weeks/' + week)).json()['current'] == before
        assert (await client.get(api + '/versions/' + saved['version_id'])).json() == saved
        assert (await client.get('/api/planned-fueling/weeks/2026-01-05/versions/' + saved['version_id'])).status_code == 404
        # A moved/changed session with the same local ID is a different exact
        # prescription; old notes remain historical rather than silently copied.
        sessions = [deepcopy(s['submitted']) for s in before['sessions']]
        next(s for s in sessions if s['session_id'] == offer['session_id'])['purpose'] = 'Explicitly changed prescription'
        after = (await post(client, '/api/planner/weeks/' + week + '/events', {'action': 'EDIT_SESSIONS', 'request_id': 'changed-prescription',
            'expected_revision': before['version_id'], 'snapshot_id': before['snapshot_id'], 'sessions': sessions,
            'actor': 'Synthetic runner', 'reason': 'Explicit session edit, keep all previous notes'}))['record']
        current = (await client.get(api)).json()
        moved = next(o for o in current['offers'] if o['session_id'] == offer['session_id'])
        assert moved['session_version'] != offer['session_version'] and moved['current'] is None
        assert current['records'][0] == previous and after['active_approved_m'] == before['active_approved_m']


def race_clock(monkeypatch):
    value = '2027-03-15T12:00:00.000000+00:00'
    for module, name in ((availability, 'now'), (wi, 'now'), (canonical, 'knowledge_time'), (storage, 'now'), (context_data, 'now')):
        monkeypatch.setattr(module, name, lambda: value)
    return value


async def race_history(client, at):
    files = []
    for index, (start, distance) in enumerate([('2027-03-11T08:00:00+00:00', 10000), ('2027-03-14T08:00:00+00:00', 42195), ('2027-03-14T16:00:00+00:00', 42195)]):
        files.append(('race-fixture-' + str(index) + '.fit', steady(index, distance=distance, elapsed=100, start=convert_datetime_to_timestamp(datetime.fromisoformat(start)))))
    await upload(client, *files)
    census = coverage(source_id='race-week', basis='START', lower_utc='2027-03-08T00:00:00Z', upper_utc='2027-03-15T00:00:00Z', observed_through=at, reported_at=at)
    response = await client.post('/api/workload/import', files={'file': ('census.json', json.dumps(census), 'application/json')})
    assert response.status_code == 200, response.text
    snap = await post(client, '/api/snapshots', {'as_of': at, 'mode': 'AS_KNOWN'})
    week = '2027-03-08'; base = '/api/planner/weeks/' + week
    pending = (await post(client, base + '/events', manual_proposal(snap, request_id='race-training-target',
        options=[{'option_id': 'manual', 'label': 'Synthetic training target', 'target_m': 40000}])) )['record']
    plan = (await post(client, base + '/events', {'action': 'APPROVE_TARGET', 'request_id': 'race-training-approval',
        'expected_revision': pending['version_id'], 'candidate_id': pending['proposal']['candidate_id'], 'option_id': 'manual', 'confirm': True,
        'actor': 'Synthetic runner', 'reason': 'Retrospective accounting fixture only'}))['record']
    return week, snap, plan


async def test_explicit_race_link_separates_training_and_preserves_canonical_actuals_and_fueling(history, monkeypatch):
    at = race_clock(monkeypatch)
    async with server() as client:
        week, snap, before = await race_history(client, at)
        assert before['completed_m'] == 94390 and len(before['accounting']['actuals']) == 3
        policy = await configure(client, race_activity_id=2, race_snapshot_id=snap['id'])
        raw = {'action': 'REFRESH', 'request_id': 'separate-race', 'expected_revision': before['version_id'], 'snapshot_id': snap['id'],
               'actor': 'Synthetic runner', 'reason': 'Explicitly linked race separated from training', 'cause_code': 'SCHEDULE_ONLY'}
        after = (await post(client, '/api/planner/weeks/' + week + '/events', raw))['record']
        account = after['accounting']
        assert account['canonical_completed_m'] == 94390 and account['completed_m'] == 52195
        assert [a['activity_id'] for a in account['race_actuals']] == [2]
        assert [a['activity_id'] for a in account['actuals']] == [1, 3]  # Equal-distance training run stays training.
        assert after['active_approved_m'] == after['original_approved_m'] == 40000 and after['overrun_m'] == 12195
        assert next(d for d in after['day_occupancy'] if d['date'] == '2027-03-14')['completed_session_count'] == 2
        assert len(after['occupied_intervals']) == 3
        canonical_account = (await client.get('/api/planner/snapshots/' + snap['id'] + '/weeks/' + week)).json()
        assert canonical_account['completed_m'] == 94390
        assert (await client.get('/api/planner/weeks/' + week + '/versions/' + before['version_id'])).json() == before
        for record in (before, after):
            assert (await client.get('/api/planner/weeks/' + week + '/versions/' + record['version_id'] + '/replay')).json()['status'] == 'IDENTICAL'
        report_raw = {'kind': 'fueling', 'source': 'synthetic', 'source_id': 'race-practice', 'activity_id': 2, 'actor': 'Synthetic runner',
                      'reported_at': at, 'practice_status': 'COMPLETED', 'user_strategy': 'My own exact strategy', 'tolerance': 'Runner-entered observation', 'tolerance_reported_at': at}
        report = (await post(client, '/api/activities/2/fueling', report_raw))['records'][0]
        report = (await client.get('/api/fueling/versions/' + report['version_id'])).json()
        offer = (await client.get('/api/planned-fueling/weeks/' + week)).json()['offers'][0]
        endpoint = '/api/planned-fueling/weeks/' + week + '/sessions/' + offer['session_id']
        body = {'request_id': 'link-race-practice', 'expected_revision': None, 'plan_revision': policy['version_id'], 'practice_status': 'COMPLETED',
                'completed_report_version': report['version_id'], 'actual_snapshot_id': snap['id'], 'actual_activity_id': 2,
                'actor': 'Synthetic runner', 'reason': 'Explicitly link this exact completed-run report to the race event'}
        saved = (await post(client, endpoint, body))['record']
        assert saved['completion']['report']['version_id'] == report['version_id']
        assert saved['completion']['activity']['canonical_version_id'] == report['target_at_entry']['canonical_version_id']
        await post(client, '/api/activities/2/fueling', {**report_raw, 'source_id': 'separate-race-report', 'practice_status': 'UNKNOWN'})
        multiple = (await client.get('/api/planned-fueling/weeks/' + week)).json()['current_practice'][0]
        assert multiple['state'] == 'MULTIPLE_REPORTS' and multiple['practice_status'] == 'UNKNOWN'
        assert len(multiple['reports']) == 2 and multiple['completed_report']['version_id'] == report['version_id']
        # A correction with a future report time is withheld from the current
        # projection, without changing the original completed report or plan.
        future = {**report_raw, 'reported_at': '2027-03-16T12:00:00+00:00', 'practice_status': 'UNKNOWN', 'supersedes': report['version_id'], 'correction_reason': 'Synthetic future report boundary'}
        await post(client, '/api/activities/2/fueling', future)
        projection = (await client.get('/api/planned-fueling/weeks/' + week)).json()['current_practice'][0]
        assert projection['practice_status'] == 'UNKNOWN' and projection['state'] == 'CURRENT_REPORT_WITHHELD'
        assert (await client.get('/api/planned-fueling/weeks/' + week + '/versions/' + saved['version_id'])).json() == saved
        assert (await client.get('/api/planner/weeks/' + week)).json()['current'] == after
        await post(client, '/api/planner/input-refresh', {})
        assert (await client.get('/api/planner/weeks/' + week)).json()['current'] == after
