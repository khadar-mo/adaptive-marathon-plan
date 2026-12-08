"""Local, read-only audit views and explicit closeout entry."""
from datetime import datetime, timedelta
import json
from uuid import uuid4
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

import availability
from availability_web import e, reject_constant, unique_object
import fm_snapshots
import outcomes
import plan_audit
import planner
import planner_snapshot
from planner_views import amount, detail
from planner_web import call
import views

router = APIRouter()


@router.get("/api/audit/weeks/{week}")
def explain(request: Request, week: str, version: str | None = None, as_of: str | None = None):
    return call(plan_audit.explain_plan, request.app.state.store, week, identity=version, as_of=as_of)


@router.get("/api/audit/weeks/{week}/export")
def export(request: Request, week: str, version: str | None = None, as_of: str | None = None):
    result = call(plan_audit.export, request.app.state.store, week, identity=version, as_of=as_of)
    return JSONResponse(result, headers={"Content-Disposition": f'attachment; filename="plan-audit-{week}.json"'})


@router.get("/api/audit/weeks/{week}/replay")
def replay(request: Request, week: str, version: str | None = None, as_of: str | None = None):
    return call(plan_audit.replay, request.app.state.store, week, identity=version, as_of=as_of)


@router.post("/api/outcomes/weeks/{week}")
async def closeout(request: Request, week: str):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 256 * 1024:
            raise HTTPException(413, "Closeout submissions are limited to 256 KiB.")
    try:
        raw = json.loads(body, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Use valid finite JSON with unique field names.") from None
    result = call(outcomes.save, request.app.state.store, week, raw)
    return {**result, "html_url": f"/audit?week={week}",
            "version_url": f"/api/outcomes/weeks/{week}/versions/{result['record']['version_id']}"}


@router.get("/api/outcomes/weeks/{week}")
def current(request: Request, week: str):
    return call(outcomes.read, request.app.state.store, week)


@router.get("/api/outcomes/weeks/{week}/versions/{identity}")
def version(request: Request, week: str, identity: str):
    return call(outcomes.read, request.app.state.store, week, identity)


@router.get("/api/outcomes/weeks/{week}/versions/{identity}/replay")
def outcome_replay(request: Request, week: str, identity: str):
    return call(outcomes.replay, request.app.state.store, week, identity)


SCRIPT = """<script>
const exactPayload = (value, key = '') => {
  if (key === 'actual_activity_id' && value !== null) {
    if (!/^[1-9][0-9]*$/.test(value) || BigInt(value) > 9223372036854775807n) throw Error('Activity IDs must be positive 64-bit integers.');
    return value;
  }
  if (Array.isArray(value)) return '[' + value.map(v => exactPayload(v)).join(',') + ']';
  if (value !== null && typeof value === 'object') return '{' + Object.entries(value).map(([k,v]) => JSON.stringify(k) + ':' + exactPayload(v,k)).join(',') + '}';
  return JSON.stringify(value);
};
const form = document.querySelector('#closeout-editor');
if (form) {
  const initial = JSON.parse(form.dataset.initial), dirty = new Set();
  form.addEventListener('input', event => dirty.add(event.target.name));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const data = new FormData(form), body = {...initial}, status = form.querySelector('[role=status]');
    body.actor = data.get('actor'); body.reason = data.get('reason'); body.confirm = data.has('confirm');
    if (dirty.has('note')) body.note = data.get('note');
    body.entries = initial.entries.map((entry, index) => {
      const kind = data.get('outcome-' + index), id = data.get('actual-' + index);
      return {...entry, outcome:kind, actual_activity_id:kind === 'MISSED' || kind === 'UNREPORTED' ? null : id || null,
        note:dirty.has('note-' + index) ? data.get('note-' + index) : entry.note};
    });
    const button = form.querySelector('button'); button.disabled = true; status.textContent = 'Saving…';
    try {
      const response = await fetch(form.action,{method:'POST',headers:{'Content-Type':'application/json'},body:exactPayload(body)});
      const result = await response.json(); if (!response.ok) throw new Error(result.detail || 'Closeout could not be saved.');
      location.assign(result.html_url + '&saved=' + result.record.version_id);
    } catch (error) {status.textContent = error.message; button.disabled = false;}
  });
}
</script>"""


def editor(week, audit, snapshot_id, actuals):
    prescription, old = audit["prescription"], audit["closeout"]
    entries = [{k: s.get(k) for k in ("session_id", "plan_revision", "outcome", "actual_activity_id", "note")} for s in old["sessions"]] if old else [
        {"session_id": s["session_id"], "outcome": "COMPLETED" if s.get("actual_activity_id") else "UNREPORTED", "actual_activity_id": s.get("actual_activity_id"), "note": None} for s in prescription["sessions"]]
    initial = {"request_id": str(uuid4()), "expected_revision": audit["plan_revision"],
        "expected_closeout": old["version_id"] if old else None, "plan_revision": prescription["version_id"],
        "snapshot_id": snapshot_id, "entries": entries, "note": old["submitted"]["note"] if old else None}
    exact_initial = {**initial, "entries": [{**entry, "actual_activity_id": str(entry["actual_activity_id"]) if entry["actual_activity_id"] is not None else None} for entry in entries]}
    body = (f'<form id="closeout-editor" data-initial="{e(json.dumps(exact_initial))}" action="/api/outcomes/weeks/{week}"><fieldset>'
            '<legend>Record closeout correction</legend>' if old else
            f'<form id="closeout-editor" data-initial="{e(json.dumps(exact_initial))}" action="/api/outcomes/weeks/{week}"><fieldset><legend>Close this week</legend>')
    body += '<p>Choose each reported outcome deliberately. Unreported sessions remain unknown. Accepted actuals count once whether linked or unlinked; strength and race stay separate.</p>'
    session_prescriptions = [s["prescription"] for s in old["sessions"]] if old else prescription["sessions"]
    for index, (session, entry) in enumerate(zip(session_prescriptions, entries)):
        body += f'<fieldset><legend>{e(session["session_id"])} · {amount(session["distance_m"])}</legend><label for="outcome-{index}">Outcome for {e(session["session_id"])}</label><select id="outcome-{index}" name="outcome-{index}">'
        body += ''.join(f'<option{" selected" if entry["outcome"] == kind else ""}>{kind}</option>' for kind in ("UNREPORTED", "COMPLETED", "SHORTENED", "MISSED")) + '</select>'
        body += f'<label for="actual-{index}">Actual run for {e(session["session_id"])}</label><select id="actual-{index}" name="actual-{index}"><option value="">No link</option>'
        body += ''.join(f'<option value="{a["activity_id"]}"{" selected" if entry["actual_activity_id"] == a["activity_id"] else ""}>Run {a["activity_id"]}: {amount(a["distance_m"])} · {e(a["local_start"])}</option>' for a in actuals) + '</select>'
        body += f'<label for="note-{index}">Notes for {e(session["session_id"])}</label><textarea id="note-{index}" name="note-{index}">{e(entry["note"])}</textarea></fieldset>'
    body += (f'<label for="closeout-note">Closeout notes</label><textarea id="closeout-note" name="note">{e(initial["note"])}</textarea>'
        '<label>Recorded by<input name="actor" maxlength="100" required></label><label for="closeout-reason">Recording reason</label><textarea id="closeout-reason" name="reason" required></textarea>'
        '<label><input type="checkbox" name="confirm" required> I confirm these reported outcomes and close this week without changing its approved prescription.</label>'
        '<button>Save closeout</button><p role="status"></p></fieldset></form>')
    return body + SCRIPT


@router.get("/audit", response_class=HTMLResponse)
def page(request: Request, week: str | None = None, version: str | None = None,
         as_of: str | None = None, snapshot: str | None = None, saved: str | None = None, prescription: str | None = None):
    today = datetime.now(ZoneInfo("Europe/London")).date()
    week = week or (today - timedelta(days=today.weekday())).isoformat()
    call(availability.week_bounds, week)
    store = request.app.state.store
    state = call(planner.read, store, week)
    body = (f'<form method="get"><label>Week beginning Monday<input type="date" name="week" value="{e(week)}" required></label>'
        f'<label>Known by (optional UTC timestamp)<input name="as_of" value="{e(as_of)}"></label><button>Inspect week</button></form>'
        f'<p><a href="/planner?week={week}">Weekly planner</a> · <a href="/validation">Predictions and qualified outcomes</a></p>')
    if not state["current"]:
        report_query = urlencode({"to_week": week, **({"as_of": as_of} if as_of else {})})
        return views.page("Plan audit and outcomes", body + '<p>No saved plan for this week.</p>'
            + f'<p><a href="/coaching-outcomes?{e(report_query)}">Coaching outcomes over time</a></p>')
    audit = call(plan_audit.explain_plan, store, week, identity=version, as_of=as_of or None)
    report_query = urlencode({"to_week": week, "as_of": audit["knowledge_as_of"]})
    body += f'<p><a href="/coaching-outcomes?{e(report_query)}">Coaching outcomes over time</a></p>'
    query = "?" + urlencode({"version": audit["plan_revision"]} if version else {"as_of": audit["knowledge_as_of"]})
    body += (f'<section id="audit-record" data-version="{audit["plan_revision"]}"><h2>{e(audit["status"])} · week {week}</h2>'
        f'<p>Evidence known by {e(audit["knowledge_as_of"])}. Viewing does not approve a candidate or acknowledge a warning.</p>'
        f'<p><a href="/api/audit/weeks/{week}/export{e(query)}" download>Download local audit JSON</a> · '
        f'<a href="/api/audit/weeks/{week}/replay{e(query)}">Replay frozen evidence</a></p><dl class="totals">')
    for label, key in (("Original approved", "original_approved_m"), ("Current approved", "current_approved_m"),
                       ("Verified actual", "completed_m"), ("Known subtotal", "known_completed_m")):
        body += f'<div><dt>{label}</dt><dd>{amount(audit["arithmetic"][key])}</dd></div>'
    body += '</dl><p>Running totals exclude strength and the separately linked race. Missing coverage is unknown, never assumed rest.</p></section>'
    closeout = audit["closeout"]
    if closeout:
        body += f'<section id="closeout-record" data-version="{closeout["version_id"]}"><h2>Closeout revision {closeout["revision"]}</h2>'
        if saved == closeout["version_id"]:
            body += '<p role="status">Closeout saved.</p>'
        body += f'<p>{e(closeout["evaluation"]["kind"])}. Shortfall: {amount(closeout["shortfall_m"])}; no new running prescription.</p><ul>'
        for session in closeout["sessions"]:
            body += f'<li>{e(session["session_id"])}: {e(session["outcome"])} · {amount(session["actual_m"])}</li>'
        body += '</ul>' + detail("Frozen closeout, feedback and identity links", closeout) + '</section>'
    for title, key in (("Selected session prescription and intended adaptation", "prescription"), ("Current approved prescription at closeout", "current_prescription"), ("Sources and snapshot clocks", "snapshot"),
        ("Warnings, evidence and alternatives", "warnings_and_alternatives"), ("Ordered decisions, actors and reasons", "decisions"),
        ("Specific approvals", "approvals"), ("Specific warning acknowledgements", "acknowledgements"),
        ("Original code and computation timing", "original_computation"), ("Input event delivery and material changes", "input_handlings"),
        ("Frozen predictions and qualified outcomes", "prospective_ledger"), ("Weekly monitoring counters", "monitoring"), ("Evidence validity", "evidence_status")):
        body += detail(title, audit[key])
    body += '<h2>Immutable plan history</h2><ul>' + ''.join(f'<li><a href="/audit?week={week}&version={r["id"]}">Revision {r["revision"]}</a></li>' for r in state["versions"]) + '</ul>'
    if version or as_of:
        body += f'<p>Historical evidence is read only. <a href="/audit?week={week}">Open current audit</a>.</p>'
    elif audit["prescription"]["active_approved_m"] is not None:
        snapshots = fm_snapshots.history(store)
        chosen = snapshot or (closeout["snapshot_id"] if closeout else snapshots[0]["id"] if snapshots else None)
        if chosen:
            with store.history() as db:
                selected = call(planner_snapshot.accepted, db, chosen, availability.now())
            account = call(planner_snapshot.week_accounting, selected, week)
            body += f'<form method="get"><input type="hidden" name="week" value="{week}"><label for="outcome-snapshot">Outcome snapshot</label><select id="outcome-snapshot" name="snapshot">'
            body += ''.join(f'<option value="{r["id"]}"{" selected" if r["id"] == chosen else ""}>T {e(r["event_cutoff"])} · K {e(r["knowledge_cutoff"])}</option>' for r in snapshots) + '</select>'
            if not closeout:
                selected = call(planner.read, store, week, prescription) if prescription else audit["prescription"]
                if not selected or selected["status"] == "COMPLETED" or selected["active_approved_m"] is None:
                    raise HTTPException(422, "Choose an approved historical session prescription from this week.")
                audit = {**audit, "prescription": selected}
                body += '<label for="prescription-choice">Session prescription revision</label><select id="prescription-choice" name="prescription">'
                for revision in state["versions"]:
                    candidate = call(planner.read, store, week, revision["id"])
                    if candidate["active_approved_m"] is not None and candidate["status"] != "COMPLETED":
                        body += f'<option value="{revision["id"]}"{" selected" if revision["id"] == selected["version_id"] else ""}>Revision {revision["revision"]}: {len(candidate["sessions"])} sessions · {amount(candidate["active_approved_m"])}</option>'
                body += '</select><p>Earlier session identities remain selectable after reallocation. This selection cannot restore an earlier weekly target.</p>'
            body += '<button>Inspect outcome snapshot</button></form>'
            if account["week_state"] == "CLOSED":
                body += editor(week, audit, chosen, account["actuals"])
            else:
                body += '<p>Closeout requires a snapshot through the end of this week. Absence so far is not a missed session.</p>'
    return views.page("Plan audit and outcomes", body)
