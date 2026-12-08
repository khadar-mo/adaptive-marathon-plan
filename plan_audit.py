"""Joined frozen evidence, as-known exports and deterministic end-to-end replay."""
import json
from time import perf_counter_ns

import audit_provenance
import availability
from availability import digest
import baseline
import fitness
import fm_snapshots
import forecast_validation
import goal_forecast
import outcomes
import planner
import progression
import recovery
import scheduling
import taper
import workout_candidates
import workload_inputs as wi

VERSION = "plan-audit-v1"
MODULES = {"baseline_proposals": baseline, "progression_proposals": progression,
           "workout_candidate_versions": workout_candidates, "scheduling_versions": scheduling,
           "recovery_versions": recovery, "outcome_closeouts": outcomes}


def _payload(row):
    value = row["payload"]
    return fitness.unpack(value) if isinstance(value, bytes) else json.loads(value)


def _known(value, cutoff, fallback=None):
    clock = value.get("created_at", value.get("received_at", value.get("processed_at", value.get("decided_at", fallback))))
    return clock is not None and wi.stamp(clock) <= wi.stamp(cutoff)


def _snapshot_refs(table, value):
    # These are schema-owned local G6 links. Provider source_refs and arbitrary
    # notes may also use the word snapshot_id, without referring to this database.
    if table == "planned_fueling_versions":
        return {value["completion"]["snapshot_id"]} if value["completion"] else set()
    if table == "taper_policies":
        return {value["race_link"]["snapshot_id"]} if value["race_link"] else set()
    fields = ("snapshot_id", "compared_snapshot_id") if table == "planner_input_handlings" else ("snapshot_id",)
    return {value[field] for field in fields if value.get(field) is not None}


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


def export(store, week, *, identity=None, as_of=None):
    availability.week_bounds(week)
    as_of = wi.utc(as_of or availability.now())
    with store.history() as db:
        revisions = [dict(r) for r in db.execute("SELECT * FROM planner_revisions WHERE week=? ORDER BY revision", (week,))] if wi.table(db, "planner_revisions") else []
        eligible = [r for r in revisions if _known(_payload(r), as_of)]
        chosen = next((r for r in eligible if r["id"] == identity), None) if identity else eligible[-1] if eligible else None
        if not chosen:
            raise KeyError("No plan revision exists at this recorded-knowledge cutoff.")
        plan = _payload(chosen)
        # A version permalink has an immutable evidence horizon. Later knowledge
        # is available only through a later version or an explicit as-of report.
        horizon = plan["created_at"] if identity else as_of
        metadata = audit_provenance.read(db, "planner_revisions", chosen["id"])
        frontier = metadata.get("recorded_artifact_frontier") if identity else None
        def boundary(table):
            return frontier.get(table, 0) if frontier is not None else 2**63 - 1
        chain = [r for r in eligible if r["revision"] <= plan["revision"]]
        events = [dict(db.execute("SELECT * FROM planner_events WHERE id=?", (r["event_id"],)).fetchone()) for r in chain]
        artifacts = {}
        for table in (*MODULES, "planned_fueling_versions", "planner_input_handlings"):
            if not wi.table(db, table):
                artifacts[table] = []
                continue
            artifacts[table] = [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE week=? AND rowid<=? ORDER BY rowid", (week, boundary(table)))
                                if _known(_payload(r), horizon)]
        closed_ids = {json.loads(r["payload"]).get("closeout_id") for r in chain}
        artifacts["outcome_closeouts"] = [r for r in artifacts["outcome_closeouts"] if r["id"] in closed_ids]
        for table in ("taper_versions", "taper_policies"):
            artifacts[table] = [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE rowid<=? ORDER BY rowid", (boundary(table),))
                if _known(_payload(r), horizon) and week in (_payload(r).get("weeks") or
                    [w["week"] for w in _payload(r).get("result", {}).get("weeks", [])])] if wi.table(db, table) else []
        source_ids = {s for r in artifacts["planner_input_handlings"] for s in _payload(r)["source_ids"]}
        taper_ids = {r["id"] for r in artifacts["taper_versions"]}
        preparation = []
        if wi.table(db, "preparation_receipts"):
            for row in db.execute("SELECT * FROM preparation_receipts WHERE rowid<=? ORDER BY rowid", (boundary("preparation_receipts"),)):
                value = _payload(row)
                review = value["goal_review"]
                if _known(value, horizon) and (row["source_id"] in source_ids or value["taper_version"] in taper_ids
                        or review and review["goal"]["version_id"] == plan["source_versions"]["goal"]):
                    preparation.append(dict(row))
        source_ids.update(r["source_id"] for r in preparation)
        receipts = [dict(r) for r in db.execute("SELECT * FROM planner_input_receipts WHERE week=?", (week,)) if r["source_id"] in source_ids] if wi.table(db, "planner_input_receipts") else []
        sources = [dict(db.execute("SELECT * FROM planner_input_sources WHERE id=?", (key,)).fetchone()) for key in sorted(source_ids)]
        _, _, first, last = availability.week_bounds(week)
        predictions = [_payload(r) for r in db.execute("SELECT payload FROM fm_predictions WHERE rowid<=? ORDER BY rowid", (boundary("fm_predictions"),))
            if _known(_payload(r), horizon) and first <= wi.stamp(_payload(r)["scheduled_start"]) < last] if wi.table(db, "fm_predictions") else []
        reviews = [_payload(r)["goal_review"] for r in preparation if _payload(r)["goal_review"]]
        for review in reviews:
            if review["prediction"] and review["prediction"]["id"] not in {p["id"] for p in predictions}:
                predictions.append(review["prediction"])
        ids = {p["id"] for p in predictions}
        evaluations = [_payload(r) for r in db.execute("SELECT payload FROM fm_evaluations WHERE rowid<=? ORDER BY rowid", (boundary("fm_evaluations"),))
            if _payload(r)["prediction_id"] in ids and _known(_payload(r), horizon)] if wi.table(db, "fm_evaluations") else []
        snapshot_ids = {json.loads(r["payload"])["snapshot_id"] for r in chain}
        snapshot_ids.update(p["snapshot_id"] for p in predictions)
        snapshot_ids.update(e["outcome_snapshot_id"] for e in evaluations)
        snapshot_ids.update(e["revision_snapshot_id"] for e in evaluations if e.get("revision_snapshot_id"))
        snapshot_ids.update(r["snapshot"]["id"] for r in reviews if r["snapshot"])
        for table, rows in artifacts.items():
            for row in rows:
                snapshot_ids.update(_snapshot_refs(table, _payload(row)))
        snapshots = []
        for key in sorted(snapshot_ids):
            row = fm_snapshots.get_row(db, key)
            snapshots.append({"header": fm_snapshots.header(row), "inputs": fitness.unpack(row["inputs"]),
                              "result": fitness.unpack(row["result"]), "changes": fitness.unpack(row["changes"])})
        provenance = {table: {r["id"]: audit_provenance.read(db, table, r["id"]) for r in rows}
                      for table, rows in {"planner_revisions": chain, **artifacts}.items()}
        provenance["fm_snapshots"] = {key: audit_provenance.read(db, "fm_snapshots", key) for key in sorted(snapshot_ids)}
        for family, values in (("fm_predictions", predictions), ("fm_evaluations", evaluations)):
            provenance[family] = {value["id"]: audit_provenance.read(db, family, value["id"]) for value in values}
        provenance["preparation_receipts"] = {r["source_id"]: audit_provenance.read(db, "preparation_receipts", r["source_id"]) for r in preparation}
    result = {"schema_version": VERSION, "week": week, "plan_revision": plan["version_id"],
        "knowledge_as_of": horizon, "mode": "FROZEN_VERSION" if identity else "AS_KNOWN_RECORDS",
        "recorded_sequence_boundary": {"plan_event_sequence": chain[-1]["revision"],
            "artifact_frontier": frontier, "status": "RECORDED" if frontier is not None else "TIMESTAMP_ONLY_LEGACY" if identity else "AS_OF_TIMESTAMP"},
        "plan_revisions": chain, "events": events, "artifacts": artifacts, "snapshots": snapshots,
        "input_delivery": {"sources": sources, "receipts": receipts, "preparation_receipts": preparation},
        "prospective_ledger": {"predictions": predictions, "evaluations": evaluations,
            "evaluation_audits": [evaluation_audit(next(p for p in predictions if p["id"] == value["prediction_id"]), value) for value in evaluations],
            "personal_validity": "NOT_VALIDATED", "causal_benefit": "NOT_ESTABLISHED"},
        "original_computation": provenance,
        "privacy": "Local export contains athlete evidence and notes; sharing remains the runner's choice.",
        "historical_identity_policy": "Exact saved canonical/source/snapshot versions; current aliases are never substituted."}
    return {**result, "export_hash": digest(result)}


def explain_plan(store, week, *, identity=None, as_of=None):
    bundle = export(store, week, identity=identity, as_of=as_of)
    plan = json.loads(bundle["plan_revisions"][-1]["payload"])
    closeout = next((json.loads(r["payload"]) for r in bundle["artifacts"]["outcome_closeouts"] if r["id"] == plan.get("closeout_id")), None)
    prescription = plan
    current_prescription = plan
    if closeout:
        prescription = next(json.loads(r["payload"]) for r in bundle["plan_revisions"] if r["id"] == closeout["prescription_revision"])
        current_prescription = next(json.loads(r["payload"]) for r in bundle["plan_revisions"] if r["id"] == closeout["current_prescription_revision"])
    snapshot = next(s for s in bundle["snapshots"] if s["header"]["id"] == plan["snapshot_id"])
    decisions = [{"event_id": r["id"], "sequence": r["sequence"], "received_at": r["received_at"],
                  "event": json.loads(r["payload"])} for r in bundle["events"]]
    warnings = {"uncertainty": prescription["uncertainty"], "conflict": prescription["conflict"],
                "allocation": (prescription.get("scheduling") or {}).get("result", {}).get("warnings", [])}
    acknowledgements = list(prescription["acknowledgements"])
    for table in ("scheduling_versions", "recovery_versions", "taper_versions"):
        for row in bundle["artifacts"][table]:
            value = json.loads(row["payload"])
            decision = value.get("decision") or {}
            if "warning_ids" in decision:
                acknowledgements.append({"family": table, "version_id": row["id"], "decision": decision,
                    "warnings": [w for w in value["result"].get("warnings", []) if w["warning_id"] in decision["warning_ids"]]})
    audit = {"schema_version": VERSION, "week": week, "plan_revision": plan["version_id"],
        "knowledge_as_of": bundle["knowledge_as_of"], "status": plan["status"], "prescription": prescription,
        "current_prescription": current_prescription,
        "arithmetic": {"original_approved_m": plan["original_approved_m"], "current_approved_m": plan["active_approved_m"],
            "completed_m": plan["completed_m"], "known_completed_m": plan["known_completed_m"],
            "remaining_m": plan["remaining_m"], "allocated_m": plan["planned_remaining_m"], "overrun_m": plan["overrun_m"],
            "basis": "One half-up metre conversion per canonical run; canonical START week; strength and race separate."},
        "intended_adaptation": [s["purpose"] for s in prescription["sessions"]],
        "evidence_and_rule": prescription.get("proposal"), "sources": prescription["source_versions"],
        "snapshot": snapshot["header"], "snapshot_lineage": snapshot["result"]["lineage"],
        "warnings_and_alternatives": warnings, "approvals": current_prescription["approvals"],
        "acknowledgements": acknowledgements, "decisions": decisions,
        "original_computation": bundle["original_computation"], "closeout": closeout,
        "prospective_ledger": bundle["prospective_ledger"],
        "input_handlings": [json.loads(r["payload"]) for r in bundle["artifacts"]["planner_input_handlings"]],
        "preparation_receipts": [json.loads(r["payload"]) for r in bundle["input_delivery"]["preparation_receipts"]],
        "monitoring": {"plan_revision_count": len(bundle["plan_revisions"]),
            "conflict_revision_count": sum(json.loads(r["payload"])["status"] == "CONFLICT" for r in bundle["plan_revisions"]),
            "acknowledgement_count": len(acknowledgements),
            "flagged_session_spikes": sum("SPIKE" in w.get("code", "") or w.get("code") == "SESSION_DISTANCE_REVIEW" for w in warnings["allocation"]),
            "causal_benefit": "NOT_ESTABLISHED"},
        "evidence_status": {"software": "DETERMINISTIC_REPLAY_AVAILABLE", "personal_prediction": "NOT_VALIDATED",
            "physiological": "UNVALIDATED", "causal_benefit": "NOT_ESTABLISHED",
            "manual_garmin_comparison": "Runner reported ten comparisons passed on 26 November 2026; individual frozen snapshots retain their original labels."},
        "export_hash": bundle["export_hash"]}
    return audit


def replay(store, week, *, identity=None, as_of=None):
    started = perf_counter_ns()
    bundle = export(store, week, identity=identity, as_of=as_of)
    checks = []
    prior, previous_event = None, 0
    for row, event in zip(bundle["plan_revisions"], bundle["events"]):
        value = json.loads(row["payload"])
        links = row["previous_id"] == prior and event["previous_revision"] == prior and event["sequence"] == previous_event + 1
        event_id = digest({"week": week, "sequence": event["sequence"], "request_hash": event["request_hash"]})
        result = planner.replay(store, week, row["id"])
        result["family"] = "planner_revisions"
        if not links or event_id != event["id"] or digest({k:v for k,v in value.items() if k != "version_id"}) != row["id"]:
            result["status"] = "MISMATCH"
        checks.append(result)
        prior, previous_event = row["id"], event["sequence"]
    for table, module in MODULES.items():
        for row in bundle["artifacts"][table]:
            checks.append({"family": table, **module.replay(store, week, row["id"])})
    for row in bundle["artifacts"]["taper_versions"]:
        checks.append({"family": "taper_versions", **taper.replay(store, row["id"])})
    for snapshot in bundle["snapshots"]:
        checks.append({"family": "fm_snapshots", **fm_snapshots.load_snapshot(store, snapshot["header"]["id"], "replay")})
    for prediction in bundle["prospective_ledger"]["predictions"]:
        checks.append({"family": "fm_predictions", **forecast_validation.prediction_record(store, prediction["id"], replay=True)})
    previous_evaluation = {}
    for evaluation in bundle["prospective_ledger"]["evaluations"]:
        value = {k: v for k, v in evaluation.items() if k not in ("id", "prediction_id", "created_at", "previous_id")}
        key = wi.digest({"prediction_id": evaluation["prediction_id"], "decision": value})
        source = next(s for s in bundle["snapshots"] if s["header"]["id"] == evaluation["outcome_snapshot_id"])
        observation = next((o for o in source["inputs"]["observations"] if o["id"] == evaluation["outcome_observation_id"]), None)
        same = (key == evaluation["id"] and evaluation["previous_id"] == previous_evaluation.get(evaluation["prediction_id"])
                and observation is not None and forecast_validation.compact_observation(observation) == evaluation["outcome"]
                and observation["candidate"]["elapsed_coordinate_s"] == evaluation["observed_seconds"])
        if evaluation.get("revision_snapshot_id"):
            revision = next(s for s in bundle["snapshots"] if s["header"]["id"] == evaluation["revision_snapshot_id"])
            selected = next((a for a in revision["inputs"]["g5"]["workload"]["activities"]
                             if a["activity_id"] == evaluation["outcome"]["ref"]["activity_id"]), None)
            same = same and selected is not None and selected["selection"] == evaluation["selection_evidence"]
        checks.append({"family": "fm_evaluations", "version_id": evaluation["id"], "status": "IDENTICAL" if same else "MISMATCH",
                       "check": "FROZEN_DECISION_IDENTITY_CHAIN_AND_OUTCOME_SOURCE"})
        previous_evaluation[evaluation["prediction_id"]] = evaluation["id"]
    for family in ("planned_fueling_versions", "taper_policies", "planner_input_handlings"):
        for row in bundle["artifacts"][family]:
            record = json.loads(row["payload"])
            identity_hash = wi.digest if family == "planner_input_handlings" else digest
            checks.append({"family": family, "version_id": row["id"], "check": "FROZEN_RECORD_IDENTITY",
                "status": "IDENTICAL" if identity_hash({k: v for k, v in record.items() if k != "version_id"}) == row["id"] else "MISMATCH"})
    for row in bundle["input_delivery"]["preparation_receipts"]:
        record = json.loads(row["payload"])
        source = next(s for s in bundle["input_delivery"]["sources"] if s["id"] == row["source_id"])
        same = (wi.digest({"source": source["source"], "source_key": source["source_key"]}) == row["source_id"]
                and record["source_id"] == row["source_id"] and record["processed_at"] == row["processed_at"])
        review = record["goal_review"]
        if review:
            snapshot = next((s["result"] for s in bundle["snapshots"] if review["snapshot"] and s["header"]["id"] == review["snapshot"]["id"]), None)
            calculated = goal_forecast.calculate(review["goal"], snapshot, review["prediction"])
            same = same and all(review.get(k) == v for k, v in calculated.items())
        checks.append({"family": "preparation_receipts", "version_id": row["source_id"],
            "check": "FROZEN_SOURCE_RECEIPT_AND_OPTIONAL_GOAL_REVIEW", "status": "IDENTICAL" if same else "MISMATCH"})
    with store.history() as db:
        for family, records in bundle["original_computation"].items():
            for key, metadata in records.items():
                if metadata["status"] != "RECORDED":
                    continue
                column = "source_id" if family == "preparation_receipts" else "id"
                row = db.execute(f"SELECT * FROM {family} WHERE {column}=?", (key,)).fetchone()
                same = row is not None and audit_provenance.record_hash(dict(row)) == metadata["frozen_record_sha256"]
                checks.append({"family": family, "version_id": key, "check": "ORIGINAL_TRANSACTION_INTEGRITY",
                               "status": "IDENTICAL" if same else "MISMATCH"})
    statuses = {c["status"] for c in checks}
    return {"schema_version": VERSION, "plan_revision": bundle["plan_revision"], "knowledge_as_of": bundle["knowledge_as_of"],
        "status": "IDENTICAL" if statuses == {"IDENTICAL"} else "MISMATCH" if "MISMATCH" in statuses else "REQUIRES_RECORDED_CODE",
        "checks": checks, "export_hash": bundle["export_hash"],
        "replay_engine": {**audit_provenance.engine(), "elapsed_ns": perf_counter_ns() - started,
            "role": "CURRENT_RECONSTRUCTION_ONLY", "overwrites_original_provenance": False},
        "original_code_recording": "PARTLY_OR_NOT_RECORDED" if any(m["status"] == "NOT_RECORDED" for rows in bundle["original_computation"].values() for m in rows.values()) else "RECORDED"}
