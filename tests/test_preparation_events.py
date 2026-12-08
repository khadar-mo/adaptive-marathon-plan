"""Due-only events, Sunday checkpoint, rollback, catch-up and immutable receipts."""
import asyncio
from contextlib import suppress
import time

import pytest

import app
import availability
import planner_refresh
import taper
import workload_inputs as wi
from test_imports import history, server
from test_taper import build_history, configure
from test_workout_candidates import post

pytestmark = pytest.mark.anyio
PRODUCTION_RUN = planner_refresh.run


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture(autouse=True)
def controlled_refresh(monkeypatch):
    run = planner_refresh.run
    monkeypatch.setattr(planner_refresh, 'run', lambda store: run(store, interval=3600))


def clock(monkeypatch, value):
    monkeypatch.setattr(availability, 'now', lambda: value)
    monkeypatch.setattr(wi, 'now', lambda: value)


async def test_sunday_goal_review_without_planning_weeks_or_training_has_one_durable_receipt(history, monkeypatch):
    async with server() as client:
        original = (await client.get('/api/runner-settings/goal')).json()['current']
        clock(monkeypatch, '2027-02-07T00:00:00.000001+00:00')
        first = await post(client, '/api/planner/input-refresh', {})
        review = next(r for r in first['preparation'] if r['goal_review'])
        assert review['scheduled_date'] == '2027-02-07'
        assert review['goal_review']['goal'] == original
        assert review['goal_review']['status'] == 'FORECAST_UNAVAILABLE'
        assert review['goal_review']['gap_seconds'] is None
        assert (await client.get('/api/runner-settings/goal')).json()['current'] == original
        assert (await client.get('/api/taper')).json()['current'] is None
        await post(client, '/api/planner/input-refresh', {})
        saved = (await client.get('/api/planner/input-refresh')).json()['preparation']
        assert [r for r in saved if r['goal_review']] == [review]
        assert (await client.get('/api/preparation/receipts/' + review['source_id'])).json() == review


async def test_due_taper_creates_missing_weeks_even_when_frozen_inputs_are_unchanged(history, monkeypatch):
    async with server() as client:
        await build_history(client)
        policy = await configure(client)
        await post(client, '/api/planner/input-refresh', {})
        assert (await client.get('/api/taper')).json()['current'] is None
        clock(monkeypatch, '2027-02-22T00:00:00.000001+00:00')
        first = await post(client, '/api/planner/input-refresh', {})
        record = (await client.get('/api/taper')).json()['current']
        assert record['result']['reference']['reference_m'] == 49000
        assert record['operation'] == 'AUTOMATIC_REVIEW'
        assert all(w['status'] == 'PENDING_APPROVAL' and w['active_approved_m'] is None for w in record['result']['weeks'])
        due = [r for r in first['preparation'] if r['scheduled_date'] == policy['weeks'][0]]
        assert len(due) == 1 and due[0]['taper_version'] == record['version_id']
        audit_path='/api/audit/weeks/'+policy['weeks'][0]
        audit=(await client.get(audit_path)).json()
        assert due[0] in audit['preparation_receipts']
        goal_review=next(r for r in audit['preparation_receipts'] if r['goal_review'])
        assert goal_review['goal_review']['goal']['target_duration_s']==9000
        assert goal_review['goal_review']['status']=='FORECAST_UNAVAILABLE'
        assert (await client.get(audit_path+'/replay')).json()['status']=='IDENTICAL'
        assert all(r['status'] in ('NO_OP', 'NO_RELEVANT_INPUT') for r in first['handlings'])
        await post(client, '/api/planner/input-refresh', {})
        assert (await client.get('/api/taper')).json()['current'] == record
        # A new application lifespan sees the committed source/receipt and does
        # not need the target week to have existed when the due source arrived.
    async with server() as client:
        await post(client, '/api/planner/input-refresh', {})
        assert (await client.get('/api/taper')).json()['current'] == record
        assert (await client.get('/api/taper/versions/' + record['version_id'] + '/replay')).json()['status'] == 'IDENTICAL'
        assert (await client.get(audit_path)).json()['preparation_receipts']==audit['preparation_receipts']


async def test_due_discovery_failure_rolls_back_targets_and_recovers_once(history, monkeypatch):
    async with server() as client:
        await build_history(client)
        policy = await configure(client)
        await post(client, '/api/planner/input-refresh', {})
        clock(monkeypatch, '2027-02-22T12:00:00+00:00')
        original = taper.append
        def fail(*args, **kwargs):
            raise RuntimeError('Synthetic interruption before taper ledger append')
        monkeypatch.setattr(taper, 'append', fail)
        with pytest.raises(RuntimeError, match='Synthetic interruption'):
            planner_refresh.refresh(app.app.state.store)
        assert (await client.get('/api/taper')).json()['current'] is None
        for week in policy['weeks']:
            assert (await client.get('/api/planner/weeks/' + week)).json()['current'] is None
        monkeypatch.setattr(taper, 'append', original)
        await post(client, '/api/planner/input-refresh', {})
        state = (await client.get('/api/taper')).json()
        assert len(state['versions']) == 1 and all(p['active_approved_m'] is None for p in state['plans'].values())
        await post(client, '/api/planner/input-refresh', {})
        assert (await client.get('/api/taper')).json() == state


async def test_clock_crossing_alone_is_consumed_by_production_timer(history, monkeypatch):
    clock(monkeypatch, '2027-02-06T23:59:59+00:00')
    async with server() as client:
        goal = (await client.get('/api/runner-settings/goal')).json()['current']
        # Exercise the actual default 15-second worker, without a refresh POST,
        # new activity, weekly plan, or clock-change source record.
        timer = asyncio.create_task(PRODUCTION_RUN(app.app.state.store))
        try:
            assert (await client.get('/api/planner/input-refresh')).json()['status'] == 'NOT_INITIALIZED'
            clock(monkeypatch, '2027-02-07T00:00:00+00:00')
            deadline = time.monotonic() + 22
            while True:
                state = (await client.get('/api/planner/input-refresh')).json()
                reviews = [r for r in state.get('preparation', []) if r['goal_review']]
                if reviews:
                    break
                assert time.monotonic() < deadline, 'The production timer missed the scheduled review.'
                await asyncio.sleep(.05)
            assert len(reviews) == 1 and reviews[0]['scheduled_date'] == '2027-02-07'
            assert reviews[0]['goal_review']['goal'] == goal
            assert (await client.get('/api/runner-settings/goal')).json()['current'] == goal
            assert (await client.get('/api/taper')).json()['current'] is None
        finally:
            timer.cancel()
            with suppress(asyncio.CancelledError):
                await timer
