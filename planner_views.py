"""Read-only evidence inspection and deliberate weekly decision forms."""
import json
from uuid import uuid4

from availability_web import e
import views


def amount(value):
    return "Unknown" if value is None else f"{value:,} m"


def detail(title, value):
    return f'<details><summary>{e(title)}</summary><pre style="white-space:pre-wrap">{e(json.dumps(value, indent=2, ensure_ascii=False))}</pre></details>'


def form(action, week, record, label, fields, **extra):
    common = {"action": action, "request_id": str(uuid4()), "expected_revision": record["version_id"] if record else None, **extra}
    return (f'<form class="planner-form" data-event="{e(json.dumps(common))}" action="/api/planner/weeks/{e(week)}/events">'
            f'<fieldset><legend>{e(label)}</legend>{fields}'
            '<label>Decided by<input name="actor" maxlength="100" required></label>'
            '<label>Reason<textarea name="reason" maxlength="8000" required></textarea></label>'
            f'<button type="submit">{e(label)}</button><p role="status"></p></fieldset></form>')


def inspect(record):
    account, header = record["accounting"], record["snapshot"]["header"]
    result = (f'<section id="planner-record" data-version="{record["version_id"]}"><h2>Week of {e(record["week"])}</h2>'
              f'<p><strong>{e(record["status"])}</strong> · {e(record["scheduling_status"])} · revision {record["revision"]}</p>'
              '<p>A target decision does not activate a running schedule. These records retain the evidence needed for a later allocation.</p><dl class="totals">'
              + ''.join(f'<div><dt>{e(label)}</dt><dd>{amount(value)}</dd></div>' for label, value in (
                  ("Original approved target", record["original_approved_m"]), ("Current approved target", record["active_approved_m"]),
                  ("Verified completed distance", record["completed_m"]), ("Known imported subtotal", record["known_completed_m"]),
                  ("Remaining target", record["remaining_m"]), ("Overrun", record["overrun_m"]))) + '</dl>'
              f'<p>History: {e(account["completeness"])}. Week: {e(account["week_state"])}. '
              f'Closed complete week: {"yes" if account["closed_week_complete"] else "no"}. '
              'Future dates are not import gaps. Unknown completed distance leaves the authoritative remainder unknown.</p>'
              f'<p>Goal: {record["goal"]["target_duration_s"]:,} seconds on {e(record["goal"]["race_local_date"])}; '
              f'review {e(record["goal"]["review_date"])}. <a href="/runner-settings">Goal and preferences</a>.</p>'
              f'<p>Snapshot event cutoff T: {e(header["event_cutoff"])}<br>Knowledge cutoff K: {e(header["knowledge_cutoff"])}<br>'
              f'Artifact created C: {e(header["created_at"])}<br>{e(header["kind"])} · {e(record["snapshot"]["freshness"]["state"])}</p>'
              f'<p><a href="/api/snapshots/{header["id"]}">Frozen FitnessSnapshot</a> · '
              f'<a href="/api/planner/weeks/{record["week"]}/versions/{record["version_id"]}">This immutable plan record</a></p>'
              '<h2>Completed runs</h2><p>Whole runs belong to their London start week. Fitness rolling windows use the end. '
              'Each source distance is rounded once, half up to whole metres; the source value is preserved.</p><ul class="run-list">')
    for run in account["actuals"]:
        result += (f'<li><a href="/activities/{run["activity_id"]}">Run {run["activity_id"]}</a> · '
                   f'{e(run["local_start"])} · {amount(run["distance_m"])}<br>'
                   f'Source {e(run["source_distance_m"])} m; conversion delta {e(run["conversion_delta_m"])} m. '
                   f'End week {e(run["fm_end_week"])}. <a href="{e(run["source_url"])}">Frozen source and ownership</a></li>')
    result += '</ul>' if account["actuals"] else '</ul><p>No accepted completed runs in this selected start week.</p>'
    calendar = record["availability"]
    link = f'/availability?week={record["week"]}' + (f'&version={calendar["version_id"]}' if calendar else '')
    result += f'<h2>Calendar and occupied sessions</h2><p><a href="{link}">Inspect selected weekly availability</a> · <a href="/availability?week={record["week"]}">Edit weekly availability</a></p><ul>'
    for day in record["day_occupancy"]:
        cap = "unknown" if day["remaining_session_slots"] is None else day["remaining_session_slots"]
        result += f'<li>{day["date"]}: {day["completed_session_count"]} completed, {cap} remaining session slots; doubles {"permitted" if day["doubles_permitted"] else "not permitted"}.</li>'
    result += '</ul><h2>Concerns and missing information</h2><ul>'
    for warning in record["uncertainty"]["items"]:
        result += f'<li><strong>{e(warning["code"])}</strong>: {e(warning["limitation"])}</li>'
    result += '</ul>'
    for title, value in (("Coverage and unassigned measurements", account), ("Target proposal and ordered options", record["proposal"]),
                         ("Planned sessions", record["sessions"]), ("Conflict and alternatives", record["conflict"]),
                         ("Approval and acknowledgement history", {"approvals": record["approvals"], "acknowledgements": record["acknowledgements"]}),
                         ("Last decision", record["decision"]), ("Snapshot lineage and configuration", record["snapshot"]),
                         ("Selected runner inputs", {k: record[k] for k in ("goal", "preferences", "availability")})):
        result += detail(title, value)
    return result + '</section>'


SCRIPT = """
<script>
document.querySelectorAll('.planner-form').forEach(form => form.addEventListener('submit', async event => {
  event.preventDefault();
  const body = JSON.parse(form.dataset.event), data = new FormData(form), status = form.querySelector('[role=status]');
  body.actor = data.get('actor'); body.reason = data.get('reason');
  if (data.has('snapshot_id')) body.snapshot_id = data.get('snapshot_id');
  try {
    if (body.action === 'PROPOSE_TARGET') {
      body.options = [{option_id:'entered', label:'Runner-entered target', target_m:Number(data.get('target_m'))}];
      body.evidence = [{reference:'Local runner entry', tier:'RUNNER_DECISION', explanation:body.reason}];
      body.cause_code = data.get('cause_code');
    }
    if (body.action === 'APPROVE_TARGET') body.option_id = data.get('option_id');
    if (body.action === 'ACKNOWLEDGE_WARNING') { body.warning_id = data.get('warning_id'); body.option_id = data.get('option_id'); }
    if (body.action === 'EDIT_SESSIONS') body.sessions = JSON.parse(data.get('sessions'));
    if (data.has('confirm')) body.confirm = data.get('confirm') === 'on';
    form.querySelector('button').disabled = true; status.textContent = 'Recording decision…';
    const response = await fetch(form.action, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Decision could not be saved.');
    window.location.assign(result.html_url + '&saved=' + result.record.version_id);
  } catch (error) { status.textContent = error.message; form.querySelector('button').disabled = false; }
}));
</script>
"""


def page(week, state, record, snapshots, *, historical=False, saved=None, input_handling=''):
    body = (f'<form method="get"><label>Week beginning Monday<input type="date" name="week" value="{e(week)}" required></label>'
            '<button>Open week</button></form>'
            '<p><a href="/validation">Fitness snapshots</a> · <a href="/workload">Running census and workload</a> · '
            f'<a href="/availability?week={week}">Weekly availability</a> · <a href="/baseline?week={week}">Starting weekly distance</a> · '
            f'<a href="/progression?week={week}">Weekly progression</a> · <a href="/workout-candidates?week={week}">Workout candidates</a> · <a href="/scheduling?week={week}">Exact-distance scheduling</a> · <a href="/recovery?week={week}">Recovery and strength</a> · <a href="/taper">Taper preparation</a> · <a href="/goal-forecast">Goal and evidence</a> · <a href="/planned-fueling?week={week}">Optional planned fueling</a> · <a href="/planner/contract">Planner contract</a></p>')
    if saved and record and saved == record["version_id"]:
        body += f'<p role="status">Saved revision {record["revision"]}.</p>'
    body += inspect(record) if record else '<p>No planner revision for this week. Choose a saved FitnessSnapshot to inspect its completed runs.</p>'
    if not historical:
        body += input_handling
    body += f'<p><a href="/audit?week={week}">Audit and outcomes</a></p>'
    if historical or record and record["status"] == "COMPLETED":
        body += f'<p>Historical revision; retained unchanged. <a href="/planner?week={week}">Open current week</a>.</p>'
    else:
        chosen = record["snapshot_id"] if record else snapshots[0]["id"] if snapshots else None
        if snapshots:
            options = ''.join(f'<option value="{r["id"]}"{" selected" if r["id"] == chosen else ""}>T {e(r["event_cutoff"])} · K {e(r["knowledge_cutoff"])} · {e(r["kind"])}</option>' for r in snapshots)
            selector = '<label>Saved FitnessSnapshot<select name="snapshot_id" aria-label="Saved FitnessSnapshot">' + options + '</select></label>'
            body += '<h2>Use saved evidence</h2><p>This creates a calendar/accounting revision and preserves the approved target. It selects the currently saved goal, preferences and weekly availability.</p>'
            body += form("REFRESH", week, record, "Reconcile selected snapshot", selector)
            causes = ["BASELINE_INITIAL"] if not record or record["active_approved_m"] is None else ["USER_EDIT", "RECOVERY_PROPOSAL", "EASIER_WEEK", "TAPER"]
            fields = selector + '<label>Weekly target (whole metres)<input name="target_m" type="number" min="0" max="9007199254740991" step="1" required></label>'
            fields += '<label>Reason for target change<select name="cause_code">' + ''.join(f'<option>{c}</option>' for c in causes) + '</select></label>'
            body += '<h2>Prepare a target decision</h2><p>Enter a target you want to consider. This is a manual proposal, with no automated dose recommendation. Approval is a separate deliberate step.</p>'
            body += form("PROPOSE_TARGET", week, record, "Prepare target proposal", fields, policy_version="runner-entered-target-v1")
        else:
            body += '<p><a href="/validation">Save a FitnessSnapshot</a> before preparing a planner revision.</p>'
        if record:
            proposal = record["proposal"]
            if proposal and proposal["status"] == "PENDING_APPROVAL":
                fields = '<label>Target option<select name="option_id">' + ''.join(f'<option value="{e(o["option_id"])}">{e(o["label"])}: {amount(o["target_m"])}</option>' for o in proposal["options"]) + '</select></label>'
                fields += '<label><input type="checkbox" name="confirm" required> I approve the selected weekly distance target</label>'
                body += form("APPROVE_TARGET", week, record, "Approve weekly target", fields, candidate_id=proposal["candidate_id"])
            fields = '<label>Current warning<select name="warning_id">' + ''.join(f'<option value="{w["warning_id"]}">{e(w["code"])}</option>' for w in record["uncertainty"]["items"]) + '</select></label>'
            fields += '<label>Chosen action<select name="option_id"><option>RETAIN_TARGET_FOR_REVIEW</option><option>REVISE_INPUTS</option></select></label><label><input type="checkbox" name="confirm" required> I acknowledge this specific warning</label>'
            body += form("ACKNOWLEDGE_WARNING", week, record, "Record warning acknowledgement", fields)
            fields = '<p>Store candidate sessions for the future scheduler. This does not establish duration plausibility or activate the plan. Keep exact local timestamps, folds and offsets in the JSON.</p><label>Candidate sessions (JSON)<textarea name="sessions" aria-label="Candidate sessions (JSON)" rows="12" style="width:100%;box-sizing:border-box">' + e(json.dumps([s["submitted"] for s in record["sessions"]], indent=2)) + '</textarea></label>'
            body += '<details><summary>Edit candidate session records</summary>' + form("EDIT_SESSIONS", week, record, "Save candidate sessions", fields,
                snapshot_id=record["snapshot_id"], goal_version=record["source_versions"]["goal"], preferences_version=record["source_versions"]["preferences"], availability_version=record["source_versions"]["availability"]) + '</details>'
    body += '<h2>Revision history</h2><ul>' + ''.join(f'<li><a href="/planner?week={week}&version={v["id"]}">Revision {v["revision"]}</a> · <a href="/api/planner/weeks/{week}/versions/{v["id"]}/replay">Replay</a></li>' for v in state["versions"]) + '</ul>'
    return views.page("Weekly planner", body + SCRIPT)
