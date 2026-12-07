"""Runner-facing progression evidence, versioned policy editing and decisions."""
import json
from uuid import uuid4

from availability_web import e
from planner_views import amount, detail
import progression
import readiness
import views


def input_field(name, label, value="", *, kind="text", required=False):
    return f'<label>{e(label)}<input type="{kind}" name="{name}" aria-label="{e(label)}" value="{e(str(value))}"{" required" if required else ""}></label>'


def area(name, label, value="", *, required=False, max_length=8000):
    value = value if value is not None else ""
    # HTML strips a leading LF and normalizes CRLF. Keep untouched API text exact.
    return (f'<label>{e(label)}<textarea name="{name}" aria-label="{e(label)}" maxlength="{max_length}"'
            f' data-exact-text="{e(json.dumps(value))}"{" required" if required else ""}>\n{e(value)}</textarea></label>')


def select(name, label, choices, value):
    options = ''.join(f'<option value="{e(key)}"{" selected" if key==value else ""}>{e(text)}</option>' for key,text in choices)
    return f'<label>{e(label)}<select name="{name}" aria-label="{e(label)}">{options}</select></label>'


def form(kind, url, label, fields, event):
    return (f'<form class="progression-form" action="{url}" data-kind="{kind}" data-event="{e(json.dumps(event))}">'
        f'<fieldset><legend>{e(label)}</legend>{fields}' + input_field("actor", "Decided by", required=True)
        + area("reason", "Decision reason", required=True) + f'<button type="submit">{e(label)}</button><p role="status"></p></fieldset></form>')


def session_row(session, library, index):
    options = [(r["version_id"], r["name"] + " · revision " + str(r["revision"])) for r in library]
    return (f'<fieldset class="capacity-session" data-session="{e(json.dumps(session))}"><legend>Capacity workout {index}</legend>'
            + select("template", "Workout revision", [("", "Choose a saved workout"), *options], session.get("template_version_id", ""))
            + '<div class="block-distances"></div><button type="button" class="remove-session">Remove workout</button></fieldset>')


def page(week, state, record, snapshots, policies, ready_policies, library, key, *, historical=False):
    versions = policies["versions"]
    key = key or (record["policy"]["policy_key"] if record else versions[0]["policy_key"] if versions else "build")
    policy = next((p for p in versions if p["policy_key"] == key), None)
    plan, source = state["plan"], state["source"]
    body = (f'<p>Review the next week’s target from completed training, readiness and declared time. '
            'The numerical policy is provisional. A target decision does not activate a schedule.</p>'
            f'<form method="get"><label>Week beginning Monday<input type="date" name="week" value="{week}" required></label>'
            '<button>Open week</button></form>'
            f'<p><a href="/planner?week={week}">Weekly planner</a> · <a href="/availability?week={week}">Weekly availability</a> · '
            '<a href="/workout-templates">Workout templates and pace evidence</a></p>')
    if plan:
        body += f'<section id="progression-plan" data-version="{plan["version_id"]}"><h2>Approved target and actuals</h2><dl class="totals">'
        for label,name in (("Originally approved","original_approved_m"),("Currently approved","active_approved_m"),("Completed","completed_m"),("Remaining","remaining_m"),("Overage","overrun_m")):
            body += f'<div><dt>{label}</dt><dd>{amount(plan[name])}</dd></div>'
        body += f'</dl><p>Schedule: {e(plan["scheduling_status"])}. Activation: {e(plan["activation_status"])}.</p></section>'
    if record:
        r = record["result"]
        body += (f'<section id="progression-record" data-version="{record["version_id"]}"><h2>Saved review {record["revision"]}</h2>'
                 f'<p><strong>{e(r["mode"])}</strong> · {e(r["status"])}. Candidate: <strong>{amount(r["candidate_m"])}</strong>.</p>'
                 f'<p>{e(r["limitations"])}</p><h3>Evidence gates</h3><ul>')
        body += ''.join(f'<li>{e(name.replace("_"," ").capitalize())}: {"demonstrated" if passed else "review needed"}</li>' for name,passed in r['gates'].items())
        body += '</ul><h3>Reasons and alternatives</h3><ul>' + ''.join(f'<li>{e(reason.replace("_"," ").capitalize())}</li>' for reason in r['reasons']) + '</ul>'
        body += '<ul>' + ''.join(f'<li>{e(option["label"])}: {amount(option["target_m"])}</li>' for option in r['options']) + '</ul>'
        body += '<h3>The preceding four calendar weeks</h3><div class="table-wrap"><table><thead><tr><th>Week</th><th>Complete and closed</th><th>Completed</th></tr></thead><tbody>'
        for row in r['recent_weeks']:
            body += f'<tr><th><a href="{row["source_url"]}">{row["week"]}</a></th><td>{"Yes" if row["closed_week_complete"] else "No"}</td><td>{amount(row["completed_m"])}</td></tr>'
        body += '</tbody></table></div>'
        if r['completion']:
            comp=r['completion'];ratio=comp['ratio']
            body += f'<p>Latest eligible prescribed week {comp["week"]}: {amount(comp["completed_m"])} completed / {amount(comp["approved_m"])} approved. Exact ratio {ratio["numerator"]}/{ratio["denominator"]}.</p>'
        body += (f'<p>Readiness: <a href="/readiness?snapshot_id={record["snapshot_id"]}&week={week}&policy_version={e(record["submitted"]["readiness_policy_version"])}">{e(r["readiness"]["state"])}</a>. '
                 f'Capacity: {e(r["capacity"]["status"])} for {amount(r["capacity"]["fixed_total_m"])} of fixed workouts.</p>')
        for title,value in (("Concrete capacity placements and duration assumptions",r['capacity']),('Readiness sources and missingness',r['readiness']),
                            ('Exact arithmetic and spacing',{'increment':r['build_increment'],'spacing':r['spacing']}),
                            ('Policy and actual approval grant',{'policy':record['policy'],'grant':r['automatic_authorization']}),
                            ('Distance discrepancies',r['discrepancies']),('Saved inputs and decision source',record['submitted'])):
            body += detail(title,value)
        if r.get('replacement_requires_approval'):
            body += '<p>A different target is already approved for this week. Keep it or explicitly approve the proposed replacement; the routine policy cannot overwrite it.</p>'
        if r.get('destination_approval'):
            body += detail('Existing target decision for this week',r['destination_approval'])
        if r.get('input_authority'):
            authority=r['input_authority']
            if not authority['eligible']:
                if authority['state'] in ('INPUT_PUBLICATION_PENDING','INGRESS_IN_PROGRESS'):
                    body+='<p>New inputs are still being processed. Wait for the input check to finish before preparing a routine target.</p>'
                else:
                    body+='<p>New inputs need review before this saved evidence can authorize a routine target. Select the latest saved FitnessSnapshot and current runner inputs for a new review.</p>'
                if authority.get('current_readiness'):
                    body+=f'<p>Latest published readiness: <a href="/readiness?snapshot_id={authority["current_snapshot_id"]}&week={week}&policy_version={e(record["submitted"]["readiness_policy_version"])}">{e(authority["current_readiness"]["state"])}</a>.</p>'
            body+=detail('Comparison with currently known inputs',authority)
        body += '</section>'
    if historical:
        body += f'<p>This historical review is read only. <a href="/progression?week={week}">Open the current review</a>.</p>'
    else:
        proposed=(plan or {}).get('proposal')
        if record and proposed and proposed['candidate_id']==record['candidate_id']:
            body += f'<p id="progression-decision">Candidate: <strong>{e(proposed["status"])}</strong>.</p>'
            if proposed['status']=='PENDING_APPROVAL':
                fields=select('option_id','Target option',[(o['option_id'],o['label']+' · '+amount(o['target_m'])) for o in proposed['options']],'calculated')
                fields+='<label><input type="checkbox" name="confirm" required> I explicitly approve this exact target and its reasons</label>'
                common={'request_id':str(uuid4()),'expected_revision':plan['version_id'],'candidate_id':proposed['candidate_id'],'action':'APPROVE_TARGET'}
                body+=form('decision',f'/api/planner/weeks/{week}/events','Approve selected target',fields,common)
                body+=form('decision',f'/api/planner/weeks/{week}/events','Reject this target','<label><input type="checkbox" name="confirm" required> Reject this candidate and retain the approved target</label>',
                           {**common,'request_id':str(uuid4()),'action':'REJECT_TARGET'})
        elif record and record['candidate_id']:
            body+='<p>The saved candidate has been superseded. Prepare a new review against the current inputs before deciding.</p>'
        body+='<h2>Progression policy</h2>'
        if versions:
            body+='<p>Open a policy: '+ ' · '.join(f'<a href="/progression?week={week}&policy={e(k)}">{e(k)}</a>' for k in dict.fromkeys(p['policy_key'] for p in versions))+'</p>'
        config=policy['config'] if policy else progression.Configuration(effective_from_week=week).model_dump(mode='json')
        fields=area('name','Policy name',policy['name'] if policy else 'My progression policy',required=True,max_length=200)
        fields+=input_field('effective_from_week','Policy starts Monday',config['effective_from_week'],kind='date',required=True)
        fields+=input_field('effective_through_week','Policy ends Monday (optional)',config['effective_through_week'] or '',kind='date')
        for name,label in (('completion_gate','Completion fraction required'),('step_relative','Relative increase cap'),('step_absolute_m','Absolute increase cap (metres)'),
                           ('block_target_m','Optional block target (metres)'),('minimum_session_spacing_s','Minimum time between workouts (seconds)'),
                           ('easier_fraction','Planned easier-week reduction fraction'),('easier_reference_m','Easier-week reference (metres)')):
            fields+=input_field(name,label,config[name] if config[name] is not None else '')
        fields+=input_field('easier_weeks','Planned easier Mondays (comma separated)',', '.join(config['easier_weeks']))
        fields+=input_field('held_weeks','Held Mondays (comma separated)',', '.join(config['held_weeks']))
        fields+=f'<label><input type="checkbox" name="auto_build"{" checked" if config["auto_build"] else ""}> Allow routine BUILD targets after explicit policy approval and all evidence gates</label>'
        fields+=area('note','Policy note',policy['note'] if policy else '')
        fields+='<p>Use exact decimal fractions. Missing spacing or easier-week choices stay unconfigured; this page supplies no physiological threshold. Editing creates a new version that needs its own approval.</p>'
        body+=form('policy','/api/progression/policies/'+key,'Save policy version',fields,{'request_id':str(uuid4()),'expected_revision':policy['version_id'] if policy else None})
        if policy:
            body+=f'<p id="progression-policy" data-version="{policy["version_id"]}">{e(policy["name"])} · version {policy["revision"]}</p>'
            grants=[g for g in policies['grants'] if g['policy_id']==policy['version_id']]
            if grants:
                body+=detail('Recorded policy approvals',grants)
            if source:
                fields=f'<p>Anchor: <a href="/planner?week={source["week"]}&version={source["version_id"]}">{source["week"]} approved {amount(source["active_approved_m"])}</a>.</p>'
                fields+='<label><input type="checkbox" name="confirm" required> I approve this exact policy for routine future BUILD targets in this target lineage</label>'
                body+=form('grant','/api/progression/policies/'+key+'/approval','Approve policy',fields,
                           {'request_id':str(uuid4()),'expected_revision':policy['version_id'],'source_week':source['week'],'source_revision':source['version_id']})
        body+='<h2>Prepare a future-week review</h2>'
        if not source:
            body+='<p>No prior approved target is available. <a href="/baseline">Review and explicitly approve a starting target</a> first. A policy cannot approve the initial baseline.</p>'
        if snapshots and versions:
            submitted=record['submitted'] if record else {}
            fields=select('snapshot_id','Saved FitnessSnapshot',[(s['id'],'T '+s['event_cutoff']+' · '+s['kind']) for s in snapshots],submitted.get('snapshot_id',snapshots[0]['id']))
            if record:
                fields+='<label><input type="checkbox" name="use_current_runner_inputs"> Use current saved goal, preferences and availability</label><p>Otherwise retain the exact runner input versions from this review. If its calendar was absent, a new review resolves any calendar now saved.</p>'
            fields+=select('policy_version','Progression policy version',[(p['version_id'],p['name']+' · version '+str(p['revision'])) for p in versions],policy['version_id'] if policy else versions[0]['version_id'])
            ready=ready_policies if isinstance(ready_policies,list) else ready_policies.get('policies',[])
            fields+=select('readiness_policy_version','Readiness policy',[(p['version'],p['version']) for p in ready],submitted.get('readiness_policy_version',readiness.DEFAULT_POLICY))
            fields+=select('phase','Preparation phase',[(m,m.replace('_',' ').title()) for m in progression.MODES],submitted.get('phase','BUILD'))
            fields+='<p>The following fixed workouts demonstrate candidate capacity using saved pace bounds and actual windows. This does not assign an active schedule. Adjust permitted easy blocks only; protected work stays unchanged.</p><div id="capacity-sessions">'
            fields+=''.join(session_row(s,library,i+1) for i,s in enumerate(submitted.get('sessions',[])))+'</div><button type="button" id="add-capacity">Add capacity workout</button>'
            fields+=input_field('search_budget','Capacity search budget',submitted.get('search_budget',10000),kind='number')
            fields+=input_field('manual_target_m','Runner-entered alternative (whole metres)',submitted.get('manual_target_m') if submitted.get('manual_target_m') is not None else '')
            fields+=area('manual_target_reason','Reason for the entered target',submitted.get('manual_target_reason'))
            fields+=area('review_reason','Reason to require explicit review',submitted.get('review_reason'))
            fields+=area('note','Review note',submitted.get('note'))
            event={'request_id':str(uuid4()),'expected_revision':plan['version_id'] if plan else None,'expected_progression':state['current']['version_id'] if state['current'] else None,
                   'expected_source_revision':source['version_id'] if source else None}
            if record:
                event.update(goal_version=record['source_versions']['goal'],preferences_version=record['source_versions']['preferences'],availability_version=record['source_versions']['availability'])
            body+=form('proposal',f'/api/progression/weeks/{week}/proposals','Prepare progression review',fields,event)
            body+='<template id="capacity-template">'+session_row({},library,1)+'</template>'
        else:
            body+='<p>Save a policy above and <a href="/validation">save a FitnessSnapshot</a> to prepare a review.</p>'
    body+='<h2>Review history</h2><ul>'+''.join(f'<li><a href="/progression?week={week}&version={v["id"]}">Review {v["revision"]}</a> · <a href="/api/progression/weeks/{week}/versions/{v["id"]}/replay">Replay</a></li>' for v in state['versions'])+'</ul>'
    data=json.dumps({r['version_id']:r for r in library}).replace('<','\\u003c')
    body+=f'<script id="capacity-library" type="application/json">{data}</script><script>const progressionWeek={json.dumps(week)}, progressionKey={json.dumps(key)};</script>'
    return views.page('Weekly progression','<style>textarea{display:block;font:inherit;width:100%;box-sizing:border-box}fieldset{min-width:0}.progression-form label:has(textarea),.progression-form p,.progression-form fieldset fieldset{flex-basis:100%}#capacity-sessions{min-width:0;width:100%}.capacity-session{margin:1rem 0;width:100%;box-sizing:border-box}.capacity-session>label{width:100%}.block-distances{display:flex;flex-wrap:wrap;gap:1rem;min-width:0;width:100%}.table-wrap{overflow:auto}</style>'+body+SCRIPT)


SCRIPT = r"""<script>
const capacityLibrary=JSON.parse(document.getElementById('capacity-library').textContent);
document.querySelectorAll('[data-exact-text]').forEach(field=>field.addEventListener('input',()=>{field.dataset.edited='true';}));
function setupSession(row,changed=false){
  const choice=row.querySelector('[name=template]'), container=row.querySelector('.block-distances');
  if(changed)row.dataset.session='{}';
  const saved=JSON.parse(row.dataset.session), template=capacityLibrary[choice.value];
  container.replaceChildren();
  for(const b of template?.blocks||[]){
    const label=document.createElement('label'), input=document.createElement('input');
    label.textContent=b.block_id+' · '+b.kind.toLowerCase().replaceAll('_',' ')+' metres';
    input.type='text';input.inputMode='numeric';input.dataset.block=b.block_id;
    input.value=saved.distances_m?.[b.block_id]??b.distance_m;
    input.readOnly=b.protected||b.kind==='WORK'||b.min_m===null;
    label.append(input);container.append(label);
  }
  choice.onchange=()=>setupSession(row,true);
  row.querySelector('.remove-session').onclick=()=>{row.remove();document.getElementById('add-capacity').focus();};
}
document.querySelectorAll('.capacity-session').forEach(row=>setupSession(row));
document.getElementById('add-capacity')?.addEventListener('click',()=>{
  const row=document.getElementById('capacity-template').content.firstElementChild.cloneNode(true);
  const list=document.getElementById('capacity-sessions');row.querySelector('legend').textContent='Capacity workout '+(list.children.length+1);
  list.append(row);setupSession(row);row.querySelector('select').focus();
});
function whole(value,optional=false){
  if(optional&&!value)return null;
  if(!/^\d+$/.test(value)||!Number.isSafeInteger(Number(value)))throw new Error('Enter a nonnegative whole number.');
  return Number(value);
}
document.querySelectorAll('.progression-form').forEach(form=>form.addEventListener('submit',async event=>{
  event.preventDefault();const data=new FormData(form), body=JSON.parse(form.dataset.event), status=form.querySelector('[role=status]'), button=form.querySelector('[type=submit]');
  const exactText=name=>{
    const field=form.elements.namedItem(name);
    return field.dataset.exactText!==undefined&&field.dataset.edited!=='true'&&field.value===field.defaultValue ? JSON.parse(field.dataset.exactText) : data.get(name);
  };
  try{
    body.actor=data.get('actor');body.reason=exactText('reason');
    if(form.dataset.kind==='policy'){
      body.name=exactText('name');body.note=exactText('note');body.config={};
      for(const name of ['effective_from_week','completion_gate','step_relative'])body.config[name]=data.get(name);
      for(const name of ['effective_through_week','minimum_session_spacing_s','easier_fraction'])body.config[name]=data.get(name)||null;
      body.config.step_absolute_m=whole(data.get('step_absolute_m'));
      for(const name of ['block_target_m','easier_reference_m'])body.config[name]=whole(data.get(name),true);
      for(const name of ['easier_weeks','held_weeks'])body.config[name]=data.get(name).split(',').map(x=>x.trim()).filter(Boolean);
      body.config.auto_build=data.has('auto_build');
    }else if(form.dataset.kind==='proposal'){
      if(data.has('use_current_runner_inputs')){
        body.goal_version=null;body.preferences_version=null;body.availability_version=null;
      }
      for(const name of ['snapshot_id','policy_version','readiness_policy_version','phase'])body[name]=data.get(name);
      body.note=exactText('note');
      for(const name of ['manual_target_reason','review_reason'])body[name]=exactText(name)||null;
      body.manual_target_m=whole(data.get('manual_target_m'),true);body.search_budget=whole(data.get('search_budget'));body.sessions=[];
      for(const row of form.querySelectorAll('.capacity-session')){
        const selected=row.querySelector('[name=template]').value;if(!selected)continue;
        const saved=JSON.parse(row.dataset.session), template=capacityLibrary[selected], distances={...(saved.distances_m||{})};
        for(const input of row.querySelectorAll('[data-block]')){
          if(input.readOnly)continue;const key=input.dataset.block, value=whole(input.value), original=template.blocks.find(b=>b.block_id===key).distance_m;
          if(value!==original||Object.hasOwn(distances,key))distances[key]=value;
        }
        body.sessions.push({session_id:saved.session_id||'capacity-'+crypto.randomUUID(),template_id:template.template_id,template_version_id:selected,distances_m:distances});
      }
    }else{
      body.confirm=data.has('confirm');if(body.action==='APPROVE_TARGET')body.option_id=data.get('option_id');
    }
    button.disabled=true;status.textContent='Saving…';
    const response=await fetch(form.action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}), result=await response.json();
    if(!response.ok)throw new Error(result.detail||'Could not save this decision.');
    location.assign('/progression?week='+encodeURIComponent(progressionWeek)+'&policy='+encodeURIComponent(progressionKey)+'&saved='+result.record.version_id);
  }catch(error){status.textContent=error.message;button.disabled=false;}
}));
</script>"""
