"""Runner-facing candidate explanations and lossless server-initialized editing."""
import json
from decimal import Decimal
from uuid import uuid4

from availability_web import e
from planner_views import amount, detail
import views
import workout_candidates as candidates


def compact(value):
    """Readable display only; exact saved numbers and editable strings stay intact."""
    return format(Decimal(value), ".6g") if value is not None else "unknown"


def text(label, name, value="", *, required=False, multiline=False):
    value = value if value is not None else ""
    attributes = f'aria-label="{e(label)}" name="{e(name)}" {"required" if required else ""}'
    if multiline:
        # HTML normalizes CRLF and strips a textarea's first newline. Keep the
        # untouched API value separately and compensate for that first newline.
        field = f'<textarea {attributes} data-exact-text="{e(json.dumps(value))}">\n{e(value)}</textarea>'
    else:
        field = f'<input {attributes} value="{e(value)}">'
    return f'<label>{e(label)}{field}</label>'


def select(label, name, choices, selected):
    return f'<label>{e(label)}<select aria-label="{e(label)}" name="{e(name)}">' + ''.join(f'<option value="{e(key)}" {"selected" if key == selected else ""}>{e(title)}</option>' for key, title in choices) + '</select></label>'


def explain(record):
    result = record["result"]
    body = (f'<section id="workout-candidate-record" data-version="{record["version_id"]}"><h2>Saved workout review {record["revision"]}</h2>'
            f'<p><strong>{e(result["status"])}</strong>. Preparing or choosing an alternative does not approve a new target or activate a schedule.</p>'
            '<dl class="totals">' + ''.join(f'<div><dt>{label}</dt><dd>{amount(result.get(key))}</dd></div>' for label, key in (
                ("Approved distance", "target_m"), ("Completed", "completed_m"), ("Remaining", "remaining_m"), ("Selected objectives", "selected_total_m"))) + '</dl>'
            '<ul>' + ''.join(f'<li>{e(reason.replace("_", " ").capitalize())}</li>' for reason in result["reasons"]) + '</ul>')
    if result.get("message"):
        body += f'<p>{e(result["message"])}</p>'
    for item in result["selected"]:
        a, spike = item["accounting"], item["exposure"]
        share = Decimal(item["weekly_share"]) * 100 if item["weekly_share"] else None
        body += (f'<article><h3>{e(item["role"].replace("_", " ").title())}: {e(item["name"])}</h3>'
                 f'<p>{e(item["date"])} · <strong>{amount(item["distance_m"])}</strong> ({Decimal(item["distance_m"])/1000:,} km)'
                 f' · {share:.2f}% of the approved week.</p><p>Expected duration: {e(a["duration_lower_s"])}–{e(a["duration_upper_s"])} seconds, including {e(a["rest_s"])} seconds of explicit rest. '
                 f'Work blocks: {amount(a["work_m"])}; other running: {amount(a["easy_m"])}.</p>'
                 f'<p>Prior 30-day maximum: {e(spike["denominator_m"]) if spike["denominator_m"] is not None else "not established"} m. '
                 f'{e(spike["status"])}. Ratio: {compact(spike["ratio"]) if spike["ratio"] is not None else "unavailable"}. {e(spike["warning"].replace("_", " ").capitalize())}.</p>'
                 '<p>This comparison does not estimate injury probability or certify safety. A larger observed maximum may be missing when the census is incomplete.</p>'
                 f'<p>Planned purpose: {e(item["primary"])}. Completed classification: UNKNOWN. Tags: {e(", ".join(item["tags"]) or "none")}. '
                 'A benchmark tag never proves maximal effort or joins interval repetitions.</p>')
        template = next(t for t in record["handoff"]["templates"] if t["version_id"] == item["template_version_id"])
        body += '<div class="table-wrap"><table><thead><tr><th>Block</th><th>Purpose</th><th>Metres</th><th>Allowed metres</th><th>Protected</th><th>Rest seconds</th></tr></thead><tbody>'
        for original, dose in zip(template["blocks"], a["blocks"]):
            body += (f'<tr><th>{e(original["block_id"])}</th><td>{e(original["kind"])}</td><td>{dose["distance_m"]}</td>'
                     f'<td>{dose["min_m"]}–{dose["max_m"]}</td><td>{"Yes" if original["protected"] or original["kind"] == "WORK" else "No"}</td><td>{e(original["rest_after_s"])}</td></tr>')
        body += '</tbody></table></div>'
        if item.get("score"):
            body += '<h4>Long-run score</h4><p>Lower is preferred under this explicitly supplied provisional policy. Display values are rounded; the exact calculation is retained below.</p><dl>'
            for key, term in item["score"]["components"].items():
                body += f'<dt>{e(key.title())}</dt><dd>{compact(term["weighted"]["value"]) if term["weighted"] else "Omitted: unknown history"}; weight {compact(term["weight"])}, normalization {compact(term["normalization"])}.</dd>'
            body += '</dl>' + detail("Exact score and duration-pressure formula", item["score"])
        body += detail("Individual time window and exposure evidence", {"fit": item["time_fit"], "exposure": spike}) + '</article>'
    rejected = result.get("rejected", [])
    if rejected:
        body += '<h3>Options that do not fit</h3><p>The first 20 exclusions are shown here; the full saved list is available below. The weekly target is retained.</p><div class="table-wrap"><table><thead><tr><th>Date</th><th>Metres</th><th>Weekly share</th><th>Duration seconds</th><th>Reason</th></tr></thead><tbody>'
        for item in rejected[:20]:
            share = f'{Decimal(item["weekly_share"])*100:.2f}%' if item.get("weekly_share") else "unknown"
            dose = item.get("accounting", {})
            duration = f'{dose.get("duration_lower_s")}–{dose.get("duration_upper_s")}' if dose.get("duration_upper_s") is not None else "unknown"
            body += f'<tr><td>{e(item["date"])}</td><td>{item["distance_m"]}</td><td>{e(share)}</td><td>{e(duration)}</td><td>{e(item["reason"].replace("_"," ").capitalize())}</td></tr>'
        body += '</tbody></table></div>'
    body += '<h3>Historical long runs and source records</h3>'
    seen = set()
    for day, history in result.get("l30_by_date", {}).items():
        body += f'<p>For {day}: {e(history["status"])}. END-date interval {e(history["bounds"]["lower_utc"])} to {e(history["bounds"]["upper_utc"])} (upper boundary excluded).</p>'
        recent = result.get("recent_long_runs", {}).get(day)
        if recent:
            selected = recent["selected"]
            body += f'<p>Most recent comparable long run: {amount(Decimal(selected["distance_m"])) if selected else "unknown"}. Observed comparable runs: {recent["observed_long_run_count"]}. Planned labels alone do not establish a completed long run.</p>'
        for source in history["sources"]:
            if source["activity_id"] in seen:
                continue
            seen.add(source["activity_id"])
            body += f'<p><a href="{e(source["source_url"])}">Run {source["activity_id"]}</a>: {e(source["distance_m"])} m; elapsed {e(source["elapsed_seconds"])} seconds; completed {e(source["end_utc"])}.</p>'
    if "conditional_quality" in result:
        body += '<h3>Conditional second quality</h3><p>' + e(result["conditional_quality"]["status"].replace("_", " ").capitalize()) + '</p>' + detail("Reasons and required spacing", result["conditional_quality"])
    if "intensity" in result:
        i = result["intensity"]
        body += f'<h3>Intensity time</h3><p>{e(i["status"])}. {e(i["limitation"])}</p>'
        for band, bounds in i["time_seconds"].items():
            body += f'<p>{band.title()}: {e(bounds["lower"])}–{e(bounds["upper"])} seconds assigned by the stated method.</p>'
        body += '<p>About 80% low-intensity time and low &gt; mid &gt; high are soft provisional preferences, not mandatory proportions.</p>' + detail("Calibrated methods, time bounds and missingness", i)
    body += detail("All ranked alternatives and rejected time constraints", {"alternatives":result.get("alternatives"),"rejected":result.get("rejected")})
    body += detail("Readiness, recovery and classification layers", {"readiness":result.get("readiness"), "classification":result.get("observed_classification")})
    body += detail("Frozen sources, exact configuration and template constraints", {"configuration":record["configuration"],"handoff":record["handoff"],"source_versions":record["source_versions"]})
    return body + '</section>'


SCRIPT = r"""<script>
const form = document.querySelector('#candidate-editor');
if (form) for (const field of form.querySelectorAll('[data-exact-text]')) {
 field.addEventListener('input', () => { field.dataset.edited='true'; });
}
if (form) form.addEventListener('submit', async event => {
 event.preventDefault();
 const status = form.querySelector('[role=status]'), data = new FormData(form), body = JSON.parse(form.dataset.event);
 const integer = name => { const value=data.get(name); if(!/^\d+$/.test(value||'') || !Number.isSafeInteger(Number(value))) throw Error('Enter whole numbers for '+name.replaceAll('_',' ')+'.'); return Number(value); };
 const exactText = name => {
  const field=form.elements.namedItem(name);
  return field.dataset.exactText !== undefined && field.dataset.edited !== 'true' && field.value === field.defaultValue
   ? JSON.parse(field.dataset.exactText) : data.get(name);
 };
 try {
  body.actor=data.get('actor'); body.reason=exactText('reason'); body.note=exactText('note');
  body.phase=data.get('phase'); body.adaptation_objective=exactText('adaptation_objective') || null;
  body.readiness_policy_version=data.get('readiness_policy_version');
  body.second_quality_min_spacing_s=data.get('second_quality_min_spacing_s') || null;
  body.candidate_budget=integer('candidate_budget');
  if(data.has('configure_long_run')) {
   body.long_run={minimum_m:integer('minimum_m'),maximum_m:integer('maximum_m'),fraction_reference:data.get('fraction_reference'),
     duration_reference_s:data.get('duration_reference_s'),duration_pressure_power:integer('duration_pressure_power'),recent_lookback_days:integer('recent_lookback_days'),weights:{},normalization:{}};
   for(const key of ['fraction','history','time','spike']) { body.long_run.weights[key]=data.get('weight_'+key);body.long_run.normalization[key]=data.get('normal_'+key); }
  } else body.long_run=null;
  body.templates=[];
  for(const row of form.querySelectorAll('[data-template]')) if(row.querySelector('[type=checkbox]').checked) {
   body.templates.push({...JSON.parse(row.dataset.template),dates:row.querySelector('[name=dates]').value.split(',').map(v=>v.trim()).filter(Boolean)});
  }
  body.choices={}; for(const role of ['LONG_RUN','PRIMARY_QUALITY','SECOND_QUALITY','EASY']) if(data.get('choice_'+role)) body.choices[role]=data.get('choice_'+role);
  const mappings=[]; for(const row of form.querySelectorAll('[data-zone]')) if(row.querySelector('select').value) mappings.push({...JSON.parse(row.dataset.zone),research_band:row.querySelector('select').value});
  body.intensity_model=data.has('configure_intensity') ? {name:exactText('intensity_name'),source_ref:exactText('intensity_source'),evidence_known_at:data.get('intensity_known'),mappings} : null;
  form.querySelector('button[type=submit]').disabled=true; status.textContent='Saving…';
  const response=await fetch(form.action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}), result=await response.json();
  if(!response.ok) throw Error(typeof result.detail==='string' ? result.detail : JSON.stringify(result.detail));
  location.assign(result.html_url);
 } catch(error) { status.textContent=error.message; form.querySelector('button[type=submit]').disabled=false; }
});
</script>"""


def page(week, state, record, template_rows, *, historical=False):
    body = (f'<p><a href="/planner?week={week}">Weekly planner</a> · <a href="/workout-templates">Edit workout templates</a> · '
            f'<a href="/availability?week={week}">Edit available windows</a> · <a href="/context">Feedback and context</a></p>'
            '<form method="get"><label>Week beginning<input name="week" type="date" value="'+week+'" required></label><button>Open week</button></form>'
            '<p>Preserve the long-run objective first, then the principal quality workout. Any remaining running stays easy within the template’s explicit limits. '
            'A second quality workout needs supported readiness, time and recovery spacing. No fixed goal pace or 30 km minimum is imposed.</p>')
    plan = state["plan"]
    if record:
        body += explain(record)
    if record and not state["current_plan_matches"] and not historical:
        body += '<p><strong>The weekly plan has changed.</strong> This saved review retains its original evidence. Prepare new candidates against the current approved plan before using them.</p>'
    if historical:
        body += f'<p>This historical review is read only. <a href="/workout-candidates?week={week}">Open the current review</a>.</p>'
    elif not plan:
        body += f'<p><a href="/baseline?week={week}">Prepare and explicitly approve a starting target</a> before selecting workouts.</p>'
    else:
        s = record["submitted"] if record else {}
        event = {"request_id":str(uuid4()),"expected_revision":plan["version_id"],"expected_candidates":record["version_id"] if record else None}
        body += f'<form id="candidate-editor" action="/api/workout-candidates/weeks/{week}/proposals" data-event="{e(json.dumps(event))}"><h2>Prepare or revise workout candidates</h2>'
        body += '<fieldset><legend>Phase and purpose</legend>'
        body += select("Preparation phase", "phase", [(key,key.replace("_"," ").title()) for key in ("UNKNOWN","BUILD","HOLD","PLANNED_EASIER","RECOVERY_REVIEW","TAPER")], s.get("phase","UNKNOWN"))
        body += text("Primary adaptation objective", "adaptation_objective", s.get("adaptation_objective"), multiline=True)
        body += text("Readiness interpretation policy", "readiness_policy_version", s.get("readiness_policy_version", "readiness-unconfigured-v1"), required=True)
        body += text("Second quality minimum spacing (seconds, optional)", "second_quality_min_spacing_s", s.get("second_quality_min_spacing_s")) + '</fieldset>'
        long = s.get("long_run") or {}
        body += '<fieldset><legend>Provisional long-run scoring</legend><label><input name="configure_long_run" type="checkbox" '+ ('checked' if long else '') + '> Use explicitly configured scoring</label>'
        body += '<p>Weights and normalization have no preselected physiological values. Leaving this unconfigured produces a reviewable unavailable choice. The 0.30 reference share is provisional.</p>'
        for label, key, value in (("Minimum long run (metres)","minimum_m",None),("Maximum long run (metres)","maximum_m",None),
            ("Reference weekly share","fraction_reference","0.30"),("Time-on-feet reference (seconds)","duration_reference_s",None),
            ("Comparable long-run lookback (days)","recent_lookback_days",None)):
            body += text(label,key,long.get(key,value))
        body += select("Time pressure power", "duration_pressure_power",[("1","Linear"),("2","Squared")],str(long.get("duration_pressure_power",1)))
        for key in candidates.TERMS:
            body += text(key.title()+" weight","weight_"+key,long.get("weights",{}).get(key))
            body += text(key.title()+" normalization","normal_"+key,long.get("normalization",{}).get(key))
        body += text("Maximum candidate evaluations", "candidate_budget",s.get("candidate_budget",2000),required=True) + '</fieldset>'
        rows = {r["version_id"]:r for r in template_rows}
        if record:
            rows.update({r["version_id"]:r for r in record["handoff"]["templates"]})
        prior = {t["template_version_id"]:t for t in s.get("templates",[])}
        body += '<fieldset><legend>Saved workout revisions and allowed dates</legend><p>Enter proposed START dates separated by commas. Each date is checked against the actual saved availability and its own preceding 30-day history.</p>'
        zones = {}
        for revision, row in sorted(rows.items(),key=lambda item:(item[1]["template_id"],item[1]["revision"])):
            data = {"template_id":row["template_id"],"template_version_id":revision}
            dates = prior.get(revision,{}).get("dates",[])
            body += f'<div data-template="{e(json.dumps(data))}"><label><input type="checkbox" {"checked" if revision in prior else ""}> {e(row["name"])} · {e(row["role"].replace("_"," ").title())} · revision {row["revision"]}</label>'
            body += text("Proposed dates for "+row["name"]+" revision "+str(row["revision"]),"dates",", ".join(dates))
            body += f'<a href="/workout-templates/{e(row["template_id"])}?version_id={revision}">Inspect this template</a></div>'
            for block in row["blocks"]:
                zone = block.get("zone")
                if zone and zone.get("calibration"):
                    zones[(zone["method"],zone["calibration"],zone["band"])]=zone
        if not rows:
            body += '<p>No saved workout templates. Create explicit dose and pace inputs before preparing candidates.</p>'
        body += '</fieldset><fieldset><legend>Preferred alternatives</legend><p>Automatic ranking uses the policy above. A chosen alternative is saved with this exact review; unavailable choices must be cleared before preparing changed inputs.</p>'
        for role in candidates.ROLES:
            options = (record or {}).get("result",{}).get("alternatives",{}).get(role,[])
            body += select(role.replace("_"," ").title()+" choice","choice_"+role,[("","Use ranked choice")]+[(o["option_id"],f'{o["date"]} · {o["name"]} · {o["distance_m"]} m') for o in options], s.get("choices",{}).get(role,""))
        body += '</fieldset>'
        model = s.get("intensity_model") or {}
        mapping = {(r["method"],r["calibration"],r["band"]):r["research_band"] for r in model.get("mappings",[])}
        for method, calibration, band in mapping:
            zones[(method,calibration,band)]={"method":method,"calibration":calibration,"band":band}
        body += '<fieldset><legend>Calibrated research-zone mapping</legend><label><input type="checkbox" name="configure_intensity" '+('checked' if model else '')+'> Apply an explicit calibrated mapping</label><p>No automatic Garmin five-zone translation. Without this evidence, intensity remains unverified.</p>'
        for label,key,field in (("Calibration name","intensity_name","name"),("Calibration source","intensity_source","source_ref"),("Calibration first known (timestamp with offset)","intensity_known","evidence_known_at")):
            body += text(label,key,model.get(field),multiline=field in {"name","source_ref"})
        for key, zone in sorted(zones.items()):
            body += f'<div data-zone="{e(json.dumps(zone))}">'+select(" / ".join(key),"zone_band",[("","Unverified"),("low","Low"),("mid","Mid"),("high","High")],mapping.get(key,""))+'</div>'
        body += '</fieldset><fieldset><legend>Save review</legend>' + text("Decided by","actor",required=True) + text("Decision reason","reason",required=True,multiline=True)
        body += text("Review note","note",s.get("note",""),multiline=True)+'<button type="submit">Prepare workout review</button><p role="status"></p></fieldset></form>'+SCRIPT
    body += '<h2>Saved history</h2><ul>'+''.join(f'<li><a href="/workout-candidates?week={week}&version={r["id"]}">Review {r["revision"]}</a> · <a href="/api/workout-candidates/weeks/{week}/versions/{r["id"]}/replay">Check frozen replay</a></li>' for r in state["versions"])+ '</ul>'
    body += '<style>textarea{display:block;box-sizing:border-box;max-width:100%;width:36rem;min-height:5rem;font:inherit} fieldset{margin:1rem 0} fieldset>p{flex-basis:100%}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-width:100%}[data-template]{width:100%} [data-template] input[type=checkbox]{display:inline} article{border-top:1px solid #bccbc2;padding-top:.5rem}article table{min-width:36rem}article th,article td{white-space:nowrap}</style>'
    return views.page("Workout candidates",body)
