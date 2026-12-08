"""Append-only prospective protocols, registered targets and frozen evaluation receipts."""
import json
from fractions import Fraction
from zoneinfo import ZoneInfo

import fitness
import fm_snapshots
import forecast_protocol as method
import forecast_validation as validation
from prospective_evidence import evaluation_audit
import runner_settings
import source_history
import workload_inputs as wi


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS personal_forecast_protocols (
        id TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS personal_forecast_cases (
        prediction_id TEXT PRIMARY KEY REFERENCES fm_predictions(id), request_key TEXT NOT NULL UNIQUE,
        protocol_id TEXT NOT NULL REFERENCES personal_forecast_protocols(id), created_at TEXT NOT NULL, payload TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS personal_forecast_receipts (
        id TEXT PRIMARY KEY, protocol_id TEXT NOT NULL REFERENCES personal_forecast_protocols(id),
        phase TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(protocol_id,phase))""")


def now():
    return wi.utc(wi.now())


def cutoff(as_of):
    current = now()
    at = wi.utc(as_of) if as_of else current
    if at > current:
        raise ValueError("The evidence cutoff cannot be in the future.")
    return at


def protocols(db, at):
    if not wi.table(db, "personal_forecast_protocols"):
        return []
    return [json.loads(row[0]) for row in db.execute("SELECT payload FROM personal_forecast_protocols WHERE created_at<=? ORDER BY rowid DESC", (at,))]


def receipt(db, identity, phase, at):
    row = db.execute("""SELECT payload FROM personal_forecast_receipts
        WHERE protocol_id=? AND phase=? AND created_at<=?""", (identity, phase, at)).fetchone()
    return json.loads(row[0]) if row else None


def active(db, identity, at):
    previous = protocols(db, at)
    if not previous or previous[0]["id"] != identity:
        raise wi.Conflict("This protocol is no longer active. Open the current protocol.")
    return previous[0]


def training_snapshot(db, identity, at):
    row = fm_snapshots.get_row(db, identity)
    if row["kind"] != fm_snapshots.AS_KNOWN or max(row["created_at"], row["knowledge_cutoff"]) > at:
        raise ValueError("Select an as-known snapshot available at registration.")
    return row


def register(store, submission):
    config = submission.model_dump()
    with store.connect(write=True, create=True) as db:
        initialize(db)
        at = now()
        prior = protocols(db, at)
        if prior and prior[0]["config"] == config:
            return prior[0]
        if (prior[0]["id"] if prior else None) != config["previous_protocol"]:
            raise wi.Conflict("The active protocol changed. Reload before registering a replacement.")
        recipe = method.snapshot_recipe(training_snapshot(db, config["snapshot_id"], at))
        if not method.supported(recipe):
            raise ValueError("Select a snapshot captured with the current forecasting code.")
        value = {"created_at": at, "config": config, "recipe": recipe}
        value["id"] = wi.digest(value)
        db.execute("INSERT INTO personal_forecast_protocols VALUES(?,?,?)", (value["id"], at, wi.encoded(value)))
        return value


def enroll(store, identity, *, snapshot_id, benchmark, scheduled_start, goal_version=None):
    request = {"protocol_id": identity, "snapshot_id": snapshot_id, "benchmark": benchmark,
               "scheduled_start": wi.utc(scheduled_start), "goal_version": goal_version}
    key = wi.digest(request)
    with store.connect(write=True, create=True) as db:
        at = now()
        if wi.table(db, "personal_forecast_cases"):
            old = db.execute("SELECT payload FROM personal_forecast_cases WHERE request_key=?", (key,)).fetchone()
            if old:
                return json.loads(old[0])
        protocol = active(db, identity, at)
        config = protocol["config"]
        row = training_snapshot(db, snapshot_id, at)
        recipe = method.snapshot_recipe(row)
        if recipe != protocol["recipe"] or not method.supported(recipe):
            raise ValueError("The snapshot's model, configuration or missing-data regime differs from this protocol.")
        if goal_version:
            goal = runner_settings.read_record(db, "goal", as_of=at)
            day = wi.stamp(request["scheduled_start"]).astimezone(ZoneInfo(goal["timezone"])).date().isoformat()
            if goal["version_id"] != goal_version or day != goal["race_local_date"] or Fraction(config["target_distance_m"]) != 42195:
                raise ValueError("The selected goal requires its current revision, local race date and 42,195 metres.")
        calibration = receipt(db, identity, "CALIBRATION", at)
        qualification = receipt(db, identity, "VERIFICATION", at)
        if calibration:
            progress = report_in_db(db, at, identity)
            if progress["status"] in ("STALE", "FAILED", "DEGENERATE_INTERVAL"):
                raise wi.Conflict(progress["next_action"])
        if goal_version and (not qualification or qualification["status"] != "PASSED"):
            raise wi.Conflict("Complete verification before registering a forecast for the selected goal.")
        stage = qualification or calibration or protocol
        phase = "APPLICATION" if qualification else "VERIFICATION" if calibration else "CALIBRATION"
        source = method.select_source(fitness.unpack(row["inputs"]), config, recipe["config"]["recent_days"])
        last_row = db.execute("SELECT COALESCE(MAX(rowid),0) FROM fm_predictions").fetchone()[0]
        prediction = validation.freeze_in_db(db, snapshot_id=snapshot_id, benchmark=benchmark,
            scheduled_start=request["scheduled_start"], distance_m=config["target_distance_m"], kind="PROSPECTIVE", riegel_observation_id=source)
        seq = db.execute("SELECT rowid FROM fm_predictions WHERE id=?", (prediction["id"],)).fetchone()[0]
        if seq <= last_row or prediction["created_at"] <= stage["created_at"]:
            raise ValueError("Register a new forecast after the start of this phase and before its workout.")
        if not method.within_horizon(prediction["forecast_horizon_seconds"], config):
            raise ValueError("The scheduled start is outside the protocol's forecast horizon.")
        case = {**request, "prediction_id": prediction["id"], "created_at": prediction["created_at"], "phase": phase,
                "phase_record_id": stage["id"], "source_observation_id": source}
        db.execute("INSERT INTO personal_forecast_cases VALUES(?,?,?,?,?)",
                   (prediction["id"], key, identity, case["created_at"], wi.encoded(case)))
        return case


def observed_case(prediction, evaluation, config, groups):
    """Evaluate the frozen point against evidence known at this view's cutoff."""
    selected = prediction["methods"][config["method"]]
    baseline = prediction["methods"]["LAST_COMPARABLE"]
    reasons = []
    if selected["predicted_seconds"] is None:
        reasons.append(selected["reason"] or "METHOD_UNAVAILABLE")
    if baseline["predicted_seconds"] is None:
        reasons.append("NO_COMPARABLE_BASELINE")
    state = {"point_s": selected["predicted_seconds"], "baseline_s": baseline["predicted_seconds"],
             "observed_s": None, "evaluation_id": None, "workout_tokens": [], "reasons": reasons}
    if not evaluation:
        return {**state, "status": "EXCLUDED" if reasons else "AWAITING_OUTCOME"}
    audit = evaluation_audit(prediction, evaluation)
    reasons.extend(audit["reasons"])
    if audit["status"] != "QUALIFIED":
        reasons.append("OUTCOME_NOT_QUALIFIED")
    outcome = evaluation["outcome"]
    if not method.eligible_category(outcome, outcome["qualification"], config["outcome_category"]):
        reasons.append("OUTCOME_CATEGORY_OR_REST_EVIDENCE_MISMATCH")
    if method.london_day(evaluation["workout_start"]) != method.london_day(prediction["scheduled_start"]):
        reasons.append("DIFFERENT_SCHEDULED_WORKOUT_DATE")
    if not method.within_horizon(evaluation["actual_horizon_seconds"], config):
        reasons.append("ACTUAL_HORIZON_OUTSIDE_PROTOCOL")
    token_sets = [tokens for tokens, _ in groups]
    tokens = validation.expand(evaluation["outcome_workout_tokens"], token_sets)
    if validation.overlap(prediction["training_workout_tokens"], tokens, token_sets):
        reasons.append("TRAIN_TEST_WORKOUT_OVERLAP")
    # A later alias can identify raw outcome bytes whose *acquisition* predates the forecast.
    for related, facts in groups:
        if tokens.intersection(related) and any(t <= prediction["created_at"] for t in facts):
            reasons.append("FORECAST_NOT_FROZEN_BEFORE_OUTCOME_ACQUISITION")
            break
    return {**state, "observed_s": evaluation["observed_seconds"], "evaluation_id": evaluation["id"],
            "evaluated_at": evaluation["created_at"], "workout_tokens": sorted(tokens),
            "reasons": sorted(set(reasons)), "status": "EXCLUDED" if reasons else "ELIGIBLE"}


def cases(db, protocol, at):
    records = db.execute("""SELECT c.payload,p.payload AS forecast,(SELECT e.payload FROM fm_evaluations e
        WHERE e.prediction_id=c.prediction_id AND e.created_at<=? ORDER BY e.rowid DESC LIMIT 1) AS observed
        FROM personal_forecast_cases c JOIN fm_predictions p ON c.prediction_id=p.id
        WHERE c.protocol_id=? AND c.created_at<=? ORDER BY c.rowid""", (at, protocol["id"], at)).fetchall()
    groups = []
    if any(r["observed"] for r in records):
        for group in source_history.read_in_db(db, at)["groups"]:
            times = [wi.utc(s["first_source_evidence"]["known_at"]) for s in group["sources"]
                     if s["kind"] in ("fit", "original") and s.get("first_source_evidence", {}).get("known_at")]
            groups.append((fm_snapshots.workout_tokens(group), times))
    result = []
    for record in records:
        case = json.loads(record["payload"])
        evaluation = fitness.unpack(record["observed"]) if record["observed"] else None
        evidence = observed_case(fitness.unpack(record["forecast"]), evaluation, protocol["config"], groups)
        result.append({**case, **evidence})
    # Each independent workout counts once. Earlier phases take priority; within
    # a phase the first outcome known wins. Later aliases expose duplicates.
    seen = set()
    for phase in ("CALIBRATION", "VERIFICATION", "APPLICATION"):
        eligible = sorted((r for r in result if r["phase"] == phase and r["status"] == "ELIGIBLE"),
                          key=lambda r: (r["evaluated_at"], r["created_at"], r["prediction_id"]))
        for row in eligible:
            if seen.intersection(row["workout_tokens"]):
                row.update(status="EXCLUDED", reasons=["REPEATED_OUTCOME"])
            seen.update(row["workout_tokens"])
    return result


def members(rows):
    return [{k: row[k] for k in ("prediction_id", "evaluation_id", "point_s", "baseline_s", "observed_s", "workout_tokens")} for row in rows]


def evidence_current(locked, rows):
    available = {row["prediction_id"]: row for row in rows if row["status"] == "ELIGIBLE"}
    return all(item["prediction_id"] in available and members([available[item["prediction_id"]]])[0] == item for item in locked["members"])


NEXT = {
    "NO_PROTOCOL": "Capture an as-known fitness snapshot and register your evaluation criteria.",
    "CALIBRATING": "Register each benchmark before its start, then record its qualifying result.",
    "READY_TO_FREEZE": "Freeze the calibration interval before registering verification benchmarks.",
    "VERIFYING": "Register later independent benchmarks and record their qualifying results.",
    "READY_TO_EVALUATE": "Record the verification result under the registered criteria.",
    "PASSED": "Register a later matching forecast. To show it on the goal page, select the current marathon goal.",
    "DEGENERATE_INTERVAL": "The residual width is zero. Inspect the evidence before beginning a new protocol.",
    "FAILED": "Inspect the observed errors and coverage. New criteria require a new prospective protocol.",
    "STALE": "The saved evidence or code changed. Inspect the frozen receipts and register a new protocol.",
    "SUPERSEDED": "Inspect this protocol's history or open the active protocol.",
}


def report_in_db(db, at, identity=None):
    history = protocols(db, at)
    choices = [{k: p[k] for k in ("id", "created_at")} | {"name": p["config"]["name"]} for p in history]
    if not history and not identity:
        return {"status": "NO_PROTOCOL", "next_action": NEXT["NO_PROTOCOL"], "protocols": [], "protocol": None,
                "cases": [], "calibration": None, "verification": None, "progress": None}
    selected = next((p for p in history if p["id"] == identity), None) if identity else history[0]
    if not selected:
        raise KeyError("No such protocol was registered at this cutoff.")
    rows = cases(db, selected, at)
    config = selected["config"]
    phases = {p: sorted((r for r in rows if r["phase"] == p and r["status"] == "ELIGIBLE"),
                        key=lambda r: (r["evaluated_at"], r["created_at"], r["prediction_id"])) for p in ("CALIBRATION", "VERIFICATION")}
    cal = receipt(db, selected["id"], "CALIBRATION", at)
    ver = receipt(db, selected["id"], "VERIFICATION", at)
    width = cal["interval"]["width_s"] if cal else None
    progress = {
        "calibration": method.performance(phases["CALIBRATION"][:config["calibration_n"]]),
        "verification": method.performance(phases["VERIFICATION"][:config["verification_n"]], width),
    }
    if selected != history[0]:
        status = "SUPERSEDED"
    elif not method.supported(selected["recipe"]) or any(lock and not evidence_current(lock, rows) for lock in (cal, ver)):
        status = "STALE"
    elif cal and Fraction(width) == 0:
        status = "DEGENERATE_INTERVAL"
    elif ver:
        status = ver["status"]
    elif cal:
        status = "READY_TO_EVALUATE" if len(phases["VERIFICATION"]) >= config["verification_n"] else "VERIFYING"
    else:
        status = "READY_TO_FREEZE" if len(phases["CALIBRATION"]) >= config["calibration_n"] else "CALIBRATING"
    return {"protocol": selected, "protocols": choices, "status": status, "next_action": NEXT[status], "cases": rows,
            "progress": progress, "calibration": cal, "verification": ver}


def read(store, *, protocol_id=None, as_of=None):
    with store.history() as db:
        return report_in_db(db, cutoff(as_of), protocol_id)


def lock_phase(store, identity, phase):
    with store.connect(write=True, create=True) as db:
        at = now()
        protocol = active(db, identity, at)
        existing = receipt(db, identity, phase, at)
        if existing:
            return existing
        report = report_in_db(db, at, identity)
        needed = "READY_TO_FREEZE" if phase == "CALIBRATION" else "READY_TO_EVALUATE"
        if report["status"] != needed:
            raise wi.Conflict(report["next_action"])
        config = protocol["config"]
        eligible = sorted((r for r in report["cases"] if r["phase"] == phase and r["status"] == "ELIGIBLE"),
                          key=lambda r: (r["evaluated_at"], r["created_at"], r["prediction_id"]))
        n = config["calibration_n" if phase == "CALIBRATION" else "verification_n"]
        sample = eligible[:n]
        value = {"protocol_id": identity, "phase": phase, "created_at": at, "version": method.VERSION, "members": members(sample)}
        if phase == "CALIBRATION":
            value["interval"] = method.residual_width(sample, config["nominal_coverage"])
        else:
            cal = report["calibration"]
            metrics = method.performance(sample, cal["interval"]["width_s"])
            passed = (Fraction(metrics["observed_coverage"]) >= Fraction(config["required_coverage"])
                      and Fraction(metrics["method"]["exact"]["mae_s"]) <= Fraction(config["max_mae_s"]))
            value.update(calibration_id=cal["id"], metrics=metrics, status="PASSED" if passed else "FAILED")
        value["id"] = wi.digest(value)
        db.execute("INSERT INTO personal_forecast_receipts VALUES(?,?,?,?,?)", (value["id"], identity, phase, at, wi.encoded(value)))
        return value


def for_goal(db, goal, snapshot_id, at):
    """An immutable G6 point can only acquire a separately evidenced goal projection at enrollment."""
    current = protocols(db, at)
    if not current:
        return None
    identity = current[0]["id"]
    candidates = db.execute("""SELECT c.payload,p.payload AS forecast FROM personal_forecast_cases c
        JOIN fm_predictions p ON p.id=c.prediction_id WHERE p.snapshot_id=? AND c.protocol_id=? AND c.created_at<=?
        ORDER BY c.rowid DESC""", (snapshot_id, identity, at))
    for row in candidates:
        case = json.loads(row["payload"])
        if case["goal_version"] != goal["version_id"] or case["phase"] != "APPLICATION":
            continue
        p = fitness.unpack(row["forecast"])
        race_day = wi.stamp(p["scheduled_start"]).astimezone(ZoneInfo(goal["timezone"])).date().isoformat()
        if Fraction(p["distance_m"]) != 42195 or race_day != goal["race_local_date"]:
            continue
        report = report_in_db(db, at, identity)
        ver = report["verification"]
        if report["status"] != "PASSED" or case["phase_record_id"] != ver["id"]:
            return None
        method_name = current[0]["config"]["method"]
        point = p["methods"][method_name]["predicted_seconds"]
        if point is None or p["methods"]["LAST_COMPARABLE"]["predicted_seconds"] is None:
            return None
        cal = report["calibration"]
        band = method.interval(point, cal["interval"]["width_s"])
        if Fraction(band["lower_seconds"]) <= 0:
            return None
        return {**p, "qualified_predicted_seconds": point, "personal_validity": "VALIDATED",
                "predictor_qualification": {"status": "PERSONALLY_EVALUATED", "model_version": p["model_version"],
                    "evaluation_version": method.VERSION, "method": method_name, "snapshot_id": snapshot_id,
                    "goal_version": goal["version_id"], "protocol_id": identity, "calibration_id": cal["id"],
                    "validation_record_id": ver["id"], "verified_at": ver["created_at"], "metrics": ver["metrics"]},
                "prediction_interval": {"status": "CALIBRATED", **band, **cal["interval"]}}
    return None
