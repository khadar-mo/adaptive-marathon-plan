"""Original computation provenance, committed atomically outside deterministic hashes.

The clock measures the enclosing write transaction, including its calculations.
Several artifacts from one transaction share this clock; it is not a per-solver
benchmark. Existing artifacts are never backfilled with today's code or duration.
"""
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter_ns

import availability
import workload_inputs as wi

TABLES = ("planner_revisions", "baseline_proposals", "progression_policies", "progression_grants",
          "progression_proposals", "workout_candidate_versions", "scheduling_versions", "recovery_versions",
          "taper_policies", "taper_versions", "preparation_receipts", "planned_fueling_versions",
          "planner_input_handlings", "outcome_closeouts", "fm_snapshots", "fm_predictions", "fm_evaluations")
SCHEMA = """CREATE TABLE IF NOT EXISTS computation_provenance (
 family TEXT NOT NULL, artifact_id TEXT NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(family,artifact_id))"""


def engine():
    root = Path(__file__).parent
    manifest = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(root.glob("*.py"))}
    return {"code_sha256": availability.digest(manifest), "source_manifest": manifest,
            "scope": "APPLICATION_PYTHON_SOURCES"}


def record_hash(row):
    return availability.digest({k: {"bytes_sha256": sha256(v).hexdigest()} if isinstance(v, bytes) else v for k, v in row.items()})


def begin(db):
    return ({table: db.execute(f"SELECT coalesce(max(rowid),0) FROM {table}").fetchone()[0]
             if wi.table(db, table) else 0 for table in TABLES}, perf_counter_ns(), availability.now())


def finish(db, start):
    before, tick, at = start
    elapsed = perf_counter_ns() - tick
    new = [(table, dict(row)) for table in TABLES if wi.table(db, table)
           for row in db.execute(f"SELECT * FROM {table} WHERE rowid>? ORDER BY rowid", (before[table],))]
    if not new:
        return
    db.execute(SCHEMA)
    code = engine()
    frontier = {table: db.execute(f"SELECT coalesce(max(rowid),0) FROM {table}").fetchone()[0]
                if wi.table(db, table) else 0 for table in TABLES}
    transaction_id = availability.digest({"started_at": at, "artifacts": [(t, r.get("id", r.get("source_id"))) for t, r in new]})
    for table, row in new:
        value = {"status": "RECORDED", "schema_version": "computation-provenance-v1", **code,
                 "transaction_id": transaction_id, "started_at": at, "completed_at": availability.now(),
                 "elapsed_ns": elapsed, "timing_scope": "ENCLOSING_COMPUTATION_AND_WRITE_TRANSACTION",
                 "timing_is_candidate_hash_input": False,
                 "recorded_artifact_frontier": frontier,
                 "frozen_record_sha256": record_hash(row),
                 "configuration_and_inputs": "See the exact frozen artifact and inputs in the export."}
        db.execute("INSERT INTO computation_provenance VALUES (?,?,?)",
                   (table, row.get("id", row.get("source_id")), availability.encoded(value)))


def read(db, family, identity):
    row = db.execute("SELECT payload FROM computation_provenance WHERE family=? AND artifact_id=?",
                     (family, identity)).fetchone() if wi.table(db, "computation_provenance") else None
    return json.loads(row[0]) if row else {"status": "NOT_RECORDED", "code_sha256": None,
        "elapsed_ns": None, "reason": "Original code hash and runtime duration were not recorded; no reconstruction is substituted."}
