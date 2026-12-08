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
            if not method.marathon_race(config):
                raise ValueError("The marathon race goal needs a 42,195-m protocol evaluated on attested races.")
            goal = runner_settings.read_record(db, "goal", as_of=at)
            day = wi.stamp(request["scheduled_start"]).astimezone(ZoneInfo(goal["timezone"])).date().isoformat()
            if goal["version_id"] != goal_version or day != goal["race_local_date"]:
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
        evidence_horizon = validation.clock_seconds(request["scheduled_start"], prediction["event_cutoff"])
        if not all(method.within_horizon(h, config) for h in (prediction["forecast_horizon_seconds"], evidence_horizon)):
            raise ValueError("The scheduled start is outside the protocol's forecast horizon.")
        issued = None
        if qualification:
            point = prediction["methods"][config["method"]]["predicted_seconds"]
            if point is not None and prediction["methods"]["LAST_COMPARABLE"]["predicted_seconds"] is not None:
                band = method.interval(point, calibration["interval"]["width_s"])
                if Fraction(band["lower_seconds"]) > 0:
                    issued = {"point_s": point, **band, "method": config["method"],
                              "calibration_id": calibration["id"], "verification_id": qualification["id"]}
        case = {**request, "prediction_id": prediction["id"], "created_at": prediction["created_at"], "phase": phase,
                "phase_record_id": stage["id"], "source_observation_id": source, "issued_estimate": issued}
        db.execute("INSERT INTO personal_forecast_cases VALUES(?,?,?,?,?)",
                   (prediction["id"], key, identity, case["created_at"], wi.encoded(case)))
        return case


def outcome_fingerprint(prediction, e):
    """A new snapshot can attest exactly the same outcome and acquisition chronology."""
    observation = e["outcome"]
    source = {k: observation[k] for k in ("observation_id", "ref", "source_version_id", "canonical_version_id",
              "distance_m", "kind", "qualification", "start", "end", "unavailable_reasons")}
    provenance = observation["provenance"]
    source["attestation"] = {k: provenance.get(k) for k in ("category", "tags", "protocol", "verified_maximal", "qualification")}
    audit = evaluation_audit(prediction, e)
    acquired = audit["first_recorded_outcome_acquisition"]
    return wi.digest({"source": source, "observed_s": str(Fraction(e["observed_seconds"])), "workout_start": wi.utc(e["workout_start"]),
                      "workout_end": wi.utc(e["workout_end"]), "actual_horizon": str(Fraction(e["actual_horizon_seconds"])),
                      "first_acquisition": wi.utc(acquired) if acquired else None,
                      "status": audit["status"], "reasons": audit["reasons"]})


def first_material_receipt(db, prediction, e, fingerprint):
    """Keep eligibility order across contiguous equivalent re-observations."""
    earliest = e["created_at"]
    while e["previous_id"]:
        e = validation.stored(db, "fm_evaluations", e["previous_id"])
        if outcome_fingerprint(prediction, e) != fingerprint:
            break
        earliest = e["created_at"]
    return earliest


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
    evidence_horizon = validation.clock_seconds(evaluation["workout_start"], prediction["event_cutoff"])
    if not all(method.within_horizon(h, config) for h in (evaluation["actual_horizon_seconds"], evidence_horizon)):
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


def current_outcome(db, e, at):
    """Check dated decisions that may arrive before the scheduled G6 reevaluation."""
    obs = e["outcome"]
    ref = obs["ref"]
    for table, expected in (("canonical_selections", obs["canonical_version_id"]), ("effort_selections", ref["version_id"])):
        row = db.execute(f"SELECT version_id FROM {table} WHERE activity_id=? AND selected_at<=? ORDER BY id DESC LIMIT 1",
                         (ref["activity_id"], at)).fetchone()
        if row and row[0] != expected:
            return False
    context = db.execute("""SELECT id FROM effort_contexts WHERE version_id=? AND candidate_id=? AND known_at<=?
        ORDER BY rowid DESC LIMIT 1""", (ref["version_id"], ref["candidate_id"], at)).fetchone()
    if context and context[0] != obs["provenance"]["qualification"].get("context_id"):
        return False
    decision = db.execute("""SELECT action FROM effort_reviews WHERE version_id=? AND candidate_id=? AND created_at<=?
        AND action!='annotate' ORDER BY id DESC LIMIT 1""", (ref["version_id"], ref["candidate_id"], at)).fetchone()
    return not decision or decision[0] != "reject"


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
        prediction = fitness.unpack(record["forecast"])
        evidence = observed_case(prediction, evaluation, protocol["config"], groups)
        if evaluation and evidence["status"] == "ELIGIBLE" and not current_outcome(db, evaluation, at):
            evidence.update(status="EXCLUDED", reasons=["OUTCOME_EVIDENCE_CHANGED"])
        if evaluation and evidence["status"] == "ELIGIBLE":
            fingerprint = outcome_fingerprint(prediction, evaluation)
            evidence["outcome_evidence_id"] = fingerprint
            evidence["evaluated_at"] = first_material_receipt(db, prediction, evaluation, fingerprint)
        if case["phase"] == "APPLICATION" and not case["issued_estimate"] and evidence["point_s"] and evidence["baseline_s"]:
            evidence.update(status="EXCLUDED", reasons=[*evidence["reasons"], "INTERVAL_REACHES_NONPOSITIVE_TIME"])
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
    return [{k: row[k] for k in ("prediction_id", "evaluation_id", "outcome_evidence_id", "point_s", "baseline_s", "observed_s", "workout_tokens")} for row in rows]


def evidence_current(locked, rows):
    available = {row["prediction_id"]: row for row in rows if row["status"] == "ELIGIBLE"}
    for item in locked["members"]:
        current = available.get(item["prediction_id"])
        if not current:
            return False
        # The original evaluation ID is part of the frozen receipt's provenance.
        # Its successor may independently report identical evidence in a newer snapshot.
        if any(current.get(k) != value for k, value in item.items() if k != "evaluation_id"):
            return False
        if "outcome_evidence_id" not in item and current["evaluation_id"] != item["evaluation_id"]:
            return False
    return True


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


def report_in_db(db, at, identity=None, *, check_installed=True):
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
    elif (check_installed and not method.supported(selected["recipe"])) or any(lock and not evidence_current(lock, rows) for lock in (cal, ver)):
        status = "STALE"
    elif cal and Fraction(width) == 0:
        status = "DEGENERATE_INTERVAL"
    elif ver:
        status = ver["status"]
    elif cal:
        status = "READY_TO_EVALUATE" if len(phases["VERIFICATION"]) >= config["verification_n"] else "VERIFYING"
    else:
        status = "READY_TO_FREEZE" if len(phases["CALIBRATION"]) >= config["calibration_n"] else "CALIBRATING"
    action = NEXT[status]
    if status == "PASSED" and not method.marathon_race(config):
        action = "Register later benchmarks at this distance and in this category. A marathon race goal needs a separate 42,195-m race protocol."
    return {"protocol": selected, "protocols": choices, "status": status, "next_action": action, "cases": rows,
            "progress": progress, "calibration": cal, "verification": ver}


def read(store, *, protocol_id=None, as_of=None):
    with store.history() as db:
        return report_in_db(db, cutoff(as_of), protocol_id, check_installed=not as_of)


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


def goal_snapshot(db, goal, at):
    registered = protocols(db, at)
    if not registered or not method.marathon_race(registered[0]["config"]):
        return None
    rows = db.execute("""SELECT payload FROM personal_forecast_cases
        WHERE protocol_id=? AND created_at<=? ORDER BY rowid DESC""", (registered[0]["id"], at))
    for row in rows:
        case = json.loads(row[0])
        if case["goal_version"] == goal["version_id"] and case["phase"] == "APPLICATION":
            return case["snapshot_id"]
    return None


def for_goal(db, goal, snapshot_id, at, *, check_installed=True):
    """An immutable G6 point can only acquire a separately evidenced goal projection at enrollment."""
    current = protocols(db, at)
    if not current or not method.marathon_race(current[0]["config"]):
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
        report = report_in_db(db, at, identity, check_installed=check_installed)
        ver = report["verification"]
        current_case = next(c for c in report["cases"] if c["prediction_id"] == p["id"])
        if report["status"] != "PASSED" or current_case["status"] == "EXCLUDED" or case["phase_record_id"] != ver["id"]:
            return None
        issued = case["issued_estimate"]
        if not issued:
            return None
        cal = report["calibration"]
        band = {field: issued[field] for field in ("lower_seconds", "upper_seconds")}
        return {**p, "qualified_predicted_seconds": issued["point_s"], "personal_validity": "VALIDATED",
                "predictor_qualification": {"status": "PERSONALLY_EVALUATED", "model_version": p["model_version"],
                    "evaluation_version": ver["version"], "method": issued["method"], "snapshot_id": snapshot_id,
                    "goal_version": goal["version_id"], "protocol_id": identity, "calibration_id": cal["id"],
                    "validation_record_id": ver["id"], "verified_at": ver["created_at"], "metrics": ver["metrics"]},
                "prediction_interval": {"status": "CALIBRATED", **band, **cal["interval"]}}
    return None
