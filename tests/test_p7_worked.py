"""Joined W2/W3 through normal public calendar, FIT, feedback and refresh routes."""
import json
from datetime import datetime

import pytest

from demo_recordings import convert_datetime_to_timestamp
from test_availability import available, submission, window
from test_fit_import import upload
from test_fitness import steady
from test_imports import history, server
from test_p7_lifecycle import clock, controlled
from test_scheduling import future_setup, request
from test_workload import coverage
from test_workout_candidates import post

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


async def calendar(client, week, name, offsets, end='12:00'):
    current = (await client.get('/api/availability/' + week)).json()['current']
    doc = submission(week, request_id=name, expected_revision=current['version_id'])
    for offset in offsets:
        day = doc['days'][offset]['date']
        available(doc, offset, [window(day + 'T08:00', day + 'T' + end)])
    return await post(client, '/api/availability/' + week, doc)


async def test_w2_five_to_three_then_w3_28000_actual_52000_remaining_35000_capacity(history, monkeypatch):
    async with server() as client:
        week, plan, candidate = await future_setup(client)
        base = '/api/planner/weeks/' + week
        schedules = '/api/scheduling/weeks/' + week
        original_goal = (await client.get('/api/runner-settings/goal')).json()['current']
        schedule = (await post(client, schedules + '/reallocate', request(plan, candidate)))['record']
        await calendar(client, week, 'five-days', (0, 1, 2, 3, 6))
        await post(client, '/api/planner/input-refresh', {})
        schedule = (await client.get(schedules)).json()['current']
        await post(client, schedules + '/approval', {'request_id': 'publish-five-days',
            'expected_revision': schedule['planner_revision_id'], 'expected_schedule': schedule['version_id'],
            'candidate_id': schedule['result']['candidate_id'],
            'warning_ids': [w['warning_id'] for w in schedule['result']['warnings']],
            'confirm': True, 'actor': 'Synthetic runner', 'reason': 'Approve this exact synthetic schedule'})
        original = (await client.get(base)).json()['current']
        assert original['status'] == 'ACTIVE'
        await calendar(client, week, 'three-days', (0, 2, 6))
        refreshed = await post(client, '/api/planner/input-refresh', {})
        handling = next(h for h in refreshed['handlings'] if h['week'] == week)
        assert handling['material_change'] and handling['handler_inputs']['P4']['status'] == 'REALLOCATED'
        three = (await client.get(schedules)).json()['current']
        assert three['result']['target_m'] == three['result']['future_m'] == 80000
        assert sorted(s['distance_m'] for s in three['result']['sessions']) == [25000, 27000, 28000]
        assert (await client.get(base + '/versions/' + original['version_id'])).json() == original

        at = week + 'T11:00:00+00:00'
        clock(monkeypatch, at)
        start = convert_datetime_to_timestamp(datetime.fromisoformat(week + 'T08:00:00+00:00'))
        raw = steady(76, distance=28000, elapsed=9000, start=start)
        imported = await upload(client, ('w3-28000.fit', raw))
        activity = imported['activities'][0]['id']
        census = coverage(source_id='w3-start-census', basis='START', lower_utc=week + 'T00:00:00Z',
            upper_utc=at, upper_inclusive=True, observed_through=at, reported_at=at)
        response = await client.post('/api/workload/import', files={'file': ('census.json', json.dumps(census), 'application/json')})
        assert response.status_code == 200, response.text
        await post(client, '/api/context/records', {'kind': 'post_run', 'source': 'synthetic-w3',
            'source_id': 'actual-feedback', 'activity_id': activity, 'reported_at': at,
            'notes': 'Synthetic reported completion; no readiness threshold or recovery clearance inferred.'})
        await calendar(client, week, '35000-capacity', (6,), end='10:55')
        await post(client, '/api/planner/input-refresh', {})
        current = (await client.get(base)).json()['current']
        result = (await client.get(schedules)).json()['current']['result']
        assert current['original_approved_m'] == current['active_approved_m'] == 80000
        assert current['completed_m'] == result['completed_m'] == 28000
        assert current['remaining_m'] == result['remaining_m'] == 52000
        assert current['status'] == 'CONFLICT' and result['status'] == 'IMPOSSIBLE'
        assert result['capacity']['upper_m'] == 35000 and result['capacity']['deficit_at_least_m'] == 17000
        await upload(client, ('same-workout-again.fit', raw))
        await post(client, '/api/planner/input-refresh', {})
        assert (await client.get(base)).json()['current'] == current
        audit = (await client.get('/api/audit/weeks/' + week + '/export')).json()
        assert any(r['kind'] == 'post_run' and r['activity_id'] == activity
                   for snapshot in audit['snapshots'] for r in snapshot['inputs']['g5']['context_records'])
        assert (await client.get('/api/audit/weeks/' + week + '/replay')).json()['status'] == 'IDENTICAL'
        assert (await client.get('/api/runner-settings/goal')).json()['current'] == original_goal
