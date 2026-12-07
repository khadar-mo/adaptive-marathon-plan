"""P6 public reference selection, exact taper consent and preserved history."""
from copy import deepcopy
from fractions import Fraction

import pytest

import planner_refresh
import taper
from test_imports import history, server
from test_scheduling import future_setup
from test_workout_candidates import post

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


@pytest.mark.parametrize('values', [['.5', '.4'], ['.25', '1'], ['-.1', '.5'], ['.5'], ['0', '.1', '.2', '.3']])
def test_invalid_curves_are_rejected(values):
    with pytest.raises(ValueError):
        taper.Configuration(reductions=values)
