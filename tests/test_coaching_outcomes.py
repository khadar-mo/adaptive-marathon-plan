"""Descriptive outcome report, through public synthetic ingress and closeout."""
import pytest
from datetime import datetime, timedelta
import json

from test_imports import history, server
from test_outcomes import setup, API, WEEK
from test_planner import capture, proposal, event
from test_fit_import import upload
from test_fitness import steady
from demo_recordings import convert_datetime_to_timestamp
from test_workload import coverage


async def post(client, url, body):
    response = await client.post(url, json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def additional_week(client, week, target, actuals, prescriptions, entries, complete=True):
    """Public data entry, with independent expected numbers supplied by each case."""
    path = '/api/planner/weeks/' + week
    for offset, distance in enumerate(actuals):
        start = datetime.fromisoformat(week + 'T10:00:00+00:00') + timedelta(days=offset)
        await upload(client, (f'{week}-{offset}.fit', steady(70 + offset, distance=distance, elapsed=3600,
            start=convert_datetime_to_timestamp(start))))
    end = (datetime.fromisoformat(week) + timedelta(days=7)).isoformat() + 'Z'
    if complete:
        census = coverage(source_id='census-' + week, basis='START', lower_utc=week+'T00:00:00Z',
            upper_utc=end, upper_inclusive=False, observed_through=end, reported_at=end)
        response = await client.post('/api/workload/import', files={'file': ('census.json', json.dumps(census), 'application/json')})
        assert response.status_code == 200, response.text
    snapshot = await capture(client, as_of=end)
    pending = await event(client, proposal(snapshot, request_id='target-' + week,
        options=[{'option_id': 'manual', 'label': 'Synthetic target', 'target_m': target}]), base=path)
    plan = await event(client, {'action': 'APPROVE_TARGET', 'request_id': 'approve-' + week,
        'expected_revision': pending['version_id'], 'candidate_id': pending['proposal']['candidate_id'], 'option_id': 'manual',
        'confirm': True, 'actor': 'Synthetic runner', 'reason': 'Explicit historical target'}, base=path)
    plan = await event(client, {'action': 'EDIT_SESSIONS', 'request_id': 'sessions-' + week, 'expected_revision': plan['version_id'],
        'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Recorded roles', 'sessions': prescriptions}, base=path)
    accepted = (await client.get('/api/snapshots/' + snapshot['id'] + '/planner')).json()['actuals']
    week_actuals = sorted((a for a in accepted if week <= a['start_utc'][:10] < end[:10]), key=lambda a: a['start_utc'])
    linked = [{**entry, **({'actual_activity_id': week_actuals[entry['actual_index']]['activity_id']} if 'actual_index' in entry else {})} for entry in entries]
    for entry in linked:
        entry.pop('actual_index', None)
    saved = await post(client, '/api/outcomes/weeks/' + week, {'request_id': 'close-' + week,
        'expected_revision': plan['version_id'], 'expected_closeout': None, 'plan_revision': plan['version_id'],
        'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Reported historical outcomes', 'confirm': True, 'entries': linked})
    return saved

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def controlled_refresh(monkeypatch):
    import planner_refresh
    run = planner_refresh.run
    monkeypatch.setattr(planner_refresh, 'run', lambda store: run(store, interval=3600))


async def test_empty_read_only_report_and_range_validation(history, tmp_path):
    async with server() as client:
        response = await client.get('/api/coaching-outcomes')
        assert response.status_code == 200, response.text
        result = response.json()
        assert len(result['weeks']) == 12
        assert all(row['status'] == 'NO_PLAN' for row in result['weeks'])
        assert result['metrics']['distance_adherence']['percent'] is None
        assert result['causal_benefit'] == 'NOT_ESTABLISHED'
        assert result['adaptation']['feedback_coverage']['denominator'] == 0
        assert not (tmp_path / 'runs.sqlite3').exists()
        for url in ('/api/coaching-outcomes', '/coaching-outcomes'):
            for query in ({'from_week': '2026-11-17'}, {'from_week': '2026-11-23', 'to_week': '2026-11-16'},
                          {'from_week': '2020-01-06', 'to_week': '2026-11-16'}, {'as_of': '2099-01-01T00:00:00Z'}):
                assert (await client.get(url, params=query)).status_code == 422
        page = await client.get('/coaching-outcomes')
        assert page.status_code == 200
        assert 'No observations available' in page.text
        assert 'Coaching benefit is not established' in page.text


async def test_existing_closeout_is_one_observation_with_unknowns_and_source_links(history):
    async with server() as client:
        plan, snapshot, raw = await setup(client)
        response = await client.post(API, json=raw)
        assert response.status_code == 200, response.text
        saved = response.json()
        query = {'from_week': WEEK, 'to_week': WEEK}
        report = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert report['metrics']['distance_adherence']['numerator'] == 10501
        assert report['metrics']['distance_adherence']['denominator'] == 80000
        assert report['metrics']['explicitly_missed'] | {} == {
            'numerator': 1, 'denominator': 2, 'percent': '50.00',
            'denominator_basis': 'Reported session outcomes in closed weeks; unreported sessions are excluded.',
            'unknown': 1, 'status': 'OBSERVED'}
        assert report['metrics']['meaningful_conflicts']['denominator'] == 0  # P0 unscheduled is not a solver failure.
        assert report['chronology'] == {'RETROSPECTIVE_OR_UNESTABLISHED': 1}
        assert len(report['weeks'][0]['actuals']) == 2
        assert (await client.get(report['weeks'][0]['source_url'])).status_code == 200
        old_query = {**query, 'as_of': report['knowledge_as_of']}
        correction = {**raw, 'request_id': 'later-note', 'expected_revision': saved['planner_revision']['version_id'],
            'expected_closeout': saved['record']['version_id'], 'note': 'Synthetic unrelated note correction'}
        changed = await client.post(API, json=correction)
        assert changed.status_code == 200, changed.text
        latest = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert latest['metrics'] == report['metrics']
        assert latest['weeks'][0]['closeout_revision'] == 2
        assert (await client.get('/api/coaching-outcomes', params=old_query)).json() == report
        exported = await client.get('/api/coaching-outcomes/export', params=old_query)
        assert exported.json() == report and 'attachment' in exported.headers['content-disposition']
        page = await client.get('/coaching-outcomes', params=query)
        assert page.status_code == 200 and '10,501 m' in page.text
        assert 'Coaching outcomes over time' in (await client.get('/audit', params={'week': WEEK})).text


async def test_multiweek_independent_denominators_roles_missing_coverage_and_no_plan(history):
    async with server() as client:
        _, _, raw = await setup(client)
        await post(client, API, raw)
        await additional_week(client, '2026-11-02', 20000, [10000, 8000], [
            {'session_id': 'long', 'category': 'LONG_RUN', 'purpose': 'Endurance', 'distance_m': 10000, 'source_refs': ['role:LONG_RUN']},
            {'session_id': 'quality', 'category': 'THRESHOLD', 'purpose': 'Principal work', 'distance_m': 9000, 'source_refs': ['role:PRIMARY_QUALITY']},
            {'session_id': 'easy', 'category': 'EASY', 'purpose': 'Easy running', 'distance_m': 1000}], [
            {'session_id': 'long', 'outcome': 'COMPLETED', 'actual_index': 0}, {'session_id': 'quality', 'outcome': 'SHORTENED', 'actual_index': 1}])
        await additional_week(client, '2026-11-09', 15000, [5000], [
            {'session_id': 'long', 'category': 'LONG_RUN', 'purpose': 'Endurance', 'distance_m': 10000},
            {'session_id': 'quality', 'category': 'THRESHOLD', 'purpose': 'Principal work', 'distance_m': 5000, 'source_refs': ['role:PRIMARY_QUALITY']}], [
            {'session_id': 'long', 'outcome': 'SHORTENED', 'actual_index': 0}, {'session_id': 'quality', 'outcome': 'MISSED'}], complete=False)
        result = (await client.get('/api/coaching-outcomes', params={'from_week': WEEK, 'to_week': '2026-11-16'})).json()
        measures = result['metrics']
        assert (measures['distance_adherence']['numerator'], measures['distance_adherence']['denominator'], measures['distance_adherence']['unknown']) == (28501, 100000, 2)
        assert (measures['explicitly_missed']['numerator'], measures['explicitly_missed']['denominator'], measures['explicitly_missed']['unknown']) == (2, 6, 2)
        assert (measures['long_run_completion']['numerator'], measures['long_run_completion']['denominator']) == (1, 2)
        assert (measures['primary_quality_completion']['numerator'], measures['primary_quality_completion']['denominator']) == (0, 2)
        assert (measures['closed_weeks']['numerator'], measures['closed_weeks']['denominator']) == (3, 3)
        assert result['weeks'][2]['completed_m'] is None and result['weeks'][2]['known_completed_m'] == 5000
        assert result['weeks'][3]['status'] == 'NO_PLAN'
        assert result['adaptation']['feedback_coverage']['numerator'] == 0
        assert result['adaptation']['feedback_coverage']['denominator'] == 5
        assert all(row['chronology'] != 'PROSPECTIVE' for row in result['outcome_strata'])


async def test_explicit_zero_target_and_complete_empty_census_have_undefined_adherence(history):
    async with server() as client:
        await additional_week(client, '2026-11-02', 0, [], [], [])
        result = (await client.get('/api/coaching-outcomes', params={'from_week': '2026-11-02', 'to_week': '2026-11-02'})).json()
        metric = result['metrics']['distance_adherence']
        assert (metric['numerator'], metric['denominator'], metric['eligible_observations']) == (0, 0, 1)
        assert metric['status'] == 'ZERO_DENOMINATOR' and metric['percent'] is None and metric['unknown'] == 0
        assert result['weeks'][0]['completed_m'] == 0 and result['weeks'][0]['sessions'] == []


async def test_committed_manual_alternative_rejection_and_warning_are_distinct(history):
    async with server() as client:
        plan, snapshot, _ = await setup(client)
        endpoint = '/api/planner/weeks/' + WEEK + '/events'
        baseline = '/api/baseline/weeks/' + WEEK + '/proposals'
        first = (await post(client, baseline, {'request_id': 'manual-alternative', 'expected_revision': plan['version_id'],
            'expected_baseline': None, 'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Review an entered alternative',
            'manual_target_m': 79000, 'manual_target_reason': 'Explicit choice with no safety claim'}))['record']
        consent = {'action': 'APPROVE_TARGET', 'request_id': 'manual-consent', 'expected_revision': first['planner_revision_id'],
            'candidate_id': first['candidate_id'], 'option_id': 'manual', 'confirm': True, 'actor': 'Synthetic runner', 'reason': 'I choose this alternative'}
        plan = (await post(client, endpoint, consent))['record']
        await post(client, endpoint, consent)  # Receipt read does not add a decision.
        second = (await post(client, baseline, {'request_id': 'rejected-alternative', 'expected_revision': plan['version_id'],
            'expected_baseline': first['version_id'], 'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Consider another target',
            'manual_target_m': 78000, 'manual_target_reason': 'Consider only'}))['record']
        plan = (await post(client, endpoint, {'action': 'REJECT_TARGET', 'request_id': 'reject-alternative',
            'expected_revision': second['planner_revision_id'], 'candidate_id': second['candidate_id'], 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Keep the approved target'}))['record']
        warning = plan['uncertainty']['items'][0]
        await post(client, endpoint, {'action': 'ACKNOWLEDGE_WARNING', 'request_id': 'warning-only', 'expected_revision': plan['version_id'],
            'warning_id': warning['warning_id'], 'option_id': 'RETAIN_TARGET_FOR_REVIEW', 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Acknowledgement is not another target override'})
        result = (await client.get('/api/coaching-outcomes', params={'from_week': WEEK, 'to_week': WEEK})).json()
        metric = result['metrics']['committed_target_overrides']
        assert (metric['numerator'], metric['denominator']) == (1, 2)
        assert [d['kind'] for d in result['target_decisions']] == ['TARGET_SELECTION', 'RUNNER_ENTERED_ALTERNATIVE', 'TARGET_REJECTED']
        assert result['metrics']['warning_acknowledgement_weeks']['numerator'] == 1
        assert result['weeks'][0]['approved_m'] == 79000
        assert result['target_decisions'][1]['manual_entry']['reason'] == 'Explicit choice with no safety claim'


async def test_recorded_date_movement_and_same_date_completion_are_separate(history):
    async with server() as client:
        plan, snapshot, body = await setup(client)
        endpoint = '/api/planner/weeks/' + WEEK + '/events'
        sessions = [{'session_id': 'short', 'category': 'EASY', 'purpose': 'Deliberately rearranged', 'distance_m': 10000,
            'start': {'local': '2026-10-27T10:00'}, 'end': {'local': '2026-10-27T11:00'}}]
        initial = (await post(client, endpoint, {'action': 'EDIT_SESSIONS', 'request_id': 'dated-prescription', 'expected_revision': plan['version_id'],
            'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'First exact date', 'sessions': sessions}))['record']
        sessions[0]['start']['local'] = '2026-10-26T10:00'
        sessions[0]['end']['local'] = '2026-10-26T11:00'
        changed = (await post(client, endpoint, {'action': 'EDIT_SESSIONS', 'request_id': 'move-date', 'expected_revision': initial['version_id'],
            'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Move from Tuesday to Monday', 'sessions': sessions}))['record']
        unchanged = (await post(client, endpoint, {'action': 'REFRESH', 'request_id': 'same-prescription-refresh', 'expected_revision': changed['version_id'],
            'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Evidence refresh only'}))['record']
        await post(client, API, {**body, 'expected_revision': unchanged['version_id'], 'plan_revision': unchanged['version_id'],
            'entries': [body['entries'][0]]})
        result = (await client.get('/api/coaching-outcomes', params={'from_week': WEEK, 'to_week': WEEK})).json()
        assert (result['metrics']['rearranged_sessions']['numerator'], result['metrics']['rearranged_sessions']['denominator']) == (1, 1)
        assert result['metrics']['different_date_completion']['numerator'] == 0
        assert result['metrics']['different_date_completion']['denominator'] == 1
        moved, = result['rearrangements']
        assert (moved['from_date'], moved['to_date']) == ('2026-10-27', '2026-10-26')
        assert moved['previous_session_version'] == initial['sessions'][0]['version_id']
        assert moved['session_version'] == changed['sessions'][0]['version_id']


@pytest.mark.parametrize('seed_options,status,conflicts,assessed,spikes,unknown', [
    ({}, 'FEASIBLE', 0, 1, 1, 2),  # Census ends Monday 00:00; Wednesday/Sunday history is not complete.
    ({'census': False}, 'FEASIBILITY_UNCERTAIN', 0, 0, 0, 0),
    ({'missing_pace': True}, 'FEASIBILITY_UNCERTAIN', 0, 0, 0, 0),
    ({'target': 800000}, 'IMPOSSIBLE', 1, 0, 0, 0),
])
async def test_scheduler_rates_use_distinct_candidates_and_session_ancestry(history, seed_options, status, conflicts, assessed, spikes, unknown):
    from test_scheduling import setup as schedule_setup, request as schedule_request, WEEK as schedule_week
    async with server() as client:
        plan, candidates, _ = await schedule_setup(client, **seed_options)
        endpoint = '/api/scheduling/weeks/' + schedule_week
        raw = schedule_request(plan, candidates)
        first = (await post(client, endpoint + '/reallocate', raw))['record']
        assert first['result']['status'] == status
        await post(client, endpoint + '/reallocate', raw)
        result = (await client.get('/api/coaching-outcomes', params={'from_week': schedule_week, 'to_week': schedule_week})).json()
        assert len(result['candidate_observations']) == 1
        assert (result['metrics']['meaningful_conflicts']['numerator'], result['metrics']['meaningful_conflicts']['denominator']) == (conflicts, int(status != 'FEASIBILITY_UNCERTAIN'))
        assert (result['metrics']['flagged_sessions']['numerator'], result['metrics']['flagged_sessions']['denominator'], result['metrics']['flagged_sessions']['unknown']) == (spikes, assessed, unknown)
        assert (result['metrics']['distance_equality_violations']['numerator'], result['metrics']['distance_equality_violations']['denominator']) == (0, int(status == 'FEASIBLE'))
