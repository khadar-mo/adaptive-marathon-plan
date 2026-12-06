"""Read-only readiness inspection with explicit immutable policy/record saves."""
import json
from urllib.parse import urlencode

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import HTMLResponse

import context_data
from context_web import bounded_body
from fitness_web import call
from fitness_views import details, e, field, link
import fm_snapshots
import readiness
import views

router = APIRouter()


def select(name, label, options, selected):
    items = ''.join('<option value="' + e(value) + '"' + (' selected' if value == selected else '') + '>' + e(text) + '</option>' for value,text in options)
    identity = 'readiness-' + name
    return '<label for="' + identity + '">' + e(label) + '</label><select id="' + identity + '" name="' + e(name) + '">' + items + '</select>'


def choice(identity, policy, week, activity):
    return {"snapshot_id": identity, "policy_version": policy, "scope": {"week": week or None, "activity_id": activity}}


@router.get("/api/snapshots/{identity}/readiness")
def read(request: Request, identity: str = Path(pattern=r"^[a-f0-9]{64}$"), policy_version: str = readiness.DEFAULT_POLICY,
         week: str | None = None, activity_id: int | None = Query(None, ge=1, le=context_data.MAX_SQLITE_INTEGER)):
    return call(readiness.evaluate, request.app.state.store, choice(identity, policy_version, week, activity_id))


@router.get("/api/readiness/policies")
def policies(request: Request):
    return readiness.policies(request.app.state.store)


@router.post("/api/readiness/policies")
async def policy(request: Request):
    return call(readiness.register, request.app.state.store, await bounded_body(request))


@router.post("/api/readiness/records")
async def save(request: Request):
    return call(readiness.save, request.app.state.store, call(readiness.fi.parse, await bounded_body(request)))


@router.get("/api/readiness/records/{identity}")
def saved(request: Request, identity: str = Path(pattern=r"^[a-f0-9]{64}$")):
    return call(readiness.saved, request.app.state.store, identity)


@router.get("/api/readiness/records/{identity}/replay")
def replay(request: Request, identity: str = Path(pattern=r"^[a-f0-9]{64}$")):
    return call(readiness.replay, request.app.state.store, identity)


def facts(items):
    return '<dl class="readiness-facts">' + ''.join('<div><dt>' + e(label) + '</dt><dd>' + e(value if value is not None else 'Unknown') + '</dd></div>' for label,value in items) + '</dl>'


def evidence(result):
    text = '<h2>Readiness: ' + e(result["state"]) + '</h2><p>' + e(result["reason"]) + '</p>'
    for missing in result['missingness']:
        if missing.get('activity_id'):
            text += '<p>Selected run ' + e(missing['activity_id']) + ': ' + e(missing['reason']) + '</p>'
    text += '<p>Policy ' + e(result["policy"]["version"]) + ' · ' + e(result["policy_time_basis"]) + '</p>'
    scope = result['scope']
    target = 'Completed run ' + str(scope['activity_id']) if scope['activity_id'] else 'Week beginning ' + scope['week']
    text += facts([('Target', target), ('Event cutoff T',result['event_cutoff']), ('Knowledge cutoff K',result['knowledge_cutoff']),
                   ('Target reference time',scope['target_reference_time']), ('Snapshot',result['snapshot_id'])])
    text += details('Target applicability and lookback policy',scope)
    if result["state"] == "PAIN_OR_ILLNESS_REVIEW":
        text += '<p>Review the reported pain or illness. This result does not clear demanding exercise; seek appropriate professional advice for concerning symptoms.</p>'
    text += '<h3>Runner reports</h3>'
    for row in result['runner_reports']:
        record = row['record']
        target = 'Week beginning ' + record['week'] if record.get('week') else 'Completed run ' + str(record['activity_id'])
        text += '<section class="readiness-report"><h4>' + e(record['source'] + ' / ' + record['source_id']) + '</h4>'
        text += facts([('Interpretation',row['state']),('Applies to this target','Yes' if row['applicable'] else 'No'),
                       ('Report target',target),('Reported at',record['reported_at']),('Known at',record['known_at'])])
        text += '<ul>' + ''.join('<li>' + e(s.get('field',s.get('kind'))) + ': ' + e(s.get('value',s.get('basis'))) +
                                (' · '+e(s['scale_version']) if 'scale_version' in s else '') + '</li>' for s in row['signals']) + '</ul>'
        if row['reasons']:
            text += '<p>' + e(' · '.join(row['reasons'])) + '</p>'
        text += '</section>'
    if not result['runner_reports']:
        text += '<p>No runner reports in this frozen snapshot.</p>'
    text += '<h3>Compatible wellness evidence</h3>'
    for row in result['wellness_evidence']:
        stream = row['rule']['stream']
        text += '<section class="readiness-report"><h4>' + e(stream['metric'] + ' · ' + stream['source'] + ' · ' + stream['unit']) + '</h4><p>' + e(row['state']) + '</p>'
        for day in row['days']:
            descriptor = day['g5_descriptor']; robust = descriptor['robust_deviation']
            text += facts([('Local date',day['local_date']),('Daily interpretation',day['level']),('Current value',descriptor['current']),
                           ('Baseline median',descriptor['baseline']),('Observed baseline days',descriptor['observed_days']),
                           ('MAD',robust['mad']),('Descriptive deviation',robust['value']),('Basis',day['reason'])])
        if row['reasons']:
            text += '<p>' + e(' · '.join(row['reasons'])) + '</p>'
        text += details('Compatible stream and explicit threshold · '+row['rule']['id'],row['rule']) + '</section>'
    if not result['wellness_evidence']:
        text += '<p>No wellness interpretation rules are configured. Supplied streams remain available in the evidence below.</p>'
    text += '<h3>Missingness and limitations</h3><ul>' + ''.join('<li>' + e(note) + '</li>' for note in result["limitations"]) + '</ul>'
    for title, data in (("Missing evidence", result["missingness"]), ("Persistence proof", result["persistence"]),
                        ("Runner values, scales and source versions", result["runner_reports"]),
                        ("Wellness dates, baseline and threshold provenance", result["wellness_evidence"]),
                        ("Unconfigured compatible streams", result["unconfigured_wellness_streams"]),
                        ("Unlinked or time-uncertain evidence", {k:result[k] for k in ("unlinked_feedback", "uncertain_context")}),
                        ("Immutable policy and actor", result["policy"])):
        text += details(title, data)
    return text


STYLE = '<style>textarea{box-sizing:border-box;width:100%;font:inherit}form{margin:1rem 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}form>label{margin-top:.7rem}.readiness-facts>div{padding:.25rem 0}.readiness-report{border-top:1px solid #bccbc2;padding:.5rem 0}h4{margin:.7rem 0}</style>'


@router.get("/readiness", response_class=HTMLResponse)
def page(request: Request, snapshot_id: str | None = None, policy_version: str = readiness.DEFAULT_POLICY,
         week: str | None = None, activity_id: str | None = None):
    # Native GET forms submit the unselected run as an empty string.
    activity_id = call(int, activity_id) if activity_id else None
    if activity_id is not None:
        call(readiness.Scope, activity_id=activity_id)
    store = request.app.state.store
    records = fm_snapshots.history(store)
    definitions = readiness.policies(store)
    selected = next((p for p in definitions if p["version"] == policy_version), None)
    if selected is None:
        return call(readiness.policy, None, policy_version)
    text = STYLE + '<p>Interpret a saved FitnessSnapshot using an explicit provisional policy. Nothing here changes a plan, distance target or athlete decision.</p>'
    text += '<p>' + link('/validation', 'Choose or create a fitness snapshot') + ' · ' + link('/context', 'Enter runner or wellness reports') + '</p>'
    if records:
        snapshot_id = snapshot_id or records[0]["id"]
        snap = call(fm_snapshots.load_snapshot, store, snapshot_id)
        text += '<form action="/readiness"><fieldset><legend>Interpret frozen evidence</legend>'
        text += select('snapshot_id', 'Saved snapshot', [(r['id'],r['event_cutoff'] + ' · ' + r['id'][:10]) for r in records], snapshot_id)
        text += select('policy_version', 'Readiness policy', [(p['version'],p['version']) for p in definitions], policy_version)
        text += field('week', 'Target week (Monday)', week, typ='date')
        text += select('activity_id', 'Completed run (leave blank for week)', [('', 'No run selected'), *[(str(r['activity_id']),f"Run {r['activity_id']} · {r['start_utc']}") for r in snap['planner']['actuals']]], str(activity_id) if activity_id else '')
        text += '<p>Choose a week or a completed run, not both. Only this snapshot’s frozen evidence is used.</p></fieldset><button>Inspect readiness</button></form>'
        if week or activity_id:
            current = choice(snapshot_id, policy_version, week, activity_id)
            result = call(readiness.evaluate, store, current)
            query = urlencode({k:v for k,v in {"policy_version":policy_version,"week":week,"activity_id":activity_id}.items() if v is not None and v != ''})
            text += '<p>' + link('/api/snapshots/' + snapshot_id + '/readiness?' + query, 'Same interpretation JSON') + '</p>' + evidence(result)
            text += '<form data-save="' + e(json.dumps(current)) + '"><button>Save immutable interpretation</button><p role="status"></p></form>'
    else:
        text += '<p>No saved FitnessSnapshot. Capture one before interpreting readiness.</p>'
    text += '<details><summary>Define a new immutable policy</summary><p>Copy the selected version, give it a new name, and record who chose the rules and why. No personal thresholds are supplied by default. Rating rules name the exact source, field, scale and ordinary/concern ranges. Wellness rules name the entire compatible stream and reuse its G5 direction/MAD/epsilon.</p>'
    text += '<form id="readiness-policy">' + field('version','New policy version',required=True) + field('actor','Policy author',required=True)
    text += '<label for="readiness-reason">Policy reason</label><textarea id="readiness-reason" name="reason" required></textarea>'
    text += '<label for="readiness-config">Policy configuration (JSON)</label><textarea id="readiness-config" name="config" rows="15" required>\n' + e(json.dumps(selected['config'],ensure_ascii=False,indent=2)) + '</textarea>'
    text += '<button>Save policy version</button><p role="status"></p></form></details>'
    return views.page('Readiness from a frozen snapshot', text + SCRIPT)


@router.get('/readiness/records/{identity}', response_class=HTMLResponse)
def record_page(request: Request, identity: str = Path(pattern=r'^[a-f0-9]{64}$')):
    value = saved(request, identity)
    return views.page('Saved readiness interpretation', STYLE + '<p>' + link('/api/readiness/records/'+identity,'Frozen interpretation JSON') + ' · ' + link('/api/readiness/records/'+identity+'/replay','Replay frozen interpretation') + ' · ' + link('/readiness','Inspect another scope or policy') + '</p>' + evidence(value['result']))


SCRIPT = r"""<script>
document.querySelectorAll('#readiness-policy,form[data-save]').forEach(form=>form.addEventListener('submit',async event=>{
 event.preventDefault();const button=event.submitter,status=form.querySelector('[role=status]');button.disabled=true;
 try{
  let body=form.dataset.save,url='/api/readiness/records';
  if(form.id==='readiness-policy'){
   const data=Object.fromEntries(new FormData(form));JSON.parse(data.config);
   body='{"version":'+JSON.stringify(data.version)+',"actor":'+JSON.stringify(data.actor)+',"reason":'+JSON.stringify(data.reason)+',"config":'+data.config+'}';
   url='/api/readiness/policies';
  }
  const response=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body});const result=await response.json();
  if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail));
  if(form.id==='readiness-policy'){const next=new URL(location.href);next.searchParams.set('policy_version',result.version);location.assign(next.pathname+next.search);}
  else location.assign('/readiness/records/'+encodeURIComponent(result.id));
 }catch(error){status.textContent=error.message;}finally{button.disabled=false;}
}));
</script>"""
