"""Independent review regressions: real public entries, frozen lineage and evidence."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from test_coaching_outcomes import history, server, anyio_backend, controlled_refresh, post
from test_outcomes import setup, API, WEEK
from test_planner import event, capture, proposal
from test_p7_lifecycle import clock

pytestmark = pytest.mark.anyio


async def report(client, week=WEEK, **options):
    response = await client.get('/api/coaching-outcomes', params={'from_week': week, 'to_week': week, **options})
    assert response.status_code == 200, response.text
    return response.json()


async def edit(client, plan, snapshot, sessions, request_id):
    return await event(client, {'action': 'EDIT_SESSIONS', 'request_id': request_id, 'expected_revision': plan['version_id'],
        'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Change recorded prescription', 'sessions': sessions})


@pytest.mark.parametrize('opaque', [None, [], 'provider text', True, 3, {'manual': None}, {'manual': []}, {'manual': {'source': 'RUNNER_ENTRY'}}])
async def test_opaque_optional_metadata_is_not_typed_override_evidence(history, opaque):
    async with server() as client:
        snapshot = await capture(client)
        pending = await event(client, proposal(snapshot, policy_parameters={'option_provenance': opaque, 'manual_target_reason': opaque}))
        assert (await report(client))['target_decisions'] == []
        await event(client, {'action': 'APPROVE_TARGET', 'request_id': 'approve-opaque', 'expected_revision': pending['version_id'],
            'candidate_id': pending['proposal']['candidate_id'], 'option_id': 'manual', 'confirm': True, 'actor': 'Synthetic runner', 'reason': 'Ordinary explicit target'})
        result = await report(client)
        assert result['metrics']['committed_target_overrides']['numerator'] == 0
        assert result['metrics']['committed_target_overrides']['denominator'] == 1
        assert (await client.get('/coaching-outcomes', params={'from_week': WEEK, 'to_week': WEEK})).status_code == 200


async def test_material_duration_priority_and_role_changes_and_unplaced_movement(history):
    async with server() as client:
        plan, snapshot, _ = await setup(client)
        sessions = deepcopy([s['submitted'] for s in plan['sessions']])
        sessions[0].update(upper_duration_s=4200, source_refs=['role:PRIMARY_QUALITY'])
        plan = await edit(client, plan, snapshot, sessions, 'original-duration')
        initial = await report(client)
        sessions[0]['upper_duration_s'] = 1800
        plan = await edit(client, plan, snapshot, sessions, 'duration-only')
        duration = await report(client)
        assert len(duration['weeks'][0]['changes']) == len(initial['weeks'][0]['changes']) + 1
        sessions[0]['source_refs'] = ['role:SECOND_QUALITY']
        plan = await edit(client, plan, snapshot, sessions, 'role-only')
        role = await report(client)
        assert len(role['weeks'][0]['changes']) == len(duration['weeks'][0]['changes']) + 1
        sessions[0]['priority'] = 5
        plan = await edit(client, plan, snapshot, sessions, 'priority-only')
        priority = await report(client)
        assert len(priority['weeks'][0]['changes']) == len(role['weeks'][0]['changes']) + 1
        dated = []
        for day, request_id in [('2026-10-27', 'tuesday'), (None, 'unplaced'), ('2026-10-30', 'friday')]:
            sessions[0]['start'] = {'local': day+'T09:00'} if day else None
            sessions[0]['end'] = {'local': day+'T10:00'} if day else None
            plan = await edit(client, plan, snapshot, sessions, request_id)
            dated.append(plan['sessions'][0]['version_id'])
        result = await report(client)
        assert (result['metrics']['rearranged_sessions']['numerator'], result['metrics']['rearranged_sessions']['denominator']) == (1, 1)
        moved, = result['rearrangements']
        assert (moved['from_date'], moved['to_date']) == ('2026-10-27', '2026-10-30')
        assert moved['previous_session_version'] == dated[0] and moved['intervening_unplaced_versions'] == [dated[1]]


@pytest.mark.parametrize('earlier_outcome', [None, 'MISSED', 'COMPLETED'])
async def test_closed_session_descendants_are_one_observation_and_conflicts_are_unknown(history, earlier_outcome):
    async with server() as client:
        prior, snapshot, raw = await setup(client)
        sessions = deepcopy([s['submitted'] for s in prior['sessions']])
        sessions[0]['distance_m'] = 4000
        if earlier_outcome == 'COMPLETED':
            # Both distinct actuals can meet these two doses, but cannot establish
            # one unambiguous completion of this single prescription lineage.
            sessions[0]['distance_m'] = 2000
        new = await edit(client, prior, snapshot, sessions, 'shorter-successor')
        entries = [{'session_id': 'short', 'outcome': 'COMPLETED', 'plan_revision': new['version_id'],
                    'actual_activity_id': 2 if earlier_outcome == 'COMPLETED' else 1}]
        if earlier_outcome == 'MISSED':
            entries.append({'session_id': 'short', 'outcome': 'MISSED', 'plan_revision': prior['version_id']})
        elif earlier_outcome == 'COMPLETED':
            # The original is 10km, so report its actual 8km as SHORTENED.
            entries.append({'session_id': 'short', 'outcome': 'SHORTENED', 'plan_revision': prior['version_id'], 'actual_activity_id': 1})
        closed = await post(client, API, {**raw, 'expected_revision': new['version_id'], 'entries': entries})
        result = await report(client)
        assert len(result['weeks'][0]['sessions']) == 4  # Raw closeout remains intact.
        assert len(result['weeks'][0]['session_observations']) == 3
        metric = result['metrics']['explicitly_missed']
        assert metric['numerator'] == 0 and metric['denominator'] == (0 if earlier_outcome == 'COMPLETED' else 1)
        assert metric['unknown'] == (3 if earlier_outcome == 'COMPLETED' else 2)
        selected = next(s for s in result['weeks'][0]['session_observations'] if s['session_id'] == 'short')
        assert selected['outcome'] == ('UNKNOWN' if earlier_outcome == 'COMPLETED' else 'COMPLETED')
        if earlier_outcome == 'COMPLETED':
            assert 'MULTIPLE_WORKOUTS_FOR_ONE_SESSION_LINEAGE' in selected['exclusions']
        assert (await client.get(API + '/versions/' + closed['record']['version_id'])).json() == closed['record']


@pytest.mark.parametrize('reported_outcome', ['MISSED', 'SHORTENED'])
@pytest.mark.parametrize('explicit_newer_unknown', [False, True])
async def test_older_explicit_outcome_survives_newer_generated_placeholder(history, reported_outcome, explicit_newer_unknown):
    async with server() as client:
        prior, snapshot, raw = await setup(client)
        sessions = deepcopy([s['submitted'] for s in prior['sessions']])
        sessions[0]['distance_m'] = 4000
        successor = await edit(client, prior, snapshot, sessions, 'shorter-successor')
        earlier = {'session_id': 'short', 'plan_revision': prior['version_id'], 'outcome': reported_outcome}
        if reported_outcome == 'SHORTENED':
            earlier['actual_activity_id'] = 1
        entries = [earlier]
        if explicit_newer_unknown:
            entries.append({'session_id': 'short', 'outcome': 'UNREPORTED'})
        raw = {**raw, 'plan_revision': successor['version_id'], 'expected_revision': successor['version_id'], 'entries': entries}
        closed = await post(client, API, raw)
        result = await report(client)
        metric = result['metrics']['explicitly_missed']
        assert (metric['numerator'], metric['denominator'], metric['unknown']) == (
            (0, 0, 3) if explicit_newer_unknown else (int(reported_outcome == 'MISSED'), 1, 2))
        selected = next(s for s in result['weeks'][0]['session_observations'] if s['session_id'] == 'short')
        assert selected['submission_evidence'] == 'EXPLICIT_ENTRY'
        assert selected['latest_prescription_version'] == successor['sessions'][0]['version_id']
        assert selected['session_version'] == (successor if explicit_newer_unknown else prior)['sessions'][0]['version_id']
        assert len(result['weeks'][0]['sessions']) == 4 and len(result['weeks'][0]['session_observations']) == 3
        assert (await client.get(API + '/versions/' + closed['record']['version_id'])).json() == closed['record']
        if not explicit_newer_unknown:
            # A later explicit closeout correction still controls the current
            # report; the previous explicit older outcome remains reproducible.
            await post(client, API, {**raw, 'request_id': 'explicit-closeout-correction',
                'expected_revision': closed['planner_revision']['version_id'], 'expected_closeout': closed['record']['version_id'],
                'entries': [{'session_id': 'short', 'outcome': 'UNREPORTED'}]})
            corrected = await report(client)
            assert corrected['metrics']['explicitly_missed']['denominator'] == 0
            assert await report(client, as_of=result['knowledge_as_of']) == result


async def test_late_within_week_donor_merge_excludes_ambiguous_distance_and_session_rates(history):
    from test_imports import submit
    from test_fit_import import upload, resolve, zipped
    from test_canonical import trace_fit
    from fit_fixture import START
    from test_workload import coverage
    from runs import ConnectionProblem
    history.original_error = ConnectionProblem('Synthetic original temporarily unavailable')
    week, end = '2024-02-26', '2024-03-04T00:00:00Z'
    path = '/api/planner/weeks/' + week
    async with server() as client:
        await submit(client)
        raw = trace_fit(points=((0, 0), (1000, 2500), (2000, 5000)), start=START + 300)
        await upload(client, ('separate-original.fit', raw))
        census = coverage(source_id='complete-week', basis='START', lower_utc=week+'T00:00:00Z', upper_utc=end,
            upper_inclusive=False, observed_through=end, reported_at=end)
        response = await client.post('/api/workload/import', files={'file': ('census.json', json.dumps(census), 'application/json')})
        assert response.status_code == 200, response.text
        snapshot = await capture(client, as_of=end)
        pending = await event(client, proposal(snapshot), base=path)
        plan = await event(client, {'action': 'APPROVE_TARGET', 'request_id': 'approve-two-recordings', 'expected_revision': pending['version_id'],
            'candidate_id': pending['proposal']['candidate_id'], 'option_id': 'manual', 'confirm': True, 'actor': 'Synthetic runner', 'reason': 'Explicit target'}, base=path)
        plan = await event(client, {'action': 'EDIT_SESSIONS', 'request_id': 'two-long-runs', 'expected_revision': plan['version_id'],
            'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Recorded independent prescriptions',
            'sessions': [{'session_id': str(i), 'category': 'LONG_RUN', 'purpose': 'Endurance', 'distance_m': 1000} for i in (1, 2)]}, base=path)
        closed = await post(client, '/api/outcomes/weeks/' + week, {'request_id': 'close-two-recordings', 'expected_revision': plan['version_id'],
            'expected_closeout': None, 'plan_revision': plan['version_id'], 'snapshot_id': snapshot['id'], 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Reported completions before duplicate review',
            'entries': [{'session_id': str(i), 'outcome': 'COMPLETED', 'actual_activity_id': i} for i in (1, 2)]})
        before = await report(client, week)
        assert before['metrics']['distance_adherence']['numerator'] == 10001
        assert before['metrics']['long_run_completion']['numerator'] == 2
        history.original_error, history.original = None, zipped(raw)
        imported = await submit(client)
        response = await resolve(client, imported, {'action': 'link', 'activity_id': 2})
        assert response.status_code == 200, response.text
        await capture(client, as_of=end)
        after = await report(client, week)
        assert after['weeks'][0]['completed_m'] == 10001  # Frozen evidence is not rewritten.
        assert after['weeks'][0]['actual_for_rates_m'] is None
        assert 'WORKOUT_IDENTITY_OVERLAPS_WITHIN_WEEK' in after['weeks'][0]['exclusions']
        assert after['metrics']['distance_adherence']['denominator'] == 0
        long = after['metrics']['long_run_completion']
        assert (long['numerator'], long['denominator'], long['unknown']) == (0, 0, 2)
        assert after['adaptation']['feedback_coverage']['denominator'] == 1
        assert await report(client, week, as_of=before['knowledge_as_of']) == before
        assert (await client.get('/api/outcomes/weeks/' + week + '/versions/' + closed['record']['version_id'])).json() == closed['record']


async def test_g5_saved_profiles_are_reported_and_g6_does_not_duplicate_the_state(history, monkeypatch):
    from test_fit_import import upload
    from test_fitness import steady
    from demo_recordings import convert_datetime_to_timestamp
    base = datetime.now(timezone.utc) + timedelta(seconds=1)
    query = {'from_week': '2026-11-02', 'to_week': '2026-11-09'}
    async with server() as client:
        captured = []
        for index, (day, elapsed) in enumerate([('2026-11-02', 300), ('2026-11-09', 260)]):
            clock(monkeypatch, (base + timedelta(minutes=index)).isoformat(timespec='microseconds'))
            await upload(client, (day + '.fit', steady(index, distance=1000, elapsed=elapsed,
                start=convert_datetime_to_timestamp(datetime.fromisoformat(day + 'T10:00:00+00:00')))))
            captured.append(await post(client, '/api/fitness/capture', {'as_of': day+'T12:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'}))
        old = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert old['adaptation']['fitness_stability'] and all(s['n'] == 2 for s in old['adaptation']['fitness_stability'])
        for row in old['adaptation']['fitness_estimates']:
            source = (await client.get(row['source_url'])).json()
            primary = next(w['primary'] for w in source['state']['cs_candidate']['windows'] if w['days'] == row['window_days'])
            assert row['source_kind'] == 'G5' and row['cs_mps'] == str(primary['cs_mps'])
        latest = captured[-1]['state']
        clock(monkeypatch, (base + timedelta(minutes=2)).isoformat(timespec='microseconds'))
        snapshot = await post(client, '/api/snapshots', {'as_of': latest['event_cutoff'], 'knowledge_cutoff': latest['knowledge_cutoff'], 'mode': latest['time_basis']})
        current = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert len(current['adaptation']['fitness_estimates']) == len(old['adaptation']['fitness_estimates'])
        assert all(s['n'] == 2 for s in current['adaptation']['fitness_stability'])
        matching = [r for r in current['adaptation']['fitness_estimates'] if r['week'] == '2026-11-09']
        assert all({s['source_kind'] for s in row['sources']} == {'G5', 'G6'} for row in matching)
        assert (await client.get('/api/coaching-outcomes', params={**query, 'as_of': old['knowledge_as_of']})).json() == old


async def test_benchmark_links_open_the_exact_qualification_and_protocol(history):
    from test_fit_import import upload
    from test_fitness import steady
    from test_validation import whole, label
    from demo_recordings import convert_datetime_to_timestamp
    async with server() as client:
        await upload(client, ('qualified.fit', steady(1, distance=1000, elapsed=301,
            start=convert_datetime_to_timestamp(datetime.fromisoformat('2026-11-02T10:00:00+00:00')))))
        snapshot = await capture(client, as_of='2026-11-02T12:00:00Z')
        observation = await whole(client, snapshot, 1)
        await label(client, observation['ref'])
        await capture(client, as_of='2026-11-02T12:00:00Z')
        result = await report(client, '2026-11-02')
        benchmark, = result['adaptation']['benchmarks']
        source = (await client.get(benchmark['observation_url'])).json()
        assert source['observation_id'] == benchmark['observation_id']
        assert source['elapsed_coordinate_s'] == '301'
        assert source['provenance']['protocol'] == benchmark['protocol'] == 'Controlled measured course'
        assert source['qualification'] == benchmark['qualification']
        context_id = source['qualification']['qualification']['context_id']
        assert context_id
        page = await client.get(benchmark['source_url'])
        assert page.status_code == 200 and context_id in page.text and '301 seconds' in page.text
        assert 'Controlled measured course' in page.text
        assert (await client.get(benchmark['observation_url'] + '-wrong')).status_code == 404


@pytest.mark.parametrize('state', ['NO_PLAN', 'OPEN', 'CLOSED'])
async def test_race_policy_link_is_visible_without_refresh_and_preserves_closed_accounting(history, monkeypatch, state):
    from test_preparation_fueling import race_clock, race_history, configure
    from test_fit_import import upload
    from test_fitness import steady
    from demo_recordings import convert_datetime_to_timestamp
    at = race_clock(monkeypatch)
    async with server() as client:
        week, activity_id = '2027-03-08', 2
        if state == 'NO_PLAN':
            await upload(client, ('race-only.fit', steady(3, distance=42195, elapsed=100,
                start=convert_datetime_to_timestamp(datetime.fromisoformat('2027-03-14T08:00:00+00:00')))))
            snapshot = await capture(client, as_of=at, mode='AS_KNOWN')
            activity_id = 1
        else:
            week, snapshot, plan = await race_history(client, at)
            if state == 'CLOSED':
                await post(client, '/api/outcomes/weeks/' + week, {'request_id': 'close-before-race-link', 'expected_revision': plan['version_id'],
                    'expected_closeout': None, 'plan_revision': plan['version_id'], 'snapshot_id': snapshot['id'], 'confirm': True,
                    'actor': 'Synthetic runner', 'reason': 'Close current accounting before new race evidence', 'entries': []})
        before = await report(client, week)
        assert before['adaptation']['recorded_races'] == []
        clock(monkeypatch, (datetime.fromisoformat(at) + timedelta(minutes=1)).isoformat(timespec='microseconds'))
        policy = await configure(client, race_activity_id=activity_id, race_snapshot_id=snapshot['id'])
        after = await report(client, week)
        race, = after['adaptation']['recorded_races']
        assert race['distance_m'] == 42195 and race['elapsed_seconds'] == '100.0'
        assert race['source_url'] == '/api/taper/policies/' + policy['version_id']
        assert (await client.get(race['source_url'])).json()['race_link']['activity_id'] == activity_id
        assert after['metrics'] == before['metrics']  # Passive report never reapplies accounting.
        assert await report(client, week, as_of=before['knowledge_as_of']) == before
        if state == 'CLOSED':
            assert race['accounting_status'] == 'NOT_APPLIED_TO_SELECTED_CLOSEOUT'
            assert after['metrics']['distance_adherence']['numerator'] == 94390
        if state == 'OPEN':
            await post(client, '/api/planner/weeks/' + week + '/events', {'action': 'REFRESH', 'request_id': 'apply-race-accounting',
                'expected_revision': plan['version_id'], 'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Explicit subsequent refresh'})
            refreshed = await report(client, week)
            race, = refreshed['adaptation']['recorded_races']
            assert race['accounting_status'] == 'EXCLUDED_IN_SELECTED_ACCOUNTING'
            assert len(race['link_evidence']) == 2


async def test_corrected_and_withdrawn_race_links_leave_only_historical_accounting(history, monkeypatch):
    from test_preparation_fueling import race_clock, race_history, configure
    at = race_clock(monkeypatch)
    async with server() as client:
        week, snapshot, plan = await race_history(client, at)
        clock(monkeypatch, (datetime.fromisoformat(at) + timedelta(minutes=1)).isoformat(timespec='microseconds'))
        await configure(client, race_activity_id=2, race_snapshot_id=snapshot['id'])
        current = await event(client, {'action': 'REFRESH', 'request_id': 'apply-first-race-link',
            'expected_revision': plan['version_id'], 'snapshot_id': snapshot['id'],
            'actor': 'Synthetic runner', 'reason': 'Explicit linked race accounting'}, base='/api/planner/weeks/' + week)
        closed = await post(client, '/api/outcomes/weeks/' + week, {'request_id': 'close-first-race-link',
            'expected_revision': current['version_id'], 'expected_closeout': None, 'plan_revision': current['version_id'],
            'snapshot_id': snapshot['id'], 'confirm': True, 'actor': 'Synthetic runner', 'reason': 'Freeze original accounting', 'entries': []})
        original = await report(client, week)
        assert original['metrics']['distance_adherence']['numerator'] == 52195
        assert [r['activity_id'] for r in original['adaptation']['recorded_races']] == [2]
        assert original['adaptation']['historical_race_accounting'] == []
        clock(monkeypatch, (datetime.fromisoformat(at) + timedelta(minutes=2)).isoformat(timespec='microseconds'))
        await configure(client, request_id='correct-race-link', race_activity_id=3, race_snapshot_id=snapshot['id'])
        corrected = await report(client, week)
        assert [r['activity_id'] for r in corrected['adaptation']['recorded_races']] == [3]
        old, = corrected['adaptation']['historical_race_accounting']
        assert old['activity_id'] == 2 and old['link_status'] == 'SUPERSEDED'
        assert corrected['metrics'] == original['metrics']
        assert await report(client, week, as_of=original['knowledge_as_of']) == original
        clock(monkeypatch, (datetime.fromisoformat(at) + timedelta(minutes=3)).isoformat(timespec='microseconds'))
        await configure(client, request_id='withdraw-race-link')
        withdrawn = await report(client, week)
        assert withdrawn['adaptation']['recorded_races'] == []
        old, = withdrawn['adaptation']['historical_race_accounting']
        assert old['activity_id'] == 2 and old['link_status'] == 'WITHDRAWN'
        assert withdrawn['metrics'] == original['metrics']
        assert await report(client, week, as_of=corrected['knowledge_as_of']) == corrected
        assert (await client.get('/api/outcomes/weeks/' + week + '/versions/' + closed['record']['version_id'])).json() == closed['record']
        page = await client.get('/coaching-outcomes', params={'from_week': week, 'to_week': week})
        assert 'Historical race accounting' in page.text and 'WITHDRAWN' in page.text
        assert 'aria-label="Linked race observations"' not in page.text
