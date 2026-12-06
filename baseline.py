"""P1: provisional starting targets from a frozen G6 history, never passive approval."""
from datetime import timedelta
from decimal import Decimal, localcontext
import json
from statistics import median
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator

import availability
from availability import digest, encoded
import planner
import planner_snapshot
from planner_numbers import rounded_distance
import workload_inputs as wi

VERSION = "baseline-calendar-median-v1"
DEFAULTS = {"version": VERSION, "recent_calendar_weeks": 4, "minimum_complete_recent": 3,
            "sustained_consecutive_weeks": 3, "alpha": "0.00", "consistency_lookback_weeks": 4,
            "volume_increment_m": 100, "distance_conversion": "planner-distance-half-up-v1",
            "historical_window": "ALL_FROZEN_HISTORY_BEFORE_TARGET_WEEK", "evidence_status": "PROVISIONAL"}
SCHEMA = """CREATE TABLE IF NOT EXISTS baseline_proposals (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, revision INTEGER NOT NULL, previous_id TEXT,
 request_id TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL, payload TEXT NOT NULL,
 UNIQUE(week,revision)
)"""


class Prepare(planner.ContextEvent):
    expected_baseline: planner.Hash | None
    alpha: str = Field(default="0.00", min_length=1, max_length=200,
                       pattern=r"^(?:0(?:\.\d+)?|1(?:\.0+)?)$")
    consistency_lookback_weeks: int = Field(default=4, ge=1, le=520)
    note: str = Field(default="", max_length=8000)
    review_reason: planner.Text | None = None
    manual_target_m: int | None = Field(default=None, ge=0, le=2**53 - 1)
    manual_target_reason: planner.Text | None = None

    @field_validator("note")
    @classmethod
    def valid_note(cls, value):
        if "\x00" in value:
            raise ValueError("Notes cannot contain NUL characters.")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def manual_source(self):
        if (self.manual_target_m is None) != (self.manual_target_reason is None):
            raise ValueError("A runner-entered target needs its own reason; supply both together.")
        return self


def configuration(event):
    raw = {**DEFAULTS, "alpha": event.alpha, "consistency_lookback_weeks": event.consistency_lookback_weeks}
    return {**raw, "version_id": digest(raw)}


def monday(value):
    return value - timedelta(days=value.weekday())


def week_summary(snapshot, week):
    account = planner_snapshot.week_accounting(snapshot, week)
    actuals = [{k: row[k] for k in ("activity_id", "canonical_version_id", "source_version_id", "start_utc", "end_utc",
               "source_distance_m", "distance_m", "conversion_delta_m", "source_url", "measures")} for row in account["actuals"]]
    known = [row for row in actuals if row["distance_m"] is not None]
    longest = max((row["distance_m"] for row in known), default=None)
    return {**{key: account[key] for key in ("week", "start_utc", "end_exclusive_utc", "week_state", "closed_week_complete",
                "completed_m", "known_completed_m", "completeness", "missing_distance_count", "unassigned_timing_count")},
            "coverage_complete": bool(account["coverage"] and account["coverage"]["complete"]),
            "processing_complete": bool(account["processing"] and account["processing"]["complete"]),
            "observed_run_count": len(actuals), "actuals": actuals,
            "longest_observed_m": longest, "longest_runs": [row for row in known if row["distance_m"] == longest],
            "source_url": f"/api/planner/snapshots/{snapshot['header']['id']}/weeks/{week}"}


def analyze(snapshot, week, config):
    """Pure calculation over frozen inputs; target and following weeks never backfill history."""
    first, _, _, _ = availability.week_bounds(week)
    lower = first - timedelta(weeks=max(config["recent_calendar_weeks"], config["consistency_lookback_weeks"]))
    source = snapshot["planner"]
    starts = [wi.stamp(row["start_utc"]) for row in source["actuals"]]
    starts += [wi.stamp(row["lower_utc"]) for row in source["coverage"] if row["basis"] == "START"]
    if starts:
        lower = min(lower, monday(min(starts).astimezone(ZoneInfo(availability.ZONE)).date()))
    weeks = []
    while lower < first:
        weeks.append(week_summary(snapshot, lower.isoformat()))
        lower += timedelta(days=7)
    by_week = {row["week"]: row for row in weeks}
    recent = [by_week[(first - timedelta(weeks=n)).isoformat()] for n in range(4, 0, -1)]
    eligible = [row for row in recent if row["closed_week_complete"]]
    windows = []
    for i in range(2, len(weeks)):
        group = weeks[i-2:i+1]
        if all(row["closed_week_complete"] for row in group):
            windows.append({"weeks": [row["week"] for row in group],
                            "weekly_m": [row["completed_m"] for row in group],
                            "median_m": int(median(row["completed_m"] for row in group))})
    sustained = max((row["median_m"] for row in windows), default=None)
    best = [row for row in windows if row["median_m"] == sustained]
    b = median([Decimal(row["completed_m"]) for row in eligible]) if len(eligible) >= 3 else None
    with localcontext() as ctx:
        ctx.prec = 256  # The accepted alpha lexeme has at most 200 digits.
        formula_h = Decimal(sustained) if sustained is not None else b
        raw = b + Decimal(config["alpha"]) * max(Decimal(0), formula_h - b) if b is not None else None
        conversion = rounded_distance(raw, quantum=100) if raw is not None else None
        count_weeks = weeks[-config["consistency_lookback_weeks"]:]
        observed = sum(bool(row["observed_run_count"]) for row in count_weeks)
        consistency = {"observed_running_weeks": observed, "calendar_weeks": len(count_weeks),
                       "fraction": f"{observed}/{len(count_weeks)}", "ratio": str(Decimal(observed) / len(count_weeks)),
                       "complete_weeks": sum(row["closed_week_complete"] for row in count_weeks),
                       "weeks": [row["week"] for row in count_weeks],
                       "status": "COMPLETE" if all(row["closed_week_complete"] for row in count_weeks) else "PARTIAL",
                       "interpretation": "Observed frequency only; unknown weeks are not known rest weeks. The ratio is a lower bound when coverage is incomplete."}
    reasons = []
    if b is None:
        reasons.append("BASELINE_INSUFFICIENT")
    if len(eligible) < 4:
        reasons.append("RECENT_HISTORY_INCOMPLETE")
    if sustained is None:
        reasons.append("HISTORICAL_CAPACITY_UNKNOWN")
    recovery = snapshot["recovery"]
    if recovery["attention_signals"]:
        reasons.append("RECOVERY_REVIEW")
    if recovery["feedback_status"] == "MISSING" or any(row["state"] == "MISSING" for row in recovery["wellness"].values()):
        reasons.append("RECOVERY_INFORMATION_MISSING")
    if Decimal(config["alpha"]) > 0:
        reasons.append("HISTORY_RECLAIM_REQUIRES_EXPLICIT_CHOICE")
    return {"schema_version": VERSION, "week": week, "status": "PROVISIONAL" if b is not None else "BASELINE_INSUFFICIENT",
            "snapshot_id": snapshot["header"]["id"], "snapshot": snapshot["header"],
            "basis": "CANONICAL_START", "timezone": availability.ZONE,
            "recent_weeks": recent, "eligible_recent_weeks": [row["week"] for row in eligible],
            "excluded_recent_weeks": [row["week"] for row in recent if not row["closed_week_complete"]],
            "recent_baseline_m": str(b) if b is not None else None,
            "historical_sustained_m": sustained, "historical_sustained_windows": best,
            "historical_windows": windows, "historical_weeks": weeks,
            "historical_capacity_status": "OBSERVED" if sustained is not None else "HISTORICAL_CAPACITY_UNKNOWN",
            "formula_h_m": str(formula_h) if formula_h is not None else None,
            "raw_proposed_m": str(raw) if raw is not None else None,
            "rounding": conversion, "proposed_m": conversion["distance_m"] if conversion else None,
            "consistency": consistency, "recovery": recovery, "quality": snapshot["quality"], "review_reasons": reasons,
            "context_policy": "Long runs, frequency, feedback and recovery are review evidence, never automatic dose multipliers.",
            "review_options": ["REVIEW_RECENT_MEDIAN", "ENTER_ALTERNATIVE_WITH_REASON", "ADD_OR_CORRECT_EVIDENCE"],
            "limitations": "Provisional engineering proposal, not an optimal dose, recovery clearance or prediction from the marathon goal."}


def choices(analysis, event):
    options, provenance = [], {}
    if analysis["proposed_m"] is not None:
        reclaim = Decimal(event.alpha) > 0
        options.append({"option_id": "calculated", "target_m": analysis["proposed_m"],
                        "label": "Reclaim historical capacity using the stated alpha" if reclaim else "Recent complete-week median"})
        provenance["calculated"] = {"source": "HISTORY_RECLAIM" if reclaim else "RECENT_MEDIAN", "alpha": event.alpha,
                                     "approval_reason_required": True}
        if reclaim:
            recent = rounded_distance(analysis["recent_baseline_m"], quantum=100)["distance_m"]
            options.append({"option_id": "recent", "target_m": recent, "label": "Keep the recent median (alpha = 0)"})
            provenance["recent"] = {"source": "RECENT_MEDIAN", "alpha": "0.00", "approval_reason_required": True}
    if event.manual_target_m is not None:
        options.append({"option_id": "manual", "target_m": event.manual_target_m, "label": "Runner-entered alternative; history limitations remain"})
        provenance["manual"] = {"source": "RUNNER_ENTRY", "target_m": event.manual_target_m,
                                 "reason": event.manual_target_reason, "actor": event.actor, "approval_reason_required": True}
    return options, provenance


def current(db, week):
    if not wi.table(db, "baseline_proposals"):
        return None
    row = db.execute("SELECT payload FROM baseline_proposals WHERE week=? ORDER BY revision DESC LIMIT 1", (week,)).fetchone()
    return json.loads(row[0]) if row else None


def read_version(db, week, identity):
    if not wi.table(db, "baseline_proposals"):
        return None
    row = db.execute("SELECT payload FROM baseline_proposals WHERE week=? AND id=?", (week, identity)).fetchone()
    return json.loads(row[0]) if row else None


def prepare(store, week, raw):
    availability.week_bounds(week)
    event = Prepare.model_validate(raw)
    request_hash = digest({"week": week, "input": event.model_dump()})
    with store.connect(create=True, write=True) as db:
        db.execute(SCHEMA)
        previous = db.execute("SELECT request_hash,payload FROM baseline_proposals WHERE request_id=?", (event.request_id,)).fetchone()
        if previous:
            if previous["request_hash"] != request_hash:
                raise planner.Conflict("This baseline request ID already records different content.")
            return {"record": json.loads(previous["payload"]), "replayed": True}
        prior = current(db, week)
        if event.expected_baseline != (prior["version_id"] if prior else None):
            raise planner.Conflict("The baseline inputs changed. Reload the current proposal before editing.")
        at = availability.now()
        snapshot = planner_snapshot.accepted(db, event.snapshot_id, at)
        config = configuration(event)
        analysis = analyze(snapshot, week, config)
        options, provenance = choices(analysis, event)
        previous_plan = planner.current(db, week)
        common = {key: value for key, value in event.model_dump().items() if key in planner.ContextEvent.model_fields}
        common["request_id"] = "baseline-" + request_hash
        if options:
            payload = {**common, "action": "PROPOSE_TARGET", "options": options,
                       "cause_code": "BASELINE_INITIAL" if not previous_plan or previous_plan["active_approved_m"] is None else "USER_EDIT",
                       "evidence": [{"reference": f"/api/snapshots/{event.snapshot_id}", "tier": "OBSERVATION", "explanation": "Frozen START-week actuals, coverage, long-run and recovery evidence."},
                                    {"reference": "Master C §3 / Appendix A", "tier": "PROVISIONAL", "explanation": "Four calendar weeks, at least three complete; no backfill. Decimal half-up 100 m proposal rounding."}],
                       "policy_version": VERSION, "policy_parameters": {"configuration": config, "analysis": analysis,
                           "option_provenance": provenance, "review_reason": event.review_reason, "note": event.note}}
        else:
            # A new insufficient review supersedes a pending candidate without inventing a target.
            payload = {**common, "action": "REFRESH", "cause_code": "SCHEDULE_ONLY"}
        saved = planner.save_in_db(db, week, payload, at=at)["record"]
        record = {"schema_version": VERSION, "week": week, "revision": prior["revision"] + 1 if prior else 1,
                  "previous_id": prior["version_id"] if prior else None, "received_at": at,
                  "actor": event.actor, "reason": event.reason, "submitted": event.model_dump(),
                  "configuration": config, "analysis": analysis, "options": options, "option_provenance": provenance,
                  "planner_revision_id": saved["version_id"], "candidate_id": saved["proposal"]["candidate_id"] if options else None,
                  "source_versions": saved["source_versions"], "snapshot_id": event.snapshot_id}
        record["version_id"] = digest(record)
        db.execute("INSERT INTO baseline_proposals VALUES (?,?,?,?,?,?,?)", (record["version_id"], week, record["revision"],
                   record["previous_id"], event.request_id, request_hash, encoded(record)))
    return {"record": record, "replayed": False}


def read(store, week, identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            return read_version(db, week, identity)
        versions = [dict(row) for row in db.execute("SELECT id,revision,previous_id FROM baseline_proposals WHERE week=? ORDER BY revision DESC", (week,))] if wi.table(db, "baseline_proposals") else []
        return {"week": week, "current": current(db, week), "versions": versions, "plan": planner.current(db, week)}


def replay(store, week, identity):
    with store.history() as db:
        record = read_version(db, week, identity)
        if record is None:
            raise KeyError("Baseline proposal not found in this week.")
        if record["schema_version"] != VERSION:
            return {"version_id": identity, "status": "REQUIRES_RECORDED_CODE"}
        row = db.execute("SELECT inputs FROM planner_revisions WHERE id=?", (record["planner_revision_id"],)).fetchone()
        snapshot = json.loads(row["inputs"])["snapshot"]
        event = Prepare.model_validate(record["submitted"])
        analysis = analyze(snapshot, week, record["configuration"])
        options, provenance = choices(analysis, event)
        same = (analysis == record["analysis"] and options == record["options"] and provenance == record["option_provenance"]
                and configuration(event) == record["configuration"]
                and digest({key: value for key, value in record.items() if key != "version_id"}) == identity)
    return {"version_id": identity, "status": "IDENTICAL" if same else "MISMATCH"}
