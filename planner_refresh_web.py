"""Read-only processing ledger and an explicit local processing diagnostic."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from availability_web import e
import planner_refresh
from planner_web import call
import views

router=APIRouter()


@router.post('/api/planner/input-refresh')
def process(request: Request):
    return call(planner_refresh.refresh,request.app.state.store)


@router.get('/api/planner/input-refresh')
def read(request: Request, week: str | None=None):
    return call(planner_refresh.status,request.app.state.store,week)


@router.get('/api/planner/input-events/{identity}')
def source(request: Request, identity: str):
    return call(planner_refresh.source,request.app.state.store,identity)


@router.get('/api/planner/input-handlings/{identity}')
def handling(request: Request, identity: str):
    return call(planner_refresh.handler_input,request.app.state.store,identity)


def panel(state, week=None):
    text='<section id="planner-input-handling"><h2>Automatic input handling</h2><p>New committed inputs are checked in the background. Reconciliation preserves the approved target; it does not approve or activate a schedule.</p>'
    text+='<p>Recorded inputs awaiting a check: '+str(state['pending'])+'. '+('Background checks enabled.' if state['status']=='TRACKING' else 'No check recorded yet.')+'</p>'
    if not state['handlings']:
        text+='<p>No input handling recorded for this week.</p>'
    for row in state['handlings'][:20]:
        title={'MATERIAL_CHANGE':'Inputs updated','NO_OP':'Inputs unchanged','NO_RELEVANT_INPUT':'No relevant new inputs',
               'CLOSED_OUTCOME_PRESERVED':'Completed outcome retained','NEWER_EXPLICIT_SNAPSHOT_PRESERVED':'Newer selected evidence retained'}.get(row['status'],row['status'])
        text+='<details><summary>'+e(title)+' · '+e(row['week'])+' · '+e(row['processed_at'])+'</summary>'
        text+='<p><a href="/planner?week='+row['week']+'&version='+row['after_revision']+'">Resulting plan revision</a> · <a href="/api/snapshots/'+row['snapshot_id']+'">Saved fitness inputs</a> · <a href="/api/planner/input-handlings/'+row['id']+'">Exact handling inputs</a></p>'
        text+='<p>Changed inputs: '+e(', '.join(row.get('changed_components',[])) or 'None')+'.</p><ul>'
        for source in row['sources']:
            meaning={'KNOWN_BEFORE_WEEK_CREATED':'Already available when this week was opened','OTHER_WEEK':'Applies to another week',
                'SETTINGS_AFTER_WEEK':'Entered after this week ended','HISTORICAL_SNAPSHOT':'Earlier evidence retained for history',
                'UNKNOWN_SOURCE_TIME':'Arrival time unknown','COMPARE_FROZEN_INPUTS':'Checked against the saved inputs'}.get(source['applicability'],source['applicability'])
            text+='<li><a href="'+e(source['url'])+'">'+e(source.get('label',source['source']+' / '+source['source_key']))+'</a> · <a href="/api/planner/input-events/'+source['id']+'">Source event</a> · '+e(meaning)+'</li>'
        text+='</ul><p>'+('Inputs updated. Your recorded distance approvals are unchanged. The schedule still needs review.' if row['material_change'] else 'These inputs did not change this saved week.')+'</p></details>'
    return text+'<p><a href="/api/planner/input-refresh'+('?week='+week if week else '')+'">Input handling JSON</a></p></section>'


@router.get('/planner/input-refresh',response_class=HTMLResponse)
def page(request: Request,week: str | None=None):
    return views.page('Planner input handling',panel(read(request,week),week))
