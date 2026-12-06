"""Review saved history, choose a starting target, and preserve every decision."""
import json
from decimal import Decimal
from uuid import uuid4

from availability_web import e
from planner_views import amount, detail
import views


def form(url, label, fields, event):
    return (f'<form class="baseline-form" action="{url}" data-event="{e(json.dumps(event))}">'
            f'<fieldset><legend>{e(label)}</legend>{fields}'
            '<label>Decided by<input name="actor" maxlength="100" required></label>'
            '<label>Decision reason<textarea name="reason" aria-label="Decision reason" maxlength="8000" required></textarea></label>'
            f'<button type="submit">{e(label)}</button><p role="status"></p></fieldset></form>')


def evidence(record):
    a = record["analysis"]
    body = (f'<section id="baseline-record" data-version="{record["version_id"]}"><h2>Saved proposal {record["revision"]}</h2>'
            f'<p><strong>{e(a["status"])}</strong>. {e(a["limitations"])}</p>'
            '<dl class="totals">' + ''.join(f'<div><dt>{label}</dt><dd>{e(value)}</dd></div>' for label, value in (
                ("Recent median", f'{Decimal(a["recent_baseline_m"]):,} m' if a["recent_baseline_m"] is not None else "Insufficient history"),
                ("Historical sustained median", amount(a["historical_sustained_m"])),
                ("Formula proposal", amount(a["proposed_m"])), ("History reclaim alpha", record["configuration"]["alpha"]))) + '</dl>'
            '<h3>The preceding four calendar weeks</h3><p>Only closed weeks with complete START-based coverage and distance measurements enter the median. '
            'Missing weeks are never zero or backfilled from older weeks. On a small screen, scroll the table sideways.</p><div class="table-wrap"><table>'
            '<thead><tr><th>Monday</th><th>Eligible</th><th>Completed</th><th>Known subtotal</th><th>Observed runs</th><th>Longest observed</th></tr></thead><tbody>')
    for row in a["recent_weeks"]:
        body += (f'<tr><th><a href="{row["source_url"]}">{row["week"]}</a></th><td>{"Yes" if row["closed_week_complete"] else e(row["completeness"]) + " · " + e(row["week_state"])}</td>'
                 f'<td>{amount(row["completed_m"])}</td><td>{amount(row["known_completed_m"])}</td><td>{row["observed_run_count"]}</td><td>{amount(row["longest_observed_m"])}</td></tr>')
    body += '</tbody></table></div><h3>Historical capacity and consistency</h3>'
    if a["historical_sustained_windows"]:
        body += '<ul>' + ''.join(f'<li>{amount(row["median_m"])} median across weeks {", ".join(row["weeks"])}.</li>' for row in a["historical_sustained_windows"]) + '</ul>'
    else:
        body += '<p>HISTORICAL_CAPACITY_UNKNOWN. No three consecutive complete weeks; the formula uses the recent median only as a fallback.</p>'
    consistency = a["consistency"]
    body += (f'<p>Observed running in {consistency["observed_running_weeks"]} of {consistency["calendar_weeks"]} calendar weeks. '
             f'{e(consistency["status"])}. {e(consistency["interpretation"])}</p><p>Earlier capacity is context, not permission to jump back to it. '
             'Alpha defaults to 0. A positive value offers a separate choice to reclaim history and still needs explicit approval with a reason.</p>'
             '<h3>Review reasons and recovery context</h3><ul>' + ''.join(f'<li>{e(reason)}</li>' for reason in a["review_reasons"]) + '</ul>')
    if record["submitted"]["review_reason"]:
        body += f'<p>Runner review reason: {e(record["submitted"]["review_reason"])}</p>'
    body += ('<p>' + e(a["context_policy"]) + ' Recorded attention retains its date and target; it is not a current readiness classification. Missing reports never mean recovered. If recent running is unrepresentative, review the recent-median choice alongside an entered alternative or add the missing evidence.</p>'
             f'<p><a href="/readiness?snapshot_id={record["snapshot_id"]}&week={record["week"]}">Inspect readiness for this week</a> using its separate stated policy.</p>')
    if a["status"] == "BASELINE_INSUFFICIENT":
        body += '<p><strong>No inferred target can be approved.</strong> <a href="/imports">Add missing runs</a> and <a href="/workload">review the running census</a>, then save a new snapshot; or enter a starting target and its reason below. Manual approval does not make the missing history complete.</p>'
    body += '<h3>Recent longest runs and time on feet</h3><ul>'
    for week in a["recent_weeks"]:
        for run in week["longest_runs"]:
            duration = run["measures"]["elapsed_seconds"]
            body += (f'<li><a href="{e(run["source_url"])}">Run {run["activity_id"]}, week {week["week"]}</a>: {amount(run["distance_m"])}; '
                     f'original {e(run["source_distance_m"])} m, conversion {e(run["conversion_delta_m"])} m; elapsed {e(duration) if duration is not None else "unknown"} seconds.</li>')
    body += '</ul>'
    for title, value in (("Recovery observations and missingness", a["recovery"]), ("All frozen historical weeks and gaps", a["historical_weeks"]),
                         ("All consecutive three-week windows", a["historical_windows"]), ("Exact calculation and configuration", {"configuration":record["configuration"],"raw_m":a["raw_proposed_m"],"rounding":a["rounding"]}),
                         ("Source clocks, lineage and quality", {"snapshot":a["snapshot"],"runner_inputs":record["source_versions"],"quality":a["quality"]}),
                         ("Entered alternatives and reasons", record["option_provenance"])):
        body += detail(title, value)
    return body + '</section>'


SCRIPT = """
<script>
document.querySelectorAll('.baseline-form').forEach(form => form.addEventListener('submit', async event => {
  event.preventDefault();
  const body = JSON.parse(form.dataset.event), data = new FormData(form), status = form.querySelector('[role=status]');
  body.actor = data.get('actor'); body.reason = data.get('reason');
  try {
    if (!body.action) {
      body.snapshot_id = data.get('snapshot_id'); body.alpha = data.get('alpha');
      body.consistency_lookback_weeks = Number(data.get('consistency_lookback_weeks'));
      body.note = data.get('note'); body.review_reason = data.get('review_reason') || null;
      const target = data.get('manual_target_m');
      if (target && (!/^\\d+$/.test(target) || !Number.isSafeInteger(Number(target)))) throw new Error('Enter a nonnegative whole-metre target.');
      body.manual_target_m = target ? Number(target) : null;
      body.manual_target_reason = data.get('manual_target_reason') || null;
      if (data.has('use_current_runner_inputs')) {
        body.goal_version = null; body.preferences_version = null; body.availability_version = null;
      }
    } else {
      body.confirm = data.get('confirm') === 'on';
      if (body.action === 'APPROVE_TARGET') body.option_id = data.get('option_id');
    }
    form.querySelector('button').disabled = true; status.textContent = 'Saving…';
    const response = await fetch(form.action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Could not save this decision.');
    window.location.assign('/baseline?week=' + encodeURIComponent(result.record.week) + '&saved=' + result.record.version_id);
  } catch(error) { status.textContent = error.message; form.querySelector('button').disabled = false; }
}));
</script>
"""


def page(week, state, record, snapshots, *, historical=False):
    body = (f'<form method="get"><label>Week beginning Monday<input type="date" name="week" value="{week}" required></label><button>Open baseline week</button></form>'
            f'<p><a href="/planner?week={week}">Weekly planner</a> · <a href="/validation">Save a FitnessSnapshot</a> · '
            '<a href="/context">Recovery and feedback</a> · <a href="/workload">Running census</a></p>')
    body += evidence(record) if record else '<p>No baseline review saved for this week. Choose a snapshot to inspect the four preceding calendar weeks.</p>'
    plan = state["plan"]
    if plan:
        body += (f'<section id="baseline-plan" data-version="{plan["version_id"]}"><h2>Weekly target decisions</h2><dl class="totals">'
                 + ''.join(f'<div><dt>{label}</dt><dd>{amount(value)}</dd></div>' for label, value in (
                     ("Original approved target",plan["original_approved_m"]),("Current approved target",plan["active_approved_m"]),
                     ("Completed running",plan["completed_m"]),("Remaining distance",plan["remaining_m"])))
                 + f'</dl><p>{e(plan["status"])} · activation {e(plan["activation_status"])}. Target approval is separate from demonstrating a feasible schedule.</p>'
                 + detail("Snapshot age and newer evidence", plan["snapshot"]["freshness"])
                 + detail("Approval and decision evidence", {"approvals":plan["approvals"],"last_decision":plan["decision"]}) + '</section>')
    if historical:
        body += f'<p>Historical baseline inputs are read only. Target totals above are the current week. <a href="/baseline?week={week}">Open current baseline review</a>.</p>'
    else:
        proposal = plan["proposal"] if plan else None
        matched = record and proposal and record["candidate_id"] == proposal["candidate_id"]
        if matched:
            body += f'<p id="baseline-decision">Candidate decision: <strong>{e(proposal["status"])}</strong>.</p>'
            body += '<ul>' + ''.join(f'<li>{e(option["label"])}: <strong>{amount(option["target_m"])}</strong>.</li>' for option in proposal["options"]) + '</ul>'
        elif record and record["candidate_id"]:
            body += '<p>This baseline candidate was superseded by another planner revision. Prepare it again against the current inputs before deciding.</p>'
        if matched and proposal["status"] == "PENDING_APPROVAL":
            options = ''.join(f'<option value="{e(o["option_id"])}">{e(o["label"])}: {amount(o["target_m"])}</option>' for o in proposal["options"])
            fields = '<label>Baseline option<select name="option_id" aria-label="Baseline option">' + options + '</select></label>'
            fields += '<label><input type="checkbox" name="confirm" required> I explicitly approve this selected target and its stated use of history</label>'
            common = {"expected_revision":plan["version_id"],"candidate_id":proposal["candidate_id"]}
            body += form(f'/api/planner/weeks/{week}/events', "Approve selected baseline", fields,
                         {**common,"action":"APPROVE_TARGET","request_id":str(uuid4())})
            body += form(f'/api/planner/weeks/{week}/events', "Reject this baseline", '<label><input type="checkbox" name="confirm" required> I reject this candidate; keep any approved target</label>',
                         {**common,"action":"REJECT_TARGET","request_id":str(uuid4())})
        if snapshots:
            value = record["submitted"] if record else {"alpha":"0.00","consistency_lookback_weeks":4,"note":"","review_reason":None,"manual_target_m":None,"manual_target_reason":None}
            chosen = record["snapshot_id"] if record else snapshots[0]["id"]
            options = ''.join(f'<option value="{r["id"]}"{" selected" if r["id"] == chosen else ""}>T {e(r["event_cutoff"])} · K {e(r["knowledge_cutoff"])} · {e(r["kind"])}</option>' for r in snapshots)
            fields = '<label>Saved FitnessSnapshot<select name="snapshot_id" aria-label="Saved FitnessSnapshot">' + options + '</select></label>'
            if record:
                fields += '<label><input type="checkbox" name="use_current_runner_inputs"> Use current saved goal, preferences and availability</label><p>Otherwise retain the exact runner input versions from this review.</p>'
                if record["source_versions"]["availability"] is None:
                    fields += '<p>This review had no saved availability. A new review will include any calendar now saved for this week.</p>'
            fields += (f'<label>History reclaim alpha<input type="text" inputmode="decimal" name="alpha" maxlength="200" value="{e(value["alpha"])}" required></label>'
                       '<p>Exact decimal from 0 to 1. Default 0 uses recent mileage. A positive value does not apply until explicitly chosen and approved.</p>'
                       f'<label>Consistency lookback (calendar weeks)<input type="number" name="consistency_lookback_weeks" min="1" max="520" step="1" value="{value["consistency_lookback_weeks"]}" required></label>'
                       '<p>The descriptive consistency window defaults to four weeks. Changing it never changes the fixed four-week baseline gate.</p>'
                       f'<label>Review note<textarea name="note" aria-label="Review note" maxlength="8000">{e(value["note"])}</textarea></label>'
                       f'<label>Conflicting evidence or recent restart (optional)<textarea name="review_reason" aria-label="Conflicting evidence or recent restart (optional)" maxlength="8000">{e(value["review_reason"] or "")}</textarea></label>'
                       f'<label>Alternative starting target (whole metres, optional)<input type="text" inputmode="numeric" name="manual_target_m" value="{value["manual_target_m"] if value["manual_target_m"] is not None else ""}"></label>'
                       f'<label>Reason for the entered target<textarea name="manual_target_reason" aria-label="Reason for the entered target" maxlength="8000">{e(value["manual_target_reason"] or "")}</textarea></label>'
                       '<p>Manual targets preserve the exact entered whole metres. Entering a target prepares a choice; it does not approve it.</p>')
            event = {"request_id":str(uuid4()),"expected_revision":plan["version_id"] if plan else None,
                     "expected_baseline":state["current"]["version_id"] if state["current"] else None}
            if record:
                event.update(goal_version=record["source_versions"]["goal"],preferences_version=record["source_versions"]["preferences"],availability_version=record["source_versions"]["availability"])
            body += '<h2>Prepare or revise the evidence and options</h2>' + form(f'/api/baseline/weeks/{week}/proposals', "Prepare baseline review", fields, event)
        else:
            body += '<p><a href="/validation">Save a FitnessSnapshot</a> to begin a review. Missing evidence will remain explicit.</p>'
    body += '<h2>Baseline history</h2><ul>' + ''.join(f'<li><a href="/baseline?week={week}&version={r["id"]}">Proposal {r["revision"]}</a> · <a href="/api/baseline/weeks/{week}/versions/{r["id"]}/replay">Replay calculation</a></li>' for r in state["versions"]) + '</ul>'
    return views.page("Starting weekly distance", '<style>textarea{display:block;font:inherit;max-width:100%;width:100%;box-sizing:border-box}.baseline-form label:has(textarea),.baseline-form fieldset p{flex-basis:100%}.table-wrap table{min-width:44rem}.table-wrap th,.table-wrap td{white-space:nowrap}</style>' + body + SCRIPT)
