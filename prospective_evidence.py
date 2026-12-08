"""Evidence shared by the benchmark ledger and weekly audit."""
import workload_inputs as wi


def evaluation_audit(prediction, evaluation):
    """Supplement G6's saved qualification without rewriting it or claiming causality."""
    reasons = list(evaluation["reasons"])
    known = [s["first_source_evidence"]["known_at"] for s in evaluation.get("outcome_source_group", {}).get("sources", [])
             if s.get("kind") in ("fit", "original") and s.get("first_source_evidence", {}).get("known_at")]
    if prediction["kind"] == "PROSPECTIVE":
        if not known:
            reasons.append("OUTCOME_ACQUISITION_NOT_ESTABLISHED")
        elif wi.stamp(prediction["created_at"]) >= min(wi.stamp(t) for t in known):
            reasons.append("FORECAST_NOT_FROZEN_BEFORE_OUTCOME_ACQUISITION")
    return {"evaluation_id": evaluation["id"], "prediction_id": prediction["id"], "kind": prediction["kind"],
            "status": "QUALIFIED" if evaluation["status"] == "QUALIFIED" and not reasons else "EXCLUDED",
            "reasons": sorted(set(reasons)), "first_recorded_outcome_acquisition": min(known) if known else None,
            "basis": "Saved G6 holdout and identity evidence plus strict prospective acquisition ordering; not a new prediction.",
            "personal_validity": "NOT_VALIDATED", "causal_benefit": "NOT_ESTABLISHED"}


def audited_ledger(ledger):
    """Overlay stricter prospective eligibility without changing the saved evaluations."""
    predictions = {p["id"]: p for p in ledger["predictions"]}
    evaluations = []
    for evaluation in ledger["evaluations"]:
        prediction = predictions[evaluation["prediction_id"]]
        if prediction["kind"] == "PROSPECTIVE":
            audit = evaluation_audit(prediction, evaluation)
            evaluation = {**evaluation, "status": audit["status"], "reasons": audit["reasons"]}
        evaluations.append(evaluation)
    return {**ledger, "evaluations": evaluations}
