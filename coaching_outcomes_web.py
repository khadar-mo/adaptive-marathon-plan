"""Accessible, read-only longitudinal coaching report."""
import json
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

import coaching_outcomes
from availability_web import e
from planner_views import amount, detail
import views

router = APIRouter()
LABELS = {
    "closed_weeks": "Explicitly closed weeks",
    "distance_adherence": "Completed / approved metres",
    "changed_weeks": "Weeks with a prescription change",
    "warning_acknowledgement_weeks": "Weeks with a deliberate warning acknowledgement",
    "meaningful_conflicts": "Scheduling conflicts",
    "distance_equality_violations": "Distance reconciliation failures",
    "flagged_sessions": "Distinct sessions flagged for distance review",
    "explicitly_missed": "Explicitly missed sessions",
    "different_date_completion": "Sessions completed on a different date",
    "long_run_completion": "Long runs completed",
    "primary_quality_completion": "Principal quality workouts completed",
}


@router.get("/api/coaching-outcomes")
def data(request: Request, from_week: str | None = None, to_week: str | None = None, as_of: str | None = None):
    try:
        return coaching_outcomes.report(request.app.state.store, from_week=from_week or None, to_week=to_week or None, as_of=as_of or None)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/api/coaching-outcomes/export")
def export(request: Request, from_week: str | None = None, to_week: str | None = None, as_of: str | None = None):
    result = data(request, from_week, to_week, as_of)
    return JSONResponse(result, headers={"Content-Disposition": 'attachment; filename="coaching-outcomes.json"'})


def filters(first, last, cutoff):
    return ('<form method="get"><fieldset><legend>Report range</legend>'
        f'<label for="from-week">From Monday</label><input id="from-week" type="date" name="from_week" value="{e(first)}" required>'
        f'<label for="to-week">Through Monday</label><input id="to-week" type="date" name="to_week" value="{e(last)}" required>'
        f'<label for="known-by">Known by (UTC timestamp)</label><input id="known-by" name="as_of" value="{e(cutoff)}" placeholder="Leave blank for now">'
        '<button>Show report</button></fieldset></form>')


def measure(value):
    proportion = f'{value["percent"]}%' if value["percent"] is not None else 'Unknown — no eligible observations'
    return (f'<strong>{e(proportion)}</strong> · {value["numerator"]:,} / {value["denominator"]:,}'
        f'<small>{e(value["denominator_basis"])} Unknown or excluded: {value["unknown"]:,}.</small>')


def table(headers, rows, label):
    if not rows:
        return '<p>No observations available in this range at this cutoff.</p>'
    return (f'<div class="table-wrap" tabindex="0" role="region" aria-label="{e(label)}"><table>'
        '<thead><tr>' + ''.join(f'<th scope="col">{e(h)}</th>' for h in headers) + '</tr></thead><tbody>'
        + ''.join('<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>' for row in rows) + '</tbody></table></div>')


def comparable(groups, label, unit):
    rows = []
    for group in groups:
        description = ' · '.join(f'{key.replace("_", " ")}: {value if value is not None else "Unknown"}' for key, value in group["group"].items())
        observations = '<ul>' + ''.join(f'<li><a href="{e(row["source_url"])}">{e(row["observed_at"])}</a>: '
            f'{e(row[group["measurement"]]) if row[group["measurement"]] is not None else "Unknown"} {e(unit)}</li>' for row in group["observations"]) + '</ul>'
        rows.append([e(description), f'{group["n"]} observed; {group["unknown"]} unknown',
            e(group['first']) if group['first'] is not None else 'Unknown',
            e(group['last']) if group['last'] is not None else 'Unknown',
            e(group['last_minus_first']) if group['last_minus_first'] is not None else 'Need two comparable observations',
            f'<details><summary>Source observations</summary>{observations}</details>'])
    return table(['Comparable group', 'Evidence', f'First ({unit})', f'Last ({unit})', 'Last − first', 'Sources'], rows, label)


def content(result):
    query = urlencode({"from_week": result["from_week"], "to_week": result["to_week"], "as_of": result["knowledge_as_of"]})
    body = (f'<section id="coaching-report" data-report-hash="{result["report_hash"]}">'
        f'<p>Weeks {result["from_week"]} to {result["to_week"]}, inclusive. Evidence known by {e(result["knowledge_as_of"])}.</p>'
        '<p>This view is read only. It does not change a plan, approve a candidate or acknowledge a warning.</p>'
        f'<p><a href="/api/coaching-outcomes/export?{e(query)}" download>Download this report as JSON</a> · '
        '<a href="/validation">Frozen predictions and outcome qualification</a></p>'
        f'<p><strong>Coaching benefit is not established.</strong> {e(result["interpretation"])}</p>'
        '<h2>Plan and completion measures</h2><dl class="totals">')
    for key, value in result['metrics'].items():
        body += f'<div id="metric-{key}"><dt>{LABELS[key]}</dt><dd>{measure(value)}</dd></div>'
    body += '</dl><p>Rates combine the chronologies shown below. A reconstructed or mixed week is not prospective evidence. '
    body += f'Session role not recorded: {result["session_role_unknown"]}. Running totals exclude strength and separately linked races.</p>'
    rows = []
    for week in result['weeks']:
        counts = {outcome: sum(s['outcome'] == outcome for s in week['sessions']) for outcome in ('COMPLETED', 'SHORTENED', 'MISSED', 'UNREPORTED')}
        rows.append([f'<a href="{e(week["source_url"])}">{week["week"]}</a>', e(week['status']),
            amount(week['original_approved_m']), amount(week['approved_m']), amount(week['completed_m']), amount(week['known_completed_m']),
            e(week['coverage']), e(week['chronology']),
            '<br>'.join(f'{key.lower()}: {value}' for key, value in counts.items()) if week['closeout_id'] else 'No explicit closeout',
            e(', '.join(week['exclusions']) or 'None')])
    body += '<h2>Weekly evidence and chronology</h2>' + table(['Week and audit', 'State', 'Original target', 'Current target', 'Actual', 'Known subtotal', 'Coverage', 'Chronology', 'Session outcomes', 'Aggregate exclusions'], rows, 'Weekly coaching evidence')
    adaptation = result['adaptation']
    body += '<h2>Comparable benchmark and race performance</h2><p>' + e(adaptation['methods']['benchmarks']) + '</p>'
    body += comparable(adaptation['benchmark_series'], 'Comparable performance', 'seconds')
    body += '<p>Explicit race links alone do not establish comparable, verified performance.</p>'
    body += table(['Race source', 'Distance', 'Elapsed seconds', 'Observed at'], [[f'<a href="{e(r["source_url"])}">Run {r["activity_id"]}</a>', amount(r['distance_m']), e(r['elapsed_seconds']) if r['elapsed_seconds'] is not None else 'Unknown', e(r['observed_at'])] for r in adaptation['recorded_races']], 'Linked race observations')
    body += '<h2>Fitness estimate stability</h2><p>' + e(adaptation['methods']['fitness']) + '</p>'
    body += comparable(adaptation['fitness_stability'], 'Fitness estimate stability', 'm/s')
    body += '<h2>Reported difficulty, fatigue and soreness</h2><p>' + e(adaptation['methods']['subjective']) + '</p>'
    body += '<p>Post-run feedback coverage: ' + measure(adaptation['feedback_coverage']) + '</p>'
    body += comparable(adaptation['subjective_series'], 'Subjective feedback', 'recorded scale')
    body += '<p>' + e(adaptation['methods']['difference']) + '</p>'
    timing = result['computation']
    body += '<h2>Recorded computation time</h2>'
    body += f'<p>{timing["observed_transactions"]} timed transactions; {timing["legacy_records_without_timing"]} legacy plan records have no original timing. Median: {e(timing["median_ns"]) if timing["median_ns"] is not None else "Unknown"} ns. {e(timing["scope"])}</p>'
    for label, evidence in [('Recorded prescription changes', [c for w in result['weeks'] for c in w['changes']]),
        ('Assessed scheduling candidates', result['candidate_observations']), ('Deliberate warning decisions', result['warning_decisions']),
        ('Distinct flagged session evidence', result['flagged_sessions']), ('Available feedback and missingness', adaptation['feedback_reports']),
        ('Performance exclusions', adaptation['exclusions'])]:
        body += detail(label, evidence)
    return body + '</section>'


@router.get('/coaching-outcomes', response_class=HTMLResponse)
def page(request: Request, from_week: str | None = None, to_week: str | None = None, as_of: str | None = None):
    try:
        result = data(request, from_week, to_week, as_of)
    except HTTPException as exc:
        return HTMLResponse(views.page('Coaching outcomes over time', filters(from_week, to_week, as_of)
            + f'<p role="alert">{e(exc.detail)}</p>'), status_code=exc.status_code)
    return views.page('Coaching outcomes over time', filters(result['from_week'], result['to_week'], result['knowledge_as_of']) + content(result))
