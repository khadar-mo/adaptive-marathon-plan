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


def panel(state, week=None):
    text='<section><h2>Automatic input handling</h2><p>New committed inputs are checked in the background. Reconciliation preserves the approved target; it does not approve or activate a schedule.</p>'
    text+='<p>Pending source events: '+str(state['pending'])+'. Processing: '+e(state['status'])+'.</p>'
    if not state['handlings']:
        text+='<p>No input handling recorded for this week.</p>'
    for row in state['handlings'][:20]:
        text+='<details><summary>'+e(row['status'])+' · '+e(row['week'])+' · '+e(row['processed_at'])+'</summary>'
        text+='<p><a href="/planner?week='+row['week']+'&version='+row['after_revision']+'">Resulting plan revision</a> · <a href="/api/snapshots/'+row['snapshot_id']+'">Saved fitness inputs</a></p><ul>'
        for source in row['sources']:
            text+='<li><a href="'+e(source['url'])+'">'+e(source['source']+' / '+source['source_key'])+'</a> · '+e(source['applicability'])+'</li>'
        text+='</ul><p>Later policy handlers: '+e(', '.join(row['handler_inputs']['handlers']) or 'No material change')+'. No prescription handler is applied here.</p></details>'
    return text+'<p><a href="/api/planner/input-refresh'+('?week='+week if week else '')+'">Input handling JSON</a></p></section>'


@router.get('/planner/input-refresh',response_class=HTMLResponse)
def page(request: Request,week: str | None=None):
    return views.page('Planner input handling',panel(read(request,week),week))
