"""Chronology and independent adaptation observations, using synthetic public routes."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from test_coaching_outcomes import history, server, anyio_backend, controlled_refresh, post
from test_p7_lifecycle import clock
from test_scheduling import future_setup, request as schedule_request
from test_fit_import import upload
from test_fitness import steady
from demo_recordings import convert_datetime_to_timestamp
from test_workload import coverage
from test_validation import whole, label
from test_planner import proposal

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize('posthoc_target', [False, True])
async def test_prospective_and_mixed_chronology_keep_separate_outcome_denominators(history, monkeypatch, posthoc_target):
    async with server() as client:
        week, plan, choices = await future_setup(client)
        base = '/api/planner/weeks/' + week
        scheduling = '/api/scheduling/weeks/' + week
        candidate = (await post(client, scheduling + '/reallocate', schedule_request(plan, choices)))['record']
        consent = {'request_id': 'publish-prospective-plan', 'expected_revision': candidate['planner_revision_id'],
            'expected_schedule': candidate['version_id'], 'candidate_id': candidate['result']['candidate_id'],
            'warning_ids': [w['warning_id'] for w in candidate['result']['warnings']], 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Deliberately publish the original prescription'}
        await post(client, scheduling + '/approval', consent)
        await post(client, scheduling + '/approval', consent)
        original = (await client.get(base)).json()['current']
        assert original['status'] == 'ACTIVE'
        before = (await client.get('/api/coaching-outcomes', params={'from_week': week, 'to_week': week})).json()
        assert len(before['candidate_observations']) == 1  # Approval and retry are not new candidates.
        assert before['metrics']['closed_weeks']['denominator'] == 0
        first = sorted(original['sessions'], key=lambda s: s['start']['utc'])[0]
        end = (datetime.fromisoformat(week) + timedelta(days=7)).replace(tzinfo=timezone.utc).isoformat(timespec='microseconds')
        clock(monkeypatch, end)
        imported = await upload(client, ('actual.fit', steady(80, distance=8000, elapsed=3600,
            start=convert_datetime_to_timestamp(datetime.fromisoformat(first['start']['utc'])))))
        census = coverage(source_id='completed-week', basis='START', lower_utc=week+'T00:00:00Z',
            upper_utc=end, upper_inclusive=False, observed_through=end, reported_at=end)
        response = await client.post('/api/workload/import', files={'file': ('census.json', json.dumps(census), 'application/json')})
        assert response.status_code == 200, response.text
        snapshot = await post(client, '/api/snapshots', {})
        if posthoc_target:
            pending = (await post(client, base + '/events', proposal(snapshot, request_id='late-target',
                expected_revision=original['version_id'], cause_code='USER_EDIT',
                options=[{'option_id': 'manual', 'target_m': 8000, 'label': 'Posthoc target'}])))['record']
            current = (await post(client, base + '/events', {'action': 'APPROVE_TARGET', 'request_id': 'late-consent',
                'expected_revision': pending['version_id'], 'candidate_id': pending['proposal']['candidate_id'],
                'option_id': 'manual', 'confirm': True, 'actor': 'Synthetic runner', 'reason': 'Late target test'}))['record']
        else:
            current = (await post(client, base + '/events', {'action': 'REFRESH', 'request_id': 'unchanged-refresh',
                'expected_revision': original['version_id'], 'snapshot_id': snapshot['id'],
                'actor': 'Synthetic runner', 'reason': 'Keep exact prescription and approval'}))['record']
        await post(client, '/api/outcomes/weeks/' + week, {'request_id': 'close-future-week', 'expected_revision': current['version_id'],
            'expected_closeout': None, 'plan_revision': original['version_id'], 'snapshot_id': snapshot['id'], 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Observed shortened session',
            'entries': [{'session_id': first['session_id'], 'outcome': 'SHORTENED', 'actual_activity_id': imported['activities'][0]['id']}]})
        result = (await client.get('/api/coaching-outcomes', params={'from_week': week, 'to_week': week})).json()
        stratum, = result['outcome_strata']
        assert stratum['chronology'] == ('MIXED' if posthoc_target else 'PROSPECTIVE')
        assert stratum['distance_adherence']['numerator'] == 8000
        assert stratum['distance_adherence']['denominator'] == (8000 if posthoc_target else 80000)
        assert stratum['session_outcomes'] == {'COMPLETED': 0, 'SHORTENED': 1, 'MISSED': 0, 'UNREPORTED': 2}
        assert (await client.get('/api/coaching-outcomes', params={'from_week': week, 'to_week': week, 'as_of': before['knowledge_as_of']})).json() == before


async def test_comparable_performance_fitness_feedback_precision_and_late_corrections(history, monkeypatch):
    base = datetime.now(timezone.utc) + timedelta(seconds=2)
    clock(monkeypatch, base.isoformat(timespec='microseconds'))
    precision = '4.500000000000000000000000000000000000001'
    query = {'from_week': '2026-11-02', 'to_week': '2026-11-09'}
    async with server() as client:
        for version, name, maximum in [('soreness-v1', 'Synthetic soreness', '4'), ('fatigue-v1', 'Synthetic fatigue', '10'), ('rpe-20-v1', 'Different RPE scale', '20')]:
            await post(client, '/api/context/definitions/scale/' + version, {'name': name, 'minimum': '0', 'maximum': maximum,
                'unit': 'rating', 'description': 'Synthetic runner-defined measure; no clinical threshold'})
        first_feedback = None
        for index, (day, elapsed, rpe) in enumerate([('2026-11-02', 300, precision), ('2026-11-09', 320, '6.25')]):
            clock(monkeypatch, (base + timedelta(minutes=index)).isoformat(timespec='microseconds'))
            raw = steady(index, distance=1000, elapsed=elapsed, start=convert_datetime_to_timestamp(datetime.fromisoformat(day+'T10:00:00+00:00')))
            report = await upload(client, (day + '.fit', raw))
            await upload(client, ('duplicate-' + day + '.fit', raw))
            activity_id = report['activities'][0]['id']
            options = {'as_of': day+'T12:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'}
            snap = await post(client, '/api/snapshots', options)
            observation = await whole(client, snap, activity_id)
            await label(client, observation['ref'])
            await post(client, '/api/snapshots', options)
            feedback = {'kind': 'post_run', 'source': 'synthetic-runner', 'source_id': 'rpe-' + str(index),
                'activity_id': activity_id, 'reported_at': day+'T12:00:00Z', 'ratings': {'rpe': {'value': rpe, 'scale_version': 'rpe-0-10-v1'},
                    'soreness': {'value': str(1 + 2*index), 'scale_version': 'soreness-v1'}}}
            entered = await post(client, '/api/context/records', feedback)
            if first_feedback is None:
                first_feedback = (feedback, entered['records'][0]['version_id'])
        # An accepted third workout without a rating/qualification remains explicit missing evidence.
        await upload(client, ('unknown-rating.fit', steady(5, distance=1000, elapsed=330,
            start=convert_datetime_to_timestamp(datetime.fromisoformat('2026-11-10T10:00:00+00:00')))))
        await post(client, '/api/snapshots', {'as_of': '2026-11-10T12:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'})
        await post(client, '/api/context/records', {'kind': 'post_run', 'source': 'synthetic-runner', 'source_id': 'missing-report',
            'activity_id': 3, 'reported_at': '2026-11-10T12:00:00Z', 'missing_reason': 'No recalled difficulty or soreness'})
        await post(client, '/api/context/records', {'kind': 'preweek', 'source': 'synthetic-runner', 'source_id': 'preweek',
            'week': '2026-11-02', 'reported_at': '2026-11-01T12:00:00Z', 'ratings': {'fatigue': {'value': '2', 'scale_version': 'fatigue-v1'}}})
        await post(client, '/api/context/records', {'kind': 'post_run', 'source': 'separate-scale', 'source_id': 'second-source',
            'activity_id': 2, 'reported_at': '2026-11-09T12:00:00Z', 'ratings': {'rpe': {'value': '8', 'scale_version': 'rpe-20-v1'}}})
        response = await client.get('/api/coaching-outcomes', params=query)
        assert response.status_code == 200, response.text
        old = response.json()
        performance, = old['adaptation']['benchmark_series']
        assert performance['n'] == 2 and performance['last_minus_first'] == '20'
        assert performance['group']['control_state'] == 'CONTROLLED'
        assert len(old['adaptation']['benchmarks']) == 2
        ratings = next(g for g in old['adaptation']['subjective_series'] if g['group']['scale_version'] == 'rpe-0-10-v1')
        assert ratings['n'] == 2 and ratings['denominator'] == 3 and ratings['unknown'] == 1
        assert ratings['first'] == precision and ratings['last'] == '6.25'
        assert ratings['last_minus_first'] == '1.749999999999999999999999999999999999999'
        assert old['adaptation']['feedback_coverage']['numerator'] == 2
        assert old['adaptation']['feedback_coverage']['unknown'] == 1
        soreness = next(g for g in old['adaptation']['subjective_series'] if g['group']['metric'] == 'soreness')
        assert (soreness['n'], soreness['unknown'], soreness['last_minus_first']) == (2, 1, '2')
        fatigue = next(g for g in old['adaptation']['subjective_series'] if g['group']['metric'] == 'fatigue')
        assert (fatigue['n'], fatigue['denominator'], fatigue['unknown'], fatigue['last_minus_first']) == (1, 2, 1, None)
        other_scale = next(g for g in old['adaptation']['subjective_series'] if g['group']['scale_version'] == 'rpe-20-v1')
        assert (other_scale['n'], other_scale['unknown'], other_scale['last_minus_first']) == (1, 2, None)
        assert all(group['n'] == 2 for group in old['adaptation']['fitness_stability'])
        for row in old['adaptation']['feedback_reports'] + old['adaptation']['benchmarks']:
            assert (await client.get(row['source_url'])).status_code == 200
        clock(monkeypatch, (base + timedelta(minutes=2)).isoformat(timespec='microseconds'))
        value, version = first_feedback
        await post(client, '/api/context/records', {**value, 'supersedes': version, 'correction_reason': 'Correct exact rating',
            'ratings': {'rpe': {'value': '5.5', 'scale_version': 'rpe-0-10-v1'}}})
        # Public context rejects an extra same-source check-in; it cannot inflate N.
        duplicate = await client.post('/api/context/records', json={**value, 'source_id': 'same-workout-later-report',
            'reported_at': '2026-11-02T13:00:00Z', 'ratings': {'rpe': {'value': '5.75', 'scale_version': 'rpe-0-10-v1'}}})
        assert duplicate.status_code == 409
        updated = (await client.get('/api/coaching-outcomes', params=query)).json()
        changed_ratings = next(g for g in updated['adaptation']['subjective_series'] if g['group']['scale_version'] == 'rpe-0-10-v1')
        assert changed_ratings['n'] == 2 and changed_ratings['first'] == '5.5'
        assert (await client.get('/api/coaching-outcomes', params={**query, 'as_of': old['knowledge_as_of']})).json() == old
        page = await client.get('/coaching-outcomes', params={**query, 'as_of': old['knowledge_as_of']})
        assert page.status_code == 200 and precision in page.text
        # A new primary original changes the frozen source selection. Qualification
        # of its previous recording is not inherited by the corrected performance.
        from test_imports import add_run, submit
        from test_fit_import import zipped
        clock(monkeypatch, (base + timedelta(minutes=3)).isoformat(timespec='microseconds'))
        history.listed = []
        row = add_run(history, 91, '2026-11-02')
        fields = {'startTimeLocal': '2026-11-02 10:00:00', 'startTimeGMT': '2026-11-02 10:00:00',
            'distance': 1000, 'duration': 301, 'elapsedDuration': 301, 'movingDuration': 301}
        row.update(fields)
        history.extra_details['91']['summaryDTO'].update(fields)
        history.original = zipped(steady(0, distance=1000, elapsed=301,
            start=convert_datetime_to_timestamp(datetime.fromisoformat('2026-11-02T10:00:00+00:00'))))
        imported = await submit(client, {'from': '2026-11-02', 'to': '2026-11-02'})
        assert imported['state'] == 'complete'
        await post(client, '/api/snapshots', {'as_of': '2026-11-10T12:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'})
        corrected = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert len(corrected['adaptation']['benchmarks']) == 1
        assert corrected['adaptation']['benchmark_series'][0]['n'] == 1
        assert corrected['adaptation']['benchmark_series'][0]['last_minus_first'] is None
        assert (await client.get('/api/coaching-outcomes', params={**query, 'as_of': old['knowledge_as_of']})).json() == old


async def test_late_public_identity_merge_deduplicates_workouts_without_rewriting_old_cutoff(history):
    from test_imports import submit
    from test_fit_import import resolve, zipped
    from test_canonical import trace_fit
    from fit_fixture import START
    from runs import ConnectionProblem
    history.original_error = ConnectionProblem('Synthetic original temporarily unavailable')
    query = {'from_week': '2024-02-26', 'to_week': '2024-02-26'}
    async with server() as client:
        await submit(client)
        await post(client, '/api/snapshots', {'as_of': '2024-03-04T00:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'})
        first = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert first['adaptation']['feedback_coverage']['denominator'] == 1
        raw = trace_fit(start=START+300)
        await upload(client, ('manual-original.fit', raw))
        await post(client, '/api/snapshots', {'as_of': '2024-03-04T00:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'})
        separate = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert separate['adaptation']['feedback_coverage']['denominator'] == 2
        history.original_error = None
        history.original = zipped(raw)
        imported = await submit(client)
        response = await resolve(client, imported, {'action': 'link', 'activity_id': 2})
        assert response.status_code == 200, response.text
        await post(client, '/api/snapshots', {'as_of': '2024-03-04T00:00:00Z', 'mode': 'EVENT_TIME_RECONSTRUCTION'})
        merged = (await client.get('/api/coaching-outcomes', params=query)).json()
        assert merged['adaptation']['feedback_coverage']['denominator'] == 1
        assert merged['metrics']['distance_adherence']['denominator'] == 0  # No explicit closeout.
        assert (await client.get('/api/coaching-outcomes', params={**query, 'as_of': separate['knowledge_as_of']})).json() == separate
        assert (await client.get('/api/coaching-outcomes', params={**query, 'as_of': first['knowledge_as_of']})).json() == first


async def test_explicit_race_is_separate_from_training_and_legacy_timing_stays_unknown(history, monkeypatch, tmp_path):
    import app
    from test_preparation_fueling import race_clock, race_history, configure
    at = race_clock(monkeypatch)
    async with server() as client:
        week, snapshot, before = await race_history(client, at)
        await configure(client, race_activity_id=2, race_snapshot_id=snapshot['id'])
        current = (await post(client, '/api/planner/weeks/' + week + '/events', {'action': 'REFRESH', 'request_id': 'separate-race',
            'expected_revision': before['version_id'], 'snapshot_id': snapshot['id'], 'actor': 'Synthetic runner', 'reason': 'Explicit race source link'}))['record']
        await post(client, '/api/outcomes/weeks/' + week, {'request_id': 'close-race-week', 'expected_revision': current['version_id'],
            'expected_closeout': None, 'plan_revision': current['version_id'], 'snapshot_id': snapshot['id'], 'confirm': True,
            'actor': 'Synthetic runner', 'reason': 'Close with no invented session outcomes', 'entries': []})
        with app.app.state.store.connect(write=True) as db:
            db.execute('DROP TABLE computation_provenance')  # An existing-format store without original timing metadata.
        query = {'from_week': week, 'to_week': week}
        before_bytes = (tmp_path / 'runs.sqlite3').read_bytes()
        response = await client.get('/api/coaching-outcomes', params=query)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['metrics']['distance_adherence']['numerator'] == 52195
        assert result['metrics']['distance_adherence']['denominator'] == 40000
        race, = result['adaptation']['recorded_races']
        assert race['activity_id'] == 2 and race['distance_m'] == 42195 and race['elapsed_seconds'] == '100.0'
        assert result['adaptation']['benchmark_series'] == []  # An explicit race link does not qualify its performance.
        assert result['computation']['median_ns'] is None and result['computation']['legacy_records_without_timing'] == 4
        page = await client.get('/coaching-outcomes', params=query)
        assert page.status_code == 200 and '52,195 m' in page.text and '42,195 m' in page.text
        assert (tmp_path / 'runs.sqlite3').read_bytes() == before_bytes
