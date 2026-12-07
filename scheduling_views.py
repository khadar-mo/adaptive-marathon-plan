"""Server-initialized, exact-string scheduling editor and immutable history."""
import json
from uuid import uuid4

from availability_web import e
from planner_views import amount,detail
from workout_candidate_views import text
import scheduling
import views


def page(week,state,record,historical=False):
    body=(f'<h1>Exact-distance scheduling</h1><p><a href="/planner?week={week}">Weekly planner</a> · '
          f'<a href="/workout-candidates?week={week}">Workout candidates</a> · <a href="/availability?week={week}">Edit weekly availability</a></p>'
          '<p>Keep the approved target exactly. Missing pace or unproved search remains visible. No schedule certifies medical safety.</p>')
    if record:
        r=record["result"]
        if not historical and not state["current_plan_matches"]:
            body+=(f'<p role="alert"><strong>This saved allocation no longer applies to the current plan.</strong> '
                   f'Current state: {e(state["effective_status"])}. Review the changed inputs and workout choices before scheduling again. '
                   f'<a href="/planner?week={week}">Inspect current accounting and conflict</a>.</p>')
        body+=(f'<section id="schedule-record" data-version="{record["version_id"]}"><h2>Saved allocation {record["revision"]}</h2>'
            f'<p><strong>{e(r["lifecycle_status"])}</strong> · {e(r["status"])} · {e(record["cause_code"])}</p>'
            '<dl class="totals">'+''.join(f'<div><dt>{name}</dt><dd>{amount(r[key])}</dd></div>' for name,key in
            (("Approved target","target_m"),("Completed","completed_m"),("Remaining","remaining_m"),("Future allocation","future_m"),("Overage","overage_m")))+'</dl>')
        body+='<h3>Before and after</h3><h4>Previous prescription</h4><ul>'
        for s in record["before"]:
            body+=f'<li>{e(s["purpose"])} · {amount(s["distance_m"])} · {e((s["start"] or {}).get("utc","Unplaced"))}'+(' · completed link retained' if s["actual_activity_id"] else '')+'</li>'
        body+='</ul><h4>Exact new allocation</h4><ul>'
        for s in r["sessions"]:
            body+=(f'<li><strong>{e(s["role"])}</strong>: {amount(s["distance_m"])} · {e(s["date"])}<br>{e(s["start_utc"])} to {e(s["end_utc"])}<br>'
                   f'Work: {amount(s["accounting"]["work_m"])}; other running: {amount(s["accounting"]["easy_m"])}; rest: {e(s["accounting"]["rest_s"])} seconds. '
                   f'Exposure: {e(s["exposure"]["status"])}.</li>')
        body+='</ul><h3>Concerns and activation requirements</h3><ul>'+''.join(f'<li>{e(w["code"])}: {e(w["explanation"])}</li>' for w in r["warnings"])
        body+=''.join(f'<li>{e(c)}</li>' for c in r["activation_blockers"])+ '</ul>'
        for title,value in (("Capacity proof and conflict alternatives",{"capacity":r["capacity"],"reasons":r["reasons"],"alternatives":r["alternatives"]}),
            ("Actual windows",r["available_windows"]),("Solver objective and bounds",{"score":r["score"],"search":r["search"],"config":r["configuration"]}),
            ("Cause, immutable revisions and consent",{k:record[k] for k in ("cause_code","source_plan_revision","planner_revision_id","candidate_version_id","source_versions","snapshot_id","decision")})):
            body+=detail(title,value)
        body+=f'<p><a href="/api/scheduling/weeks/{week}/versions/{record["version_id"]}/replay">Replay this frozen allocation</a></p></section>'
    plan=state["plan"]; candidates=state["candidates"]
    if not historical and plan and candidates:
        old=(record or {}).get("submitted",{})
        config=old.get("config",scheduling.Configuration().model_dump(mode="json"))
        metadata={"request_id":str(uuid4()),"expected_revision":plan["version_id"],"expected_schedule":(record or {}).get("version_id"),
            "candidates_version":candidates["version_id"],"config":config,"note":old.get("note","")}
        body+=f'<form id="schedule-editor" data-base="{e(json.dumps(metadata))}"><fieldset><legend>Reallocate approved metres</legend>'
        if candidates["plan_revision_id"]!=plan["version_id"]:
            body+='<p>The workout review predates the current plan. Reopen Workout candidates and prepare its current frozen inputs before scheduling.</p>'
        for key,label in (("concentration","Concentration weight"),("spike","Session exposure weight"),("hard_adjacency","Hard-day adjacency weight"),("strength_adjacency","Strength adjacency weight"),("moved","Moved-session weight")):
            body+=text(label,"weight-"+key,(config["weights"] or {}).get(key,""))
        for key,label in (("minimum_session_spacing_s","Minimum session spacing seconds"),("quality_spacing_s","Quality spacing seconds"),("strength_spacing_s","Strength spacing seconds")):
            body+=text(label,key,config[key])
        body+=text("Search budget","search_budget",str(config["search_budget"]))+text("Maximum easy sessions","maximum_easy_sessions",str(config["maximum_easy_sessions"]))
        body+=text("Scheduling note","note",metadata["note"],multiline=True)
        body+=text("Decided by","actor",required=True)+text("Decision reason","reason",required=True,multiline=True)
        body+='<button>Reallocate exact target</button><p role="status"></p></fieldset></form>'
        if record and record["result"]["lifecycle_status"]=="PENDING_APPROVAL" and plan["version_id"]==record["planner_revision_id"]:
            consent={"request_id":str(uuid4()),"expected_revision":plan["version_id"],"expected_schedule":record["version_id"],"candidate_id":record["result"]["candidate_id"]}
            body+=f'<form id="schedule-approval" data-base="{e(json.dumps(consent))}"><fieldset><legend>Approve this exact allocation</legend>'
            for warning in record["result"]["warnings"]:
                body+=f'<label><input type="checkbox" name="warning" value="{warning["warning_id"]}" required>{e(warning["code"])}: {e(warning["explanation"])}</label>'
            body+='<label><input type="checkbox" name="confirm" required>I approve this exact allocation and its listed significant changes.</label>'
            body+=text("Approval by","actor",required=True)+text("Approval reason","reason",required=True,multiline=True)
            body+='<button>Approve exact allocation</button><p role="status"></p></fieldset></form>'
    elif not historical:
        body+='<p>Prepare an approved planner target and current workout candidates first.</p>'
    body+='<h2>Saved versions</h2><ul>'+''.join(f'<li><a href="/scheduling?week={week}&version={v["id"]}">Read-only allocation {v["revision"]}</a></li>' for v in state["versions"])+ '</ul>'
    script=r'''<script>
for(const field of document.querySelectorAll('[data-exact-text]'))field.addEventListener('input',()=>field.dataset.edited='true');
const exact=field=>field.dataset.exactText&&field.dataset.edited!=='true'?JSON.parse(field.dataset.exactText):field.value;
for(const form of document.querySelectorAll('#schedule-editor,#schedule-approval'))form.addEventListener('submit',async event=>{
event.preventDefault();const body=JSON.parse(form.dataset.base),status=form.querySelector('[role=status]'),button=form.querySelector('button');
body.actor=form.elements.actor.value;body.reason=exact(form.elements.reason);
if(form.id==='schedule-editor'){
const keys=['concentration','spike','hard_adjacency','strength_adjacency','moved'];
body.config.weights=keys.every(k=>form.elements['weight-'+k].value==='')?null:Object.fromEntries(keys.map(k=>[k,form.elements['weight-'+k].value]));
for(const k of ['minimum_session_spacing_s','quality_spacing_s','strength_spacing_s'])body.config[k]=form.elements[k].value||null;
for(const k of ['search_budget','maximum_easy_sessions'])body.config[k]=Number(form.elements[k].value);
body.note=exact(form.elements.note);
}else{body.confirm=form.elements.confirm.checked;body.warning_ids=[...form.querySelectorAll('[name=warning]:checked')].map(x=>x.value);}
button.disabled=true;status.textContent='Saving…';
try{const response=await fetch('/api/scheduling/weeks/WEEK/'+(form.id==='schedule-editor'?'reallocate':'approval'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail));location.href='/scheduling?week=WEEK';}catch(error){status.textContent=error.message;button.disabled=false;}
});</script>'''.replace('WEEK',week)
    css='<style>form,fieldset,section,article{min-width:0}input,textarea,select{max-width:100%;box-sizing:border-box}pre,li,p,dd{overflow-wrap:anywhere}pre{white-space:pre-wrap}fieldset{display:grid;gap:.65rem}label{display:grid;gap:.25rem}.totals{display:flex;flex-wrap:wrap;gap:1.5rem}.totals div{min-width:9rem}input[type=checkbox]{width:auto;justify-self:start}</style>'
    return views.page("Exact-distance scheduling",css+body+('' if historical else script))
