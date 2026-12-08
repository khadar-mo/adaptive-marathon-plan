"""Server-initialized, lossless forms for race preparation and optional practice."""
from copy import deepcopy
import json
from uuid import uuid4
from urllib.parse import quote, urlencode

from availability_web import e
from planner_views import amount, detail
from workout_candidate_views import text, select
from fitness_views import table
import taper
import views

STYLE = '<style>form,fieldset,section,article,details{min-width:0}fieldset{display:grid;grid-template-columns:minmax(0,1fr);gap:.65rem}label{display:grid;grid-template-columns:minmax(0,1fr);gap:.2rem}input,textarea,select,button{max-width:100%;box-sizing:border-box}input[type=checkbox]{width:auto;justify-self:start}p,li,dd,td,th,pre{overflow-wrap:anywhere}pre{white-space:pre-wrap}.table-wrap{overflow:auto}.table-wrap table{min-width:36rem}</style>'
NAV = '<p><a href="/planner">Weekly planner</a> · <a href="/taper">Taper preparation</a> · <a href="/goal-forecast">Goal and evidence</a> · <a href="/runner-settings">Goal and preferences</a></p>'
SCRIPT = r'''<script>
for(const field of document.querySelectorAll('[data-exact-text]'))field.addEventListener('input',()=>field.dataset.edited='true');
const exact=field=>field.dataset.exactText&&field.dataset.edited!=='true'?JSON.parse(field.dataset.exactText):field.value;
const exactInteger=value=>{if(!/^[1-9][0-9]*$/.test(value)||BigInt(value)>9223372036854775807n)throw Error('Activity IDs must be positive 64-bit integers.');return value;};
const payload=body=>'{'+Object.entries(body).map(([key,value])=>JSON.stringify(key)+':'+(['race_activity_id','actual_activity_id'].includes(key)&&value!==null?exactInteger(value):JSON.stringify(value))).join(',')+'}';
for(const form of document.querySelectorAll('form[data-save]'))form.addEventListener('submit',async event=>{
event.preventDefault();const b=JSON.parse(form.dataset.base),status=form.querySelector('[role=status]'),fieldset=form.querySelector('fieldset');
try{b.actor=form.elements.actor.value;b.reason=exact(form.elements.reason);
if(form.dataset.save==='policy'){
b.config.reductions=form.elements.reductions.value.split(',').map(s=>s.trim());
b.config.completion_fraction=form.elements.completion_fraction.value||null;
b.config.allow_retrospective_approvals=form.elements.allow_retrospective_approvals.checked;
b.config.readiness_policy_version=form.elements.readiness_policy_version.value;
b.note=exact(form.elements.note);b.race_activity_id=form.elements.race_activity_id.value||null;
b.race_snapshot_id=form.elements.race_snapshot_id.value||null;
}else if(form.dataset.save==='prepare'){b.snapshot_id=form.elements.snapshot_id.value;b.note=exact(form.elements.note);
}else if(form.dataset.save==='approval'){b.confirm=form.elements.confirm.checked;b.warning_ids=[...form.querySelectorAll('[name=warning]:checked')].map(x=>x.value);
}else if(form.dataset.save==='fueling'){
b.practice_status=form.elements.practice_status.value;
for(const k of ['user_strategy','tolerance','notes']){const v=exact(form.elements[k]);b[k]=v===''&&b[k]==null?null:v;}
for(const k of ['tolerance_reported_at','completed_report_version','actual_snapshot_id'])b[k]=form.elements[k].value||null;
b.actual_activity_id=form.elements.actual_activity_id.value||null;
}
fieldset.disabled=true;status.textContent='Saving…';const response=await fetch(form.action,{method:'POST',headers:{'Content-Type':'application/json'},body:payload(b)});
const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail));
location.href=form.dataset.return;
}catch(error){fieldset.disabled=false;status.textContent=error.message;}});
</script>'''


def decision_fields():
    return text('Decided by', 'actor', required=True) + text('Decision reason', 'reason', required=True, multiline=True)


def taper_page(state, record, chosen, historical=False):
    body = STYLE + NAV
    body += '<p>A deliberate taper sets a new training target only after your approval. Later calendar edits keep that exact approved target or show a conflict. The separate marathon is 42,195 m; its actual recording stays in history.</p>'
    body += '<p>The example 25%, 40%, 50% reductions over three weeks is provisional. No personally optimal reduction or pre-taper overload is established.</p>'
    if record:
        result = record['result']
        body += f'<section id="taper-record" data-version="{record["version_id"]}"><h2>Taper review {record["revision"]}</h2><p><strong>{e(result["status"])}</strong> · Reference: {amount(result["reference"]["reference_m"])}.</p>'
        body += '<p>' + e(', '.join(result['reasons']) or 'The reference and calculation are available; each target remains a separate decision.') + '</p>'
        body += '<h3>Reference weeks</h3><ul>'
        for row in result['reference']['selected']:
            body += f'<li>{e(row["week"])}: approved {amount(row["approved_m"])}; completed {amount(row["accounting"]["completed_m"])}. '+('Approval recorded retrospectively.' if row['retrospective_approval'] else 'Approval recorded before the week.')+'</li>'
        body += '</ul><div class="table-wrap"><table><thead><tr><th>Week</th><th>Proposed training</th><th>Approved at review</th><th>Review state</th></tr></thead><tbody>'
        for week in result['weeks']:
            body += f'<tr><th><a href="/planner?week={week["week"]}">{week["week"]}</a></th><td>{amount(week["candidate_m"])}</td><td>{amount(week["active_approved_m"])}</td><td>{e(week["status"])}</td></tr>'
        body += '</tbody></table></div><ul>' + ''.join(f'<li>{e(w["explanation"])}</li>' for w in result['warnings']) + '</ul>'
        body += detail('Qualification, exclusions and exact source revisions', result['reference'])
        if result.get('readiness_by_week'):
            body += '<h3>Evidence for every taper week</h3>'
            body += table(['Week', 'Selected evidence', 'Current readiness', 'Source authority'], [
                [e(week), e(value['selected']['state']), e(value['current']['state']), e(value['input_authority']['state'])]
                for week, value in result['readiness_by_week'].items()])
            body += detail('Weekly readiness evidence and source comparison', result['readiness_by_week'])
        body += detail('Recorded taper decision and race event', {k: record[k] for k in ('operation', 'created_at', 'snapshot_id', 'policy_version', 'goal_version', 'decision')} | {'race_event': result['race_event']})
        body += f'<p><a href="/api/taper/versions/{record["version_id"]}/replay">Replay this taper review</a></p></section>'
    else:
        body += '<p>No taper review is saved. Configure what counts as substantial completion, then prepare the three-week reference from recorded BUILD weeks.</p>'
    if chosen:
        body += f'<section id="taper-policy-record" data-version="{chosen["version_id"]}"><h2>Policy revision {chosen["revision"]}</h2><p>Weeks: {e(", ".join(chosen["weeks"]))}. This saved configuration is not target approval.</p></section>'
        body += detail('Saved taper policy and notes', chosen)
    if not historical:
        cfg = chosen['config'] if chosen else taper.Configuration().model_dump(mode='json')
        original = chosen['submitted'] if chosen else {}
        raw = {'request_id': str(uuid4()), 'expected_revision': chosen['version_id'] if chosen else None, 'config': cfg}
        body += f'<form id="taper-policy" data-save="policy" data-base="{e(json.dumps(raw))}" data-return="/taper" action="/api/taper/policy"><fieldset><legend>Configure taper reference and curve</legend>'
        body += text('Reduction fractions, separated by commas', 'reductions', ','.join(cfg['reductions']), required=True)
        body += '<p>Enter two or three nondecreasing fractions from 0 up to, but not including, 1. Values such as 0.25 mean a 25% reduction.</p>'
        body += text('Substantial completion fraction', 'completion_fraction', cfg['completion_fraction'])
        body += '<p>Set the fraction deliberately; an unconfigured threshold keeps the reference in review.</p>'
        body += f'<label><input type="checkbox" name="allow_retrospective_approvals" {"checked" if cfg["allow_retrospective_approvals"] else ""}>Allow explicitly retrospective target approvals in this reference</label><p>These remain labelled historical reconstructions, not prospective prescriptions or evidence of coaching benefit.</p>'
        body += text('Readiness policy version', 'readiness_policy_version', cfg['readiness_policy_version'], required=True)
        body += text('Completed marathon activity ID', 'race_activity_id', original.get('race_activity_id'))
        body += text('Marathon source snapshot', 'race_snapshot_id', original.get('race_snapshot_id'))
        body += '<p>Leave both marathon fields blank until the actual race is recorded. Only this exact source link separates its actual metres from race-week training. A same-distance training run is not inferred to be the race.</p>'
        body += text('Taper notes', 'note', original.get('note', ''), multiline=True) + decision_fields()
        body += '<button>Save taper policy</button><p role="status"></p></fieldset></form>'
        if chosen and state['snapshot_id']:
            raw = {'request_id': str(uuid4()), 'expected_revision': (state['current'] or {}).get('version_id'),
                   'policy_version': chosen['version_id'], 'expected_plans': {w: (p or {}).get('version_id') for w, p in state['plans'].items()}}
            body += f'<form id="taper-prepare" data-save="prepare" data-base="{e(json.dumps(raw))}" data-return="/taper" action="/api/taper/proposals"><fieldset><legend>Review current taper evidence</legend>'
            body += text('Fitness snapshot', 'snapshot_id', state['snapshot_id'], required=True)
            body += text('Review notes', 'note', multiline=True) + decision_fields()
            body += '<button>Prepare taper review</button><p role="status"></p></fieldset></form>'
        if record:
            for item in record['result']['weeks']:
                plan = state['plans'].get(item['week'])
                candidate = item['proposal']
                if item['status'] != 'PENDING_APPROVAL' or not plan or not candidate:
                    continue
                if plan['version_id'] != item['planner_revision_id'] or (plan['proposal'] or {}).get('status') != 'PENDING_APPROVAL':
                    body += f'<p role="alert">The {item["week"]} plan changed after this review. Prepare current evidence before deciding.</p>'
                    continue
                raw = {'request_id': str(uuid4()), 'expected_revision': plan['version_id'], 'expected_taper': record['version_id'], 'candidate_id': candidate['candidate_id']}
                body += f'<form class="taper-approval" data-week="{item["week"]}" data-save="approval" data-base="{e(json.dumps(raw))}" data-return="/taper" action="/api/taper/weeks/{item["week"]}/approval"><fieldset><legend>Approve {item["week"]}: {amount(item["candidate_m"])}</legend>'
                for warning in record['result']['warnings']:
                    body += f'<label><input type="checkbox" name="warning" value="{warning["warning_id"]}" required>{e(warning["explanation"])}</label>'
                body += '<label><input type="checkbox" name="confirm" required>I approve this exact taper training target. Workout and readiness concerns remain separate.</label>'
                body += decision_fields() + '<button>Approve taper target</button><p role="status"></p></fieldset></form>'
    body += '<h2>Saved history</h2><ul>' + ''.join(f'<li><a href="/taper?version={r["id"]}">Read-only taper review {r["revision"]}</a></li>' for r in state['versions']) + '</ul><ul>'
    body += ''.join(f'<li><a href="/taper?policy_version={r["version_id"]}">Read-only policy {r["revision"]}</a></li>' for r in state['policies']) + '</ul>'
    body += '<h2>Session preparation</h2><p>Use shorter, explicitly supported workout templates when appropriate. Changes to intensity or the number of sessions are explained in workout and scheduling review.</p><ul>'
    for week in chosen['weeks'] if historical and chosen else state['weeks']:
        body += f'<li>{week}: <a href="/workout-candidates?week={week}">Workout choices</a> · <a href="/scheduling?week={week}">Allocate exact training metres</a> · <a href="/planned-fueling?week={week}">Optional fueling practice</a></li>'
    return views.page('Taper preparation', body + '</ul>' + ('' if historical else SCRIPT))


def forecast_page(record, receipts):
    goal = record['goal']
    body = STYLE + NAV
    body += f'<section id="goal-forecast" data-goal-version="{goal["version_id"]}"><h2>Selected race goal</h2><p><strong>{goal["target_duration_s"]:,} seconds</strong> on {goal["race_local_date"]}. Goal revision {goal["revision"]}. Original goal: 9,000 seconds (2:30:00).</p>'
    body += f'<p><strong>{e(record["status"])}</strong> · {e(record["interpretation"])}. {e(record["qualification"].get("reason", "Personally evaluated predictor"))}</p>'
    body += '<p><a href="/personal-forecast">Personal forecast evaluation</a></p>'
    if record['status'] == 'QUALIFIED_FORECAST':
        band = record['prediction_interval']
        body += f'<p>Forecast: {e(record["predicted_seconds"])} s. Evaluated interval: {e(band["lower_seconds"])}–{e(band["upper_seconds"])} s.</p>'
        q = record['qualification']
        if q.get("protocol_id"):
            query = urlencode({"protocol_id":q["protocol_id"], "as_of":record["viewed_at"]})
            body += f'<p>Met the recorded {e(q["method"])} criteria on {e(q["metrics"]["n"])} verification workouts. <a href="/personal-forecast?{e(query)}">Inspect the protocol</a>.</p>'
    body += '<p>Gap: ' + (e(record['gap_seconds']) + ' seconds. ' + e(record['gap_sign']) if record['gap_seconds'] is not None else 'Unavailable until the predictor is personally evaluated with calibrated uncertainty.') + '</p>'
    body += f'<p>Optional goal review: {goal["review_date"]} · {e(record["review"]["status"])}. Viewing this page or reaching the date never changes the goal. <a href="/runner-settings">Make an explicit goal decision</a>.</p>'
    if record['snapshot']:
        body += f'<p>Evidence through {e(record["snapshot"]["event_cutoff"])}; known by {e(record["snapshot"]["knowledge_cutoff"])}. <a href="/api/snapshots/{record["snapshot"]["id"]}">Frozen evidence</a>.</p>'
    body += '</section><h2>Observed performances</h2><p>These are recorded achievements, kept separate from current estimates and the goal.</p>'
    markers = record['observed_markers']
    recent_days = markers.get('cs_candidate', {}).get('primary_window_days')
    def performance(best, missing):
        if not best or best['status'] != 'SUPPORTED_OBSERVATION':
            return e(missing)
        return e(str(best['elapsed_seconds']) + ' s · ' + best['category']) + f' · <a href="/activities/{best["ref"]["activity_id"]}/efforts">Recorded run</a>'
    rows = []
    for alltime, recent in zip(markers.get('pb_all', []), markers.get('pb_recent', [])):
        window = next((v for v in recent['windows'] if v['days'] == recent_days), {})
        rows.append([e(alltime['distance_m']), performance(alltime['best'], alltime['state']), performance(window.get('best'), window.get('state', 'MISSING_RECENT'))])
    body += table(['Distance (m)', 'Historical best', f'Recent ({recent_days} days)'], rows) if rows else '<p>No eligible observed performance is available.</p>'
    for title, key in (('Historical bests', 'pb_all'), ('Recent observed bests', 'pb_recent')):
        body += detail(title, markers.get(key, []))
    body += '<h2>Current estimates and preparation evidence</h2><p>Experimental estimates do not establish marathon capability. Training exposure and recovery are factual context, not odds of reaching the goal.</p>'
    body += table(['Window (days)', 'Candidate critical speed (m/s)', 'Estimate status'], [
        [e(w['days']), e(w['primary']['cs_mps'] if w['primary']['cs_mps'] is not None else 'Unavailable'), e(w['primary']['status'])]
        for w in markers.get('cs_candidate', {}).get('windows', [])])
    body += table(['Window (days)', 'Observed runs', 'Distance subtotal (m)', 'Coverage'], [
        [e(w['days']), e(w['run_count']), e(w['measures']['distance_m']['known_subtotal']), e(w['measures']['distance_m']['status'])]
        for w in markers.get('exposure', {}).get('rolling', [])])
    recovery = markers.get('recovery', {})
    body += '<p>Recovery feedback: ' + e(recovery.get('feedback_status', 'UNKNOWN')) + '. Missing observations remain unknown.</p>'
    for title, key in (('Candidate capability estimate', 'cs_candidate'), ('Endurance observations', 'endurance'), ('Completed training exposure', 'exposure'), ('Recovery evidence and missingness', 'recovery')):
        body += detail(title, markers.get(key, {'status': 'UNAVAILABLE'}))
    if record['prediction']:
        body += detail('Experimental benchmark prediction and model provenance', record['prediction'])
    body += detail('Forecast qualification and uncertainty', {k: record[k] for k in ('qualification', 'prediction_interval', 'fitness_validation', 'limits') if k in record})
    body += '<h2>Recorded scheduled reviews</h2><ul>' + ''.join(f'<li>{e(r["scheduled_date"])}: discovered {e(r["discovered_at"])}. <a href="/api/preparation/receipts/{r["source_id"]}">Exact saved goal review</a>.</li>' for r in receipts if r.get('goal_review')) + '</ul>'
    body += '<p>' + e(record['limitations']) + '</p>'
    return views.page('Goal and evidence', body)


def fueling_page(state, record=None):
    week = state['week']
    body = STYLE + NAV + f'<p><a href="/planner?week={week}">Week {week}</a>. OPTIONAL · RESEARCH_PENDING. Record your own strategy and tolerance. Missing notes never become a negative readiness score or completed practice.</p>'
    if record:
        body += f'<section id="planned-fueling-record" data-version="{record["version_id"]}"><h2>Read-only practice revision {record["revision"]}</h2>' + detail('Exact prescription, notes and completed-report provenance', record) + '</section>'
    else:
        for offer in state['offers']:
            old = offer['current']
            raw = deepcopy(old['submitted']) if old else {'plan_revision': offer['plan_revision'], 'practice_status': 'OFFERED'}
            raw.update(request_id=str(uuid4()), expected_revision=old['version_id'] if old else None)
            endpoint = f'/api/planned-fueling/weeks/{week}/sessions/{quote(offer["session_id"], safe="")}'
            body += f'<article data-session="{e(offer["session_id"])}" data-version="{old["version_id"] if old else ""}"><h2>{e(offer["session_id"])}</h2><p>Exact prescription {e(offer["session_version"][:12])} · {e(offer["kind"])}.</p>'
            if old:
                body += f'<p><a href="/planned-fueling?week={week}&version={old["version_id"]}">Inspect saved practice revision {old["revision"]}</a></p>'
                projection = next(p for p in state['current_practice'] if p['record_id'] == old['record_id'])
                body += f'<p>Current practice evidence: {e(projection["practice_status"])} · {e(projection["state"])}.</p>'
            body += f'<form data-save="fueling" data-base="{e(json.dumps(raw))}" data-return="/planned-fueling?week={week}" action="{endpoint}"><fieldset><legend>Optional practice notes</legend>'
            body += select('Practice status', 'practice_status', [(v, v) for v in ('NOT_PLANNED', 'OFFERED', 'PLANNED', 'COMPLETED', 'UNKNOWN')], raw['practice_status'])
            for key, label in (('user_strategy', 'Your food and drink strategy'), ('tolerance', 'GI tolerance or symptoms'), ('notes', 'Practice notes')):
                body += text(label, key, raw.get(key), multiline=True)
            for key, label in (('tolerance_reported_at', 'Tolerance report timestamp'), ('completed_report_version', 'Completed-run fueling report version'), ('actual_snapshot_id', 'Actual source snapshot'), ('actual_activity_id', 'Completed activity ID')):
                body += text(label, key, raw.get(key))
            body += '<p>Leave completion links blank for planned practice. To record completion, enter the exact completed-run report, activity and snapshot from this week. Linking practice does not declare the entire workout completed. <a href="/history">Open completed runs</a> to record actual practice first.</p>'
            body += decision_fields() + '<button>Save optional practice</button><p role="status"></p></fieldset></form></article>'
        if not state['offers']:
            body += '<p>No long-run or marathon-specific prescription is present in this week. Prepare the workout allocation first; no attendance or completed practice is inferred.</p>'
    body += detail('Current linked practice and corrections', state['current_practice'])
    body += '<h2>Saved practice history</h2><ul>' + ''.join(f'<li><a href="/planned-fueling?week={week}&version={r["version_id"]}">{e(r["anchor"]["session_id"])} · revision {r["revision"]}</a></li>' for r in state['records']) + '</ul>'
    return views.page('Optional planned fueling', body + ('' if record else SCRIPT))
