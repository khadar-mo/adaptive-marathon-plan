"""Read-only goal evidence; an outcome's qualification never qualifies a predictor."""
from decimal import Decimal, InvalidOperation, localcontext
from zoneinfo import ZoneInfo

import availability
import fitness
import fm_snapshots
import personal_forecast
import runner_settings
import workload_inputs as wi

VERSION = "goal-evidence-view-v1"


def gap_seconds(target, prediction):
    """Signed exact seconds, used only after the predictor qualification gate."""
    value = Decimal(str(prediction))
    if not value.is_finite() or value <= 0:
        raise ValueError("A qualified prediction needs positive finite seconds.")
    with localcontext() as ctx:
        ctx.prec = max(128, len(value.as_tuple().digits) + abs(value.as_tuple().exponent) + 30)
        return format(Decimal(str(target)) - value, "f")


def calculate(goal, snapshot, prediction=None):
    state = snapshot["fitness"] if snapshot else None
    validation = snapshot["validation"] if snapshot else {}
    qualification = (prediction or {}).get("predictor_qualification") or {}
    interval = (prediction or {}).get("prediction_interval") or {}
    try:
        lower, point, upper = [Decimal(str(value)) for value in (interval.get("lower_seconds"), (prediction or {}).get("qualified_predicted_seconds"), interval.get("upper_seconds"))]
        usable_interval = all(v.is_finite() for v in (lower, point, upper)) and 0 < lower <= point <= upper
    except (InvalidOperation, ValueError, TypeError):
        usable_interval = False
    scoped_receipt = bool(prediction and qualification.get("evaluation_version") == "prospective-absolute-residual-v1"
                          and qualification.get("snapshot_id") == prediction.get("snapshot_id")
                          and qualification.get("goal_version") == goal["version_id"]
                          and qualification.get("calibration_id") and qualification.get("protocol_id"))
    qualified = bool(prediction and (scoped_receipt or validation.get("personal_prediction") == "VALIDATED")
                     and prediction.get("personal_validity") == "VALIDATED"
                     and qualification.get("status") == "PERSONALLY_EVALUATED"
                     and qualification.get("validation_record_id")
                     and prediction.get("model_version")
                     and qualification.get("model_version") == prediction.get("model_version")
                     and interval.get("status") == "CALIBRATED"
                     and usable_interval)
    return {"version": VERSION, "goal": goal, "original_goal": runner_settings.original("goal"),
            "status": "QUALIFIED_FORECAST" if qualified else "FORECAST_UNAVAILABLE",
            "interpretation": "PERSONALLY_EVALUATED" if qualified else "EXPERIMENTAL",
            "predicted_seconds": prediction.get("qualified_predicted_seconds") if qualified else None,
            "gap_seconds": gap_seconds(goal["target_duration_s"], prediction["qualified_predicted_seconds"]) if qualified else None,
            "gap_sign": "Positive predicts faster than the selected goal revision; negative predicts slower.",
            "prediction": prediction, "prediction_interval": interval if qualified else {"status": "UNAVAILABLE"},
            "qualification": qualification if qualified else {"status": "NOT_VALIDATED", "reason": "No personally qualified marathon predictor and calibrated uncertainty are available. Qualified observed outcomes are not predictor validation."},
            "observed_markers": {k: state[k] for k in ("pb_all", "pb_recent", "cs_candidate", "endurance", "exposure", "recovery") if k in state} if state else {},
            "fitness_validation": validation, "success_probability": None,
            "authority": "INFORMATION_ONLY_NO_GOAL_OR_PRESCRIPTION_CHANGE",
            "limitations": "Observed bests, current estimates and prescribed mileage are separate evidence. Mileage does not establish marathon capability or odds of success."}


def in_db(db, *, snapshot_id=None, goal_version=None, at=None, check_installed=True):
    at = wi.utc(at or availability.now())
    if wi.stamp(at) > wi.stamp(availability.now()):
        raise ValueError("A historical goal-evidence cutoff cannot be in the future.")
    goal = runner_settings.read_record(db, "goal", version_id=goal_version, as_of=at)
    if goal is None:
        raise KeyError("Goal revision not found at this cutoff.")
    row = None
    snapshot_id = snapshot_id or personal_forecast.goal_snapshot(db, goal, at)
    if snapshot_id:
        row = fm_snapshots.get_row(db, snapshot_id)
        if wi.stamp(row["created_at"]) > wi.stamp(at) or wi.stamp(row["knowledge_cutoff"]) > wi.stamp(at):
            raise ValueError("The selected snapshot was unavailable at this cutoff.")
    elif wi.table(db, "fm_snapshots"):
        row = db.execute("SELECT * FROM fm_snapshots WHERE created_at<=? AND knowledge_cutoff<=? ORDER BY knowledge_cutoff DESC,created_at DESC LIMIT 1", (at, at)).fetchone()
    snapshot = fitness.unpack(row["result"]) if row else None
    prediction = None
    if row and wi.table(db, "fm_predictions"):
        values = [fitness.unpack(r[0]) for r in db.execute("SELECT payload FROM fm_predictions WHERE created_at<=? ORDER BY created_at DESC,rowid DESC", (at,))]
        prediction = next((p for p in values if p["snapshot_id"] == row["id"] and p["kind"] == "PROSPECTIVE"
            and Decimal(p["distance_m"]) == Decimal(42195)
            and wi.stamp(p["scheduled_start"]).astimezone(ZoneInfo(goal["timezone"])).date().isoformat() == goal["race_local_date"]), None)
    if row:
        projection = personal_forecast.for_goal(db, goal, row["id"], at, check_installed=check_installed)
        prediction = projection or prediction
    result = calculate(goal, snapshot, prediction)
    result.update(snapshot=fm_snapshots.header(row) if row else None, viewed_at=at,
                  review={"local_date": goal["review_date"], "timezone": goal["timezone"],
                          "status": "DUE_OPTIONAL_REVIEW" if wi.stamp(at).astimezone(ZoneInfo(goal["timezone"])).date().isoformat() >= goal["review_date"] else "SCHEDULED",
                          "goal_change_requires": "Explicit REVISE_GOAL decision; passive viewing or the due event grants no consent."})
    return result


def read(store, **options):
    with store.history() as db:
        return in_db(db, check_installed=not options.get("at"), **options)
