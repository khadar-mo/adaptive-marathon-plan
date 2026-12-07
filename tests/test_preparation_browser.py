"""Actual Chromium taper and optional-practice editing, consent and history."""
import asyncio
import time

import httpx
from playwright.sync_api import expect, sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database
from test_taper import build_history, configure
from test_preparation_fueling import future_offer
from test_workout_candidates import post


class SeedClient(httpx.AsyncClient):
    """Follow asynchronous real-HTTP imports before the next fixture operation."""
    async def get(self, url, **kwargs):
        deadline = time.monotonic() + 30
        while True:
            response = await super().get(url, **kwargs)
            if not str(url).startswith('/api/imports/') or response.json().get('state') not in ('pending', 'running'):
                return response
            assert time.monotonic() < deadline, response.text
            await asyncio.sleep(.02)


def watch(page):
    errors, failed, console = [], [], []
    page.on('pageerror', lambda exc: errors.append(str(exc)))
    page.on('requestfailed', lambda req: errors.append(req.url))
    page.on('response', lambda response: failed.append(response.status) if response.status >= 400 else None)
    page.on('console', lambda message: console.append(message.text) if message.type == 'error' else None)
    return errors, failed, console


def decision(form):
    form.get_by_label('Decided by', exact=True).fill('Synthetic runner')
    form.get_by_label('Decision reason', exact=True).fill('Explicit synthetic browser decision')


def widths(page, tmp_path, name):
    for width in (1280, 375):
        page.set_viewport_size({'width': width, 'height': 900})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(tmp_path / f'{name}-{width}.png'), full_page=True)


def test_taper_browser_exact_fields_history_stale_errors_keyboard_and_consent(tmp_path):
    note = '\nOriginal taper note\r\nwith exact line endings\n'
    reduction = '0.250000000000000000000000000001'
    threshold = '0.900000000000000000000000000001'
    with serve_database(tmp_path / 'taper.sqlite3') as port:
        host = f'http://127.0.0.1:{port}'
        async def seed():
            async with SeedClient(base_url=host, timeout=60, trust_env=False) as client:
                await build_history(client)
                return await configure(client, note=note, config={'reductions': [reduction, '0.40', '0.50'], 'completion_fraction': threshold, 'allow_retrospective_approvals': True})
        original = asyncio.run(seed())
        with sync_playwright() as driver, driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            errors, failed, console = watch(page)
            page.goto(host + '/planner')
            page.get_by_role('link', name='Taper preparation', exact=True).press('Enter')
            expect(page.locator('#taper-policy-record')).to_have_attribute('data-version', original['version_id'])
            expect(page.get_by_label('Substantial completion fraction', exact=True)).to_have_value(threshold)

            def save(expected=200):
                form = page.locator('#taper-policy'); decision(form)
                with page.expect_response(host + '/api/taper/policy') as response:
                    form.get_by_role('button', name='Save taper policy', exact=True).press('Enter')
                assert response.value.status == expected, response.value.text()
                if expected != 200:
                    expect(form.get_by_role('status')).not_to_have_text('Saving…'); return None
                value = page.request.get(host + '/api/taper').json()['policy']
                expect(page.locator('#taper-policy-record')).to_have_attribute('data-version', value['version_id'])
                return value

            changed_threshold = '0.910000000000000000000000000001'
            page.get_by_label('Substantial completion fraction', exact=True).fill(changed_threshold)
            saved = save()
            assert saved['config']['reductions'][0] == reduction and saved['submitted']['note'] == note
            page.get_by_label('Taper notes', exact=True).fill('Only these notes changed')
            edited = save()
            assert edited['config'] == saved['config']
            assert page.request.get(host + '/api/taper/policies/' + original['version_id']).json() == original
            page.get_by_label('Substantial completion fraction', exact=True).fill('1.1'); save(422)
            assert page.request.get(host + '/api/taper').json()['policy'] == edited
            page.get_by_label('Substantial completion fraction', exact=True).fill(changed_threshold)
            concurrent = {**edited['submitted'], 'request_id': 'concurrent-taper-policy', 'expected_revision': edited['version_id'], 'note': 'Another explicit note'}
            result = page.request.post(host + '/api/taper/policy', data=concurrent)
            assert result.status == 200, result.text()
            save(409); page.reload()
            form = page.locator('#taper-prepare'); decision(form)
            with page.expect_response(host + '/api/taper/proposals') as response:
                form.get_by_role('button', name='Prepare taper review', exact=True).press('Enter')
            assert response.value.status == 200, response.value.text()
            record = page.request.get(host + '/api/taper').json()['current']
            expect(page.locator('#taper-record')).to_have_attribute('data-version', record['version_id'])
            assert record['result']['reference']['targets_m'] == [36700, 29400, 24500]
            week = record['result']['weeks'][0]['week']
            form = page.locator(f'.taper-approval[data-week="{week}"]')
            for checkbox in form.get_by_role('checkbox').all():
                checkbox.check()
            decision(form)
            with page.expect_response(host + '/api/taper/weeks/' + week + '/approval') as response:
                form.get_by_role('button', name='Approve taper target', exact=True).press('Enter')
            assert response.value.status == 200, response.value.text()
            approved = page.request.get(host + '/api/taper').json()['current']
            expect(page.locator('#taper-record')).to_have_attribute('data-version', approved['version_id'])
            assert page.request.get(host + '/api/planner/weeks/' + week).json()['current']['active_approved_m'] == 36700
            widths(page, tmp_path, 'taper')
            page.goto(host + '/goal-forecast')
            expect(page.get_by_role('heading', name='Goal and evidence', exact=True)).to_be_visible()
            expect(page.locator('#goal-forecast')).to_contain_text('FORECAST_UNAVAILABLE')
            expect(page.locator('#goal-forecast')).to_contain_text('9,000 seconds')
            widths(page, tmp_path, 'goal-forecast')
            page.goto(host + '/taper?policy_version=' + original['version_id'])
            assert page.locator('#taper-policy,#taper-prepare,.taper-approval').count() == 0
            assert original['version_id'] in page.content()
            page.goto(host + '/taper?version=' + record['version_id'])
            expect(page.locator('#taper-record')).to_have_attribute('data-version', record['version_id'])
            assert page.locator('#taper-policy,#taper-prepare,.taper-approval').count() == 0
            assert not errors and failed == [422, 409]
            assert all('Failed to load resource' in msg and any(str(code) in msg for code in (422, 409)) for msg in console)


def test_optional_fueling_browser_verbatim_fields_revision_waits_and_errors(tmp_path):
    with serve_database(tmp_path / 'fueling.sqlite3') as port:
        host = f'http://127.0.0.1:{port}'
        async def seed():
            async with SeedClient(base_url=host, timeout=60, trust_env=False) as client:
                week, offer, raw = await future_offer(client)
                raw['notes'] = '\nPractice notes\r\nkept verbatim\n'
                saved = (await post(client, '/api/planned-fueling/weeks/' + week + '/sessions/' + offer['session_id'], raw))['record']
                return week, offer, saved
        week, offer, original = asyncio.run(seed())
        api = host + '/api/planned-fueling/weeks/' + week
        endpoint = api + '/sessions/' + offer['session_id']
        with sync_playwright() as driver, driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page = browser.new_page(viewport={'width': 1280, 'height': 900}); errors, failed, console = watch(page)
            page.goto(host + '/planner?week=' + week)
            page.get_by_role('link', name='Optional planned fueling', exact=True).press('Enter')
            article = page.locator('article[data-session="' + offer['session_id'] + '"]')
            expect(article).to_have_attribute('data-version', original['version_id'])

            def save(expected=200):
                form = article.locator('form'); decision(form)
                with page.expect_response(endpoint) as response:
                    form.get_by_role('button', name='Save optional practice', exact=True).press('Enter')
                assert response.value.status == expected, response.value.text()
                if expected != 200:
                    expect(form.get_by_role('status')).not_to_have_text('Saving…'); return None
                saved = next(o for o in page.request.get(api).json()['offers'] if o['session_id'] == offer['session_id'])['current']
                expect(article).to_have_attribute('data-version', saved['version_id'])
                return saved

            article.get_by_label('Practice status', exact=True).select_option('NOT_PLANNED')
            first = save()
            assert first['user_strategy'] == original['user_strategy'] and first['notes'] == original['notes']
            article.get_by_label('Practice notes', exact=True).fill('Changed only this note')
            second = save()
            assert second['user_strategy'] == first['user_strategy'] and second['tolerance'] is None
            article.get_by_label('Practice status', exact=True).select_option('COMPLETED'); save(422)
            assert page.request.get(api + '/versions/' + second['version_id']).json() == second
            concurrent = {**second['submitted'], 'request_id': 'other-planned-fueling', 'expected_revision': second['version_id'], 'practice_status': 'UNKNOWN'}
            assert page.request.post(endpoint, data=concurrent).status == 200
            article.get_by_label('Practice status', exact=True).select_option('PLANNED'); save(409)
            page.reload(); widths(page, tmp_path, 'planned-fueling')
            page.goto(host + '/planned-fueling?week=' + week + '&version=' + original['version_id'])
            expect(page.locator('#planned-fueling-record')).to_have_attribute('data-version', original['version_id'])
            assert page.locator('form[data-save]').count() == 0
            assert page.request.get(api + '/versions/' + original['version_id']).json() == original
            assert not errors and failed == [422, 409]
            assert all('Failed to load resource' in msg and any(str(code) in msg for code in (422, 409)) for msg in console)
