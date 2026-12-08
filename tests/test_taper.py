"""P6 public reference selection, exact taper consent and preserved history."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
import json
import gzip
from pathlib import Path

import pytest

import planner_refresh
import taper
from test_imports import history, server
from test_scheduling import future_setup
from test_workout_candidates import post
from test_baseline import seed as baseline_history
from test_planner import proposal as manual_proposal

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture(autouse=True)
def controlled_refresh(monkeypatch):
    run = planner_refresh.run
    monkeypatch.setattr(planner_refresh, 'run', lambda store: run(store, interval=3600))


async def configure(client, **changes):
    state = (await client.get('/api/taper')).json()
    raw = {'request_id': 'taper-policy', 'expected_revision': (state['policy'] or {}).get('version_id'),
           'actor': 'Synthetic runner', 'reason': 'Choose an explicit synthetic qualification and provisional curve',
           'config': {'completion_fraction': '.90', 'allow_retrospective_approvals': True}, **changes}
    return (await post(client, '/api/taper/policy', raw))['record']


async def preparation(client, **changes):
    state = (await client.get('/api/taper')).json()
    return {'request_id': 'taper-prepare', 'expected_revision': (state['current'] or {}).get('version_id'),
            'policy_version': state['policy']['version_id'], 'snapshot_id': state['snapshot_id'],
            'expected_plans': {w: (p or {}).get('version_id') for w, p in state['plans'].items()},
            'actor': 'Synthetic runner', 'reason': 'Inspect current taper evidence without target consent', **changes}


async def build_history(client, weeks=None, missing=(), phases=None, actual_weeks=None):
    weeks = weeks or [('2026-10-26', 44000), ('2026-11-02', 48000), ('2026-11-09', 49000), ('2026-11-16', 50000)]
    snap = await baseline_history(client, weeks=actual_weeks if actual_weeks is not None else weeks, missing=missing)
    for week, target in weeks:
        base = '/api/planner/weeks/' + week
        pending = (await post(client, base + '/events', manual_proposal(snap, request_id='build-' + week,
            options=[{'option_id': 'manual', 'label': 'Explicit synthetic historical target', 'target_m': target}])) )['record']
        plan = (await post(client, base + '/events', {'action': 'APPROVE_TARGET', 'request_id': 'approve-' + week,
            'expected_revision': pending['version_id'], 'candidate_id': pending['proposal']['candidate_id'], 'option_id': 'manual', 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Retrospective synthetic target, not prospective benefit evidence'}))['record']
        await post(client, '/api/workout-candidates/weeks/' + week + '/proposals', {
            'request_id': 'phase-' + week, 'expected_revision': plan['version_id'], 'expected_candidates': None,
            'actor': 'Synthetic runner', 'reason': 'Record the explicit historical phase', 'phase': (phases or {}).get(week, 'BUILD'),
            'adaptation_objective': 'Synthetic explicit BUILD history; no clinical claim', 'templates': []})
    await post(client, '/api/planner/input-refresh', {})
    return snap


def consent(record, week, **changes):
    item = next(w for w in record['result']['weeks'] if w['week'] == week)
    return {'request_id': 'taper-consent-' + week, 'expected_revision': item['planner_revision_id'],
            'expected_taper': record['version_id'], 'candidate_id': item['proposal']['candidate_id'],
            'warning_ids': [w['warning_id'] for w in record['result']['warnings']], 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Deliberate approval of this exact synthetic taper target', **changes}


async def test_existing_history_missing_approved_build_reference_never_invents_target(history):
    async with server() as client:
        week, plan, _ = await future_setup(client)
        await configure(client)
        raw = await preparation(client)
        first = (await post(client, '/api/taper/proposals', raw))['record']
        assert first['result']['status'] == 'REVIEW'
        assert first['result']['reference']['reference_m'] is None
        assert all(r['candidate_m'] is None and r['planner_revision_id'] is None for r in first['result']['weeks'])
        assert (await client.get('/api/planner/weeks/' + week)).json()['current'] == plan
        assert (await post(client, '/api/taper/proposals', raw))['record'] == first
        assert (await client.get('/api/taper/versions/' + first['version_id'] + '/replay')).json()['status'] == 'IDENTICAL'
        forecast = (await client.get('/api/goal-forecast')).json()
        assert forecast['goal']['target_duration_s'] == 9000
        assert forecast['status'] == 'FORECAST_UNAVAILABLE' and forecast['gap_seconds'] is None
        assert forecast['observed_markers']['pb_all']


@pytest.mark.parametrize('reduction,expected', [('.25', 36800), ('.35', 31900), ('.3500000000000001', 31800)])
def test_exact_median_and_half_up_boundaries(reduction, expected):
    rows = [{'week': str(i), 'approved_m': m, 'eligible': True} for i, m in enumerate([50000, 49000, 48000, 100000])]
    cfg = {'reductions': [reduction, '.50']}
    value = taper.reference(rows, cfg)
    assert value['reference_m'] == 49000 and value['targets_m'][0] == expected
    assert value['targets_m'][1] == 24500


@pytest.mark.parametrize('values', [['0', '0'], ['.25', '.25', '.50'], ['0', '.999999999999999999999999999999']])
def test_equal_and_zero_reductions_are_allowed(values):
    assert [Fraction(v) for v in taper.Configuration(reductions=values).model_dump(mode='json')['reductions']] == [Fraction(v) for v in values]
    import runner_settings
    assert taper.taper_weeks(runner_settings.original('goal'), values) == ['2027-02-22', '2027-03-01', '2027-03-08'][-len(values):]


@pytest.mark.parametrize('values', [['.5', '.4'], ['.25', '1'], ['-.1', '.5'], ['.5'], ['0', '.1', '.2', '.3']])
def test_invalid_curves_are_rejected(values):
    with pytest.raises(ValueError):
        taper.Configuration(reductions=values)


async def test_public_median_exact_targets_separate_consent_rescheduling_and_retry(history):
    async with server() as client:
        await build_history(client)
        await configure(client, config={'completion_fraction': '.90'})
        default = (await post(client, '/api/taper/proposals', await preparation(client)))['record']
        assert default['result']['reference']['reference_m'] is None
        assert all('RETROSPECTIVE_APPROVAL_NOT_ALLOWED' in r['reasons'] for r in default['result']['reference']['evaluated'])
        await configure(client, request_id='permit-retrospective')
        body = await preparation(client, request_id='exact-reference')
        first = (await post(client, '/api/taper/proposals', body))['record']
        ref = first['result']['reference']
        assert ref['reference_m'] == 49000 and ref['targets_m'] == [36800, 29400, 24500]
        assert [r['week'] for r in ref['selected']] == ['2026-11-16', '2026-11-09', '2026-11-02']
        week = first['result']['weeks'][0]['week']; api = '/api/taper/weeks/' + week + '/approval'
        request = consent(first, week)
        generic = {k: v for k, v in request.items() if k not in ('expected_taper', 'warning_ids')}
        generic.update(action='APPROVE_TARGET', option_id='taper')
        assert (await client.post('/api/planner/weeks/' + week + '/events', json=generic)).status_code == 422
        assert (await client.post(api, json=consent(first, week, warning_ids=[]))).status_code == 422
        approved = (await post(client, api, request))['record']
        current = (await client.get('/api/planner/weeks/' + week)).json()['current']
        assert current['active_approved_m'] == current['original_approved_m'] == 36800
        assert current['cause_code'] == 'TAPER' and current['taper_lineage']['reference_m'] == 49000
        later = (await post(client, '/api/planner/weeks/' + week + '/events', {'action': 'REFRESH', 'cause_code': 'SCHEDULE_ONLY',
            'request_id': 'calendar-only', 'expected_revision': current['version_id'], 'snapshot_id': current['snapshot_id'],
            'actor': 'Synthetic runner', 'reason': 'Keep the exact approved tapered metres'}))['record']
        assert later['active_approved_m'] == 36800 and later['activation_status'] == 'BLOCKED'
        assert (await post(client, api, request))['record'] == approved
        assert (await client.get('/api/planner/weeks/' + week)).json()['current'] == later
        assert (await post(client, '/api/taper/proposals', body))['record'] == first
        for record in (default, first, approved):
            assert (await client.get('/api/taper/versions/' + record['version_id'] + '/replay')).json()['status'] == 'IDENTICAL'


async def test_eligibility_before_median_missing_census_hold_and_superseded_approval(history):
    async with server() as client:
        weeks = [('2026-10-19', 40000), ('2026-10-26', 42000), ('2026-11-02', 100000), ('2026-11-09', 44000), ('2026-11-16', 80000)]
        snap = await build_history(client, weeks, missing=('2026-11-02',), phases={'2026-11-16': 'HOLD'})
        await configure(client)
        first = (await post(client, '/api/taper/proposals', await preparation(client)))['record']
        assert first['result']['reference']['reference_m'] == 42000
        assert [w['week'] for w in first['result']['reference']['selected']] == ['2026-11-09', '2026-10-26', '2026-10-19']
        week = '2026-11-09'; base = '/api/planner/weeks/' + week
        plan = (await client.get(base)).json()['current']
        pending = (await post(client, base + '/events', manual_proposal(snap, request_id='replace-build-target', expected_revision=plan['version_id'],
            cause_code='USER_EDIT', options=[{'option_id': 'manual', 'label': 'Different approval lineage', 'target_m': 44000}])))['record']
        await post(client, base + '/events', {'action': 'APPROVE_TARGET', 'request_id': 'reapprove-build', 'expected_revision': pending['version_id'],
            'candidate_id': pending['proposal']['candidate_id'], 'option_id': 'manual', 'confirm': True, 'actor': 'Synthetic runner', 'reason': 'Explicitly replace the approved lineage'})
        second = (await post(client, '/api/taper/proposals', await preparation(client, request_id='after-new-approval')))['record']
        assert second['result']['reference']['reference_m'] is None
        changed = next(r for r in second['result']['reference']['evaluated'] if r['week'] == week)
        assert 'BUILD_PHASE_AND_APPROVED_TARGET_NOT_LINKED' in changed['reasons']


async def test_policy_or_goal_changes_reject_stale_consent_without_writes(history):
    async with server() as client:
        await build_history(client)
        await configure(client)
        first = (await post(client, '/api/taper/proposals', await preparation(client)))['record']
        week = first['result']['weeks'][0]['week']; api = '/api/taper/weeks/' + week + '/approval'
        goal = (await client.get('/api/runner-settings/goal')).json()['current']
        await post(client, '/api/runner-settings/goal', {'request_id': 'explicit-new-goal', 'expected_revision': goal['version_id'],
            'action': 'REVISE_GOAL', 'target_duration_s': 9100, 'actor': 'Synthetic runner', 'reason': 'Explicit synthetic decision'})
        before = (await client.get('/api/planner/weeks/' + week)).json()['current']
        assert (await client.post(api, json=consent(first, week))).status_code == 409
        assert (await client.get('/api/planner/weeks/' + week)).json()['current'] == before
        view = (await client.get('/api/goal-forecast')).json()
        assert view['goal']['target_duration_s'] == 9100 and view['original_goal']['target_duration_s'] == 9000
        assert (await client.get('/api/goal-forecast', params={'goal_version': goal['version_id']})).json()['goal'] == goal


async def test_completion_fraction_is_exact_and_open_week_cannot_qualify(history):
    from demo_recordings import convert_datetime_to_timestamp
    from test_fit_import import upload
    from test_fitness import steady
    from test_workload import coverage
    async with server() as client:
        weeks = [('2026-10-26', 50001), ('2026-11-02', 50001), ('2026-11-09', 50001), ('2026-11-23', 50001)]
        actual = [('2026-10-26', 50001), ('2026-11-02', 45000), ('2026-11-09', 22499.50), ('2026-11-23', 50001)]
        await build_history(client, weeks, actual_weeks=actual, missing=('2026-11-23',))
        start = convert_datetime_to_timestamp(datetime(2026, 11, 11, 8, tzinfo=timezone.utc))
        await upload(client, ('second-completion.fit', steady(99, distance=22500.50, elapsed=300, start=start)))
        census = coverage(source_id='closed-november-23', basis='START', lower_utc='2026-11-23T00:00:00Z',
            upper_utc='2026-11-30T00:00:00Z', observed_through='2026-12-01T00:00:00Z', reported_at='2026-12-01T00:00:00Z')
        response = await client.post('/api/workload/import', files={'file': ('closed.json', json.dumps(census), 'application/json')})
        assert response.status_code == 200, response.text
        await post(client, '/api/planner/input-refresh', {})
        await configure(client)
        record = (await post(client, '/api/taper/proposals', await preparation(client)))['record']
        rows = {r['week']: r for r in record['result']['reference']['evaluated']}
        assert rows['2026-11-23']['eligible']
        assert rows['2026-11-02']['accounting']['completed_m'] == 45000
        assert not rows['2026-11-02']['eligible'] and 'SUBSTANTIAL_COMPLETION_NOT_MET' in rows['2026-11-02']['reasons']
        assert rows['2026-11-09']['accounting']['completed_m'] == 45001 and rows['2026-11-09']['eligible']
        assert [a['distance_m'] for a in rows['2026-11-09']['accounting']['actuals']] == [22500, 22501]
        # The event-time snapshot is deliberately earlier than the closed-week
        # census. Current approval/phase records cannot turn its open week into
        # observed completion. Its stale authority also prevents target changes.
        early = await post(client, '/api/snapshots', {'as_of': '2026-11-26T12:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'})
        old = (await post(client, '/api/taper/proposals', await preparation(client, request_id='open-at-cutoff', snapshot_id=early['id'])))['record']
        row = next(r for r in old['result']['reference']['evaluated'] if r['week'] == '2026-11-23')
        assert not row['eligible'] and 'COMPLETION_CENSUS_INCOMPLETE_OR_WEEK_OPEN' in row['reasons']
        assert row['accounting']['week_state'] == 'OPEN'


async def test_w4_80_to_60_48_40_and_existing_recovery_policy_survives_calendar_edit(history):
    from test_availability import available, submission as calendar_input, window
    from test_recovery import raw as recovery_request
    from test_scheduling import request as scheduling_request
    async with server() as client:
        # Start with an actual P4/P5-managed 80 km week, including cached BUILD
        # policy, before introducing P6. Choose the fixed middle taper week.
        today = datetime.now(timezone.utc).date(); monday = today - timedelta(days=today.weekday())
        weeks_ahead = (date(2027, 3, 1) - monday).days // 7
        week, plan, candidate = await future_setup(client, weeks_ahead=weeks_ahead)
        assert week == '2027-03-01'
        await post(client, '/api/scheduling/weeks/' + week + '/reallocate', scheduling_request(plan, candidate))
        raw = await recovery_request(client, week)
        raw['config']['readiness_policy_version'] = 'readiness-unconfigured-v1'
        recovery = (await post(client, '/api/recovery/weeks/' + week + '/apply-feedback', raw))['record']
        assert recovery['base_workout_policy']['phase'] == 'BUILD'
        await build_history(client, [('2026-10-26', 80000), ('2026-11-02', 80000), ('2026-11-09', 80000)])
        await configure(client)
        first = (await post(client, '/api/taper/proposals', await preparation(client)))['record']
        assert first['result']['reference']['targets_m'] == [60000, 48000, 40000]
        # P6's own later P4/P5 handling must leave its pending proposal intact.
        await post(client, '/api/planner/input-refresh', {})
        first = (await client.get('/api/taper')).json()['current']
        pending = (await client.get('/api/planner/weeks/' + week)).json()['current']
        assert pending['active_approved_m'] == 80000 and pending['proposal']['cause_code'] == 'TAPER'
        await post(client, '/api/taper/weeks/' + week + '/approval', consent(first, week))
        doc = calendar_input(week, request_id='two-days-after-taper')
        state = (await client.get('/api/availability/' + week)).json()
        doc['expected_revision'] = state['current']['version_id']
        for offset in (0, 6):
            day = doc['days'][offset]['date']; available(doc, offset, [window(day + 'T08:00', day + 'T12:00')])
        await post(client, '/api/availability/' + week, doc)
        await post(client, '/api/planner/input-refresh', {})
        current = (await client.get('/api/planner/weeks/' + week)).json()['current']
        schedule = (await client.get('/api/scheduling/weeks/' + week)).json()['current']
        response = (await client.get('/api/recovery/weeks/' + week)).json()['current']
        assert current['active_approved_m'] == 48000 and current['original_approved_m'] == 80000
        assert response['base_workout_policy']['phase'] == 'TAPER'
        assert schedule['result']['target_m'] == 48000
        assert schedule['result']['status'] == 'CONFLICT' or schedule['result']['future_m'] == 48000
        assert (await client.get('/api/recovery/weeks/' + week + '/versions/' + recovery['version_id'])).json() == recovery
        for path, record in (('/api/recovery/weeks/' + week, response), ('/api/planner/weeks/' + week, current), ('/api/scheduling/weeks/' + week, schedule)):
            assert (await client.get(path + '/versions/' + record['version_id'] + '/replay')).json()['status'] == 'IDENTICAL'
        audit = (await client.get('/api/audit/weeks/' + week)).json()
        assert audit['arithmetic']['original_approved_m'] == 80000 and audit['arithmetic']['current_approved_m'] == 48000
        assert audit['input_handlings'] and audit['preparation_receipts']
        replay = (await client.get('/api/audit/weeks/' + week + '/replay')).json()
        assert replay['status'] == 'IDENTICAL', replay
        assert {'taper_versions', 'recovery_versions', 'scheduling_versions', 'preparation_receipts'} <= {r['family'] for r in replay['checks']}


@pytest.mark.parametrize('affected_week', ['2027-03-01', '2027-03-08'])
async def test_later_week_pain_invalidates_stale_taper_and_requires_current_warnings(history, affected_week):
    from test_readiness import scale, policy, preweek
    async with server() as client:
        await build_history(client)
        await scale(client); await policy(client)
        reports = {}
        for week in ('2027-02-22', '2027-03-01', '2027-03-08'):
            reports[week] = (await post(client, '/api/context/records', preweek(week=week, source_id='ordinary-' + week,
                reported_at=datetime.now(timezone.utc).isoformat())))['records'][0]
        await post(client, '/api/planner/input-refresh', {})
        await configure(client, config={'completion_fraction': '.90', 'allow_retrospective_approvals': True, 'readiness_policy_version': 'fixture-readiness-v1'})
        first = (await post(client, '/api/taper/proposals', await preparation(client)))['record']
        assert first['result']['readiness'] == 'ORDINARY'
        goal = (await client.get('/api/runner-settings/goal')).json()['current']
        await post(client, '/api/context/records', preweek(week=affected_week, source_id='ordinary-' + affected_week,
            reported_at=datetime.now(timezone.utc).isoformat(), attention=['distinct_pain'],
            supersedes=reports[affected_week]['version_id'], correction_reason='New synthetic pain report'))
        endpoint = '/api/taper/weeks/' + affected_week + '/approval'
        assert (await client.post(endpoint, json=consent(first, affected_week))).status_code == 409
        await post(client, '/api/planner/input-refresh', {})
        automatic = (await client.get('/api/taper')).json()['current']
        # An older snapshot can still be inspected, but cannot authorize a
        # later-week target simply because the first week's report is unchanged.
        stale = (await post(client, '/api/taper/proposals', await preparation(client,
            request_id='inspect-stale-later-week', snapshot_id=first['snapshot_id'])))['record']
        plan = (await client.get('/api/planner/weeks/' + affected_week)).json()['current']
        stale_consent = consent(automatic, affected_week, request_id='stale-later-consent', expected_taper=stale['version_id'],
            expected_revision=plan['version_id'], candidate_id=plan['proposal']['candidate_id'],
            warning_ids=[w['warning_id'] for w in stale['result']['warnings']])
        rejected = await client.post(endpoint, json=stale_consent)
        assert rejected.status_code == 409, 'An unchanged first-week report authorized a stale later-week target.'
        assert (await client.get('/api/planner/weeks/' + affected_week)).json()['current'] == plan
        assert automatic['version_id'] != first['version_id'] and automatic['operation'] == 'AUTOMATIC_REVIEW'
        assert stale['result']['status'] == 'REVIEW' and all(w['status'] == 'REVIEW' for w in stale['result']['weeks'])
        evidence = stale['result']['readiness_by_week'][affected_week]
        assert evidence['selected']['state'] == 'ORDINARY' and evidence['current']['state'] == 'PAIN_OR_ILLNESS_REVIEW'
        assert evidence['input_authority']['state'] == 'SUPERSEDED_INPUTS'
        assert automatic['result']['readiness_by_week'][affected_week]['current']['state'] == 'PAIN_OR_ILLNESS_REVIEW'
        assert automatic['result']['readiness_by_week']['2027-02-22']['current']['state'] == 'ORDINARY'
        current = (await post(client, '/api/taper/proposals', await preparation(client, request_id='current-later-week')))['record']
        warning = next(w for w in current['result']['warnings'] if w['code'] == 'READINESS_REVIEW' and w['week'] == affected_week)
        assert 'PAIN_OR_ILLNESS_REVIEW' in warning['explanation']
        raw = consent(current, affected_week, request_id='current-later-consent')
        assert (await client.post(endpoint, json={**raw, 'warning_ids': [w for w in raw['warning_ids'] if w != warning['warning_id']]})).status_code == 422
        approved = (await post(client, endpoint, raw))['record']
        actual = (await client.get('/api/planner/weeks/' + affected_week)).json()['current']
        expected = 29400 if affected_week == '2027-03-01' else 24500
        assert actual['active_approved_m'] == expected and actual['activation_status'] == 'BLOCKED'
        assert (await client.get('/api/runner-settings/goal')).json()['current'] == goal
        for record in (first, automatic, stale, current, approved):
            assert (await client.get('/api/taper/versions/' + record['version_id'])).json() == record
            assert (await client.get('/api/taper/versions/' + record['version_id'] + '/replay')).json()['status'] == 'IDENTICAL'
        html = (await client.get('/taper', params={'version': stale['version_id']})).text
        assert 'Evidence for every taper week' in html and affected_week in html and 'PAIN_OR_ILLNESS_REVIEW' in html


def test_genuine_v1_frozen_calculation_stays_identical_after_all_week_authority_upgrade():
    fixture = json.loads(gzip.decompress((Path(__file__).parent / 'fixtures/taper-v1-6a560b6.json.gz').read_bytes()))
    record, inputs = fixture['record'], fixture['inputs']
    assert fixture['synthetic_only'] and fixture['source_commit'].startswith('6a560b6')
    assert record['schema_version'] == inputs['version'] == taper.LEGACY_VERSION
    assert taper.digest(inputs) == record['input_hash']
    assert taper.digest(taper.material(inputs)) == record['material_hash']
    assert taper.digest(taper.calculate(inputs)) == record['calculation_hash']
    assert taper.digest({k: v for k, v in record.items() if k != 'version_id'}) == record['version_id']
