"""Server-initialized recovery policy editor with exact strings and history."""
import json
from uuid import uuid4

from availability_web import e
from planner_views import amount,detail
from workout_candidate_views import text
import recovery
import views


def page(week,state,record,historical=False):
    body=(f'<h1>Recovery and strength</h1><p><a href="/planner?week={week}">Weekly planner</a> · '
          f'<a href="/scheduling?week={week}">Exact-distance scheduling</a> · <a href="/context">Readiness, post-run and completed strength entry</a></p>'
          '<p>Try changes to timing, structure or intensity at the same approved distance first. Any lower recovery target needs a separate decision. '
          'Missing evidence is not recovery or medical clearance. For concerning or worsening pain or illness, seek appropriate professional advice.</p>')
    plan=state['plan'];schedule=state['schedule']
    if record:
        r=record['result']
        body+=(f'<section id="recovery-record" data-version="{record["version_id"]}"><h2>Recovery review {record["revision"]}</h2>'
            f'<p><strong>{e(r["readiness_state"])}</strong> · {e(r["action"])} · {e(r["joint_status"])}</p>'
            f'<p>Target before: {amount(r["target_before_m"])}; retained target: {amount(r["target_after_m"])}. '
            f'Reduction: {e(r["reduction_status"])}</p><p>{e(r["reason"])}</p>'
            f'<p>Same-distance attempt: <strong>{e(r["attempt_outcome"])}</strong>. {e(r["attempt_explanation"])}</p>')
        if not historical and plan and plan['version_id']!=record['planner_revision_id']:
            body+='<p role="alert">The saved recovery review no longer matches the current plan. Apply the current inputs before deciding.</p>'
        if r['proposal']:body+=f'<p>Proposed lower target: <strong>{amount(r["proposal"]["options"][0]["target_m"])}</strong>. The current target has not changed.</p>'
        body+='<h3>Concerns and choices</h3><ul>'+''.join(f'<li>{e(w["code"])}: {e(w["explanation"])}</li>' for w in r['warnings'])+'</ul>'
        for title,value in (('Separate runner and wellness evidence',record['readiness']),('Strength placements and trade-offs',r['strength']),
            ('Provisional weekly strength context',r['baseline_strength_recommendation']),('Recorded response and provenance',{k:record[k] for k in ('operation','created_at','source_plan_revision','planner_revision_id','snapshot_id','schedule_version_id','decision')})):
            body+=detail(title,value)
        body+=(f'<p><a href="/api/recovery/weeks/{week}/versions/{record["version_id"]}/replay">Replay this recovery review</a> · '
            f'<a href="/scheduling?week={week}&version={record["schedule_version_id"]}">Inspect the exact same-volume attempt</a></p></section>')
    if not historical and plan and schedule:
        old=(record or {}).get('submitted',{});config=old.get('config',recovery.Configuration().model_dump(mode='json'))
        metadata={'request_id':str(uuid4()),'expected_revision':plan['version_id'],'expected_recovery':(record or {}).get('version_id'),
            'expected_schedule':schedule['version_id'],'config':config,'scheduling_config':old.get('scheduling_config'),'note':old.get('note','')}
        body+=f'<form id="recovery-editor" data-base="{e(json.dumps(metadata))}"><fieldset><legend>Apply current feedback</legend>'
        body+=text('Readiness policy version','readiness_policy_version',config['readiness_policy_version'],required=True)
        body+='<label>Same-distance response<select name="response">'+''.join(f'<option value="{key}"'+(' selected' if config['response']==key else '')+f'>{label}</option>' for key,label in (('REARRANGE','Rearrange timing with existing objectives'),('EASY_INSTEAD_OF_QUALITY','Replace principal and second quality with supported easy volume')))+ '</select></label>'
        for key,label in (('lower_target_m','Optional lower target in metres'),('lower_target_reason','Reason for lower target'),('lambda_sc','Strength proximity weight'),('h_sc_s','Strength proximity threshold in seconds'),('placement_budget','Strength placement search budget')):
            body+=text(label,key,str(config[key]) if config[key] is not None else '',multiline=key=='lower_target_reason')
        body+='<p>The initial 86,400-second proximity window is provisional. Heavy lower-body work is declared explicitly; no load/RPE cutoff is inferred. Strength uses its own real available slots and contributes zero running metres.</p>'
        for key,label in (('planned_strength','Planned strength sessions'),('observed_heavy_lower','Completed strength heaviness by record ID')):
            body+=text(label,key,json.dumps(config[key],ensure_ascii=False,indent=2),multiline=True)
        body+=detail('Planned strength entry example',{'session_id':'gym-1','name':'Runner-owned strength','duration_s':'3600','heavy_lower':'unknown','windows':[{'start_utc':week+'T12:00:00Z','end_utc':week+'T14:00:00Z'}],'completed_record_id':None,'exercises':[],'note':''})
        body+='<p>To link a later completion, enter its context record ID in completed_record_id. A known actual interval must overlap this week and replaces the planned reservation; missing time retains review. Sets, exercises and loading are optional runner entries; this example is not a prescription.</p>'
        body+='<label><input type="checkbox" name="replace_workout_policy">Use the current workout choices as the response starting point</label>'
        body+=text('Recovery notes','note',metadata['note'],multiline=True)+text('Decided by','actor',required=True)+text('Decision reason','reason',required=True,multiline=True)
        body+='<button>Apply feedback at the current target</button><p role="status"></p></fieldset></form>'
        if record and record['result']['proposal'] and plan['version_id']==record['planner_revision_id'] and (plan.get('proposal') or {}).get('status')=='PENDING_APPROVAL':
            raw={'request_id':str(uuid4()),'expected_revision':plan['version_id'],'expected_recovery':record['version_id'],'candidate_id':record['result']['proposal']['candidate_id']}
            body+=f'<form id="recovery-approval" data-base="{e(json.dumps(raw))}"><fieldset><legend>Decide this exact lower target</legend>'
            for warning in record['result']['warnings']:body+=f'<label><input type="checkbox" name="warning" value="{warning["warning_id"]}" required>{e(warning["code"])}: {e(warning["explanation"])}</label>'
            body+='<label><input type="checkbox" name="confirm" required>I approve this exact lower recovery target and reason. This is not medical clearance.</label>'
            body+=text('Approval by','actor',required=True)+text('Approval reason','reason',required=True,multiline=True)
            body+='<button>Approve recovery reduction</button><p role="status"></p></fieldset></form>'
    elif not historical:body+='<p>Prepare an approved target, workout choices and scheduling policy first.</p>'
    body+='<h2>Saved recovery reviews</h2><ul>'+''.join(f'<li><a href="/recovery?week={week}&version={v["id"]}">Read-only recovery review {v["revision"]}</a></li>' for v in state['versions'])+'</ul>'
    script=r'''<script>
for(const field of document.querySelectorAll('[data-exact-text]'))field.addEventListener('input',()=>field.dataset.edited='true');
const exact=field=>field.dataset.exactText&&field.dataset.edited!=='true'?JSON.parse(field.dataset.exactText):field.value;
for(const form of document.querySelectorAll('#recovery-editor,#recovery-approval'))form.addEventListener('submit',async event=>{
event.preventDefault();const b=JSON.parse(form.dataset.base),status=form.querySelector('[role=status]'),button=form.querySelector('button');
try{b.actor=form.elements.actor.value;b.reason=exact(form.elements.reason);let raw;
if(form.id==='recovery-editor'){
for(const k of ['readiness_policy_version','response','h_sc_s'])b.config[k]=form.elements[k].value;
b.config.lambda_sc=form.elements.lambda_sc.value||null;b.config.lower_target_m=form.elements.lower_target_m.value===''?null:Number(form.elements.lower_target_m.value);
b.config.lower_target_reason=exact(form.elements.lower_target_reason)||null;b.config.placement_budget=Number(form.elements.placement_budget.value);
b.note=exact(form.elements.note);b.replace_workout_policy=form.elements.replace_workout_policy.checked;
// Preserve numeric lexemes inside runner-owned exercise JSON; never parse/stringify them.
const planned=exact(form.elements.planned_strength),observed=exact(form.elements.observed_heavy_lower);
delete b.config.planned_strength;delete b.config.observed_heavy_lower;
raw=JSON.stringify(b);raw=raw.replace('"config":{','"config":{"planned_strength":'+planned+',"observed_heavy_lower":'+observed+',');
}else{b.confirm=form.elements.confirm.checked;b.warning_ids=[...form.querySelectorAll('[name=warning]:checked')].map(x=>x.value);raw=JSON.stringify(b);}
button.disabled=true;status.textContent='Saving…';const response=await fetch('/api/recovery/weeks/WEEK/'+(form.id==='recovery-editor'?'apply-feedback':'approval'),{method:'POST',headers:{'Content-Type':'application/json'},body:raw});const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail));location.href='/recovery?week=WEEK';
}catch(error){status.textContent=error.message;button.disabled=false;}});</script>'''.replace('WEEK',week)
    css='<style>form,fieldset,section,details{min-width:0}input,textarea,select,button{max-width:100%;box-sizing:border-box}pre,li,p,dd{overflow-wrap:anywhere}pre{white-space:pre-wrap}fieldset{display:grid;grid-template-columns:minmax(0,1fr);gap:.65rem}label{display:grid;grid-template-columns:minmax(0,1fr);gap:.25rem}input[type=checkbox]{width:auto;justify-self:start}</style>'
    return views.page('Recovery and strength',css+body+('' if historical else script))
