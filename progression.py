"""Evidence-gated weekly targets and explicit, immutable routine-policy grants."""
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
import json
import re
from typing import Literal

from pydantic import Field, model_validator

import availability
from availability import Input, digest, encoded
import baseline
import calendar_fit
import fitness
import fm_snapshots
import planner
import planner_refresh
import planner_snapshot
import readiness
import validation_refresh
import workout_templates as templates
import workload_inputs as wi

VERSION = "weekly-progression-v2"
SCHEMA = """
CREATE TABLE IF NOT EXISTS progression_policies (
 id TEXT PRIMARY KEY, policy_key TEXT NOT NULL, revision INTEGER NOT NULL,
 request_id TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL, payload TEXT NOT NULL,
 UNIQUE(policy_key,revision)
);
CREATE TABLE IF NOT EXISTS progression_grants (
 id TEXT PRIMARY KEY, policy_id TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
 request_hash TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS progression_proposals (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, revision INTEGER NOT NULL, previous_id TEXT,
 request_id TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL, payload TEXT NOT NULL,
 inputs TEXT NOT NULL, UNIQUE(week,revision)
);
"""
MODES = ("BUILD", "HOLD", "PLANNED_EASIER", "RECOVERY_REVIEW", "TAPER", "INSUFFICIENT")


class Configuration(Input):
    effective_from_week: str
    effective_through_week: str | None = None
    completion_gate: templates.Quantity = Decimal("0.90")
    step_relative: templates.Quantity = Decimal("0.05")
    step_absolute_m: int = Field(default=5000, ge=0, le=200000)
    block_target_m: int | None = Field(None, ge=0, le=2000000)
    minimum_session_spacing_s: templates.Quantity | None = None
    easier_fraction: templates.Quantity | None = None
    easier_reference_m: int | None = Field(None, ge=0, le=2000000)
    easier_weeks: list[str] = Field(default_factory=list, max_length=520)
    held_weeks: list[str] = Field(default_factory=list, max_length=520)
    auto_build: bool = False

    @model_validator(mode="after")
    def valid(self):
        dates = [self.effective_from_week, *self.easier_weeks, *self.held_weeks]
        if self.effective_through_week:
            dates.append(self.effective_through_week)
            if self.effective_through_week < self.effective_from_week:
                raise ValueError("Policy end must be on or after its first week.")
        for day in dates:
            availability.week_bounds(day)
        if self.completion_gate > 1 or self.step_relative > 1 or self.easier_fraction is not None and self.easier_fraction > 1:
            raise ValueError("Completion, relative increase and easier-week fractions must be between zero and one.")
        if (self.easier_fraction is None) != (self.easier_reference_m is None):
            raise ValueError("An easier-week policy needs both its fraction and explicit reference metres.")
        if len(set(self.easier_weeks)) != len(self.easier_weeks) or len(set(self.held_weeks)) != len(self.held_weeks):
            raise ValueError("List each configured week once.")
        if set(self.easier_weeks).intersection(self.held_weeks):
            raise ValueError("A week cannot be both explicitly held and planned easier.")
        return self


class Policy(planner.Event):
    name: templates.ShortText
    config: Configuration
    note: str = Field(default="", max_length=8000)


class Grant(planner.Event):
    source_week: str
    source_revision: planner.Hash
    confirm: Literal[True]


class Prepare(planner.ContextEvent):
    expected_progression: planner.Hash | None
    expected_source_revision: planner.Hash | None = None
    policy_version: planner.Hash
    readiness_policy_version: str = Field(default=readiness.DEFAULT_POLICY, min_length=1, max_length=120)
    phase: Literal[*MODES] = "BUILD"
    sessions: list[calendar_fit.Session] = Field(default_factory=list, max_length=70)
    search_budget: int = Field(default=10000, ge=0, le=20000)
    manual_target_m: int | None = Field(None, ge=0, le=2000000)
    manual_target_reason: templates.Text | None = None
    review_reason: templates.Text | None = None
    note: str = Field(default="", max_length=8000)

    @model_validator(mode="after")
    def manual(self):
        if (self.manual_target_m is None) != (self.manual_target_reason is None):
            raise ValueError("A manual alternative needs both whole metres and its reason.")
        if len({s.session_id for s in self.sessions}) != len(self.sessions):
            raise ValueError("Each capacity session needs a unique identifier.")
        return self


def initialize(db):
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def prior_request(db, table, request_id, request_hash):
    row = db.execute(f"SELECT request_hash,payload FROM {table} WHERE request_id=?", (request_id,)).fetchone()
    if row and row[0] != request_hash:
        raise planner.Conflict("This progression request ID already records different content.")
    return json.loads(row[1]) if row else None


def policy_in_db(db, key=None, identity=None):
    if not wi.table(db, "progression_policies"):
        return None
    row = db.execute("SELECT payload FROM progression_policies WHERE id=?" if identity else
                     "SELECT payload FROM progression_policies WHERE policy_key=? ORDER BY revision DESC LIMIT 1",
                     (identity or key,)).fetchone()
    return json.loads(row[0]) if row else None


def save_policy(store, key, raw):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", key):
        raise ValueError("Use a short policy key with letters, digits, underscores or dashes.")
    event = Policy.model_validate(raw)
    submitted = event.model_dump(mode="json")
    request_hash = digest({"policy_key": key, "submitted": submitted})
    with store.connect(create=True, write=True) as db:
        initialize(db)
        replay = prior_request(db, "progression_policies", event.request_id, request_hash)
        if replay:
            return {"record": replay, "replayed": True}
        old = policy_in_db(db, key)
        if event.expected_revision != (old["version_id"] if old else None):
            raise planner.Conflict("The policy changed. Reload its latest version.")
        record = {"schema_version": VERSION, "policy_key": key, "revision": old["revision"] + 1 if old else 1,
                  "previous_id": old["version_id"] if old else None, "created_at": availability.now(),
                  "submitted": submitted, "name": event.name, "config": submitted["config"],
                  "actor": event.actor, "reason": event.reason, "note": event.note,
                  "evidence_status": "PROVISIONAL", "approval_required": True,
                  "limitation": "An editable proposal policy, not a validated safe progression rate or performance guarantee."}
        record["version_id"] = digest(record)
        db.execute("INSERT INTO progression_policies VALUES (?,?,?,?,?,?)", (record["version_id"], key, record["revision"],
                    event.request_id, request_hash, encoded(record)))
    return {"record": record, "replayed": False}


def root_approval(source):
    if not source or source["active_approved_m"] is None or not source["approvals"]:
        return None
    return source.get("progression_lineage", {}).get("root_approval_id") or source["approvals"][0]["approval_id"]


def approve_policy(store, key, raw):
    event = Grant.model_validate(raw)
    availability.week_bounds(event.source_week)
    request_hash = digest({"policy_key": key, "submitted": event.model_dump()})
    with store.connect(create=True, write=True) as db:
        initialize(db)
        replay = prior_request(db, "progression_grants", event.request_id, request_hash)
        if replay:
            return {"record": replay, "replayed": True}
        policy = policy_in_db(db, key)
        if policy is None or event.expected_revision != policy["version_id"]:
            raise planner.Conflict("Approve the current exact policy version.")
        source = planner.current(db, event.source_week)
        if not source or source["version_id"] != event.source_revision or not root_approval(source):
            raise planner.Conflict("Policy approval needs the current version of an explicitly established target lineage.")
        record = {"schema_version": VERSION, "action": "APPROVE_PROGRESSION_POLICY", "policy_id": policy["version_id"],
                  "source_week": event.source_week, "source_revision": event.source_revision,
                  "source_approvals": source["approvals"], "root_approval_id": root_approval(source),
                  "actor": event.actor, "reason": event.reason, "decided_at": availability.now(),
                  "config": policy["config"], "confirm": True,
                  "scope": "Only ordinary future BUILD proposals inside this exact policy, with all gates demonstrated. No activation, baseline, recovery cut or warning override is granted."}
        record["version_id"] = digest(record)
        db.execute("INSERT INTO progression_grants VALUES (?,?,?,?,?)", (record["version_id"], policy["version_id"],
                   event.request_id, request_hash, encoded(record)))
    return {"record": record, "replayed": False}


def read_policies(store, key=None, identity=None):
    with store.history() as db:
        if identity:
            return policy_in_db(db, identity=identity)
        records = [json.loads(r[0]) for r in db.execute("SELECT payload FROM progression_policies ORDER BY rowid DESC")] if wi.table(db, "progression_policies") else []
        grants = [json.loads(r[0]) for r in db.execute("SELECT payload FROM progression_grants ORDER BY rowid DESC")] if wi.table(db, "progression_grants") else []
        if key:
            records = [r for r in records if r["policy_key"] == key]
            grants = [g for g in grants if g["policy_id"] in {p["version_id"] for p in records}]
        return {"current": records[0] if key and records else None, "versions": records, "grants": grants}


def current(db, week):
    if not wi.table(db, "progression_proposals"):
        return None
    row = db.execute("SELECT payload FROM progression_proposals WHERE week=? ORDER BY revision DESC LIMIT 1", (week,)).fetchone()
    return json.loads(row[0]) if row else None


def approved_history(db, week):
    if not wi.table(db, "planner_revisions"):
        return []
    rows = db.execute("SELECT p.payload FROM planner_revisions p JOIN (SELECT week,max(revision) AS revision FROM planner_revisions WHERE week<? GROUP BY week) last USING(week,revision) ORDER BY week DESC", (week,))
    return [r for row in rows if (r := json.loads(row[0]))["active_approved_m"] is not None]


def exact_round(value):
    return int((value + 50) // 100) * 100


def rational(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)} if value is not None else None


def input_authority(db, week, event, at, selected, ingress_active):
    """A saved review cannot grant authority over materially newer known inputs."""
    through = validation_refresh.watermark(db)
    published = db.execute("SELECT * FROM fm_refreshes ORDER BY through_sequence DESC LIMIT 1").fetchone()
    active = ingress_active or db.execute("SELECT 1 FROM imports WHERE state='running'").fetchone() is not None
    proof = {"version": "progression-current-inputs-v1", "eligible": False,
             "selected_snapshot_id": event.snapshot_id, "known_through_sequence": through,
             "published_through_sequence": published["through_sequence"] if published else None,
             "current_snapshot_id": published["snapshot_id"] if published else None,
             "state": "INGRESS_IN_PROGRESS" if active else "INPUT_PUBLICATION_PENDING",
             "changed_components": [], "current_readiness": None}
    if active or not published or published["through_sequence"] != through:
        return proof
    current_event = event.model_copy(update={"snapshot_id": published["snapshot_id"], "goal_version": None,
                                            "preferences_version": None, "availability_version": None})
    current_facts = planner.context(db, week, current_event, at)
    before = planner_refresh.frozen_projection(db, selected, week)
    after = planner_refresh.frozen_projection(db, current_facts, week)
    changed = [key for key in before if before[key] != after[key]]
    proof.update(eligible=not changed, state="SUPERSEDED_INPUTS" if changed else "CURRENT",
                 selected_input_hash=digest(before), current_input_hash=digest(after), changed_components=changed,
                 current_source_versions={"goal": current_facts["goal"]["version_id"],
                    "preferences": current_facts["preferences"]["version_id"],
                    "availability": (current_facts["availability"] or {}).get("version_id")})
    if changed:
        proof["current_readiness"] = readiness.evaluate_in_db(db, readiness.Request(snapshot_id=published["snapshot_id"],
            policy_version=event.readiness_policy_version, scope=readiness.Scope(week=week)))
    return proof


def collect(db, week, event, at, *, ingress_active=False):
    facts = planner.context(db, week, event, at)
    destination = planner.current(db, week)
    destination_approval = {"week": week, "version_id": destination["version_id"],
                            "active_approved_m": destination["active_approved_m"],
                            "original_approved_m": destination["original_approved_m"],
                            "latest_approval": destination["approvals"][-1] if destination["approvals"] else None} if destination else None
    policy = policy_in_db(db, identity=event.policy_version)
    if policy is None:
        raise KeyError("Progression policy version not found.")
    plans = approved_history(db, week)
    source = plans[0] if plans else None
    if event.expected_source_revision is not None and (not source or source["version_id"] != event.expected_source_revision):
        raise planner.Conflict("The source approved target changed. Reload before preparing progression.")
    first, _, start, end = availability.week_bounds(week)
    recent = [baseline.week_summary(facts["snapshot"], (first - timedelta(weeks=i)).isoformat()) for i in range(4, 0, -1)]
    completion = None
    for plan in plans:
        account = planner_snapshot.week_accounting(facts["snapshot"], plan["week"])
        if account["closed_week_complete"] and plan["active_approved_m"] > 0:
            completion = {"plan": plan, "accounting": account}
            break
    row = fm_snapshots.get_row(db, event.snapshot_id)
    bundle = fitness.unpack(row["inputs"])
    ids = {a["activity_id"] for r in recent for a in r["actuals"]}
    if completion:
        ids.update(a["activity_id"] for a in completion["accounting"]["actuals"])
    # Distance/timing discrepancies are relevant to adherence. Trace continuity,
    # estimator identifiability and personal predictive validity stay separate.
    discrepancies = []
    for activity in bundle["g5"]["workload"]["activities"]:
        if activity["activity_id"] not in ids:
            continue
        comparisons = [c for c in activity.get("summary_comparisons", []) if c.get("requires_distance_review")]
        trace = bundle["g5"]["capability_evidence"]["traces"].get(str(activity["activity_id"]), {})
        flags = [f for f in trace.get("qc", {}).get("flags", []) if f["code"] == "inconsistent_total_distance"]
        if comparisons or flags or activity.get("timing_disagreement"):
            discrepancies.append({"activity_id": activity["activity_id"], "canonical_version_id": activity["canonical_version_id"],
                                  "comparisons": comparisons, "flags": flags, "timing_disagreement": activity.get("timing_disagreement")})
    interpreted = readiness.evaluate_in_db(db, readiness.Request(snapshot_id=event.snapshot_id,
                       policy_version=event.readiness_policy_version, scope=readiness.Scope(week=week)))
    occupied = [calendar_fit.Occupied(id=str(a["activity_id"]), kind="RUNNING", start_utc=a["start_utc"], end_utc=a["end_utc"])
                for a in facts["snapshot"]["planner"]["actuals"] if wi.stamp(a["start_utc"]) < end and wi.stamp(a["end_utc"]) > start]
    capacity = calendar_fit.check_calendar(db, calendar_fit.Check(week=week,
        availability_version_id=(facts["availability"] or {}).get("version_id", "0" * 64),
        preferences_version_id=facts["preferences"]["version_id"], sessions=event.sessions, search_budget=event.search_budget,
        earliest_start_utc=facts["snapshot"]["header"]["event_cutoff"], occupied=occupied))
    grant = None
    latest_policy = policy_in_db(db, policy["policy_key"])
    if latest_policy["version_id"] == policy["version_id"]:
        rows = db.execute("SELECT payload FROM progression_grants WHERE policy_id=? ORDER BY rowid DESC", (policy["version_id"],))
        grant = next((g for row in rows if (g := json.loads(row[0]))["root_approval_id"] == root_approval(source)), None)
    return {"planner": facts, "source": source, "destination_approval": destination_approval,
            "completion": completion, "recent": recent,
            "policy": policy, "policy_is_current": latest_policy["version_id"] == policy["version_id"],
            "grant": grant, "readiness": interpreted, "capacity": capacity, "discrepancies": discrepancies,
            "input_authority": input_authority(db, week, event, at, facts, ingress_active)}


def calculate(facts, submitted, week):
    event = Prepare.model_validate(submitted)
    cfg = facts["policy"]["config"]
    source, completion = facts["source"], facts["completion"]
    base = source["active_approved_m"] if source else None
    # Old v1 inputs intentionally lack this field. Replay reproduces their
    # recorded result; every new decision freezes the actual destination head.
    destination = facts.get("destination_approval")
    current_target = destination["active_approved_m"] if destination else None
    retained = current_target if current_target is not None else base
    reasons = []
    future = wi.stamp(facts["planner"]["snapshot"]["header"]["event_cutoff"]) <= availability.week_bounds(week)[2]
    coverage = len([w for w in facts["recent"] if w["closed_week_complete"]]) >= 3
    ratio = Fraction(completion["accounting"]["completed_m"], completion["plan"]["active_approved_m"]) if completion else None
    adherence = ratio is not None and ratio >= Fraction(cfg["completion_gate"])
    ordinary = facts["readiness"]["state"] == "ORDINARY"
    delta = min(Fraction(base or 0) * Fraction(cfg["step_relative"]), Fraction(cfg["step_absolute_m"]))
    proposed_build = base + exact_round(delta) if base is not None else None
    if proposed_build is not None and cfg["block_target_m"] is not None:
        proposed_build = min(proposed_build, cfg["block_target_m"])
    capacity = facts["capacity"]
    fit = capacity["status"] == "FEASIBLE" and capacity["fixed_total_m"] == proposed_build and bool(event.sessions)
    gaps = []
    placements = sorted(capacity["placements"], key=lambda p: (p["start_utc"], p["session_id"]))
    spacing = cfg["minimum_session_spacing_s"] is not None and bool(placements) and len(placements) == len(event.sessions)
    actuals = facts["planner"]["snapshot"]["planner"]["actuals"]
    previous = max(actuals, key=lambda a: (a["end_utc"], a["activity_id"])) if actuals else None
    spacing_intervals = placements
    if placements and previous:
        spacing_intervals = [{"session_id": "completed-" + str(previous["activity_id"]),
                              "start_utc": previous["start_utc"], "end_utc": previous["end_utc"]}, *placements]
    for before, after in zip(spacing_intervals, spacing_intervals[1:]):
        elapsed = wi.stamp(after["start_utc"]) - wi.stamp(before["end_utc"])
        gap = Fraction(elapsed.days * 86400 + elapsed.seconds) + Fraction(elapsed.microseconds, 1000000)
        gaps.append({"from_session": before["session_id"], "to_session": after["session_id"], "seconds": rational(gap)})
        if cfg["minimum_session_spacing_s"] is not None and gap < Fraction(cfg["minimum_session_spacing_s"]):
            spacing = False
    in_scope = cfg["effective_from_week"] <= week and (cfg["effective_through_week"] is None or week <= cfg["effective_through_week"])
    requested = "PLANNED_EASIER" if week in cfg["easier_weeks"] else "HOLD" if week in cfg["held_weeks"] else event.phase
    gates = {"future_week": future, "completed_accounting": facts["planner"]["accounting"]["completed_m"] == 0,
             "coverage": coverage, "completion": adherence, "readiness": ordinary,
             "distance_evidence": not facts["discrepancies"], "capacity": fit, "spacing": spacing,
             "policy_dates": in_scope, "build_phase": requested == "BUILD", "source_approved": base is not None}
    authority = facts.get("input_authority")
    if authority:
        gates["current_inputs"] = authority["eligible"]
        if not authority["eligible"]:
            reasons.append(authority["state"])
    reasons += [name.upper() + "_UNSUPPORTED" for name, passed in gates.items() if not passed]
    current_readiness = (authority or {}).get("current_readiness") or {}
    target, mode = retained, "HOLD"
    if not source or not coverage:
        mode = "INSUFFICIENT"
    elif requested == "TAPER":
        mode = "TAPER"
        reasons.append("TAPER_REQUIRES_SEPARATE_POLICY")
    elif requested == "RECOVERY_REVIEW" or any(state in ("PERSISTENT_CONCERN", "PAIN_OR_ILLNESS_REVIEW")
            for state in (facts["readiness"]["state"], current_readiness.get("state"))):
        mode = "RECOVERY_REVIEW"
    elif requested == "PLANNED_EASIER":
        if cfg["easier_fraction"] is None:
            reasons.append("EASIER_POLICY_UNCONFIGURED")
        else:
            mode = "PLANNED_EASIER"
            target = exact_round((1 - Fraction(cfg["easier_fraction"])) * cfg["easier_reference_m"])
    elif requested == "INSUFFICIENT":
        mode = "INSUFFICIENT"
    elif all(gates.values()) and proposed_build >= base:
        mode, target = "BUILD", proposed_build
    if proposed_build is not None and proposed_build < base:
        reasons.append("BLOCK_CEILING_BELOW_APPROVED_TARGET_REQUIRES_REVIEW")
    if event.review_reason:
        reasons.append("RUNNER_REQUESTED_REVIEW")
    replacement = current_target is not None and target != current_target
    if replacement:
        reasons.append("EXISTING_APPROVED_TARGET_REQUIRES_EXPLICIT_REPLACEMENT")
    options = []
    if target is not None and future and source:
        options.append({"option_id": "calculated", "label": mode.replace("_", " ").title() + " proposal", "target_m": target})
        if target != retained:
            options.append({"option_id": "hold", "label": "Keep the currently approved distance" if current_target is not None else "Keep the previous prescribed distance", "target_m": retained})
        if event.manual_target_m is not None:
            options.append({"option_id": "manual", "label": "Runner-entered alternative", "target_m": event.manual_target_m})
    auto = bool(mode == "BUILD" and all(gates.values()) and cfg["auto_build"] and facts["grant"]
                and facts["policy_is_current"] and not event.review_reason and event.manual_target_m is None and not replacement)
    result = {"mode": mode, "status": "SUPPORTED" if mode == "BUILD" and not replacement else "REVIEW", "candidate_m": target,
            "source_approved_m": base, "source_week": source["week"] if source else None,
            "source_revision": source["version_id"] if source else None, "future_week": future,
            "gates": gates, "reasons": sorted(set(reasons)), "recent_weeks": facts["recent"],
            "completion": {"week": completion["plan"]["week"], "approved_m": completion["plan"]["active_approved_m"],
                           "completed_m": completion["accounting"]["completed_m"], "ratio": rational(ratio),
                           "source_revision": completion["plan"]["version_id"]} if completion else None,
            "build_increment": {"raw_m": rational(delta), "rounded_m": exact_round(delta), "candidate_before_gates_m": proposed_build,
                                "rounding": "ROUND_HALF_UP to100m; add to exact original target"},
            "capacity": capacity, "spacing": {"minimum_s": cfg["minimum_session_spacing_s"], "gaps": gaps, "supported": spacing,
                "previous_actual": previous, "basis": "Latest frozen completed END to first candidate START, then candidate END to next START; elapsed UTC."},
            "readiness": facts["readiness"], "discrepancies": facts["discrepancies"], "options": options,
            "automatic_authorization": facts["grant"] if auto else None,
            "approval_required": not auto, "activation_status": "BLOCKED",
            "limitations": "Provisional policy, not a safety guarantee. Unknown readiness holds. Target approval does not validate or activate a schedule. Later-knowledge reconstruction is not a prospective historical recommendation."}
    if "destination_approval" in facts:
        result.update(destination_approval=destination, replacement_requires_approval=replacement)
    if authority:
        result["input_authority"] = authority
    return result


def prepare(store, week, raw):
    availability.week_bounds(week)
    event = Prepare.model_validate(raw)
    submitted = event.model_dump(mode="json")
    request_hash = digest({"week": week, "submitted": submitted})
    with store.connect(create=True, write=True) as db:
        initialize(db)
        replay = prior_request(db, "progression_proposals", event.request_id, request_hash)
        if replay:
            return {"record": replay, "replayed": True}
        prior = current(db, week)
        if event.expected_progression != (prior["version_id"] if prior else None):
            raise planner.Conflict("The progression review changed. Reload its current revision.")
        at = availability.now()
        facts = collect(db, week, event, at, ingress_active=bool(store.active_provider_attempts))
        result = calculate(facts, submitted, week)
        common = {k: v for k, v in submitted.items() if k in planner.ContextEvent.model_fields}
        common["request_id"] = "progression-" + request_hash
        extension = None
        if result["options"]:
            extension = {"version": VERSION, "source_week": facts["source"]["week"],
                         "source_approved_revision": facts["source"]["version_id"], "source_approvals": facts["source"]["approvals"],
                         "root_approval_id": root_approval(facts["source"]), "policy_version": event.policy_version,
                         "analysis_hash": digest(result), "automatic_authorization": result["automatic_authorization"]}
            cause = "RECOVERY_PROPOSAL" if result["mode"] == "RECOVERY_REVIEW" else "EASIER_WEEK" if result["mode"] == "PLANNED_EASIER" else "TAPER" if result["mode"] == "TAPER" else "WEEKLY_PROGRESSION"
            payload = {**common, "action": "PROPOSE_TARGET", "cause_code": cause, "options": result["options"],
                       "policy_version": VERSION, "policy_parameters": {"progression_input_hash": digest(extension), "analysis": result,
                            "policy": facts["policy"], "review_reason": event.review_reason, "manual_target_reason": event.manual_target_reason},
                       "evidence": [{"reference": "/api/snapshots/" + event.snapshot_id, "tier": "OBSERVATION", "explanation": "Frozen completed exposure, coverage and readiness."},
                                    {"reference": "Master C4 / Appendix A", "tier": "PROVISIONAL", "explanation": "Explicit policy caps and exact rounding; no validated safe rate."}]}
        else:
            payload = {**common, "action": "REFRESH", "cause_code": "SCHEDULE_ONLY"}
        plan = planner.save_in_db(db, week, payload, at=at, progression=extension)["record"]
        record = {"schema_version": VERSION, "week": week, "revision": prior["revision"] + 1 if prior else 1,
                  "previous_id": prior["version_id"] if prior else None, "created_at": at,
                  "submitted": submitted, "actor": event.actor, "reason": event.reason, "policy": facts["policy"],
                  "result": result, "input_hash": digest(facts), "planner_revision_id": plan["version_id"],
                  "candidate_id": plan["proposal"]["candidate_id"] if result["options"] else None,
                  "snapshot_id": event.snapshot_id, "source_versions": plan["source_versions"]}
        record["version_id"] = digest(record)
        db.execute("INSERT INTO progression_proposals VALUES (?,?,?,?,?,?,?,?)", (record["version_id"], week, record["revision"],
                   record["previous_id"], event.request_id, request_hash, encoded(record), encoded(facts)))
    return {"record": record, "replayed": False}


def read(store, week, identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            row = db.execute("SELECT payload FROM progression_proposals WHERE week=? AND id=?", (week, identity)).fetchone() if wi.table(db, "progression_proposals") else None
            return json.loads(row[0]) if row else None
        versions = [dict(r) for r in db.execute("SELECT id,revision,previous_id FROM progression_proposals WHERE week=? ORDER BY revision DESC", (week,))] if wi.table(db, "progression_proposals") else []
        history = approved_history(db, week)
        return {"week": week, "current": current(db, week), "versions": versions, "plan": planner.current(db, week),
                "source": history[0] if history else None}


def replay(store, week, identity):
    with store.history() as db:
        row = db.execute("SELECT payload,inputs FROM progression_proposals WHERE week=? AND id=?", (week, identity)).fetchone() if wi.table(db, "progression_proposals") else None
        if row is None:
            raise KeyError("Progression version not found.")
        record, facts = json.loads(row[0]), json.loads(row[1])
        if record["schema_version"] not in ("weekly-progression-v1", VERSION):
            return {"version_id": identity, "status": "REQUIRES_RECORDED_CODE"}
        same = digest(facts) == record["input_hash"] and calculate(facts, record["submitted"], week) == record["result"] and digest({k:v for k,v in record.items() if k != "version_id"}) == identity
        return {"version_id": identity, "status": "IDENTICAL" if same else "MISMATCH"}
