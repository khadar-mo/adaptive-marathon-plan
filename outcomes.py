"""Explicit immutable week closeout. Absence is unreported, never a missed run."""
from copy import deepcopy
import json
from typing import Literal

from pydantic import Field, model_validator

import availability
from availability import digest, encoded
import fitness
import fm_snapshots
import planner
import planner_refresh
import planner_snapshot
import taper
import workload_inputs as wi

VERSION = "week-closeout-v1"
SCHEMA = """CREATE TABLE IF NOT EXISTS outcome_closeouts (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, revision INTEGER NOT NULL, previous_id TEXT,
 created_at TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL,
 payload TEXT NOT NULL, inputs TEXT NOT NULL, UNIQUE(week,revision))"""


class Entry(availability.Input):
    session_id: str = Field(min_length=1, max_length=100)
    plan_revision: planner.Hash | None = None
    outcome: Literal["COMPLETED", "SHORTENED", "MISSED", "UNREPORTED"]
    actual_activity_id: int | None = Field(None, ge=1, le=2**63 - 1)
    note: str | None = Field(None, max_length=8000)

    @model_validator(mode="after")
    def linked(self):
        if (self.outcome in ("COMPLETED", "SHORTENED")) != (self.actual_activity_id is not None):
            raise ValueError("Completed/shortened sessions require an actual link; missed/unreported sessions cannot have one.")
        return self


class Submission(planner.Event):
    expected_closeout: planner.Hash | None
    plan_revision: planner.Hash
    snapshot_id: planner.Hash
    entries: list[Entry] = Field(default_factory=list, max_length=70)
    note: str | None = Field(None, max_length=8000)
    confirm: Literal[True]


def current(db, week):
    row = db.execute("SELECT payload FROM outcome_closeouts WHERE week=? ORDER BY revision DESC LIMIT 1", (week,)).fetchone() if wi.table(db, "outcome_closeouts") else None
    return json.loads(row[0]) if row else None


def version(db, week, identity):
    row = db.execute("SELECT payload FROM outcome_closeouts WHERE week=? AND id=?", (week, identity)).fetchone() if wi.table(db, "outcome_closeouts") else None
    return json.loads(row[0]) if row else None


def evaluation_chronology(inputs, sessions):
    """Qualify only the exact effective target and reported session versions."""
    basis = inputs["chronology_basis"]
    approval = basis["effective_target_approval"]
    approved_at = approval.get("decided_at") if approval else None
    target_reasons = []
    if not approved_at:
        target_reasons.append("TARGET_APPROVAL_TIME_NOT_RECORDED")
    elif wi.stamp(approved_at) >= wi.stamp(inputs["accounting"]["start_utc"]):
        target_reasons.append("TARGET_NOT_APPROVED_BEFORE_WEEK")
    if basis["target_snapshot_kind"] != fm_snapshots.AS_KNOWN:
        target_reasons.append("TARGET_BASIS_NOT_AS_KNOWN")
    acquisitions = {}
    for actual in inputs["accounting"]["actuals"]:
        clocks = [s["first_source_evidence"]["known_at"] for s in actual["identity"]["sources"]
                  if s.get("first_source_evidence", {}).get("known_at")]
        acquired_at = min(clocks, key=wi.stamp) if clocks else None
        acquisitions[actual["activity_id"]] = acquired_at
        if not acquired_at:
            target_reasons.append("ACTUAL_ACQUISITION_NOT_RECORDED")
        elif approved_at and wi.stamp(approved_at) >= wi.stamp(acquired_at):
            target_reasons.append("TARGET_NOT_APPROVED_BEFORE_ACTUAL_ACQUISITION")
    rows = []
    for entry in sessions:
        session, actual = entry["prescription"], entry["actual"]
        issued_at = session.get("created_at")
        outcome_start = actual["start_utc"] if actual else (session.get("start") or {}).get("utc", inputs["accounting"]["start_utc"])
        reasons = []
        if not issued_at:
            reasons.append("SESSION_ISSUE_TIME_NOT_RECORDED")
        elif wi.stamp(issued_at) >= wi.stamp(outcome_start):
            reasons.append("SESSION_NOT_ISSUED_BEFORE_OUTCOME")
        if basis["session_snapshot_kinds"].get(session["snapshot_id"]) != fm_snapshots.AS_KNOWN:
            reasons.append("SESSION_BASIS_NOT_AS_KNOWN")
        acquired_at = acquisitions[actual["activity_id"]] if actual else None
        if actual and not acquired_at:
            reasons.append("ACTUAL_ACQUISITION_NOT_RECORDED")
        elif actual and issued_at and wi.stamp(issued_at) >= wi.stamp(acquired_at):
            reasons.append("SESSION_NOT_ISSUED_BEFORE_ACTUAL_ACQUISITION")
        rows.append({"session_version": entry["session_version"], "plan_revision": entry["plan_revision"],
            "issued_at": issued_at, "outcome_start": outcome_start, "first_recorded_acquisition": acquired_at,
            "status": "PROSPECTIVE" if not reasons else "RETROSPECTIVE_OR_UNESTABLISHED", "reasons": reasons})
    target = {"approval": approval, "snapshot_kind": basis["target_snapshot_kind"],
        "status": "PROSPECTIVE" if not target_reasons else "RETROSPECTIVE_OR_UNESTABLISHED",
        "reasons": sorted(set(target_reasons))}
    return {"schema_version": "outcome-chronology-v1", "effective_target": target, "sessions": rows,
        "wholly_prospective": not target_reasons and all(not r["reasons"] for r in rows),
        "basis": "Original effective target approval and session issue clocks, before outcomes and recorded acquisition; unchanged refreshes do not issue a new prescription."}


def calculate(inputs, submitted, previous, at):
    plan, account = inputs["prescription"], inputs["accounting"]
    authority = inputs["closing_prescription"]
    submitted = Submission.model_validate(submitted).model_dump(mode="json")
    entries = {(e["plan_revision"] or plan["version_id"], e["session_id"]): e for e in submitted["entries"]}
    prescribed = {(p["version_id"], s["session_id"]): s for p in inputs["prescriptions"] for s in p["sessions"]}
    if len(entries) != len(submitted["entries"]) or set(entries) - prescribed.keys():
        raise ValueError("Each entry must identify one unique session in an exact prescribed revision of this week.")
    explicit_versions = {prescribed[key]["version_id"]: key for key in entries}
    if len(explicit_versions) != len(entries):
        raise ValueError("Submit one outcome per unchanged session version, even when it appears in several plan revisions.")
    actuals = {member: a for a in account["actuals"] for member in a["identity"]["member_ids"]}
    used, sessions = set(), []
    keys = [explicit_versions.get(s["version_id"], (plan["version_id"], s["session_id"])) for s in plan["sessions"]]
    seen_versions = {prescribed[key]["version_id"] for key in keys}
    keys += [key for key in entries if prescribed[key]["version_id"] not in seen_versions]
    for anchor, session_id in keys:
        session = prescribed[anchor, session_id]
        entry = entries.get((anchor, session_id), {"session_id": session_id, "outcome": "UNREPORTED", "actual_activity_id": None, "note": None})
        actual = actuals.get(entry["actual_activity_id"])
        if entry["actual_activity_id"] is not None:
            if actual is None:
                raise ValueError("Link only an accepted training run in this snapshot and canonical START week; cross-week links are unsupported.")
            tokens = set(actual["workout_tokens"])
            if used.intersection(tokens):
                raise ValueError("One canonical workout cannot complete multiple planned sessions.")
            used.update(tokens)
            distance = actual["distance_m"]
            if distance is None:
                raise ValueError("An unknown measured distance cannot establish completed/shortened distance; leave the session unreported.")
            if (entry["outcome"] == "SHORTENED") != (distance < session["distance_m"]):
                raise ValueError("A shorter actual must be recorded as SHORTENED; COMPLETED requires at least the prescribed distance.")
        if session.get("actual_activity_id") is not None and (actual is None or session["actual_activity_id"] not in actual["identity"]["member_ids"]):
            raise ValueError("Retain the prescription's existing immutable actual link.")
        sessions.append({**entry, "week": plan["week"], "plan_revision": anchor,
            "requested_actual_activity_id": entry["actual_activity_id"],
            "actual_activity_id": actual["activity_id"] if actual else None,
            "identity_basis": "SELECTED_SNAPSHOT_IDENTITY_GROUP" if actual else None,
            "session_version": session["version_id"], "prescription": session,
            "actual": actual, "actual_m": actual["distance_m"] if actual else None,
            "snapshot_id": inputs["snapshot"]["header"]["id"], "linked_at": at,
            "actor": submitted["actor"], "reason": submitted["reason"]})
    completed = account["completed_m"]
    target = authority["active_approved_m"]
    chronology = evaluation_chronology(inputs, sessions) if "chronology_basis" in inputs else None
    prospective = chronology["wholly_prospective"] if chronology else inputs["prospective"]
    record = {"schema_version": VERSION, "week": plan["week"], "revision": previous["revision"] + 1 if previous else 1,
        "previous_id": previous["version_id"] if previous else None, "created_at": at, "submitted": submitted,
        "prescription_revision": plan["version_id"], "current_prescription_revision": authority["version_id"],
        "original_approved_m": authority["original_approved_m"],
        "active_approved_m": target, "snapshot_id": inputs["snapshot"]["header"]["id"],
        "snapshot": {k: inputs["snapshot"][k] for k in ("header", "adapter_version", "lineage", "configuration", "validation", "freshness")},
        "sessions": sessions, "accounting": account, "completed_m": completed,
        "known_completed_m": account["known_completed_m"],
        "shortfall_m": max(0, target - completed) if completed is not None else None,
        "overrun_m": max(0, completed - target) if completed is not None else None,
        "adherence": {"distance_fraction": {"numerator": completed, "denominator": target} if completed is not None and target else None,
            "session_counts": {kind: sum(s["outcome"] == kind for s in sessions) for kind in ("COMPLETED", "SHORTENED", "MISSED", "UNREPORTED")},
            "unlinked_actual_ids": [a["activity_id"] for a in account["actuals"] if not used.intersection(a["workout_tokens"])],
            "absence_is_missed": False},
        "feedback": inputs["feedback"], "benchmarks": inputs["benchmarks"],
        "strength": inputs["strength"], "race_actuals": account.get("race_actuals", []),
        "evaluation": {"kind": "PROSPECTIVE_OBSERVATION" if prospective else "RETROSPECTIVE_RECONSTRUCTION",
            **({"chronology": chronology} if chronology else {}),
            "personal_prediction_validity": "NOT_VALIDATED", "causal_benefit": "NOT_ESTABLISHED",
            "limitation": "Completion and reported changes do not establish that the prescription caused benefit."},
        "input_hash": digest(inputs)}
    return {**record, "version_id": digest(record)}


def close_plan(prior, closeout, event_id, at):
    record = deepcopy(prior)
    record.pop("version_id")
    record.update(revision=prior["revision"] + 1, previous_revision_id=prior["version_id"], event_id=event_id,
        created_at=at, status="COMPLETED", activation_status="CLOSED", closeout_id=closeout["version_id"],
        mode="IMMUTABLE_CLOSEOUT", snapshot_id=closeout["snapshot_id"], snapshot=closeout["snapshot"], accounting=closeout["accounting"],
        completed_m=closeout["completed_m"], known_completed_m=closeout["known_completed_m"],
        remaining_m=closeout["shortfall_m"], planned_remaining_m=0, overrun_m=closeout["overrun_m"],
        decision={"action": "CORRECT_CLOSEOUT" if closeout["previous_id"] else "CLOSE_WEEK",
            "actor": closeout["submitted"]["actor"], "reason": closeout["submitted"]["reason"],
            "decided_at": at, "result": "COMPLETED", "closeout_id": closeout["version_id"]})
    record["candidate_output_hash"] = digest({"prescription": closeout["prescription_revision"], "closeout": closeout["version_id"]})
    record["version_id"] = digest(record)
    return record


def save(store, week, raw):
    availability.week_bounds(week)
    event = Submission.model_validate(raw)
    submitted = event.model_dump(mode="json")
    request_hash = digest({"week": week, "submitted": submitted})
    with store.connect(write=True, create=True) as db:
        db.execute(SCHEMA)
        replay = db.execute("SELECT request_hash,payload FROM outcome_closeouts WHERE request_id=?", (event.request_id,)).fetchone()
        if replay:
            if replay[0] != request_hash:
                raise planner.Conflict("This request ID already records different closeout content.")
            return {"record": json.loads(replay[1]), "replayed": True}
        if wi.table(db, "planner_events") and db.execute("SELECT 1 FROM planner_events WHERE request_id=?", (event.request_id,)).fetchone():
            raise planner.Conflict("This request ID already belongs to another planner event.")
        prior, previous = planner.current(db, week), current(db, week)
        if not prior or prior["version_id"] != event.expected_revision or event.expected_closeout != (previous["version_id"] if previous else None):
            raise planner.Conflict("The plan or closeout changed. Reload before recording this outcome.")
        anchor = previous["prescription_revision"] if previous else event.plan_revision
        if event.plan_revision != anchor:
            raise planner.Conflict("A correction must retain the original closeout's selected prescription.")
        plan = planner.version(db, week, anchor)
        if not plan or plan["status"] == "COMPLETED":
            raise planner.Conflict("Select an exact nonclosed prescription from this week; current approval authority remains separate.")
        authority = planner.version(db, week, previous["current_prescription_revision"]) if previous else prior
        if plan["active_approved_m"] is None or authority["active_approved_m"] is None:
            raise ValueError("Closeout requires an explicitly approved weekly target.")
        prescriptions = [plan]
        for identity in dict.fromkeys(e.plan_revision for e in event.entries if e.plan_revision and e.plan_revision != anchor):
            selected = planner.version(db, week, identity)
            if not selected or selected["status"] == "COMPLETED" or selected["active_approved_m"] is None or selected["revision"] > authority["revision"]:
                raise planner.Conflict("Session references must be approved prescriptions from this same week before closeout.")
            prescriptions.append(selected)
        at = wi.utc(availability.now())
        snapshot = planner_snapshot.accepted(db, event.snapshot_id, at)
        account = taper.race_accounting(db, snapshot, week, at)
        if account["week_state"] != "CLOSED":
            raise ValueError("Close a week only after its end with an end-of-week or later snapshot.")
        if previous:
            old_inputs = json.loads(db.execute("SELECT inputs FROM outcome_closeouts WHERE id=?", (previous["version_id"],)).fetchone()[0])
            for clock in ("event_cutoff", "knowledge_cutoff", "created_at"):
                if wi.stamp(snapshot["header"][clock]) < wi.stamp(old_inputs["snapshot"]["header"][clock]):
                    raise ValueError("A closeout correction cannot rewind the recorded evidence cutoffs.")
        bundle = fitness.unpack(fm_snapshots.get_row(db, event.snapshot_id)["inputs"])
        contexts = planner_refresh.context_for_week(bundle["g5"]["context_records"], snapshot["planner"]["actuals"], week)
        _, _, start, _ = availability.week_bounds(week)
        approval = authority["approvals"][-1] if authority["approvals"] else None
        approval_row = db.execute("SELECT payload FROM planner_revisions WHERE event_id=?", (approval["event_id"],)).fetchone() if approval else None
        target_kind = json.loads(approval_row[0])["snapshot"]["header"]["kind"] if approval_row else None
        session_snapshots = {s["snapshot_id"] for p in prescriptions for s in p["sessions"]}
        inputs = {"prescription": plan, "closing_prescription": authority, "prescriptions": prescriptions,
            "snapshot": snapshot, "accounting": account,
            "feedback": [r for r in contexts if r["kind"] != "strength"],
            "strength": [r for r in contexts if r["kind"] == "strength"],
            "benchmarks": [o for o in bundle["observations"] if o["ref"]["activity_id"] in {a["activity_id"] for a in account["actuals"] + account.get("race_actuals", [])}],
            "chronology_basis": {"effective_target_approval": approval, "target_snapshot_kind": target_kind,
                "session_snapshot_kinds": {key: fm_snapshots.get_row(db, key)["kind"] for key in sorted(session_snapshots)}},
            "prospective": wi.stamp(plan["created_at"]) < start and plan["snapshot"]["header"]["kind"] == fm_snapshots.AS_KNOWN}
        record = calculate(inputs, submitted, previous, at)
        sequence = prior["revision"] + 1
        event_id = digest({"week": week, "sequence": sequence, "request_hash": request_hash})
        closed = close_plan(prior, record, event_id, at)
        frozen = json.loads(db.execute("SELECT inputs FROM planner_revisions WHERE id=?", (prior["version_id"],)).fetchone()[0])
        frozen["closeout"] = record
        db.execute("INSERT INTO outcome_closeouts VALUES (?,?,?,?,?,?,?,?,?)", (record["version_id"], week, record["revision"], record["previous_id"], at, event.request_id, request_hash, encoded(record), encoded(inputs)))
        db.execute("INSERT INTO planner_events VALUES (?,?,?,?,?,?,?,?)", (event_id, week, sequence, event.request_id, request_hash, at,
            prior["version_id"], encoded({"action": "CLOSE_WEEK", **submitted})))
        db.execute("INSERT INTO planner_revisions VALUES (?,?,?,?,?,?,?)", (closed["version_id"], week, sequence, prior["version_id"], event_id, encoded(closed), encoded(frozen)))
        return {"record": record, "planner_revision": closed, "replayed": False}


def read(store, week, identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            record = version(db, week, identity)
            if not record:
                raise KeyError("Closeout not found in this week.")
            return record
        return {"current": current(db, week), "versions": [dict(r) for r in db.execute("SELECT id,revision,previous_id,created_at FROM outcome_closeouts WHERE week=? ORDER BY revision DESC", (week,))] if wi.table(db, "outcome_closeouts") else []}


def replay(store, week, identity):
    with store.history() as db:
        record = version(db, week, identity)
        if not record:
            raise KeyError("Closeout not found in this week.")
        inputs = json.loads(db.execute("SELECT inputs FROM outcome_closeouts WHERE id=?", (identity,)).fetchone()[0])
        previous = version(db, week, record["previous_id"]) if record["previous_id"] else None
        same = calculate(inputs, record["submitted"], previous, record["created_at"]) == record
    return {"version_id": identity, "status": "IDENTICAL" if same else "MISMATCH"}
