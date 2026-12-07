"""Versioned taper references, separate target consent and race accounting."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
import json
from typing import Literal

from pydantic import Field, field_serializer, model_validator

import availability
from availability import Input, digest, encoded
import planner
import planner_snapshot
import progression
import readiness
import runner_settings
import workout_candidates as wc
import workout_templates as wt
import workload_inputs as wi

VERSION = "taper-preparation-v2"
LEGACY_VERSION = "taper-preparation-v1"
QUALIFICATION = "approved-build-completion-v1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS taper_policies (
 id TEXT PRIMARY KEY, revision INTEGER NOT NULL UNIQUE, created_at TEXT NOT NULL,
 request_id TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS taper_versions (
 id TEXT PRIMARY KEY, revision INTEGER NOT NULL UNIQUE, created_at TEXT NOT NULL,
 request_id TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL, payload TEXT NOT NULL, inputs TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preparation_receipts (
 source_id TEXT PRIMARY KEY, processed_at TEXT NOT NULL, payload TEXT NOT NULL
);
"""


class Configuration(Input):
    reductions: list[wt.Quantity] = Field(default_factory=lambda: [Decimal("0.25"), Decimal("0.40"), Decimal("0.50")], min_length=2, max_length=3)
    completion_fraction: wt.Quantity | None = None
    allow_retrospective_approvals: bool = False
    readiness_policy_version: str = Field(default=readiness.DEFAULT_POLICY, min_length=1, max_length=120)

    @field_serializer("reductions")
    def exact_reductions(self, values):
        return [format(v, "f") for v in values]

    @field_serializer("completion_fraction")
    def exact_completion(self, value):
        return format(value, "f") if value is not None else None

    @model_validator(mode="after")
    def coherent(self):
        if any(r >= 1 for r in self.reductions) or self.reductions != sorted(self.reductions):
            raise ValueError("Use two or three nondecreasing reductions between zero (inclusive) and one (exclusive).")
        if self.completion_fraction is not None and not 0 < self.completion_fraction <= 1:
            raise ValueError("Substantial completion must be an explicit fraction above zero and at most one.")
        return self


class Policy(planner.Event):
    config: Configuration
    race_activity_id: int | None = Field(None, ge=1, le=2**63 - 1)
    race_snapshot_id: planner.Hash | None = None
    note: str = Field(default="", max_length=8000)

    @model_validator(mode="after")
    def paired(self):
        if (self.race_activity_id is None) != (self.race_snapshot_id is None):
            raise ValueError("A completed marathon link needs both its activity and frozen snapshot.")
        return self


class Prepare(planner.Event):
    policy_version: planner.Hash
    snapshot_id: planner.Hash
    expected_plans: dict[str, planner.Hash | None] = Field(max_length=3)
    note: str = Field(default="", max_length=8000)


class Approval(planner.Event):
    expected_taper: planner.Hash
    candidate_id: planner.Hash
    warning_ids: list[planner.Hash] = Field(max_length=30)
    confirm: Literal[True]


def initialize(db):
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def saved(db, table, identity=None):
    if table not in ("taper_policies", "taper_versions"):
        raise ValueError("Unknown taper ledger.")
    if not wi.table(db, table):
        return None
    row = db.execute(f"SELECT payload FROM {table} WHERE id=?" if identity else
                     f"SELECT payload FROM {table} ORDER BY revision DESC LIMIT 1", (identity,) if identity else ()).fetchone()
    return json.loads(row[0]) if row else None


def current(db):
    return saved(db, "taper_versions")


def policy(db, identity=None):
    return saved(db, "taper_policies", identity)


def repeat(db, table, request_id, request_hash):
    row = db.execute(f"SELECT request_hash,payload FROM {table} WHERE request_id=?", (request_id,)).fetchone()
    if row:
        if row[0] != request_hash:
            raise planner.Conflict("This request ID already records a different taper decision.")
        return {"record": json.loads(row[1]), "replayed": True}


def taper_weeks(goal, reductions):
    race = availability.calendar_day(goal["race_local_date"])
    final = race - timedelta(days=race.weekday())
    return [(final - timedelta(weeks=i)).isoformat() for i in reversed(range(len(reductions)))]


def save_policy(store, raw):
    event = Policy.model_validate(raw)
    submitted = event.model_dump(mode="json")
    request_hash = digest(submitted)
    with store.connect(create=True, write=True) as db:
        initialize(db)
        prior = repeat(db, "taper_policies", event.request_id, request_hash)
        if prior:
            return prior
        old = policy(db)
        if event.expected_revision != (old["version_id"] if old else None):
            raise planner.Conflict("The taper policy changed. Reload its current revision.")
        at = availability.now()
        readiness.policy(db, event.config.readiness_policy_version)
        goal = runner_settings.read_record(db, "goal", as_of=at)
        link = None
        if event.race_activity_id is not None:
            snapshot = planner_snapshot.accepted(db, event.race_snapshot_id, at)
            account = planner_snapshot.week_accounting(snapshot, taper_weeks(goal, submitted["config"]["reductions"])[-1])
            actual = next((a for a in account["actuals"] if a["activity_id"] == event.race_activity_id), None)
            if not actual or actual["local_date"] != goal["race_local_date"] or actual["distance_m"] is None:
                raise ValueError("Link a completed, measured running activity on the race's London date in this snapshot.")
            link = {"snapshot_id": event.race_snapshot_id, "activity_id": actual["activity_id"],
                    "canonical_version_id": actual["canonical_version_id"], "source_version_id": actual["source_version_id"],
                    "workout_tokens": actual["workout_tokens"], "identity": actual["identity"],
                    "actual_distance_m": actual["distance_m"], "source_distance_m": actual["source_distance_m"],
                    "start_utc": actual["start_utc"], "end_utc": actual["end_utc"], "linked_at": at}
        record = {"schema_version": VERSION, "qualification_version": QUALIFICATION,
                  "revision": old["revision"] + 1 if old else 1, "previous_id": old["version_id"] if old else None,
                  "created_at": at, "submitted": submitted, "config": submitted["config"], "goal": goal,
                  "weeks": taper_weeks(goal, event.config.reductions), "race_link": link,
                  "race_event": {"session_id": "marathon-" + goal["race_local_date"], "local_date": goal["race_local_date"],
                                 "nominal_distance_m": 42195, "training_metres": 0, "actual_link": link},
                  "evidence_status": "PROVISIONAL", "authority": "CONFIGURATION_ONLY_NO_TARGET_APPROVAL",
                  "limitations": "The curve and substantial-completion threshold are explicit policy, not a personally optimal dose. No pre-taper overload is mandated."}
        record["version_id"] = digest(record)
        db.execute("INSERT INTO taper_policies VALUES (?,?,?,?,?,?)", (record["version_id"], record["revision"], at,
                   event.request_id, request_hash, encoded(record)))
    return {"record": record, "replayed": False}


def race_accounting(db, snapshot, week, at):
    """Preserve canonical totals; only an explicit exact source link excludes a race."""
    account = planner_snapshot.week_accounting(snapshot, week)
    selected = policy(db)
    if not selected or week != selected["weeks"][-1] or wi.stamp(selected["created_at"]) > wi.stamp(at):
        return account
    link = selected["race_link"]
    excluded = []
    state = "UNLINKED"
    if link:
        excluded = [a for a in account["actuals"] if a["activity_id"] == link["activity_id"]
                    and a["canonical_version_id"] == link["canonical_version_id"]
                    and a["source_version_id"] == link["source_version_id"]
                    and a["workout_tokens"] == link["workout_tokens"]]
        state = "LINKED" if len(excluded) == 1 else "LINK_REVIEW_REQUIRED"
    training = [a for a in account["actuals"] if a not in excluded]
    removed = sum(a["distance_m"] for a in excluded)
    return {**account, "canonical_completed_m": account["completed_m"], "canonical_known_completed_m": account["known_completed_m"],
            "known_completed_m": account["known_completed_m"] - removed,
            "completed_m": account["completed_m"] - removed if account["completed_m"] is not None else None,
            "actuals": training, "race_actuals": excluded,
            "race_accounting": {"version": VERSION, "policy_version": selected["version_id"],
                                "event": selected["race_event"], "status": state, "excluded_actual_m": removed,
                                "basis": "Explicit activity + canonical/source revision + frozen identity; current redirects are not proof."}}


def approved_builds(db, snapshot, start_week, cfg):
    rows = []
    threshold = Fraction(cfg["completion_fraction"]) if cfg["completion_fraction"] is not None else None
    for plan in progression.approved_history(db, start_week):
        account = planner_snapshot.week_accounting(snapshot, plan["week"])
        choices = wc.current(db, plan["week"])
        source = planner.version(db, plan["week"], choices["plan_revision_id"]) if choices else None
        approval = plan["approvals"][-1] if plan["approvals"] else None
        phase = choices["submitted"]["phase"] if choices else None
        same_target = bool(source and approval and source["approvals"] and
                           source["approvals"][-1]["approval_id"] == approval["approval_id"])
        begin = availability.week_bounds(plan["week"])[2]
        retrospective = bool(approval and wi.stamp(approval["decided_at"]) > begin)
        reasons = []
        if phase != "BUILD" or not same_target:
            reasons.append("BUILD_PHASE_AND_APPROVED_TARGET_NOT_LINKED")
        if plan.get("taper_lineage"):
            reasons.append("TAPER_WEEK_NOT_BUILD")
        if not account["closed_week_complete"]:
            reasons.append("COMPLETION_CENSUS_INCOMPLETE_OR_WEEK_OPEN")
        if plan["active_approved_m"] <= 0:
            reasons.append("POSITIVE_APPROVED_TARGET_REQUIRED")
        ratio = Fraction(account["completed_m"], plan["active_approved_m"]) if account["completed_m"] is not None and plan["active_approved_m"] > 0 else None
        if threshold is None:
            reasons.append("COMPLETION_POLICY_UNCONFIGURED")
        elif ratio is None or ratio < threshold:
            reasons.append("SUBSTANTIAL_COMPLETION_NOT_MET")
        if retrospective and not cfg["allow_retrospective_approvals"]:
            reasons.append("RETROSPECTIVE_APPROVAL_NOT_ALLOWED")
        rows.append({"week": plan["week"], "approved_m": plan["active_approved_m"], "approved_revision": source["version_id"] if same_target else plan["version_id"],
                     "approval": approval, "phase": phase, "phase_version": choices["version_id"] if choices else None,
                     "retrospective_approval": retrospective, "accounting": account,
                     "completion_ratio": progression.rational(ratio), "eligible": not reasons, "reasons": reasons})
    return rows


def reference(rows, cfg):
    selected = [row for row in rows if row["eligible"]][:3]
    metres = sorted(r["approved_m"] for r in selected)[1] if len(selected) == 3 else None
    targets = [progression.exact_round((1 - Fraction(r)) * metres) for r in cfg["reductions"]] if metres is not None else []
    return {"status": "REFERENCE_AVAILABLE" if metres is not None else "REVIEW", "reference_m": metres,
            "selected": selected, "evaluated": rows, "targets_m": targets,
            "qualification_version": QUALIFICATION, "qualification": cfg,
            "rounding": "Exact rational product, ROUND_HALF_UP to 100 metres; median of the latest three eligible approved targets.",
            "interpretation": "Retrospectively recorded approval is labelled when explicitly permitted; it is not a prospective prescription or validation outcome."}


def collect(db, event, at, ingress_active=False):
    chosen = policy(db, event.policy_version)
    if not chosen or policy(db)["version_id"] != event.policy_version:
        raise planner.Conflict("Prepare from the current exact taper policy.")
    goal = runner_settings.read_record(db, "goal", as_of=at)
    weeks = taper_weeks(goal, chosen["config"]["reductions"])
    if set(event.expected_plans) != set(weeks):
        raise ValueError("Supply the current revision (or null) for every week in this taper.")
    plans = {week: planner.current(db, week) for week in weeks}
    if any(event.expected_plans[week] != (plan["version_id"] if plan else None) for week, plan in plans.items()):
        raise planner.Conflict("A weekly plan changed before this taper review. Reload the current weeks.")
    context_event = progression.Prepare(request_id="taper-input-check", expected_revision=None, expected_progression=None,
        policy_version=event.policy_version, actor=event.actor, reason=event.reason, snapshot_id=event.snapshot_id,
        readiness_policy_version=chosen["config"]["readiness_policy_version"])
    week_inputs = {}
    for week in weeks:
        facts = planner.context(db, week, context_event, at)
        week_inputs[week] = {
            "input_authority": progression.input_authority(db, week, context_event, at, facts, ingress_active),
            "readiness": readiness.evaluate_in_db(db, readiness.Request(snapshot_id=event.snapshot_id,
                policy_version=chosen["config"]["readiness_policy_version"], scope=readiness.Scope(week=week)))}
    builds = approved_builds(db, facts["snapshot"], weeks[0], chosen["config"])
    authorities = [value["input_authority"] for value in week_inputs.values()]
    authority = {"version": "taper-all-weeks-authority-v1", "eligible": all(p["eligible"] for p in authorities),
                 "state": next((p["state"] for p in authorities if not p["eligible"]), "CURRENT")}
    return {"version": VERSION, "policy": chosen, "goal": goal, "weeks": weeks, "plans": plans,
            "snapshot": facts["snapshot"], "reference": reference(builds, chosen["config"]),
            "input_authority": authority, "week_inputs": week_inputs, "decision_time": at}


def material(inputs):
    ref = inputs["reference"]
    builds = [{k: row[k] for k in ("week", "approved_m", "approval", "phase", "phase_version", "retrospective_approval", "completion_ratio", "eligible", "reasons")}
              | {"actuals": [{k:v for k,v in a.items() if k!="source_url"} for a in row["accounting"]["actuals"]], "complete": row["accounting"]["closed_week_complete"],
                 "coverage": row["accounting"]["coverage"], "processing": row["accounting"]["processing"]} for row in ref["evaluated"]]
    base = {"policy": inputs["policy"]["version_id"], "goal": inputs["goal"]["version_id"], "builds": builds}
    if inputs["version"] == LEGACY_VERSION:
        # Saved v1 records remain reproducible; only new v2 decisions use all
        # taper weeks. This branch never evaluates current evidence or consents.
        return {**base, "current_input_hash": inputs["input_authority"].get("current_input_hash"),
                "input_state": inputs["input_authority"]["state"], "readiness": inputs["readiness"]["state"]}
    return {**base, "version": VERSION, "week_inputs": {
        week: {"authority": {key: value["input_authority"].get(key) for key in ("eligible", "state", "selected_input_hash", "current_input_hash")},
               "selected_readiness": value["readiness"]["state"],
               "current_readiness": (value["input_authority"]["current_readiness"] or value["readiness"])["state"]}
        for week, value in inputs["week_inputs"].items()}}


def calculate(inputs):
    reference_value = inputs["reference"]
    reasons = []
    if reference_value["reference_m"] is None:
        reasons.append("THREE_QUALIFYING_BUILD_WEEKS_REQUIRED")
    if not inputs["input_authority"]["eligible"]:
        reasons.append(inputs["input_authority"]["state"])
    warnings = [{"code": "PROVISIONAL_TAPER_POLICY", "explanation": "This curve and completion definition are explicit provisional choices, not an individually optimal taper."},
                {"code": "SEPARATE_SCHEDULE_REVIEW", "explanation": "Target consent does not approve a workout allocation. Preserve supported intensity in shorter explicit templates; changes to quality or session count remain visible and separately reviewed."}]
    by_week = {}
    if inputs["version"] == LEGACY_VERSION:
        readiness_state = inputs["readiness"]["state"]
        if readiness_state != "ORDINARY":
            warnings.append({"code": "READINESS_REVIEW", "explanation": "Readiness is " + readiness_state + "; accepting taper distance does not clear pain, illness or missing evidence."})
    else:
        for week, value in inputs["week_inputs"].items():
            authority = value["input_authority"]
            current = authority["current_readiness"] or value["readiness"]
            by_week[week] = {"selected": value["readiness"], "current": current, "input_authority": authority}
            if current["state"] != "ORDINARY":
                warnings.append({"code": "READINESS_REVIEW", "week": week,
                    "explanation": "Week " + week + " readiness is " + current["state"] + "; accepting taper distance does not clear pain, illness or missing evidence."})
        states = {v["current"]["state"] for v in by_week.values()}
        readiness_state = next(iter(states)) if len(states) == 1 else "REVIEW_BY_WEEK"
    key = digest(material(inputs))
    warnings = [{**w, "warning_id": digest({"material": key, **w})} for w in warnings]
    result = {"status": "REVIEW" if reasons else "PENDING_APPROVAL", "reference": reference_value,
            "reasons": reasons, "warnings": warnings, "weeks": [], "goal_version": inputs["goal"]["version_id"],
            "race_event": inputs["policy"]["race_event"], "readiness": readiness_state,
            "limits": "No pre-taper overload or fueling dose is generated. Exact approved targets remain until explicit consent."}
    if inputs["version"] != LEGACY_VERSION:
        result["readiness_by_week"] = by_week
    return result


def append(db, prior, submitted, inputs, result, at, operation, decision=None):
    record = {"schema_version": VERSION, "revision": prior["revision"] + 1 if prior else 1,
              "previous_id": prior["version_id"] if prior else None, "created_at": at, "operation": operation,
              "submitted": submitted, "policy_version": inputs["policy"]["version_id"], "snapshot_id": inputs["snapshot"]["header"]["id"],
              "goal_version": inputs["goal"]["version_id"], "input_hash": digest(inputs), "material_hash": digest(material(inputs)),
              "calculation_hash": digest(calculate(inputs)), "result": result, "decision": decision}
    record["version_id"] = digest(record)
    db.execute("INSERT INTO taper_versions VALUES (?,?,?,?,?,?,?)", (record["version_id"], record["revision"], at,
               submitted["request_id"], digest({"operation": operation, "submitted": submitted}), encoded(record), encoded(inputs)))
    return {"record": record, "replayed": False}


def prepare_in_db(db, raw, *, at=None, ingress_active=False, automatic=False):
    initialize(db)
    event = Prepare.model_validate(raw)
    submitted = event.model_dump(mode="json")
    operation = "AUTOMATIC_REVIEW" if automatic else "PREPARE_TAPER"
    repeated = repeat(db, "taper_versions", event.request_id, digest({"operation": operation, "submitted": submitted}))
    if repeated:
        return repeated
    prior = current(db)
    if event.expected_revision != (prior["version_id"] if prior else None):
        raise planner.Conflict("The taper review changed. Reload before preparing another candidate.")
    at = at or availability.now()
    inputs = collect(db, event, at, ingress_active)
    if automatic and prior and digest(material(inputs)) == prior["material_hash"]:
        return {"record": prior, "replayed": True}
    result = calculate(inputs)
    for index, week in enumerate(inputs["weeks"]):
        plan = inputs["plans"][week]
        target = inputs["reference"]["targets_m"][index] if inputs["reference"]["targets_m"] else None
        status = "REVIEW"
        proposal = None
        closed = availability.week_bounds(week)[3] <= wi.stamp(at) or (plan or {}).get("status") == "COMPLETED"
        if closed:
            status = "CLOSED_WEEK_PRESERVED"
        elif target is not None and inputs["input_authority"]["eligible"]:
            if plan and plan.get("taper_lineage") and plan["active_approved_m"] == target:
                status = "APPROVED_TARGET_RETAINED"
            else:
                extension = {"version": VERSION, "policy_version": event.policy_version, "reference_m": inputs["reference"]["reference_m"],
                             "reference_weeks": [{k: r[k] for k in ("week", "approved_revision", "phase_version")} for r in inputs["reference"]["selected"]],
                             "reduction": inputs["policy"]["config"]["reductions"][index], "goal_version": inputs["goal"]["version_id"],
                             "material_hash": digest(material(inputs)), "training_target_m": target, "race_metres_excluded": 42195 if index == len(inputs["weeks"]) - 1 else 0}
                raw_plan = {"action": "PROPOSE_TARGET", "cause_code": "TAPER", "request_id": "taper-target-" + digest({"request": event.request_id, "week": week}),
                            "expected_revision": plan["version_id"] if plan else None, "snapshot_id": event.snapshot_id,
                            "actor": event.actor, "reason": event.reason, "options": [{"option_id": "taper", "label": "Deliberate taper training target", "target_m": target}],
                            "evidence": [{"reference": event.policy_version, "tier": "PROVISIONAL", "explanation": "Explicit taper policy and three qualifying approved BUILD weeks; separate athlete target consent required."}],
                            "policy_version": VERSION, "policy_parameters": {"taper_input_hash": digest(extension)}}
                plan = planner.save_in_db(db, week, raw_plan, at=at, taper=extension)["record"]
                proposal, status = plan["proposal"], "PENDING_APPROVAL"
        result["weeks"].append({"week": week, "candidate_m": target, "status": status, "proposal": proposal,
                               "planner_revision_id": plan["version_id"] if plan else None,
                               "original_approved_m": plan["original_approved_m"] if plan else None,
                               "active_approved_m": plan["active_approved_m"] if plan else None})
    return append(db, prior, submitted, inputs, result, at, operation)


def prepare(store, raw):
    Prepare.model_validate(raw)
    with store.connect(create=True, write=True) as db:
        return prepare_in_db(db, raw, ingress_active=bool(store.active_provider_attempts))


def continue_schedule(db, week, plan, at, ingress_active):
    import recovery
    import scheduling
    choices = wc.current(db, week)
    if not choices:
        return {"status": "WORKOUT_POLICY_REQUIRED", "plan_revision": plan["version_id"]}
    raw = {**choices["submitted"], "phase": "TAPER", "adaptation_objective": "Deliberate taper at the approved training target. Retain calibrated intensity only within explicit supported templates; display any structure or session-count changes.",
           "request_id": "taper-workouts-" + plan["version_id"], "expected_revision": plan["version_id"],
           "expected_candidates": choices["version_id"], "actor": "Taper continuation", "reason": "Apply approved taper phase while preserving explicit workout choices and calibration."}
    db.execute("SAVEPOINT taper_schedule")
    try:
        fresh = wc.prepare_in_db(db, week, raw, at=at)["record"]
        old_recovery = recovery.current(db, week)
        old_schedule = scheduling.current(db, week)
        if old_recovery and old_schedule:
            response = recovery.prepare_in_db(db, week, {**old_recovery["submitted"], "request_id": "taper-recovery-" + plan["version_id"],
                "expected_revision": plan["version_id"], "expected_recovery": old_recovery["version_id"], "expected_schedule": old_schedule["version_id"],
                "replace_workout_policy": True, "actor": "Taper continuation", "reason": "Retain recovery policy and strength at the explicitly approved taper target."},
                at=at, ingress_active=ingress_active)["record"]
            result = {"status": "RECOVERY_RESPONSE_RECORDED", "recovery_version": response["version_id"], "schedule_version": response["schedule_version_id"], "plan_revision": response["planner_revision_id"]}
        elif old_schedule:
            response = scheduling.prepare_in_db(db, week, {**old_schedule["submitted"], "request_id": "taper-schedule-" + plan["version_id"],
                "expected_revision": plan["version_id"], "expected_schedule": old_schedule["version_id"], "candidates_version": fresh["version_id"],
                "actor": "Taper continuation", "reason": "Allocate exact approved tapered metres without approving changed workouts."}, at=at, ingress_active=ingress_active)["record"]
            result = {"status": "REALLOCATED", "schedule_version": response["version_id"], "plan_revision": response["planner_revision_id"]}
        else:
            result = {"status": "SCHEDULING_POLICY_REQUIRED", "candidate_version": fresh["version_id"], "plan_revision": plan["version_id"]}
    except (ValueError, LookupError) as error:
        db.execute("ROLLBACK TO taper_schedule")
        result = {"status": "SCHEDULE_REVIEW_REQUIRED", "reason": str(error), "plan_revision": plan["version_id"]}
    db.execute("RELEASE taper_schedule")
    return result


def approve(store, week, raw):
    availability.week_bounds(week)
    event = Approval.model_validate(raw)
    submitted = {"week": week, **event.model_dump(mode="json")}
    with store.connect(create=True, write=True) as db:
        initialize(db)
        repeated = repeat(db, "taper_versions", event.request_id, digest({"operation": "APPROVE_TAPER", "submitted": submitted}))
        if repeated:
            return repeated
        old, plan = current(db), planner.current(db, week)
        if not old or old["version_id"] != event.expected_taper or not plan or plan["version_id"] != event.expected_revision:
            raise planner.Conflict("The taper review or weekly plan changed. Reopen the current candidate.")
        item = next((r for r in old["result"]["weeks"] if r["week"] == week), None)
        if not item or item["status"] != "PENDING_APPROVAL" or (item["proposal"] or {}).get("candidate_id") != event.candidate_id or (plan["proposal"] or {}).get("candidate_id") != event.candidate_id:
            raise planner.Conflict("This exact taper target is not awaiting consent.")
        if set(event.warning_ids) != {w["warning_id"] for w in old["result"]["warnings"]}:
            raise ValueError("Acknowledge every warning on this exact taper review.")
        at = availability.now()
        if availability.week_bounds(week)[3] <= wi.stamp(at):
            raise planner.Conflict("A closed week's target cannot be approved as a future taper prescription.")
        inputs = json.loads(db.execute("SELECT inputs FROM taper_versions WHERE id=?", (old["version_id"],)).fetchone()[0])
        chosen = policy(db)
        if not chosen or chosen["version_id"] != old["policy_version"]:
            raise planner.Conflict("The taper policy changed; prepare a current review.")
        refreshed = Prepare(request_id="taper-approval-inputs", expected_revision=old["version_id"], policy_version=chosen["version_id"],
            snapshot_id=old["snapshot_id"], expected_plans={w: (planner.current(db, w) or {}).get("version_id") for w in chosen["weeks"]},
            actor=event.actor, reason=event.reason)
        now_inputs = collect(db, refreshed, at, bool(store.active_provider_attempts))
        if not now_inputs["input_authority"]["eligible"] or digest(material(now_inputs)) != old["material_hash"]:
            raise planner.Conflict("Reference, goal or material inputs changed or await publication. Prepare the taper again.")
        approved = planner.save_in_db(db, week, {"action": "APPROVE_TARGET", "request_id": "taper-consent-" + digest(submitted),
            "expected_revision": plan["version_id"], "candidate_id": event.candidate_id, "option_id": "taper", "confirm": True,
            "actor": event.actor, "reason": event.reason}, at=at, taper_approval=True)["record"]
        continuation = continue_schedule(db, week, approved, at, bool(store.active_provider_attempts))
        final = planner.current(db, week)
        result = deepcopy(old["result"])
        result["status"] = "TARGET_DECISION_RECORDED"
        target = next(r for r in result["weeks"] if r["week"] == week)
        target.update(status="APPROVED_TARGET_RETAINED", planner_revision_id=final["version_id"], active_approved_m=final["active_approved_m"],
                      original_approved_m=final["original_approved_m"], proposal=approved["proposal"], continuation=continuation)
        decision = {**submitted, "action": "APPROVE_TAPER_TARGET", "decided_at": at, "target_approval_revision": approved["version_id"]}
        return append(db, old, submitted, inputs, result, at, "APPROVE_TAPER", decision)


def read(store, identity=None):
    with store.history() as db:
        if identity:
            return saved(db, "taper_versions", identity)
        chosen = policy(db)
        goal = runner_settings.read_record(db, "goal")
        weeks = taper_weeks(goal, chosen["config"]["reductions"] if chosen else [".25", ".40", ".50"])
        snapshot = db.execute("SELECT snapshot_id FROM fm_refreshes ORDER BY through_sequence DESC LIMIT 1").fetchone() if wi.table(db, "fm_refreshes") else None
        return {"current": current(db), "policy": chosen, "goal": goal, "weeks": weeks,
                "plans": {w: planner.current(db, w) for w in weeks}, "snapshot_id": snapshot[0] if snapshot else None,
                "policies": [json.loads(r[0]) for r in db.execute("SELECT payload FROM taper_policies ORDER BY revision DESC")] if chosen else [],
                "versions": [dict(r) for r in db.execute("SELECT id,revision FROM taper_versions ORDER BY revision DESC")] if wi.table(db, "taper_versions") else []}


def replay(store, identity):
    with store.history() as db:
        row = db.execute("SELECT payload,inputs FROM taper_versions WHERE id=?", (identity,)).fetchone() if wi.table(db, "taper_versions") else None
        if not row:
            raise KeyError("Taper review not found.")
        record, inputs = json.loads(row[0]), json.loads(row[1])
        if record["schema_version"] not in (LEGACY_VERSION, VERSION):
            return {"version_id": identity, "status": "REQUIRES_RECORDED_CODE"}
        same = digest(inputs) == record["input_hash"] and digest(calculate(inputs)) == record["calculation_hash"] and digest({k: v for k, v in record.items() if k != "version_id"}) == identity
    for week in record["result"]["weeks"]:
        if week["planner_revision_id"] and planner.replay(store, week["week"], week["planner_revision_id"])["status"] != "IDENTICAL":
            same = False
    return {"version_id": identity, "status": "IDENTICAL" if same else "MISMATCH"}
