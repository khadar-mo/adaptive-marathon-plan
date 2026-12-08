"""Descriptive outcome report, through public synthetic ingress and closeout."""
import pytest

from test_imports import history, server
from test_outcomes import setup, API, WEEK

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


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
