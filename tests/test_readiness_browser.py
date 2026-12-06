"""Actual context, G6, policy cloning and inspection at desktop/mobile widths."""
import json
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright
from test_fit_browser import chrome_executable
from test_health import serve_database
from test_readiness import T, WEEK, config


def test_readiness_browser_entry_precise_policy_clone_saved_revision_and_replay(tmp_path):
    exact = '1.123456789012345678901234567890'
    with serve_database(tmp_path / 'runs.sqlite3') as port, sync_playwright() as driver:
        base=f'http://127.0.0.1:{port}'
        with driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page=browser.new_page(viewport={'width':1280,'height':900})
            page.set_default_timeout(10000)
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.on('console',lambda msg:errors.append(msg.text) if msg.type in ('warning','error') else None)
            page.on('requestfailed',lambda req:errors.append(req.url))
            page.on('response',lambda res:errors.append(f'{res.status} {res.url}') if res.status>=400 else None)
            response=page.request.post(base+'/api/context/definitions/scale/fixture-fatigue-v1',data={
                'name':'Synthetic fatigue scale','minimum':'0','maximum':'10','unit':'rating','description':'Synthetic runner-defined fatigue'})
            assert response.status==200,response.text()
            page.goto(base+'/context')
            page.get_by_text('Pre-week readiness',exact=True).first.press('Enter')
            form=page.locator('form[data-kind=preweek]')
            for label,value in [('Source record ID','browser-ready'),('Report timestamp','2026-10-25T12:00:00Z'),
                                ('Week beginning Monday',WEEK),('Fatigue',exact)]:
                form.get_by_label(label,exact=True).fill(value)
            form.get_by_label('Fatigue scale',exact=True).select_option('fixture-fatigue-v1')
            form.get_by_role('button',name='Save pre-week readiness').press('Enter')
            expect(page.get_by_role('heading',name='preweek · self-report / browser-ready · revision 1')).to_be_visible()
            page.get_by_role('link',name='Fitness profile',exact=True).click()
            page.get_by_role('link',name='Fitness snapshots and benchmarks',exact=True).click()
            page.get_by_label('Event cutoff (UTC or offset)',exact=True).fill(T)
            page.locator('form[data-kind=snapshot] select[name=mode]').select_option('EVENT_TIME_RECONSTRUCTION')
            with page.expect_response(base+'/api/snapshots') as response:
                page.get_by_role('button',name='Save snapshot',exact=True).press('Enter')
            assert response.value.status==200
            page.wait_for_url('**/validation?snapshot=*')
            snapshot=parse_qs(urlsplit(page.url).query)['snapshot'][0]
            page.get_by_role('link',name='Inspect readiness for this snapshot').press('Enter')
            page.get_by_label('Target week (Monday)',exact=True).fill(WEEK)
            page.get_by_role('button',name='Inspect readiness',exact=True).press('Enter')
            expect(page.get_by_role('heading',name='Readiness: UNKNOWN',exact=True)).to_be_visible()
            page.get_by_text('Define a new immutable policy',exact=True).press('Enter')
            definition=config(); definition['subjective_rules'][0]['ordinary']['high']=exact
            # Real production script must submit this unquoted numeric lexeme unchanged.
            raw=json.dumps(definition).replace('"'+exact+'"',exact)
            form=page.locator('#readiness-policy')
            form.get_by_label('New policy version').fill('browser-ready-v1')
            form.get_by_label('Policy author').fill('Synthetic runner')
            form.get_by_label('Policy reason').fill('Explicit synthetic test ranges')
            form.get_by_label('Policy configuration (JSON)').fill(raw)
            form.get_by_role('button',name='Save policy version').press('Enter')
            # Same path, different immutable version: wait for that exact saved selection.
            expect(page.get_by_label('Readiness policy',exact=True)).to_have_value('browser-ready-v1')
            expect(page.get_by_role('heading',name='Readiness: ORDINARY',exact=True)).to_be_visible()
            page.get_by_text('Define a new immutable policy',exact=True).press('Enter')
            original=form.get_by_label('Policy configuration (JSON)').input_value()
            assert json.loads(original)['subjective_rules'][0]['ordinary']['high']==exact
            # Open the existing version, change unrelated metadata, save a new version.
            form.get_by_label('New policy version').fill('browser-ready-v2')
            form.get_by_label('Policy author').fill('Same synthetic runner')
            form.get_by_label('Policy reason').fill('Retain thresholds; clarify author only')
            assert form.get_by_label('Policy configuration (JSON)').input_value()==original
            form.get_by_role('button',name='Save policy version').press('Enter')
            expect(page.get_by_label('Readiness policy',exact=True)).to_have_value('browser-ready-v2')
            definitions=page.request.get(base+'/api/readiness/policies').json()
            for version in ('browser-ready-v1','browser-ready-v2'):
                item=next(p for p in definitions if p['version']==version)
                assert item['config']['subjective_rules'][0]['ordinary']['high']==exact
            route=page.get_by_role('link',name='Same interpretation JSON').get_attribute('href')
            result=page.request.get(base+route).json()
            assert result['state']=='ORDINARY' and result['snapshot_id']==snapshot
            assert result['runner_reports'][0]['record']['ratings']['fatigue']['value']==exact
            assert parse_qs(urlsplit(route).query)['policy_version']==['browser-ready-v2']
            for width in (1280,390):
                page.set_viewport_size({'width':width,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                heading=page.get_by_text('Runner values, scales and source versions',exact=True)
                heading.press('Enter')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                heading.press('Enter')
                page.screenshot(path=str(tmp_path/f'readiness-{width}.png'),full_page=True)
            page.get_by_role('button',name='Save immutable interpretation').press('Enter')
            expect(page.get_by_role('heading',name='Saved readiness interpretation',exact=True)).to_be_visible()
            expect(page.get_by_role('heading',name='Readiness: ORDINARY',exact=True)).to_be_visible()
            replay=page.get_by_role('link',name='Replay frozen interpretation').get_attribute('href')
            assert page.request.get(base+replay).json()['status']=='IDENTICAL'
            assert not errors
