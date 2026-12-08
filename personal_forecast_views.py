"""Server-rendered evaluation protocol, evidence and applicable next action."""
from urllib.parse import urlencode

from fitness_views import details, e, field, link, select, table
from forecast_protocol import marathon_race
import views

URL = "/api/personal-forecast/protocols"
CATEGORIES = [("", "Choose a category"), ("RACE", "Attested race"), ("VERIFIED_TEST", "Rested maximal trial")]


def form(action, kind, fields, button):
    return f'<form data-action="{e(action)}" data-kind="{kind}"><fieldset>{fields}<button>{e(button)}</button><span role="status"></span></fieldset></form>'


def protocol_form(protocol, snapshots):
    previous = protocol["config"] if protocol else {}
    fields = '<legend>Evaluation criteria</legend>'
    if protocol:
        fields += f'<input type="hidden" name="previous_protocol" value="{protocol["id"]}">'
    fields += field("name", "Protocol name", previous.get("name") or "", True)
    fields += select("snapshot_id", "Reference as-known snapshot", snapshots, previous.get("snapshot_id"))
    fields += select("method", "Forecast method", [("", "Choose a method"), ("LAST_COMPARABLE", "Last comparable workout"),
        ("RIEGEL", "Riegel")], previous.get("method"))
    fields += select("outcome_category", "Benchmark category", CATEGORIES, previous.get("outcome_category"))
    fields += select("source_category", "Riegel source category", [("", "Unused for last comparable"), *CATEGORIES[1:]], previous.get("source_category"))
    fields += field("source_distance_m", "Riegel source distance (m)", previous.get("source_distance_m") or "")
    for key, label in (("target_distance_m", "Benchmark distance (m)"), ("horizon_min_s", "Minimum time before start (s)"),
            ("horizon_max_s", "Maximum time before start (s)"), ("calibration_n", "Calibration workouts"),
            ("verification_n", "Subsequent verification workouts"), ("nominal_coverage", "Nominal coverage (fraction)"),
            ("required_coverage", "Required observed coverage (fraction)"), ("max_mae_s", "Maximum mean absolute error (s)")):
        fields += field(key, label, previous.get(key, ""), True)
    return form(URL, "protocol", fields, "Register replacement protocol" if protocol else "Register protocol")


def evidence(state):
    protocol = state["protocol"]
    config = protocol["config"]
    body = f'<section id="protocol-record" data-id="{protocol["id"]}"><h2>{e(config["name"])}</h2>'
    body += f'<p>{e(config["method"])} · {e(config["target_distance_m"])} metres · {e(config["outcome_category"])}. Registered {e(protocol["created_at"])}.</p>'
    body += details("Recorded criteria and model version", protocol) + '</section>'
    for stage, cnt in (("calibration", "calibration_n"), ("verification", "verification_n")):
        p = state["progress"][stage]
        body += f'<h3>{stage.title()} workouts</h3><p>{p["n"]} of {config[cnt]} independent workouts.</p>'
        if p["n"]:
            body += table(["Method", "Count", "Mean absolute error (s)", "Signed bias (s)"], [
                [name, m["n"], e(m["mae_s"]), e(m["bias_s"])] for name,m in
                ((e(config["method"]), p["method"]), ("Last comparable baseline", p["baseline"]))])
        if p["covered"] is not None:
            body += f'<p>Within the fixed interval: {p["covered"]} of {p["n"]}.</p>'
    for key, label in (("calibration", "Frozen residual interval"), ("verification", "Recorded verification result")):
        if state[key]:
            body += details(label, state[key])
    for case in state["cases"]:
        if case["issued_estimate"] and case["goal_version"]:
            params = {"snapshot_id":case["snapshot_id"], "goal_version":case["goal_version"], "at":case["created_at"]}
            body += '<p>' + link("/goal-forecast?" + urlencode(params), "Goal forecast as issued · " + case["benchmark"]) + '</p>'
    if state["cases"]:
        body += '<h2>Registered benchmarks</h2>' + table(["Benchmark", "Phase", "Forecast (s)", "Outcome (s)", "Evidence"], [
            [link("/api/validation/predictions/" + c["prediction_id"], c["benchmark"]), e(c["phase"]), e(c["point_s"]),
             e(c["observed_s"]), e(", ".join(c["reasons"]) or c["status"])] for c in state["cases"]])
    return body


def page(state, snapshots, goal, as_of):
    body = STYLE + '<p><a href="/validation">Fitness snapshots and benchmarks</a> · <a href="/goal-forecast">Goal and evidence</a></p>'
    status = state["status"]
    body += f'<p id="protocol-status" data-status="{status}"><strong>{e(status.replace("_", " ").title())}</strong>. {e(state["next_action"])}</p>'
    protocol = state["protocol"]
    if protocol:
        body += evidence(state)
    options = [(s["id"], f'{s["event_cutoff"]} · {s["id"][:10]}') for s in snapshots]
    editable = not as_of and status != "SUPERSEDED"
    if protocol and editable:
        base = URL + "/" + protocol["id"]
        if status in ("CALIBRATING", "VERIFYING", "PASSED") and options:
            fields = '<legend>Register a prospective benchmark</legend>' + select("snapshot_id", "Forecast snapshot", options, options[0][0])
            fields += field("benchmark", "Benchmark name", required=True) + field("scheduled_start", "Scheduled start (ISO time with UTC offset)", required=True)
            if status == "PASSED" and goal and marathon_race(protocol["config"]):
                fields += f'<label><input type="checkbox" name="goal_version" value="{e(goal["version_id"])}"> Use for the marathon goal on {e(goal["race_local_date"])}</label>'
            body += form(base + "/benchmarks", "benchmark", fields, "Freeze benchmark forecast")
            body += '<p>After the workout, record its result in <a href="/validation">Fitness snapshots and benchmarks</a>.</p>'
        elif status == "READY_TO_FREEZE":
            body += form(base + "/calibration", "phase", "<legend>Calibration complete</legend>", "Freeze calibration interval")
        elif status == "READY_TO_EVALUATE":
            body += form(base + "/verification", "phase", "<legend>Verification complete</legend>", "Record verification result")
    if options and editable:
        body += '<h2>' + ("Replace evaluation protocol" if protocol else "Register an evaluation protocol") + '</h2>'
        body += '<p>The snapshot fixes the model, configuration and evidence availability. The horizon applies from both snapshot cutoff and forecast registration to the scheduled and actual start. Enter your own error and coverage criteria. A replacement starts with new prospective benchmarks.</p>'
        body += protocol_form(protocol, options)
    elif not options and editable:
        body += '<p><a href="/validation">Create the reference as-known snapshot</a>.</p>'
    if state["protocols"]:
        body += '<form action="/personal-forecast">' + (f'<input type="hidden" name="protocol_id" value="{protocol["id"]}">' if protocol else "") + field("as_of", "Evidence known by (UTC or offset)", as_of or "", True) + '<button>Inspect dated evidence</button></form>'
        body += '<h2>Registered protocols</h2><ul>' + ''.join('<li>' + link("/personal-forecast?" + urlencode({"protocol_id": p["id"], **({"as_of": as_of} if as_of else {})}),
                 p["name"] + " · " + p["created_at"]) + '</li>' for p in state["protocols"]) + '</ul>'
    return views.page("Personal forecast evaluation", body + SCRIPT)


STYLE = '<style>form,fieldset,section{min-width:0}fieldset{display:grid;gap:.6rem}label{display:grid;gap:.2rem}input,select,button{box-sizing:border-box;max-width:100%}p,li,td{overflow-wrap:anywhere}.table-wrap{max-width:100%;overflow-x:auto}pre{overflow-wrap:anywhere}</style>'
SCRIPT = """<script>
for(const form of document.querySelectorAll('form[data-action]')) form.addEventListener('submit', async event => {
  event.preventDefault();
  const button = event.submitter, status = form.querySelector('[role=status]');
  const data = Object.fromEntries([...new FormData(form)].filter(([, value]) => value !== ''));
  if(form.dataset.kind === 'protocol') {
    data.previous_protocol ??= null;
    for(const key of ['calibration_n', 'verification_n']) {
      if(!/^[0-9]{1,5}$/.test(data[key])) { status.textContent = 'Enter a positive whole number of workouts.'; return; }
      data[key] = Number(data[key]);
    }
  }
  button.disabled = true;
  try {
    const result = await fetch(form.dataset.action, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    const value = await result.json();
    if(!result.ok) { status.textContent = typeof value.detail === 'string' ? value.detail : JSON.stringify(value.detail); return; }
    const id = form.dataset.kind === 'protocol' ? value.id : value.protocol_id;
    location.assign('/personal-forecast?protocol_id=' + encodeURIComponent(id));
  } catch(error) { status.textContent = String(error); }
  finally { button.disabled = false; }
});
</script>"""
