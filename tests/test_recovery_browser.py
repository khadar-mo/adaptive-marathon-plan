"""Real Chromium recovery edits, consent, exact values and historical reads."""
import asyncio
import json

import httpx
from playwright.sync_api import expect,sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database
from test_recovery import setup,raw,gym
from test_workout_candidates import post


def test_recovery_browser_precision_keyboard_errors_consent_and_history(tmp_path):
    exact='0.000000000000000000000000000001'
    note='\nRecovery notes\r\nwith exact breaks\n'
    with serve_database(tmp_path/'recovery.sqlite3') as port:
        host=f'http://127.0.0.1:{port}'
        async def seed():
            async with httpx.AsyncClient(base_url=host,timeout=60,trust_env=False) as client:
                week=await setup(client,concern=True);body=await raw(client,week)
                body['note']=note;body['config'].update(lambda_sc=exact,planned_strength=[gym(week)])
                saved=(await post(client,'/api/recovery/weeks/'+week+'/apply-feedback',body))['record']
                return week,saved
        week,original=asyncio.run(seed());api=host+'/api/recovery/weeks/'+week
        with sync_playwright() as driver,driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page=browser.new_page(viewport={'width':1280,'height':900});errors=[];failed=[];console=[]
            page.on('pageerror',lambda exc:errors.append(str(exc)))
            page.on('requestfailed',lambda req:errors.append(req.url))
            page.on('console',lambda msg:console.append(msg.text) if msg.type=='error' else None)
            page.on('response',lambda response:failed.append(response.status) if response.status>=400 else None)
            page.goto(host+'/planner?week='+week)
            page.get_by_role('link',name='Recovery and strength',exact=True).press('Enter')
            expect(page.locator('#recovery-record')).to_have_attribute('data-version',original['version_id'])
            expect(page.get_by_label('Strength proximity weight',exact=True)).to_have_value(exact)

            def save(expected=200):
                form=page.locator('#recovery-editor')
                form.get_by_label('Decided by',exact=True).fill('Synthetic runner')
                form.get_by_label('Decision reason',exact=True).fill('Review this saved recovery policy')
                with page.expect_response(api+'/apply-feedback') as response:
                    form.get_by_role('button',name='Apply feedback at the current target',exact=True).press('Enter')
                assert response.value.status==expected,response.value.text()
                if expected!=200:
                    expect(form.get_by_role('status')).not_to_have_text('Saving…');return None
                saved=page.request.get(api).json()['current']
                expect(page.locator('#recovery-record')).to_have_attribute('data-version',saved['version_id'])
                return saved

            page.get_by_label('Strength placement search budget',exact=True).fill('25')
            saved=save()
            assert saved['submitted']['config']['lambda_sc']==exact and saved['submitted']['note']==note
            exercise='42.123456789012345678901234567890'
            planned=json.dumps(saved['submitted']['config']['planned_strength'])
            planned=planned.replace('"exercises": []','"exercises": [{"name":"Runner exercise","sets":2,"load":'+exercise+',"load_unit":"kg"}]')
            page.get_by_label('Planned strength sessions',exact=True).fill(planned)
            precise=save()
            assert precise['submitted']['config']['planned_strength'][0]['exercises'][0]['load']==exercise
            page.get_by_label('Recovery notes',exact=True).fill('Only this note changed')
            edited=save()
            assert edited['submitted']['config']==precise['submitted']['config']
            assert page.request.get(api+'/versions/'+original['version_id']).json()==original
            assert page.request.get(api+'/versions/'+original['version_id']+'/replay').json()['status']=='IDENTICAL'
            page.get_by_label('Strength proximity weight',exact=True).fill('-1');save(422)
            assert page.request.get(api).json()['current']==edited
            page.get_by_label('Strength proximity weight',exact=True).fill(exact)
            raw_other={**edited['submitted'],'request_id':'other-recovery-editor','expected_revision':edited['planner_revision_id'],
                'expected_recovery':edited['version_id'],'expected_schedule':edited['schedule_version_id'],'note':'Concurrent edit'}
            response=page.request.post(api+'/apply-feedback',data=raw_other);assert response.status==200,response.text()
            save(409);page.reload()
            form=page.locator('#recovery-approval');expect(form).to_be_visible()
            for checkbox in form.get_by_role('checkbox').all():checkbox.check()
            form.get_by_label('Approval by',exact=True).fill('Synthetic runner')
            form.get_by_label('Approval reason',exact=True).fill('Accept exactly60000m; persistent concern still requires review')
            with page.expect_response(api+'/approval') as response:
                form.get_by_role('button',name='Approve recovery reduction',exact=True).press('Enter')
            assert response.value.status==200,response.value.text()
            approved=page.request.get(api).json()['current']
            expect(page.locator('#recovery-record')).to_have_attribute('data-version',approved['version_id'])
            state=page.request.get(host+'/api/planner/weeks/'+week).json()['current']
            assert state['active_approved_m']==60000 and state['original_approved_m']==80000 and state['activation_status']=='BLOCKED'
            assert approved['submitted']['config']['planned_strength'][0]['exercises'][0]['load']==exercise
            for width in (1280,375):
                page.set_viewport_size({'width':width,'height':900})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),page.evaluate('[...document.querySelectorAll("*")].filter(e=>e.getBoundingClientRect().right>innerWidth).map(e=>({tag:e.tagName,width:e.getBoundingClientRect().width,text:e.textContent.slice(0,100)}))')
                page.screenshot(path=str(tmp_path/f'recovery-{width}.png'),full_page=True)
            page.goto(host+'/recovery?week='+week+'&version='+original['version_id'])
            expect(page.locator('#recovery-record')).to_have_attribute('data-version',original['version_id'])
            assert page.locator('#recovery-editor,#recovery-approval').count()==0
            assert not errors and failed==[422,409]
            assert all('Failed to load resource' in message and any(str(s) in message for s in (422,409)) for message in console)
