"""Real Chromium, public local server, keyboard/filter/history and narrow view."""
import asyncio
import json

import httpx
from playwright.sync_api import expect, sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database
from test_outcomes import setup, API, WEEK


def test_coaching_report_browser_filters_exact_values_history_download_and_mobile(tmp_path):
    precision = '4.500000000000000000000000000000000000001'
    with serve_database(tmp_path / 'runs.sqlite3') as port:
        base = f'http://127.0.0.1:{port}'
        async def seed():
            async with httpx.AsyncClient(base_url=base, timeout=60, trust_env=False) as client:
                plan, snapshot, raw = await setup(client)
                response = await client.post(API, json=raw)
                assert response.status_code == 200, response.text
                saved = response.json()
                feedback = await client.post('/api/context/records', json={'kind': 'post_run', 'source': 'synthetic-runner', 'source_id': 'precise-rating',
                    'activity_id': raw['entries'][0]['actual_activity_id'], 'reported_at': '2026-10-26T12:00:00Z',
                    'ratings': {'rpe': {'value': precision, 'scale_version': 'rpe-0-10-v1'}}})
                assert feedback.status_code == 200, feedback.text
                return plan, saved
        original, closed = asyncio.run(seed())
        with sync_playwright() as driver, driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            errors, failed, console = [], [], []
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.on('requestfailed', lambda req: errors.append(req.url))
            page.on('console', lambda msg: console.append(msg.text) if msg.type == 'error' else None)
            page.on('response', lambda response: failed.append(response.status) if response.status >= 400 else None)
            page.goto(base + '/audit?week=' + WEEK)
            page.get_by_role('link', name='Coaching outcomes over time', exact=True).press('Enter')
            expect(page.get_by_role('heading', level=1)).to_have_text('Coaching outcomes over time')
            page.get_by_label('From Monday', exact=True).fill(WEEK)
            page.get_by_label('Through Monday', exact=True).fill(WEEK)
            page.get_by_role('button', name='Show report', exact=True).press('Enter')
            page.wait_for_url('**/coaching-outcomes?from_week=' + WEEK + '&to_week=' + WEEK + '&as_of=*')
            saved_url = page.url
            response = page.request.get(base + '/api/coaching-outcomes?' + saved_url.split('?', 1)[1])
            assert response.status == 200
            report = response.json()
            expect(page.locator('#coaching-report')).to_have_attribute('data-report-hash', report['report_hash'])
            expect(page.locator('#metric-distance_adherence')).to_contain_text('10,501 / 80,000')
            expect(page.get_by_role('region', name='Subjective feedback', exact=True)).to_contain_text(precision)
            assert 'Coaching benefit is not established' in page.locator('main').inner_text()
            decisions = page.locator('details').filter(has=page.locator('summary', has_text='Target selections, committed overrides and rejections')).last
            decisions.locator('summary').first.press('Enter')
            source = decisions.get_by_role('link', name='Inspect source 1', exact=True)
            assert source.get_attribute('href') == report['target_decisions'][0]['source_url']
            source.press('Enter')
            page.wait_for_url(base + report['target_decisions'][0]['source_url'])
            expect(page.get_by_role('heading', level=1)).to_have_text('Plan audit and outcomes')
            page.get_by_text('Specific approvals', exact=True).press('Enter')
            assert report['target_decisions'][0]['approval']['approval_id'] in page.locator('main').inner_text()
            page.go_back()
            expect(page.locator('#coaching-report')).to_have_attribute('data-report-hash', report['report_hash'])
            for width in (1280, 375):
                page.set_viewport_size({'width': width, 'height': 900})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert page.locator('.exact-value').evaluate_all('''values => values.every(value => {
                    const cell = value.closest('td').getBoundingClientRect();
                    const range = document.createRange(); range.selectNodeContents(value);
                    return [...range.getClientRects()].every(rect => rect.left >= cell.left && rect.right <= cell.right);
                })''')
                page.get_by_role('region', name='Weekly coaching evidence', exact=True).focus()
                page.keyboard.press('ArrowRight')
                if width == 375:
                    page.wait_for_function("document.querySelector('[aria-label=\"Weekly coaching evidence\"]').scrollLeft > 0")
                    assert page.get_by_role('region', name='Weekly coaching evidence', exact=True).locator('th').first.bounding_box()['width'] >= 80
                page.screenshot(path=str(tmp_path / f'coaching-outcomes-{width}.png'), full_page=True)
            with page.expect_download() as download:
                page.get_by_role('link', name='Download this report as JSON', exact=True).press('Enter')
            assert json.loads(open(download.value.path()).read()) == report
            # Change only the filter; stored values and old closeout remain exact.
            page.get_by_label('Known by (UTC timestamp)', exact=True).fill(original['created_at'])
            page.get_by_role('button', name='Show report', exact=True).press('Enter')
            expect(page.locator('#metric-distance_adherence')).to_contain_text('Unknown — no eligible observations')
            assert page.request.get(base + API + '/versions/' + closed['record']['version_id']).json() == closed['record']
            page.go_back()
            expect(page.locator('#coaching-report')).to_have_attribute('data-report-hash', report['report_hash'])
            expect(page.get_by_role('region', name='Subjective feedback', exact=True)).to_contain_text(precision)
            page.get_by_label('From Monday', exact=True).fill('2026-11-02')
            page.get_by_role('button', name='Show report', exact=True).press('Enter')
            expect(page.get_by_role('alert')).to_contain_text('Choose an inclusive range')
            expect(page.get_by_label('From Monday', exact=True)).to_have_value('2026-11-02')
            assert not errors and failed == [422]
            assert all('Failed to load resource' in message and '422' in message for message in console)
