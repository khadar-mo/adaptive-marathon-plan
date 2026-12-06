"""Physical FIT upload, automatic refresh and lossless calendar form edits."""
import json
import time

from playwright.sync_api import expect, sync_playwright
from test_fit_browser import chrome_executable
from test_health import serve_database
from test_planner import WEEK, BASE, proposal
from test_planner_refresh_scope import fit
from test_availability import available, submission, window
from test_workload import coverage


def test_automatic_refresh_sources_precise_calendar_mobile_and_keyboard(tmp_path):
    with serve_database(tmp_path/'runs.sqlite3') as port, sync_playwright() as driver:
        base=f'http://127.0.0.1:{port}'
        with driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page=browser.new_page(viewport={'width':1280,'height':900})
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.on('console',lambda message:errors.append(message.text) if message.type in ('error','warning') else None)
            page.on('requestfailed',lambda request:errors.append(request.url))
            page.on('response',lambda response:errors.append(response.url) if response.status>=400 else None)
            snapshot=page.request.post(base+'/api/snapshots',data={'as_of':'2026-10-25T12:00:00Z','mode':'EVENT_TIME_RECONSTRUCTION'}).json()
            pending=page.request.post(base+BASE+'/events',data=proposal(snapshot)).json()['record']
            approved=page.request.post(base+BASE+'/events',data={'action':'APPROVE_TARGET','request_id':'browser-approve',
                'expected_revision':pending['version_id'],'actor':'Synthetic runner','reason':'Explicit fixture approval',
                'candidate_id':pending['proposal']['candidate_id'],'option_id':'manual','confirm':True}).json()['record']
            page.goto(base+'/imports')
            page.get_by_label('FIT files',exact=True).set_input_files({'name':'refresh.fit','mimeType':'application/octet-stream','buffer':fit()})
            page.get_by_role('button',name='Upload FIT files',exact=True).press('Enter')
            expect(page.get_by_text('Complete',exact=True)).to_be_visible(timeout=15000)
            census=coverage(source_id='browser-complete-week',basis='START',lower_utc='2026-10-26T00:00:00Z',
                upper_utc='2026-11-02T00:00:00Z',observed_through='2026-11-02T00:00:00Z',reported_at='2026-11-02T01:00:00Z')
            assert page.request.post(base+'/api/workload/import',multipart={'file':{'name':'census.json','mimeType':'application/json','buffer':json.dumps(census).encode()}}).status==200
            # Only the production lifecycle processes this upload; page views are reads.
            deadline=time.monotonic()+35
            while (current:=page.request.get(base+BASE).json()['current'])['revision']==approved['revision']:
                assert time.monotonic()<deadline,'The normal background worker did not reconcile the run'
                page.wait_for_timeout(100)
            assert current['completed_m']==5001 and current['remaining_m']==74999
            page.goto(base+'/planner?week='+WEEK)
            expect(page.locator('#planner-record')).to_have_attribute('data-version',current['version_id'])
            expect(page.get_by_text('74,999 m',exact=True)).to_be_visible()
            panel=page.locator('#planner-input-handling')
            panel.locator('summary').first.press('Enter')
            expect(panel.get_by_text('Inputs updated. Your recorded distance approvals are unchanged. The schedule still needs review.',exact=True).first).to_be_visible()
            assert 'P4' not in panel.inner_text() and 'prescription handler' not in panel.inner_text()
            for link in panel.get_by_role('link',name='Source event',exact=True).all():
                assert page.request.get(base+link.get_attribute('href')).status==200
            hook=page.request.get(base+panel.get_by_role('link',name='Exact handling inputs',exact=True).first.get_attribute('href')).json()
            assert hook['expected_revision']==current['version_id']
            page.screenshot(path=str(tmp_path/'refresh-desktop.png'),full_page=True)

            raw=available(submission(WEEK),0,[window(WEEK+'T08:00:00.123456',WEEK+'T09:00:00.123457')])
            first=page.request.post(base+'/api/availability/'+WEEK,data=raw).json()['record']
            page.goto(base+'/availability?week='+WEEK)
            expect(page.locator('#availability-editor')).to_have_attribute('data-previous',first['version_id'])
            page.get_by_label('Change note (optional)',exact=True).fill('Only this note changes')
            with page.expect_response(base+'/api/availability/'+WEEK) as response:
                page.get_by_role('button',name='Save weekly availability',exact=True).press('Enter')
            assert response.value.status==200
            saved=page.request.get(base+'/api/availability/'+WEEK).json()['current']
            expect(page.locator('#availability-editor')).to_have_attribute('data-previous',saved['version_id'])
            assert saved['submitted']['days']==first['submitted']['days']
            assert saved['union_windows']==first['union_windows']
            assert page.request.get(base+'/api/availability/'+WEEK+'/versions/'+first['version_id']).json()==first
            assert page.request.post(base+'/api/planner/input-refresh').status==200
            revised=page.request.get(base+BASE).json()['current']
            assert revised['source_versions']['availability']==saved['version_id']
            assert revised['active_approved_m']==80000 and revised['remaining_m']==74999
            assert revised['approvals']==approved['approvals'] and revised['activation_status']=='BLOCKED'
            page.goto(base+'/planner?week='+WEEK)
            expect(page.locator('#planner-record')).to_have_attribute('data-version',revised['version_id'])
            page.set_viewport_size({'width':375,'height':850})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path=str(tmp_path/'refresh-mobile.png'),full_page=True)
            panel.locator('summary').first.press('Enter')
            panel.get_by_role('link',name='Resulting plan revision',exact=True).first.press('Enter')
            expect(page.locator('#planner-record')).to_have_attribute('data-version',revised['version_id'])
            assert page.locator('#planner-input-handling').count()==0
            assert page.request.get(base+BASE).json()['current']==revised
            assert page.request.get(base+BASE+'/versions/'+approved['version_id']).json()==approved
            assert page.request.get(base+BASE+'/versions/'+approved['version_id']+'/replay').json()['status']=='IDENTICAL'
            assert not errors
