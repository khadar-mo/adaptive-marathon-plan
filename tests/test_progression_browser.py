"""Actual Chromium policy editing, immutable revisions and explicit decisions."""
import asyncio

import httpx
from playwright.sync_api import expect, sync_playwright

from test_fit_browser import chrome_executable
from test_health import serve_database
from test_progression import BASE, PLAN, POLICY, PRIOR, WEEK, post, proposal, seed


def test_progression_precise_policy_target_controls_errors_and_responsive_keyboard(tmp_path):
    exact='0.050000000000000000000000000001'
    with serve_database(tmp_path/'browser.sqlite3') as port:
        base=f'http://127.0.0.1:{port}'
        async def fixture():
            async with httpx.AsyncClient(base_url=base,timeout=30) as client:
                facts=await seed(client,policy_changes={'step_relative':exact})
                await client.post('/api/planner/input-refresh')
                facts['source']=(await client.get('/api/planner/weeks/'+PRIOR)).json()['current']
                record=(await post(client,BASE+'/proposals',proposal(facts)))['record']
                return facts,record
        facts,initial=asyncio.run(fixture())
        with sync_playwright() as driver,driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page=browser.new_page(viewport={'width':1280,'height':900})
            errors,console_errors,bad_responses=[],[],[]
            page.on('pageerror',lambda exc:errors.append(str(exc)))
            page.on('requestfailed',lambda req:errors.append(req.url))
            page.on('console',lambda msg:console_errors.append(msg.text) if msg.type in ('warning','error') else None)
            page.on('response',lambda res:bad_responses.append(res.status) if res.status>=400 else None)
            page.goto(base+'/planner?week='+WEEK)
            page.get_by_role('link',name='Weekly progression',exact=True).press('Enter')
            expect(page.get_by_role('heading',level=1)).to_have_text('Weekly progression')

            def form(label):
                return page.locator('form').filter(has=page.get_by_role('button',name=label,exact=True))

            def submit(label,route,target,*,status=200):
                box=form(label)
                box.get_by_label('Decided by',exact=True).fill('Synthetic browser runner')
                box.get_by_label('Decision reason',exact=True).fill('Explicit synthetic browser decision')
                with page.expect_response(base+route) as result:
                    box.get_by_role('button',name=label,exact=True).press('Enter')
                assert result.value.status==status,result.value.text()
                if status!=200:
                    expect(box.get_by_role('status')).not_to_have_text('Saving…')
                    expect(box.get_by_role('button',name=label,exact=True)).to_be_enabled()
                    return None
                read_route=POLICY if label in ('Save policy version','Approve policy') else BASE if label=='Prepare progression review' else PLAN
                current=page.request.get(base+read_route).json()
                record=current['grants'][0] if label=='Approve policy' else current['current']
                if target:
                    # The URL remains the review; wait for this exact committed revision.
                    expect(page.locator(target)).to_have_attribute('data-version',record['version_id'])
                else:
                    expect(page).to_have_url(base+'/progression?week='+WEEK+'&policy=build&saved='+record['version_id'])
                    expect(page.get_by_role('heading',level=1)).to_have_text('Weekly progression')
                return record

            # Server-rendered values are ready immediately; no later fetch can replace typing.
            editor=form('Save policy version')
            expect(editor.get_by_label('Relative increase cap',exact=True)).to_have_value(exact)
            editor.get_by_label('Policy note',exact=True).fill('Only this note changed')
            changed=submit('Save policy version',POLICY,'#progression-policy')
            assert changed['config']==facts['policy']['config']
            assert page.request.get(base+'/api/progression/policy-versions/'+facts['policy']['version_id']).json()==facts['policy']
            expect(form('Save policy version').get_by_label('Policy note',exact=True)).to_have_value('Only this note changed')
            editor=form('Prepare progression review')
            editor.get_by_role('button',name='Add capacity workout',exact=True).press('Enter')
            added=editor.locator('.capacity-session').last
            added.get_by_label('Workout revision',exact=True).select_option(facts['template']['version_id'])
            expect(added.locator('[data-block=easy]')).to_have_value('7500')
            added.get_by_role('button',name='Remove workout',exact=True).press('Enter')
            expect(editor.locator('.capacity-session')).to_have_count(7)
            editor.get_by_label('Review note',exact=True).fill('Only review note changes; keep fixed workouts')
            revised=submit('Prepare progression review',BASE+'/proposals','#progression-record')
            assert revised['submitted']['sessions']==initial['submitted']['sessions']
            assert revised['policy']['config']['step_relative']==exact and revised['result']['candidate_m']==52500
            assert page.request.get(base+BASE+'/versions/'+initial['version_id']).json()==initial
            assert page.request.get(base+BASE+'/versions/'+initial['version_id']+'/replay').json()['status']=='IDENTICAL'
            assert page.request.get(base+PLAN).json()['current']['active_approved_m'] is None

            form('Reject this target').get_by_role('checkbox').check()
            rejected=submit('Reject this target',PLAN+'/events','#progression-plan')
            assert rejected['proposal']['status']=='REJECTED' and rejected['active_approved_m'] is None
            submit('Prepare progression review',BASE+'/proposals','#progression-record')
            form('Approve selected target').get_by_role('checkbox').check()
            approved=submit('Approve selected target',PLAN+'/events','#progression-plan')
            assert approved['active_approved_m']==52500 and approved['activation_status']=='BLOCKED'
            assert approved['approvals'][-1]['action']=='APPROVE_TARGET'

            form('Approve policy').get_by_role('checkbox').check()
            permission=submit('Approve policy',POLICY+'/approval',None)
            assert permission['policy_id']==changed['version_id'] and permission['actor']=='Synthetic browser runner'
            auto=submit('Prepare progression review',BASE+'/proposals','#progression-record')
            applied=page.request.get(base+PLAN).json()['current']
            assert auto['result']['automatic_authorization']==permission
            assert applied['approvals'][-1]['action']=='APPLY_APPROVED_POLICY'
            assert applied['activation_status']=='BLOCKED'

            # A saved review's old policy cannot overwrite a later explicit
            # destination-week target in either numeric direction.
            from test_planner import proposal as manual_proposal
            for chosen_m in (80000,40000):
                raw=manual_proposal(facts['snapshot'],request_id='override-'+str(chosen_m),expected_revision=applied['version_id'],
                    cause_code='USER_EDIT',options=[{'option_id':'manual','label':'Runner chosen replacement','target_m':chosen_m}])
                pending=page.request.post(base+PLAN+'/events',data=raw).json()['record']
                chosen=page.request.post(base+PLAN+'/events',data={'action':'APPROVE_TARGET','request_id':'approve-'+str(chosen_m),
                    'expected_revision':pending['version_id'],'candidate_id':pending['proposal']['candidate_id'],'option_id':'manual','confirm':True,
                    'actor':'Synthetic browser runner','reason':'Explicit replacement'}).json()['record']
                page.reload()
                form('Prepare progression review').get_by_label('Review note',exact=True).fill('Unrelated note after explicit override')
                review=submit('Prepare progression review',BASE+'/proposals','#progression-record')
                applied=page.request.get(base+PLAN).json()['current']
                assert applied['active_approved_m']==chosen_m and applied['approvals']==chosen['approvals']
                assert review['result']['automatic_authorization'] is None
                expect(page.get_by_text('A different target is already approved for this week.',exact=False)).to_be_visible()
                choice=form('Approve selected target').get_by_label('Target option',exact=True)
                choice.select_option('hold')
                expect(choice).to_have_value('hold')

            # Malformed values and concurrent policy edits fail visibly without modifying history.
            form('Save policy version').get_by_label('Completion fraction required',exact=True).fill('NaN')
            submit('Save policy version',POLICY,'#progression-policy',status=422)
            assert page.request.get(base+POLICY).json()['current']==changed
            form('Save policy version').get_by_label('Completion fraction required',exact=True).fill('0.90')
            raw={**changed['submitted'],'request_id':'concurrent-policy-edit','expected_revision':changed['version_id'],'note':'Concurrent note'}
            response=page.request.post(base+POLICY,data=raw)
            assert response.status==200,response.text()
            concurrent=response.json()['record']
            submit('Save policy version',POLICY,'#progression-policy',status=409)
            assert page.request.get(base+POLICY).json()['current']==concurrent
            assert page.request.get(base+PLAN).json()['current']==applied
            page.reload()
            expect(page.locator('#progression-policy')).to_have_attribute('data-version',concurrent['version_id'])
            for width in (1280,375):
                page.set_viewport_size({'width':width,'height':850})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(tmp_path/f'progression-{width}.png'),full_page=True)
            # Wider font metrics reproduce the intrinsic flex overflow found
            # on Linux; the actual content must fit, without hiding overflow.
            page.add_style_tag(content='body{font-family:monospace}')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert page.locator('#capacity-sessions').evaluate('(x)=>x.getBoundingClientRect().right<=x.parentElement.getBoundingClientRect().right')
            assert not errors
            assert bad_responses==[422,409]
            assert all('Failed to load resource' in value and any(str(status) in value for status in (422,409)) for value in console_errors)


def test_multiline_policy_and_review_text_survive_unrelated_edits(tmp_path):
    original_name='\nSynthetic\r\nbuild policy'
    original_note='\nUntouched\r\npolicy note'
    original_review='\nOriginal\r\nreview note'
    original_reason='\nDeliberate\r\nmanual alternative'
    original_attention='\nPlease\r\nreview this choice'
    with serve_database(tmp_path/'exact-text.sqlite3') as port:
        base=f'http://127.0.0.1:{port}'
        async def fixture():
            async with httpx.AsyncClient(base_url=base,timeout=30) as client:
                facts=await seed(client)
                await client.post('/api/planner/input-refresh')
                facts['source']=(await client.get('/api/planner/weeks/'+PRIOR)).json()['current']
                original=facts['policy']
                facts['policy']=(await post(client,POLICY,{**original['submitted'],'request_id':'multiline-policy','expected_revision':original['version_id'],
                    'name':original_name,'note':original_note}))['record']
                review=(await post(client,BASE+'/proposals',proposal(facts,manual_target_m=32123,manual_target_reason=original_reason,
                    review_reason=original_attention,note=original_review)))['record']
                return facts['policy'],review
        policy,review=asyncio.run(fixture())
        with sync_playwright() as driver,driver.chromium.launch(executable_path=chrome_executable()) as browser:
            page=browser.new_page(viewport={'width':375,'height':850})
            page.goto(base+'/progression?week='+WEEK)
            policy_form=page.locator('form[data-kind=policy]')
            # Leading LF remains visible; CRLF renders as LF but retains exact raw text.
            expect(policy_form.get_by_label('Policy name',exact=True)).to_have_value(original_name.replace('\r\n','\n'))
            expect(policy_form.get_by_label('Policy note',exact=True)).to_have_value(original_note.replace('\r\n','\n'))
            policy_form.get_by_label('Absolute increase cap (metres)',exact=True).fill('5001')
            policy_form.get_by_label('Decided by',exact=True).fill('Synthetic runner')
            policy_form.get_by_label('Decision reason',exact=True).fill('Change only integer cap')
            with page.expect_response(base+POLICY) as response:
                policy_form.get_by_role('button',name='Save policy version',exact=True).press('Enter')
            assert response.value.status==200
            saved=page.request.get(base+POLICY).json()['current']
            expect(page.locator('#progression-policy')).to_have_attribute('data-version',saved['version_id'])
            assert saved['name']==original_name and saved['note']==original_note
            assert page.request.get(base+'/api/progression/policy-versions/'+policy['version_id']).json()==policy
            review_form=page.locator('form[data-kind=proposal]')
            review_form.get_by_label('Capacity search budget',exact=True).fill('10001')
            review_form.get_by_label('Decided by',exact=True).fill('Synthetic runner')
            review_form.get_by_label('Decision reason',exact=True).fill('Change only search budget')
            with page.expect_response(base+BASE+'/proposals') as response:
                review_form.get_by_role('button',name='Prepare progression review',exact=True).press('Enter')
            assert response.value.status==200
            saved=page.request.get(base+BASE).json()['current']
            expect(page.locator('#progression-record')).to_have_attribute('data-version',saved['version_id'])
            assert saved['submitted']['note']==original_review
            assert saved['submitted']['manual_target_reason']==original_reason
            assert saved['submitted']['review_reason']==original_attention
            assert saved['submitted']['manual_target_m']==32123
            assert saved['source_versions']==review['source_versions']
            assert page.request.get(base+BASE+'/versions/'+review['version_id']).json()==review
            assert page.request.get(base+BASE+'/versions/'+review['version_id']+'/replay').json()['status']=='IDENTICAL'
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
