"""Accessible, read-only longitudinal coaching report."""
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

import coaching_outcomes
from availability_web import e
from planner_views import amount, detail
import views

router = APIRouter()
STYLE = '''<style>
body {max-width:76rem}
#coaching-report table {min-width:58rem; width:100%; overflow-wrap:normal}
#coaching-report th, #coaching-report td {vertical-align:top; min-width:5.5rem; max-width:22rem}
#coaching-report td details {min-width:9rem; max-width:22rem; overflow-wrap:anywhere}
#coaching-report .exact-value {display:block; overflow-wrap:anywhere}
#coaching-report .totals dd {font-size:1.05rem}
#known-by {width:26rem; max-width:100%}
</style>'''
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
    "rearranged_sessions": "Sessions moved to another planned date",
    "committed_target_overrides": "Committed target alternatives and overrides",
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


@router.get('/api/coaching-outcomes/observations/{snapshot_id}/{observation_id}')
def observation_data(request: Request, snapshot_id: str, observation_id: str):
    try:
        return coaching_outcomes.benchmark_observation(request.app.state.store, snapshot_id, observation_id)
    except KeyError:
        raise HTTPException(404, 'Frozen observation not found in this snapshot.') from None


@router.get('/coaching-outcomes/observations/{snapshot_id}/{observation_id}', response_class=HTMLResponse)
def observation_page(request: Request, snapshot_id: str, observation_id: str):
    value = observation_data(request, snapshot_id, observation_id)
    body = (f'<section id="benchmark-observation" data-observation="{e(observation_id)}"><dl>'
        f'<dt>Distance</dt><dd>{e(value["distance_m"])} m</dd><dt>Elapsed time</dt><dd>{e(value["elapsed_coordinate_s"])} seconds</dd>'
        f'<dt>Recorded category</dt><dd>{e(value["provenance"]["category"])}</dd>'
        f'<dt>Protocol</dt><dd>{e(value["provenance"].get("protocol") or "Unknown")}</dd></dl>'
        '<p>These are saved source observations and declarations, not independent physiological validation.</p>'
        f'<p><a href="/api/coaching-outcomes/observations/{e(snapshot_id)}/{e(observation_id)}">Exact observation JSON</a> · '
        f'<a href="{e(value["activity_url"])}">Supporting frozen workout</a></p>'
        + detail('Frozen qualification evidence', value['qualification']) + detail('Complete frozen observation', value) + '</section>')
    return views.page('Saved benchmark observation', body)


def filters(first, last, cutoff):
    return ('<form method="get"><fieldset><legend>Report range</legend>'
        f'<label for="from-week">From Monday<input id="from-week" type="date" name="from_week" value="{e(first)}" required></label>'
        f'<label for="to-week">Through Monday<input id="to-week" type="date" name="to_week" value="{e(last)}" required></label>'
        f'<label for="known-by">Known by (UTC timestamp)<input id="known-by" name="as_of" value="{e(cutoff)}" placeholder="Leave blank for now"></label>'
        '<button>Show report</button></fieldset></form>')


def measure(value):
    proportion = f'{value["percent"]}%' if value["percent"] is not None else 'Undefined — zero denominator' if value['status'] == 'ZERO_DENOMINATOR' else 'Unknown — no eligible observations'
    return (f'<strong>{e(proportion)}</strong> · {value["numerator"]:,} / {value["denominator"]:,}'
        f'<small>{e(value["denominator_basis"])} Unknown or excluded: {value["unknown"]:,}.</small>')


def table(headers, rows, label):
    if not rows:
        return '<p>No observations available in this range at this cutoff.</p>'
    return (f'<div class="table-wrap" tabindex="0" role="region" aria-label="{e(label)}"><table>'
        '<thead><tr>' + ''.join(f'<th scope="col">{e(h)}</th>' for h in headers) + '</tr></thead><tbody>'
        + ''.join('<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>' for row in rows) + '</tbody></table></div>')


def evidence_detail(title, rows):
    content = '<ul>' + ''.join('<li>' + (f'<a href="{e(row["source_url"])}">Inspect source {index + 1}</a>' if row.get('source_url') else 'Source not established')
        + detail('Recorded evidence', row) + '</li>' for index, row in enumerate(rows)) + '</ul>' if rows else '<p>No recorded observations.</p>'
    return f'<details><summary>{e(title)}</summary>{content}</details>'


def comparable(groups, label, unit):
    def exact(value):
        return f'<span class="exact-value">{e(value)}</span>'
    rows = []
    for group in groups:
        description = ' · '.join(f'{key.replace("_", " ")}: {value if value is not None else "Unknown"}' for key, value in group["group"].items() if key not in ('model_code', 'fitness_code'))
        hashes = {key: value for key, value in group['group'].items() if key in ('model_code', 'fitness_code')}
        description = e(description) + (detail('Recorded model code', hashes) if hashes else '')
        observations = '<ul>' + ''.join(f'<li><a href="{e(row["source_url"])}">{e(row["observed_at"])}</a>: '
            f'{e(row[group["measurement"]]) if row[group["measurement"]] is not None else "Unknown"} {e(unit)}</li>' for row in group["observations"]) + '</ul>'
        rows.append([description, f'{group["n"]} observed; {group["unknown"]} unknown',
            exact(group['first']) if group['first'] is not None else 'Unknown',
            exact(group['last']) if group['last'] is not None else 'Unknown',
            exact(group['last_minus_first']) if group['last_minus_first'] is not None else 'Need two comparable observations',
            exact(f'{group["minimum"]} – {group["maximum"]}') if group['minimum'] is not None else 'Unknown',
            f'<details><summary>Source observations</summary>{observations}</details>'])
    return table(['Comparable group', 'Evidence', f'First ({unit})', f'Last ({unit})', 'Last − first', 'Observed range', 'Sources'], rows, label)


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
    body += f'Session role not recorded: {result["session_role_unknown"]}. Frozen training totals follow the race links recorded with their plan or closeout. Later links are displayed separately without rewriting accounting; strength remains separate.</p>'
    rows = []
    for week in result['weeks']:
        counts = {outcome: sum(s['outcome'] == outcome for s in week['session_observations']) for outcome in ('COMPLETED', 'SHORTENED', 'MISSED', 'UNREPORTED', 'UNKNOWN')}
        rows.append([f'<a href="{e(week["source_url"])}">{week["week"]}</a>', e(week['status']),
            amount(week['original_approved_m']), amount(week['approved_m']), amount(week['completed_m']), amount(week['known_completed_m']),
            e(week['coverage']), e(week['chronology']),
            '<br>'.join(f'{key.lower()}: {value}' for key, value in counts.items()) if week['closeout_id'] else 'No explicit closeout',
            e(', '.join(week['exclusions']) or 'None')])
    body += '<h2>Weekly evidence and chronology</h2><p>Tables scroll horizontally on narrow screens. Focus a table and use the arrow keys, or swipe, to inspect every column. Frozen totals remain readable when newer identity evidence excludes them from rates. Session counts use distinct prescription lineages; conflicting links remain unknown.</p>' + table(['Week and audit', 'State', 'Original target', 'Current target', 'Frozen actual', 'Frozen known subtotal', 'Coverage', 'Chronology', 'Distinct session outcomes', 'Aggregate exclusions'], rows, 'Weekly coaching evidence')
    body += '<h2>Outcomes separated by chronology</h2>' + table(['Chronology', 'Closed / selected weeks', 'Completed / approved metres', 'Missed / reported sessions'], [
        [e(row['chronology']), f'{row["closed_weeks"]} / {row["weeks"]}', measure(row['distance_adherence']), measure(row['explicitly_missed'])]
        for row in result['outcome_strata']], 'Outcome chronology groups')
    adaptation = result['adaptation']
    body += '<h2>Comparable benchmark and race performance</h2><p>' + e(adaptation['methods']['benchmarks']) + '</p>'
    body += comparable(adaptation['benchmark_series'], 'Comparable performance', 'seconds')
    body += '<p>Explicit race links alone do not establish comparable, verified performance.</p>'
    body += table(['Race link source', 'Distance', 'Elapsed seconds', 'Observed at', 'Accounting relation'], [[f'<a href="{e(r["source_url"])}">Run {r["activity_id"]}</a>', amount(r['distance_m']), e(r['elapsed_seconds']) if r['elapsed_seconds'] is not None else 'Unknown', e(r['observed_at']), e(r['accounting_status'])] for r in adaptation['recorded_races']], 'Linked race observations')
    if adaptation['historical_race_accounting']:
        body += '<h3>Historical race accounting</h3><p>These links were superseded or withdrawn by the selected policy. They remain in frozen accounting and are not current recorded race links.</p>'
        body += table(['Original accounting source', 'Frozen distance', 'Link status', 'Policy evidence'], [[
            f'<a href="{e(r["source_url"])}">Run {r["activity_id"]}</a>', amount(r['distance_m']), e(r['link_status']),
            f'<a href="{e(r["current_policy_url"])}">Selected policy</a>'] for r in adaptation['historical_race_accounting']], 'Historical race accounting')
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
        ('Recorded date rearrangements', result['rearrangements']),
        ('Session lineage reconciliation', [{'week': w['week'], 'source_url': w['source_url'], 'raw_sessions': w['sessions'], 'distinct_observations': w['session_observations']} for w in result['weeks'] if w['closeout_id']]),
        ('Target selections, committed overrides and rejections', result['target_decisions']),
        ('Performance exclusions', adaptation['exclusions'])]:
        body += evidence_detail(label, evidence)
    return body + '</section>'


@router.get('/coaching-outcomes', response_class=HTMLResponse)
def page(request: Request, from_week: str | None = None, to_week: str | None = None, as_of: str | None = None):
    try:
        result = data(request, from_week, to_week, as_of)
    except HTTPException as exc:
        return HTMLResponse(views.page('Coaching outcomes over time', STYLE + filters(from_week, to_week, as_of)
            + f'<p role="alert">{e(exc.detail)}</p>'), status_code=exc.status_code)
    return views.page('Coaching outcomes over time', STYLE + filters(result['from_week'], result['to_week'], result['knowledge_as_of']) + content(result))
