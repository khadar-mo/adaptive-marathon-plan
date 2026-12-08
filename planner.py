"""P0 immutable weekly accounting, explicit target decisions and scheduling hand-off."""
from copy import deepcopy
import json
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, field_validator, model_validator

import availability
from availability import Input, digest, encoded
import planner_numbers
import planner_snapshot
import runner_settings as settings
import workload_inputs as wi

VERSION = "planner-foundation-v1"
CONFIG = {"version": VERSION, "distance_conversion": planner_numbers.VERSION,
          "approval_policy": "explicit-all-target-changes-v1", "snapshot_maximum_age_seconds": None,
          "activation_policy": "requires-validated-scheduler-v1",
          "priority_order": ["H0", "H1", "H2", "H3", "H4", "S1", "S2", "S3"]}
SCHEMA = """
CREATE TABLE IF NOT EXISTS planner_events (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, sequence INTEGER NOT NULL, request_id TEXT NOT NULL UNIQUE,
 request_hash TEXT NOT NULL, received_at TEXT NOT NULL, previous_revision TEXT, payload TEXT NOT NULL,
 UNIQUE(week,sequence)
);
CREATE TABLE IF NOT EXISTS planner_revisions (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, revision INTEGER NOT NULL, previous_id TEXT,
 event_id TEXT NOT NULL REFERENCES planner_events(id), payload TEXT NOT NULL, inputs TEXT NOT NULL,
 UNIQUE(week,revision)
);
"""
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = settings.Text
Cause = Literal["BASELINE_INITIAL", "WEEKLY_PROGRESSION", "SCHEDULE_ONLY", "RECOVERY_PROPOSAL", "EASIER_WEEK", "TAPER", "USER_EDIT"]


class Conflict(ValueError):
    pass


class Event(Input):
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    expected_revision: Hash | None
    actor: Annotated[Text, Field(max_length=100)]
    reason: Text

    @field_validator("confirm", mode="before", check_fields=False)
    @classmethod
    def deliberate_confirmation(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation must be the JSON boolean true.")
        return value


class ContextEvent(Event):
    snapshot_id: Hash
    goal_version: Hash | None = None
    preferences_version: Hash | None = None
    availability_version: Hash | None = None


class Refresh(ContextEvent):
    action: Literal["REFRESH"]
    cause_code: Literal["SCHEDULE_ONLY", "USER_EDIT"] = "SCHEDULE_ONLY"


class Evidence(Input):
    reference: Text
    tier: Literal["OBSERVATION", "RESEARCH", "PROVISIONAL", "RUNNER_DECISION"]
    explanation: Text


class Option(Input):
    option_id: str = Field(min_length=1, max_length=100)
    label: Text
    target_m: int = Field(ge=0, le=2**53 - 1)


class Proposal(ContextEvent):
    action: Literal["PROPOSE_TARGET"]
    cause_code: Cause
    options: list[Option] = Field(min_length=1, max_length=12)
    evidence: list[Evidence] = Field(min_length=1, max_length=50)
    policy_version: str = Field(min_length=1, max_length=120)
    policy_parameters: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_options(self):
        if len({o.option_id for o in self.options}) != len(self.options):
            raise ValueError("Option identifiers must be unique and ordered deliberately.")
        if self.cause_code == "SCHEDULE_ONLY":
            raise ValueError("A schedule-only event cannot propose a different weekly target.")
        return self


class Approval(Event):
    action: Literal["APPROVE_TARGET"]
    candidate_id: Hash
    option_id: str = Field(min_length=1, max_length=100)
    confirm: Literal[True]


class Rejection(Event):
    action: Literal["REJECT_TARGET"]
    candidate_id: Hash
    confirm: Literal[True]


class Acknowledgement(Event):
    action: Literal["ACKNOWLEDGE_WARNING"]
    warning_id: Hash
    option_id: Literal["RETAIN_TARGET_FOR_REVIEW", "REVISE_INPUTS"]
    confirm: Literal[True]


class Session(Input):
    session_id: str = Field(min_length=1, max_length=100)
    category: Text
    purpose: Text
    distance_m: int = Field(ge=0, le=2**53 - 1)
    start: availability.Boundary | None = None
    end: availability.Boundary | None = None
    upper_duration_s: int | None = Field(None, ge=1, le=604800)
    intensity_method: Text | None = None
    segments: list[dict] = Field(default_factory=list, max_length=100)
    tags: list[Text] = Field(default_factory=list, max_length=40)
    priority: int = Field(default=0, ge=0, le=100)
    actual_activity_id: int | None = Field(None, ge=1)
    source_refs: list[Text] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def both(self):
        if (self.start is None) != (self.end is None):
            raise ValueError("Supply both session boundaries, or leave the session unplaced.")
        return self


class EditSessions(ContextEvent):
    action: Literal["EDIT_SESSIONS"]
    cause_code: Literal["SCHEDULE_ONLY", "RECOVERY_PROPOSAL"] = "SCHEDULE_ONLY"
    sessions: list[Session] = Field(max_length=70)


class Activation(Event):
    action: Literal["REQUEST_ACTIVATION"]
    confirm: Literal[True]


EVENT = TypeAdapter(Annotated[Refresh | Proposal | Approval | Rejection | Acknowledgement | EditSessions | Activation,
                              Field(discriminator="action")])


def current(db, week):
    if not wi.table(db, "planner_revisions"):
        return None
    row = db.execute("SELECT payload FROM planner_revisions WHERE week=? ORDER BY revision DESC LIMIT 1", (week,)).fetchone()
    return json.loads(row[0]) if row else None


def version(db, week, identity):
    if not wi.table(db, "planner_revisions"):
        return None
    row = db.execute("SELECT payload FROM planner_revisions WHERE week=? AND id=?", (week, identity)).fetchone()
    return json.loads(row[0]) if row else None


def context(db, week, event, at):
    import taper
    snapshot = planner_snapshot.accepted(db, event.snapshot_id, at)
    goal = settings.read_record(db, "goal", version_id=event.goal_version, as_of=at)
    preferences = settings.read_record(db, "preferences", version_id=event.preferences_version, as_of=at)
    calendar = (availability.read_version(db, week, event.availability_version) if event.availability_version
                else availability.read_current(db, week, known_by_utc=at))
    if (goal is None or preferences is None or event.availability_version and calendar is None
            or calendar and wi.stamp(calendar["received_at"]) > wi.stamp(at)):
        raise ValueError("A selected runner input revision is unavailable at this decision time.")
    limits = settings.calendar_limits(db, week, preferences_version=preferences["version_id"],
                                     availability_version=calendar["version_id"] if calendar else None, as_of=at)
    return {"snapshot": snapshot, "accounting": taper.race_accounting(db, snapshot, week, at),
            "goal": goal, "preferences": preferences, "availability": calendar, "calendar_limits": limits}


def session_records(submitted, previous, facts, at):
    records, seen, linked = [], set(), set()
    past = {r["session_id"]: r for r in previous["sessions"]} if previous else {}
    actuals = {r["activity_id"]: r for r in facts["accounting"]["actuals"]}
    for item in submitted:
        if item.session_id in seen or item.actual_activity_id is not None and item.actual_activity_id in linked:
            raise ValueError("Session IDs and actual links must each be unique.")
        seen.add(item.session_id)
        linked.add(item.actual_activity_id)
        old = past.get(item.session_id)
        raw = item.model_dump()
        if old and old["submitted"] == raw:
            records.append(old)
            continue
        if old and old["actual_activity_id"] is not None:
            raise ValueError("A session already linked to an actual is immutable; keep its original prescription.")
        if item.actual_activity_id is not None and item.actual_activity_id not in actuals:
            raise ValueError("Link only an accepted completed actual in this snapshot and start week.")
        start, end = (availability.resolve(item.start), availability.resolve(item.end)) if item.start else (None, None)
        if start:
            a, b = wi.stamp(start["utc"]), wi.stamp(end["utc"])
            _, _, lower, upper = availability.week_bounds(facts["accounting"]["week"])
            if not lower <= a < b <= upper:
                raise ValueError("Planned slots must have a positive interval within the London week.")
        record = {**raw, "submitted": raw, "schema_version": "planned-session-v1", "start": start, "end": end,
                  "previous_version_id": old["version_id"] if old else None,
                  "revision": old["revision"] + 1 if old else 1, "created_at": at,
                  "snapshot_id": facts["snapshot"]["header"]["id"], "estimated_concerns": [],
                  "sc_conflict": "UNASSESSED", "spike_status": "UNASSESSED"}
        records.append({**record, "version_id": digest(record)})
    if any(old["actual_activity_id"] is not None and key not in seen for key, old in past.items()):
        raise ValueError("Keep previously linked completed sessions in all later revisions.")
    return records


def occupancy(facts):
    rows = []
    for day in facts["calendar_limits"]["days"]:
        actuals = [a for a in facts["accounting"]["actuals"] + facts["accounting"].get("race_actuals", []) if a["local_date"] == day["date"]]
        cap = day["effective_max_sessions"]
        rows.append({**day, "completed_session_count": len(actuals), "remaining_session_slots": max(0, cap - len(actuals)) if cap is not None else None,
                     "actual_intervals": [{k: a[k] for k in ("activity_id", "canonical_version_id", "start_utc", "end_utc")} for a in actuals]})
    return rows


def uncertainties(facts):
    issues = []
    def add(code, source, limitation):
        item = {"code": code, "source": source, "limitation": limitation,
                "affected_recommendation": "ACTIVATION", "evidence_tier": "OBSERVATION"}
        issues.append({**item, "warning_id": digest(item)})
    account = facts["accounting"]
    snapshot = facts["snapshot"]
    if account["completed_m"] is None and account["week_state"] != "FUTURE":
        add("COMPLETED_DISTANCE_UNKNOWN", snapshot["header"]["id"], "Known imported subtotal is not an authoritative weekly total; resolve START census, processing and measurements.")
    if facts["availability"] is None or facts["availability"]["state"] in ("UNKNOWN", "PARTIAL"):
        add("AVAILABILITY_INCOMPLETE", (facts["availability"] or {}).get("version_id"), "Enter the actual weekly windows and daily permissions.")
    if snapshot["freshness"]["state"] == "STALE":
        add("STALE_SNAPSHOT", snapshot["header"]["id"], "A later saved snapshot exists. This revision retains the selected evidence.")
    if account.get("race_accounting", {}).get("status") == "LINK_REVIEW_REQUIRED":
        add("RACE_LINK_REVIEW_REQUIRED", account["race_accounting"]["policy_version"], "The explicit race link does not match this frozen source revision. Reconfirm the actual; no current alias or distance match is treated as historical proof.")
    add("NO_MEDICAL_CLEARANCE", snapshot["header"]["id"], "Recovery and feedback remain context with missingness; this plan does not certify safety or resolution of pain or illness.")
    ledger = {"schema_version": "uncertainty-ledger-v1", "items": issues,
              "fitness_missingness": snapshot["quality"], "snapshot_freshness": snapshot["freshness"]}
    return {**ledger, "version_id": digest(ledger)}


def reduce(week, prior, event, facts, event_id, at):
    proposal = deepcopy(prior["proposal"]) if prior else None
    approvals = deepcopy(prior["approvals"]) if prior else []
    acknowledgements = deepcopy(prior["acknowledgements"]) if prior else []
    sessions = deepcopy(prior["sessions"]) if prior else []
    original, active = (prior["original_approved_m"], prior["active_approved_m"]) if prior else (None, None)
    cause = getattr(event, "cause_code", prior["cause_code"] if prior else "USER_EDIT")
    ledger = uncertainties(facts)
    decision = {"schema_version": "plan-decision-v1", "trigger": event.action, "event_id": event_id,
                "actor": event.actor, "decided_at": at, "reason": event.reason, "cause_code": cause,
                "snapshot_id": facts["snapshot"]["header"]["id"], "config_id": VERSION,
                "approval_policy": CONFIG["approval_policy"], "result": "RECORDED"}
    if isinstance(event, Proposal):
        progression = facts.get("progression")
        if active is None and cause != "BASELINE_INITIAL" and not progression and not facts.get("taper"):
            raise ValueError("An initial target must be an explicitly approved BASELINE_INITIAL proposal.")
        if active is not None and cause == "BASELINE_INITIAL":
            raise ValueError("A baseline is already approved; use an explicit revision cause.")
        candidate = {"week": week, "snapshot_id": event.snapshot_id, "goal_version": facts["goal"]["version_id"],
                     "preferences_version": facts["preferences"]["version_id"],
                     "availability_version": (facts["availability"] or {}).get("version_id"),
                     "previous_approved_m": active, "cause_code": cause, "options": [o.model_dump() for o in event.options],
                     "evidence": [e.model_dump() for e in event.evidence], "policy_version": event.policy_version,
                     "policy_parameters": event.policy_parameters, "foundation_config": CONFIG}
        if progression:
            candidate["progression"] = progression
        if facts.get("taper"):
            candidate["taper"] = facts["taper"]
        proposal = {**candidate, "candidate_id": digest(candidate), "status": "PENDING_APPROVAL", "event_id": event_id}
        decision.update(candidate_id=proposal["candidate_id"], approval_required=True, options=proposal["options"], result="PENDING_APPROVAL")
        if progression and progression["automatic_authorization"]:
            # Only the transaction-local P2 builder supplies this context. A
            # standing policy grant is not a new athlete confirmation.
            selected = next(o for o in proposal["options"] if o["option_id"] == "calculated")
            approval = {"action": "APPLY_APPROVED_POLICY", "candidate_id": proposal["candidate_id"],
                        "proposal_event_id": event_id, "option_id": "calculated", "approved_m": selected["target_m"],
                        "actor": "Approved progression policy", "decided_at": at, "event_id": event_id,
                        "expected_revision": event.expected_revision, "reason": "All recorded routine BUILD gates passed.",
                        "policy_grant": progression["automatic_authorization"],
                        "source_approved_revision": progression["source_approved_revision"],
                        "root_approval_id": progression["root_approval_id"]}
            approval["approval_id"] = digest(approval)
            approvals.append(approval)
            active = selected["target_m"]
            if original is None:
                original = active
            proposal.update(status="APPROVED", approval_id=approval["approval_id"])
            decision.update(selected_option_id="calculated", approval_id=approval["approval_id"],
                            approval_required=False, result="POLICY_TARGET_APPLIED",
                            approval_policy="explicit-approved-progression-policy-v1")
    elif isinstance(event, Approval):
        if not proposal or proposal["status"] != "PENDING_APPROVAL" or proposal["candidate_id"] != event.candidate_id:
            raise Conflict("This candidate is no longer awaiting approval. Reload the current revision.")
        selected = next((o for o in proposal["options"] if o["option_id"] == event.option_id), None)
        if selected is None:
            raise ValueError("Choose an option belonging to this exact candidate.")
        approval = {"candidate_id": event.candidate_id, "proposal_event_id": proposal["event_id"],
                    "option_id": event.option_id, "approved_m": selected["target_m"], "actor": event.actor,
                    "decided_at": at, "reason": event.reason, "event_id": event_id,
                    "expected_revision": event.expected_revision, "action": "APPROVE_TARGET"}
        approval["approval_id"] = digest(approval)
        approvals.append(approval)
        active = selected["target_m"]
        if original is None:
            original = active
        proposal.update(status="APPROVED", approval_id=approval["approval_id"])
        decision.update(candidate_id=event.candidate_id, selected_option_id=event.option_id,
                        approval_id=approval["approval_id"], approval_required=True, result="TARGET_APPROVED")
    elif isinstance(event, Rejection):
        if not proposal or proposal["status"] != "PENDING_APPROVAL" or proposal["candidate_id"] != event.candidate_id:
            raise Conflict("This candidate is no longer awaiting a decision. Reload the current revision.")
        rejection = {"candidate_id": event.candidate_id, "proposal_event_id": proposal["event_id"],
                     "actor": event.actor, "decided_at": at, "reason": event.reason, "event_id": event_id,
                     "expected_revision": event.expected_revision, "action": "REJECT_TARGET"}
        rejection["rejection_id"] = digest(rejection)
        proposal.update(status="REJECTED", rejection=rejection)
        decision.update(candidate_id=event.candidate_id, rejection_id=rejection["rejection_id"], result="TARGET_REJECTED")
    elif isinstance(event, Acknowledgement):
        warning = next((w for w in ledger["items"] if w["warning_id"] == event.warning_id), None)
        if warning is None:
            raise Conflict("That warning is not present in the current revision.")
        ack = {"warning": warning, "option_id": event.option_id, "actor": event.actor,
               "decided_at": at, "reason": event.reason, "event_id": event_id, "expected_revision": event.expected_revision}
        acknowledgements.append({**ack, "acknowledgement_id": digest(ack)})
        decision.update(result="WARNING_ACKNOWLEDGED", warning_id=event.warning_id, selected_option_id=event.option_id)
    elif isinstance(event, EditSessions):
        sessions = session_records(event.sessions, prior, facts, at)
    if isinstance(event, (Refresh, EditSessions)) and proposal and proposal["status"] == "PENDING_APPROVAL":
        proposal["status"] = "SUPERSEDED"
    account = facts["accounting"]
    actual = account["completed_m"]
    remaining = max(0, active - actual) if active is not None and actual is not None else None
    overrun = max(0, actual - active) if active is not None and actual is not None else None
    planned = sum(s["distance_m"] for s in sessions if s["actual_activity_id"] is None)
    violations = ["SCHEDULER_NOT_IMPLEMENTED"]
    if active is None:
        violations.append("TARGET_NOT_APPROVED")
    if actual is None and account["week_state"] != "FUTURE":
        violations.append("COMPLETED_DISTANCE_UNKNOWN")
    if remaining is None or planned != remaining:
        violations.append("EXACT_REMAINING_DISTANCE_UNPROVEN")
    if not sessions:
        violations.append("UNSCHEDULED")
    # P0 stores proposals, including partial placements. Only the future validated
    # scheduling engine can prove H0–H4 and replace this conservative gate.
    conflict = {"schema_version": "conflict-report-v1", "requested_week_m": active, "completed_m": actual,
                "known_completed_m": account["known_completed_m"], "remaining_m": remaining,
                "available_windows": (facts["availability"] or {}).get("union_windows", []),
                "max_demonstrably_feasible_m": None, "violated_constraints": violations,
                "alternatives": ["REVISE_INPUTS", "COMPLETE_SESSION_ALLOCATION", "EXPLICIT_TARGET_PROPOSAL"]}
    conflict["version_id"] = digest(conflict)
    if isinstance(event, Activation):
        decision.update(result="ACTIVATION_BLOCKED", violations=violations)
    decision["version_id"] = digest(decision)
    record = {"schema_version": VERSION, "plan_id": digest({"week": week, "schema": VERSION}), "week": week,
              "revision": prior["revision"] + 1 if prior else 1, "previous_revision_id": prior["version_id"] if prior else None,
              "event_id": event_id, "created_at": at, "snapshot_id": facts["snapshot"]["header"]["id"],
              "config_id": VERSION, "config": CONFIG, "source_versions": {"goal": facts["goal"]["version_id"],
                  "preferences": facts["preferences"]["version_id"], "availability": (facts["availability"] or {}).get("version_id")},
              "mode": "ACCOUNTING_AND_PROPOSAL", "cause_code": cause,
              "status": "PENDING_APPROVAL" if proposal and proposal["status"] == "PENDING_APPROVAL" else "CONFLICT" if active is not None else "DRAFT",
              "scheduling_status": "UNSCHEDULED" if not sessions else "UNVALIDATED", "activation_status": "BLOCKED",
              "original_approved_m": original, "active_approved_m": active, "completed_m": actual,
              "known_completed_m": account["known_completed_m"], "remaining_m": remaining, "overrun_m": overrun,
              "planned_remaining_m": planned, "accounting": account, "goal": facts["goal"], "preferences": facts["preferences"],
              "availability": facts["availability"], "day_occupancy": occupancy(facts), "sessions": sessions,
              "occupied_intervals": [{k: a[k] for k in ("activity_id", "canonical_version_id", "start_utc", "end_utc")}
                  for a in facts["snapshot"]["planner"]["actuals"]
                  if wi.stamp(a["start_utc"]) < wi.stamp(account["end_exclusive_utc"])
                  and wi.stamp(a["end_utc"]) > wi.stamp(account["start_utc"])],
              "proposal": proposal, "approvals": approvals, "acknowledgements": acknowledgements,
              "decision": decision, "conflict": conflict, "uncertainty": ledger,
              "snapshot": {k: facts["snapshot"][k] for k in ("header", "adapter_version", "lineage", "configuration", "validation", "freshness")}}
    lineage = (facts.get("progression") if isinstance(event, Proposal) else None) or (prior or {}).get("progression_lineage")
    if lineage:
        record["progression_lineage"] = lineage
    taper_lineage = (proposal or {}).get("taper") if isinstance(event, Approval) else (prior or {}).get("taper_lineage")
    if taper_lineage:
        record["taper_lineage"] = taper_lineage
    if isinstance(event, EditSessions) and facts.get("scheduling"):
        # P4 supplies this continuation only inside its validated transaction.
        # Public event JSON has no field that can grant scheduling authority.
        schedule = facts["scheduling"]
        result = schedule["result"]
        if (result["target_m"] != active or result["completed_m"] != actual
                or result["remaining_m"] != remaining or result["future_m"] != planned):
            raise ValueError("Scheduling evidence and immutable weekly accounting disagree.")
        if result["status"] == "FEASIBLE" and planned != remaining:
            raise ValueError("A feasible schedule must preserve every approved remaining metre.")
        record.update(mode="EXACT_DISTANCE_SCHEDULING", status=result["lifecycle_status"],
            scheduling_status=result["status"], activation_status="ACTIVE" if result["lifecycle_status"] == "ACTIVE" else "BLOCKED",
            scheduling=schedule, conflict={"schema_version":"exact-schedule-conflict-v1",
                "requested_week_m":active,"completed_m":actual,"remaining_m":remaining,
                "available_windows":result["available_windows"],"capacity":result["capacity"],
                "max_demonstrably_feasible_m":planned if result["status"] == "FEASIBLE" else None,
                "violated_constraints":result["reasons"]+result["activation_blockers"],"alternatives":result["alternatives"]})
        record["decision"]={**decision,"result":result["lifecycle_status"],"allocation_candidate_id":result["candidate_id"],
            "allocation_decision":schedule["decision"]}
        record["decision"]["version_id"]=digest({k:v for k,v in record["decision"].items() if k!="version_id"})
    record["candidate_output_hash"] = digest({k: record[k] for k in ("source_versions", "snapshot_id", "config", "accounting", "sessions", "proposal", "active_approved_m", "original_approved_m", "remaining_m", "status")})
    record["version_id"] = digest(record)
    return record


def save(store, week, raw):
    with store.connect(create=True, write=True) as db:
        return save_in_db(db, week, raw)


def save_in_db(db, week, raw, *, at=None, progression=None, scheduling=None, recovery_approval=False, taper=None, taper_approval=False):
    """Append one event inside the caller's write transaction, without committing it."""
    availability.week_bounds(week)
    event = EVENT.validate_python(raw)
    request_hash = digest({"week": week, "event": event.model_dump()})
    for statement in SCHEMA.strip().split(";"):
        if statement.strip():
            db.execute(statement)
    replay = db.execute("SELECT id,request_hash FROM planner_events WHERE request_id=?", (event.request_id,)).fetchone()
    if replay:
        if replay["request_hash"] != request_hash:
            raise Conflict("This request ID already records different content.")
        row = db.execute("SELECT payload FROM planner_revisions WHERE event_id=?", (replay["id"],)).fetchone()
        return {"record": json.loads(row[0]), "replayed": True}
    prior = current(db, week)
    if prior and prior["status"] == "COMPLETED":
        raise Conflict("This week is closed. Record an explicit closeout correction; its prescription cannot be reopened or edited.")
    if event.expected_revision != (prior["version_id"] if prior else None):
        raise Conflict("The plan changed. Reload its current revision before deciding.")
    if (isinstance(event, Approval) and (prior or {}).get("proposal")
            and prior["proposal"].get("policy_version")=="recovery-adaptation-v1" and not recovery_approval):
        raise ValueError("Approve this recovery reduction through its current recovery review, including its warnings and input check.")
    if (isinstance(event, Approval) and (prior or {}).get("proposal")
            and prior["proposal"].get("policy_version") in ("taper-preparation-v1", "taper-preparation-v2") and not taper_approval):
        raise ValueError("Approve this taper target through its current taper review, including its reference and input check.")
    at = wi.utc(at or availability.now())
    if isinstance(event, ContextEvent):
        facts = context(db, week, event, at)
        if progression is not None:
            if not isinstance(event, Proposal) or event.policy_parameters.get("progression_input_hash") != digest(progression):
                raise ValueError("Progression continuation requires its matching internal frozen evidence.")
            facts["progression"] = progression
        if scheduling is not None:
            if not isinstance(event, EditSessions):
                raise ValueError("Scheduling continuation requires exact session edits.")
            facts["scheduling"] = scheduling
        if taper is not None:
            if not isinstance(event, Proposal) or event.cause_code != "TAPER" or event.policy_parameters.get("taper_input_hash") != digest(taper):
                raise ValueError("Taper continuation requires its matching internal frozen reference.")
            facts["taper"] = taper
    else:
        if prior is None:
            raise Conflict("Create a snapshot-backed candidate before making this decision.")
        row = db.execute("SELECT inputs FROM planner_revisions WHERE id=?", (prior["version_id"],)).fetchone()
        facts = json.loads(row[0])
        planner_snapshot.accepted(db, prior["snapshot_id"], at)
    sequence = prior["revision"] + 1 if prior else 1
    event_id = digest({"week": week, "sequence": sequence, "request_hash": request_hash})
    record = reduce(week, prior, event, facts, event_id, at)
    db.execute("INSERT INTO planner_events VALUES (?,?,?,?,?,?,?,?)", (event_id, week, sequence, event.request_id,
               request_hash, at, event.expected_revision, encoded(event.model_dump())))
    db.execute("INSERT INTO planner_revisions VALUES (?,?,?,?,?,?,?)", (record["version_id"], week, sequence,
               event.expected_revision, event_id, encoded(record), encoded(facts)))
    return {"record": record, "replayed": False}


def read(store, week, identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            return version(db, week, identity)
        record = current(db, week)
        versions = [dict(r) for r in db.execute("SELECT id,revision,previous_id,event_id FROM planner_revisions WHERE week=? ORDER BY revision DESC", (week,))] if wi.table(db, "planner_revisions") else []
        return {"week": week, "current": record, "versions": versions}


def replay(store, week, identity):
    with store.history() as db:
        record = version(db, week, identity)
        if record is None:
            raise KeyError("Planner revision not found.")
        if record["config_id"] != VERSION or record["config"] != CONFIG:
            return {"version_id": identity, "status": "REQUIRES_RECORDED_CODE"}
        row = db.execute("SELECT inputs FROM planner_revisions WHERE id=?", (identity,)).fetchone()
        event = db.execute("SELECT payload,received_at FROM planner_events WHERE id=?", (record["event_id"],)).fetchone()
        prior = version(db, week, record["previous_revision_id"]) if record["previous_revision_id"] else None
        if json.loads(event["payload"]).get("action") == "CLOSE_WEEK":
            from outcomes import close_plan
            rebuilt = close_plan(prior, json.loads(row[0])["closeout"], record["event_id"], event["received_at"])
        else:
            rebuilt = reduce(week, prior, EVENT.validate_python(json.loads(event["payload"])), json.loads(row[0]), record["event_id"], event["received_at"])
    return {"version_id": identity, "status": "IDENTICAL" if rebuilt == record else "MISMATCH"}
