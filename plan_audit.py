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
    clock = value.get("created_at", value.get("processed_at", value.get("decided_at", fallback)))
    return clock is not None and wi.stamp(clock) <= wi.stamp(cutoff)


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
        chain = [r for r in eligible if r["revision"] <= plan["revision"]]
        events = [dict(db.execute("SELECT * FROM planner_events WHERE id=?", (r["event_id"],)).fetchone()) for r in chain]
        artifacts = {}
        for table in (*MODULES, "planned_fueling_versions", "planner_input_handlings"):
            if not wi.table(db, table):
                artifacts[table] = []
                continue
            artifacts[table] = [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE week=? ORDER BY rowid", (week,))
                                if _known(_payload(r), horizon)]
        for table in ("taper_versions", "taper_policies"):
            artifacts[table] = [dict(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY rowid")
                if _known(_payload(r), horizon) and week in _payload(r).get("weeks", _payload(r).get("inputs", {}).get("weeks", []))] if wi.table(db, table) else []
        # Global taper candidates name their weeks in their frozen policy/results.
        if wi.table(db, "taper_versions"):
            artifacts["taper_versions"] = [dict(r) for r in db.execute("SELECT * FROM taper_versions ORDER BY rowid")
                if _known(_payload(r), horizon) and week in json.dumps(_payload(r))]
        source_ids = {s for r in artifacts["planner_input_handlings"] for s in _payload(r)["source_ids"]}
        receipts = [dict(r) for r in db.execute("SELECT * FROM planner_input_receipts WHERE week=?", (week,)) if r["source_id"] in source_ids] if wi.table(db, "planner_input_receipts") else []
        sources = [dict(db.execute("SELECT * FROM planner_input_sources WHERE id=?", (key,)).fetchone()) for key in sorted(source_ids)]
        _, _, first, last = availability.week_bounds(week)
        predictions = [_payload(r) for r in db.execute("SELECT payload FROM fm_predictions ORDER BY rowid")
            if _known(_payload(r), horizon) and first <= wi.stamp(_payload(r)["scheduled_start"]) < last] if wi.table(db, "fm_predictions") else []
        ids = {p["id"] for p in predictions}
        evaluations = [_payload(r) for r in db.execute("SELECT payload FROM fm_evaluations ORDER BY rowid")
            if _payload(r)["prediction_id"] in ids and _known(_payload(r), horizon)] if wi.table(db, "fm_evaluations") else []
        snapshot_ids = {json.loads(r["payload"])["snapshot_id"] for r in chain}
        snapshot_ids.update(p["snapshot_id"] for p in predictions)
        snapshot_ids.update(e["outcome_snapshot_id"] for e in evaluations)
        snapshots = []
        for key in sorted(snapshot_ids):
            row = fm_snapshots.get_row(db, key)
            snapshots.append({"header": fm_snapshots.header(row), "inputs": fitness.unpack(row["inputs"]),
                              "result": fitness.unpack(row["result"]), "changes": fitness.unpack(row["changes"])})
        provenance = {table: {r["id"]: audit_provenance.read(db, table, r["id"]) for r in rows}
                      for table, rows in {"planner_revisions": chain, **artifacts}.items()}
        provenance["fm_snapshots"] = {key: audit_provenance.read(db, "fm_snapshots", key) for key in sorted(snapshot_ids)}
    result = {"schema_version": VERSION, "week": week, "plan_revision": plan["version_id"],
        "knowledge_as_of": horizon, "mode": "FROZEN_VERSION" if identity else "AS_KNOWN_RECORDS",
        "plan_revisions": chain, "events": events, "artifacts": artifacts, "snapshots": snapshots,
        "input_delivery": {"sources": sources, "receipts": receipts},
        "prospective_ledger": {"predictions": predictions, "evaluations": evaluations,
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
    if closeout:
        prescription = next(json.loads(r["payload"]) for r in bundle["plan_revisions"] if r["id"] == closeout["prescription_revision"])
    snapshot = next(s for s in bundle["snapshots"] if s["header"]["id"] == plan["snapshot_id"])
    decisions = [{"event_id": r["id"], "sequence": r["sequence"], "received_at": r["received_at"],
                  "event": json.loads(r["payload"])} for r in bundle["events"]]
    warnings = {"uncertainty": prescription["uncertainty"], "conflict": prescription["conflict"],
                "allocation": (prescription.get("scheduling") or {}).get("result", {}).get("warnings", [])}
    audit = {"schema_version": VERSION, "week": week, "plan_revision": plan["version_id"],
        "knowledge_as_of": bundle["knowledge_as_of"], "status": plan["status"], "prescription": prescription,
        "arithmetic": {"original_approved_m": plan["original_approved_m"], "current_approved_m": plan["active_approved_m"],
            "completed_m": plan["completed_m"], "known_completed_m": plan["known_completed_m"],
            "remaining_m": plan["remaining_m"], "allocated_m": plan["planned_remaining_m"], "overrun_m": plan["overrun_m"],
            "basis": "One half-up metre conversion per canonical run; canonical START week; strength and race separate."},
        "intended_adaptation": [s["purpose"] for s in prescription["sessions"]],
        "evidence_and_rule": prescription.get("proposal"), "sources": prescription["source_versions"],
        "snapshot": snapshot["header"], "snapshot_lineage": snapshot["result"]["lineage"],
        "warnings_and_alternatives": warnings, "approvals": prescription["approvals"],
        "acknowledgements": prescription["acknowledgements"], "decisions": decisions,
        "original_computation": bundle["original_computation"], "closeout": closeout,
        "prospective_ledger": bundle["prospective_ledger"],
        "input_handlings": [json.loads(r["payload"]) for r in bundle["artifacts"]["planner_input_handlings"]],
        "monitoring": {"plan_revision_count": len(bundle["plan_revisions"]),
            "conflict_revision_count": sum(json.loads(r["payload"])["status"] == "CONFLICT" for r in bundle["plan_revisions"]),
            "acknowledgement_count": len(prescription["acknowledgements"]),
            "flagged_session_spikes": sum(w.get("code") == "SESSION_SPIKE" for w in warnings["allocation"]),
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
    statuses = {c["status"] for c in checks}
    return {"schema_version": VERSION, "plan_revision": bundle["plan_revision"], "knowledge_as_of": bundle["knowledge_as_of"],
        "status": "IDENTICAL" if statuses == {"IDENTICAL"} else "MISMATCH" if "MISMATCH" in statuses else "REQUIRES_RECORDED_CODE",
        "checks": checks, "export_hash": bundle["export_hash"],
        "replay_engine": {**audit_provenance.engine(), "elapsed_ns": perf_counter_ns() - started,
            "role": "CURRENT_RECONSTRUCTION_ONLY", "overwrites_original_provenance": False},
        "original_code_recording": "PARTLY_OR_NOT_RECORDED" if any(m["status"] == "NOT_RECORDED" for rows in bundle["original_computation"].values() for m in rows.values()) else "RECORDED"}
