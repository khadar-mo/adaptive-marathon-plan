"""P3: inspectable workout alternatives, frozen evidence and exact dose boundaries.

This module prepares objectives. It does not approve a target or activate a plan.
"""
from datetime import datetime, time, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
import json
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator

import availability
from availability import Input, digest, encoded
import calendar_fit
import fitness
import fm_snapshots
import planner
import readiness
import workout_templates as wt
import workload
import workload_inputs as wi
import workload_processing

VERSION = "workout-candidates-v1"
LONDON = ZoneInfo(availability.ZONE)
ROLES = wt.ROLES
TERMS = ("fraction", "history", "time", "spike")
SCHEMA = """CREATE TABLE IF NOT EXISTS workout_candidate_versions (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, revision INTEGER NOT NULL,
 previous_id TEXT, request_id TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL,
 payload TEXT NOT NULL, inputs TEXT NOT NULL, UNIQUE(week, revision)
)"""
Positive = Annotated[wt.Quantity, Field(gt=0)]


class Terms(Input):
    fraction: wt.Quantity
    history: wt.Quantity
    time: wt.Quantity
    spike: wt.Quantity


class Normalization(Input):
    fraction: Positive
    history: Positive
    time: Positive
    spike: Positive


class LongRun(Input):
    minimum_m: int = Field(ge=100, le=200000)
    maximum_m: int = Field(ge=100, le=200000)
    fraction_reference: wt.Quantity = Decimal("0.30")
    weights: Terms
    normalization: Normalization
    duration_reference_s: Positive
    duration_pressure_power: Literal[1, 2]
    recent_lookback_days: int = Field(ge=1, le=3660)

    @model_validator(mode="after")
    def bounds(self):
        if self.maximum_m < self.minimum_m or self.minimum_m % 100 or self.maximum_m % 100:
            raise ValueError("Long-run bounds must be ordered whole multiples of 100 metres.")
        if not 0 < self.fraction_reference <= 1:
            raise ValueError("The provisional reference share must be greater than zero and at most one.")
        if not any(self.weights.model_dump().values()):
            raise ValueError("At least one explicit scoring weight must be positive.")
        return self


class TemplateChoice(Input):
    template_id: wt.Key
    template_version_id: wt.Hash
    dates: list[str] = Field(min_length=1, max_length=7)

    @field_validator("dates")
    @classmethod
    def dates_valid(cls, values):
        for value in values:
            availability.calendar_day(value)
        if len(set(values)) != len(values):
            raise ValueError("Use distinct proposed START dates for each template.")
        return sorted(values)


class ZoneMapping(Input):
    method: wt.ShortText
    calibration: wt.Text
    band: wt.ShortText
    research_band: Literal["low", "mid", "high"]


class IntensityModel(Input):
    name: wt.ShortText
    source_ref: wt.Text
    evidence_known_at: str
    mappings: list[ZoneMapping] = Field(min_length=1, max_length=64)

    @field_validator("evidence_known_at")
    @classmethod
    def clock(cls, value):
        return wi.utc(value)

    @model_validator(mode="after")
    def unique(self):
        keys = [(r.method, r.calibration, r.band) for r in self.mappings]
        if len(set(keys)) != len(keys):
            raise ValueError("Each method/calibration/band must have only one explicit research mapping.")
        return self


class Prepare(planner.Event):
    expected_candidates: planner.Hash | None
    phase: Literal["BUILD", "HOLD", "PLANNED_EASIER", "RECOVERY_REVIEW", "TAPER", "UNKNOWN"] = "UNKNOWN"
    adaptation_objective: wt.Text | None = None
    long_run: LongRun | None = None
    templates: list[TemplateChoice] = Field(default_factory=list, max_length=16)
    choices: dict[Literal[*ROLES], planner.Hash] = Field(default_factory=dict)
    readiness_policy_version: str = Field(default=readiness.DEFAULT_POLICY, min_length=1, max_length=120)
    second_quality_min_spacing_s: Positive | None = None
    intensity_model: IntensityModel | None = None
    note: str = Field(default="", max_length=8000)
    candidate_budget: int = Field(default=2000, ge=1, le=10000)

    @model_validator(mode="after")
    def distinct(self):
        keys = [(t.template_id, t.template_version_id) for t in self.templates]
        if len(set(keys)) != len(keys):
            raise ValueError("Select each template revision once, with all its proposed dates.")
        if "\x00" in self.note:
            raise ValueError("Notes cannot contain NUL characters.")
        self.note.encode("utf-8")
        return self


def numeric(value):
    return Fraction(Decimal(value))


def display(value):
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 130
        return str(Decimal(value.numerator) / Decimal(value.denominator))


def fraction_record(value):
    return {"value": display(value), "numerator": str(value.numerator), "denominator": str(value.denominator)}


def date_history(snapshot, proposed_date):
    """The G3 END-date census over the exact frozen G6 rows, never planned mileage."""
    day = availability.calendar_day(proposed_date)
    lower = datetime.combine(day - timedelta(days=30), time(), LONDON)
    upper = datetime.combine(day, time(), LONDON)
    span = workload.interval(lower.isoformat(), upper.isoformat())
    cutoff = wi.stamp(snapshot["header"]["event_cutoff"])
    source = snapshot["planner"]
    rows = [r for r in source["actuals"] if workload.inside(wi.stamp(r["end_utc"]), span)]
    census = workload.coverage({"records": source["coverage"], "event_cutoff": snapshot["header"]["event_cutoff"]}, span, "END")
    gaps = [g for g in source["processing_gaps"] if workload_processing.affects(g, span, "END", cutoff)]
    unknown = sum(workload_processing.affects({"timing": None,
        "known_start_utc": r["accepted_summary"].get("start_utc") if r["timing_issue"] != "INVALID_TIMING" else None},
        span, "END", cutoff) for r in source["unassigned"])
    report = workload.summarize(rows, census, unknown, gaps)
    maximum = report["longest"]["observed_distance_m"]
    complete = report["longest"]["status"] == "COMPLETE"
    status = "INCOMPLETE_HISTORY" if not complete else "NOT_CALCULABLE" if maximum is None or Decimal(maximum) <= 0 else "CALCULABLE"
    return {"schema_version": "planner-l30-g3-v1", "date": proposed_date, "timezone": availability.ZONE,
            "basis": "CANONICAL_END_LOCAL_DATE", "bounds": workload.bounds(span), "event_cutoff": snapshot["header"]["event_cutoff"],
            "knowledge_cutoff": snapshot["header"]["knowledge_cutoff"], "status": status,
            "denominator_m": maximum if status == "CALCULABLE" else None, "observed_maximum_m": maximum,
            "future_history_unobserved": wi.stamp(upper.isoformat()) > cutoff, "report": report,
            "sources": [{"activity_id": r["activity_id"], "canonical_version_id": r["canonical_version_id"],
                "source_version_id": r["source_version_id"], "distance_m": r["distance_m"], "start_utc": r["start_utc"],
                "end_utc": r["end_utc"], "elapsed_seconds": r["measures"]["elapsed_seconds"],
                "source_url": f"/api/snapshots/{snapshot['header']['id']}/activities/{r['activity_id']}"} for r in rows],
            "interpretation": "Exposure evidence, not an injury probability or safety clearance. Missing future days cannot prove a complete denominator."}


def exposure(distance, history):
    denominator = history["denominator_m"]
    observed = history["observed_maximum_m"]
    ratio = Fraction(distance) / numeric(denominator) if denominator else None
    observed_ratio = Fraction(distance) / numeric(observed) if observed and Decimal(observed) > 0 else None
    return {"date": history["date"], "status": history["status"], "distance_m": distance,
            "denominator_m": denominator, "ratio": display(ratio),
            "percentage_change": display((ratio - 1) * 100) if ratio is not None else None,
            "warning": "SESSION_DISTANCE_REVIEW" if ratio is not None and ratio > Fraction(11, 10) else
                       "NO_THRESHOLD_EXCEEDANCE_NOT_CLEARANCE" if ratio is not None else history["status"],
            "observed_maximum_m": observed, "observed_ratio_not_authoritative": display(observed_ratio),
            "evidence": "P05, session-distance exposure association; no individual injury probability."}


def recent_long_run(facts, proposed_date, lookback):
    lower = availability.calendar_day(proposed_date) - timedelta(days=lookback)
    eligible = []
    for row in facts["snapshot"]["planner"]["actuals"]:
        label = facts["labels"].get(str(row["activity_id"]), {})
        end_date = wi.stamp(row["end_utc"]).astimezone(LONDON).date()
        if (lower <= end_date < availability.calendar_day(proposed_date) and row["distance_m"] is not None
                and Decimal(row["distance_m"]) > 0 and label.get("effective") == "LONG_RUN" and not label.get("source_changed")):
            eligible.append({**row, "classification": label})
    eligible.sort(key=lambda r: (r["end_utc"], r["activity_id"]))
    return {"status": "OBSERVED_COMPARABLE_CATEGORY" if eligible else "UNKNOWN",
            "policy": "Most recent positive completed run classified LONG_RUN by supported inference or explicit correction; planned labels and pace alone do not qualify.",
            "lookback_days": lookback, "selected": eligible[-1] if eligible else None,
            "observed_long_run_count": len(eligible), "history": eligible,
            "continuity": "Observed occurrences only; consult END census before inferring uninterrupted training."}


def adjust(blocks, target):
    """Preserve work/repetitions; ordered permitted easy blocks absorb individual metres."""
    distances = {b["block_id"]: b["distance_m"] for b in blocks}
    delta = target - sum(distances.values())
    for b in reversed(blocks):
        if b["protected"] or b["kind"] == "WORK" or b["min_m"] is None:
            continue
        room = b["max_m"] - b["distance_m"] if delta > 0 else b["distance_m"] - b["min_m"]
        change = min(abs(delta), room) * (1 if delta > 0 else -1)
        distances[b["block_id"]] += change
        delta -= change
    return distances if delta == 0 else None


def slot_for(facts, day, upper_seconds):
    calendar = facts["calendar"]
    capacity = next((d["remaining_starts"] for d in calendar.get("start_day_limits", []) if d["date"] == day), None)
    if capacity is None:
        return {"status": "UNKNOWN", "reason": "UNKNOWN_AVAILABILITY"}
    if not capacity:
        return {"status": "UNAVAILABLE", "reason": "START_DAY_LIMIT"}
    if upper_seconds is None:
        return {"status": "UNKNOWN", "reason": "MISSING_PACE_EVIDENCE"}
    start_day = wi.stamp(datetime.combine(availability.calendar_day(day), time(), LONDON).isoformat())
    end_day = wi.stamp((datetime.combine(availability.calendar_day(day) + timedelta(days=1), time(), LONDON)).isoformat())
    duration = timedelta(seconds=calendar_fit.whole_seconds(upper_seconds))
    for free in calendar.get("free_intervals", []):
        start = max(wi.stamp(free["start_utc"]), start_day)
        end = wi.stamp(free["end_utc"])
        if start < end_day and start + duration <= end:
            return {"status": "INDIVIDUAL_WINDOW_FIT", "start_utc": start.isoformat(), "end_utc": (start + duration).isoformat(),
                    "duration_seconds": calendar_fit.whole_seconds(upper_seconds), "scope": "One session only; not joint schedule feasibility."}
    return {"status": "UNAVAILABLE", "reason": "NO_CONTINUOUS_WINDOW_AT_UPPER_DURATION"}


def option(facts, template, day, distance, histories):
    distances = adjust(template["blocks"], distance)
    if distances is None:
        return None
    account = wt.account(template["blocks"], distances)
    fit = slot_for(facts, day, account["duration_upper_s"])
    identity = {"template_version_id": template["version_id"], "date": day, "distances_m": distances}
    return {"option_id": digest(identity), **identity, "template_id": template["template_id"], "name": template["name"],
            "role": template["role"], "primary": template["primary"], "tags": template["tags"],
            "distance_m": distance, "accounting": account, "time_fit": fit, "exposure": exposure(distance, histories[day]),
            "weekly_share": display(Fraction(distance, facts["plan"]["active_approved_m"])) if facts["plan"]["active_approved_m"] else None,
            "planned_classification": template["primary"], "observed_classification": "UNKNOWN", "runner_correction": None,
            "benchmark": {"tagged": "BENCHMARK_TAG" in template["tags"], "maximality": "UNESTABLISHED",
                          "continuous_effort": "Only actual upstream trace QC can establish an observed performance."}}


def long_score(item, config, recent):
    distance = Fraction(item["distance_m"])
    # Use the original integer fraction rather than its display representation.
    share = distance / item.pop("_target_m")
    prior = recent["selected"]
    denominator = item["exposure"]["denominator_m"]
    terms = {"fraction": abs(share - numeric(config["fraction_reference"])),
             "history": abs(distance / numeric(prior["distance_m"]) - 1) if prior else None,
             "time": (numeric(item["accounting"]["duration_upper_s"]) / numeric(config["duration_reference_s"])) ** config["duration_pressure_power"],
             "spike": max(Fraction(0), distance / numeric(denominator) - Fraction(11, 10)) ** 2 if denominator else None}
    components, total = {}, Fraction(0)
    for name in TERMS:
        raw, scale, weight = terms[name], numeric(config["normalization"][name]), numeric(config["weights"][name])
        contribution = raw / scale * weight if raw is not None else None
        total += contribution or 0
        components[name] = {"raw": fraction_record(raw) if raw is not None else None,
                            "normalization": config["normalization"][name], "weight": config["weights"][name],
                            "weighted": fraction_record(contribution) if contribution is not None else None,
                            "status": "INCLUDED" if raw is not None else "OMITTED_UNKNOWN_HISTORY"}
    return {"total": fraction_record(total), "components": components,
            "duration_pressure": "(upper duration / explicitly entered reference seconds) ** configured power",
            "evidence_status": "PROVISIONAL", "recent_history_date": item["date"]}, total


def second_quality_reasons(facts, candidate, selected, event, used, remaining):
    why = []
    if facts["readiness"]["state"] != "ORDINARY":
        why.append("READINESS_NOT_SUPPORTED")
    if event.second_quality_min_spacing_s is None:
        why.append("RECOVERY_SPACING_POLICY_MISSING")
    else:
        minimum = Fraction(event.second_quality_min_spacing_s)
        for prior in selected:
            a, b = sorted([prior["time_fit"], candidate["time_fit"]], key=lambda s: s["start_utc"])
            gap = numeric(str((wi.stamp(b["start_utc"]) - wi.stamp(a["end_utc"])).total_seconds()))
            if gap < minimum:
                why.append("SECOND_QUALITY_SPACING_UNSUPPORTED")
                break
        for actual in facts["snapshot"]["planner"]["actuals"]:
            gap = numeric(str((wi.stamp(candidate["time_fit"]["start_utc"]) - wi.stamp(actual["end_utc"])).total_seconds()))
            if gap < minimum:
                why.append("COMPLETED_RUN_SPACING_UNSUPPORTED")
                break
    if used + candidate["distance_m"] > (remaining or 0):
        why.append("PRIORITY_OBJECTIVES_USE_REMAINING_DISTANCE")
    return why


def intensity(selected, template_map, model):
    totals = {band: [Fraction(0), Fraction(0)] for band in ("low", "mid", "high")}
    mapping = {(m["method"], m["calibration"], m["band"]): m["research_band"] for m in model["mappings"]} if model else {}
    rows, unknown = [], []
    for chosen in selected:
        template = template_map[chosen["template_version_id"]]
        for block, dose in zip(template["blocks"], chosen["accounting"]["blocks"]):
            zone = block["zone"]
            band = mapping.get((zone["method"], zone["calibration"], zone["band"])) if zone else None
            lower, upper = dose["running_lower_s"], dose["running_upper_s"]
            valid = band is not None and lower is not None and upper is not None
            row = {"option_id": chosen["option_id"], "block_id": block["block_id"], "distance_m": dose["distance_m"],
                   "method": block["intensity_method"], "zone": zone, "research_band": band if valid else None,
                   "running_lower_s": lower, "running_upper_s": upper,
                   "status": "CALIBRATED_MAPPING" if valid else "ZONE_UNVERIFIED"}
            rows.append(row)
            if valid:
                totals[band][0] += numeric(lower)
                totals[band][1] += numeric(upper)
            elif dose["distance_m"]:
                unknown.append(row)
    lower, upper = sum(v[0] for v in totals.values()), sum(v[1] for v in totals.values())
    known = not unknown and upper > 0
    share = {"lower": display(totals["low"][0] / upper), "upper": display(min(Fraction(1), totals["low"][1] / lower)) if lower else None} if known else None
    ordering = (totals["low"][0] > totals["mid"][1] and totals["mid"][0] > totals["high"][1]) if known else None
    return {"status": "CALIBRATED_TIME_BOUNDS" if known else "ZONE_UNVERIFIED", "model": model, "blocks": rows,
            "time_seconds": {band: {"lower": display(v[0]), "upper": display(v[1])} for band, v in totals.items()},
            "low_time_share": share, "pyramidal_order_established": ordering,
            "preference": {"low_share_reference": "0.80", "order": "low > mid > high", "authority": "SOFT_PROVISIONAL"},
            "stationary_rest": "Retained in session duration; excluded from running-zone time.",
            "limitation": "Counts estimated running time by explicit method and calibration. Session counts and unqualified Garmin five-zone numbers do not define research zones."}


def calculate(facts, submission):
    event = Prepare.model_validate(submission)
    config = event.model_dump(mode="json")
    plan, snapshot = facts["plan"], facts["snapshot"]
    days = sorted({d for item in event.templates for d in item.dates})
    histories = {day: date_history(snapshot, day) for day in days}
    recent = {day: recent_long_run(facts, day, event.long_run.recent_lookback_days) for day in days} if event.long_run else {}
    target, remaining = plan["active_approved_m"], plan["remaining_m"]
    reasons = []
    if target is None:
        reasons.append("APPROVED_TARGET_MISSING")
    if remaining is None:
        reasons.append("COMPLETED_DISTANCE_UNKNOWN")
    if event.phase == "UNKNOWN" or not event.adaptation_objective:
        reasons.append("PHASE_OR_OBJECTIVE_MISSING")
    if event.long_run is None:
        reasons.append("LONG_RUN_SCORING_POLICY_MISSING")
    alternatives = {role: [] for role in ROLES}
    rejected, considered = [], 0
    template_map = {t["version_id"]: t for t in facts["templates"]}
    scores = {}

    def budget_exceeded():
        return {"status": "REVIEW", "reasons": ["CANDIDATE_BUDGET_EXCEEDED"], "selected": [], "alternatives": {},
                "enumeration": {"budget": event.candidate_budget, "exhaustive": False}, "target_m": target,
                "remaining_m": remaining, "l30_by_date": histories, "recent_long_runs": recent,
                "message": "Narrow the explicitly configured range or raise the engineering enumeration budget. No partial ranking is selected."}

    if target is not None and target > 0 and remaining is not None and remaining > 0:
        for chosen in event.templates:
            template = template_map[chosen.template_version_id]
            if template["role"] == "EASY":
                # Its original template dose is not the prescribed residual.
                # Wait for the higher-priority choices before checking its fit.
                continue
            if template["role"] == "LONG_RUN":
                if not event.long_run:
                    continue
                distances = range(event.long_run.minimum_m, event.long_run.maximum_m + 1, 100)
            else:
                distances = [template["accounting"]["total_m"]]
            for day in chosen.dates:
                for distance in distances:
                    considered += 1
                    if considered > event.candidate_budget:
                        return budget_exceeded()
                    item = option(facts, template, day, distance, histories)
                    if item is None:
                        rejected.append({"role":template["role"],"template_id":template["template_id"],
                                         "date":day,"distance_m":distance,"reason":"TEMPLATE_DISTANCE_BOUNDS"})
                        continue
                    if distance > remaining or item["time_fit"]["status"] != "INDIVIDUAL_WINDOW_FIT":
                        rejected.append({**item, "reason": "EXCEEDS_REMAINING" if distance > remaining else item["time_fit"]["reason"]})
                        continue
                    if template["role"] == "LONG_RUN":
                        item["_target_m"] = target
                        score, exact = long_score(item, config["long_run"], recent[day])
                        item["score"] = score
                        scores[item["option_id"]] = exact
                    alternatives[template["role"]].append(item)
    for role, items in alternatives.items():
        items.sort(key=lambda r: (scores.get(r["option_id"], 0), r["date"], r["template_id"], r["distance_m"], r["option_id"]))
    selected, used = [], 0
    conditional = {"status": "NOT_REQUESTED", "reasons": []}
    for role in ROLES:
        options = alternatives[role]
        if role == "EASY" and remaining is not None and remaining > used:
            residue = remaining - used
            for chosen in event.templates:
                template = template_map[chosen.template_version_id]
                if template["role"] != "EASY":
                    continue
                for day in chosen.dates:
                    considered += 1
                    if considered > event.candidate_budget:
                        return budget_exceeded()
                    item = option(facts, template, day, residue, histories)
                    if item is None:
                        rejected.append({"role":"EASY","template_id":template["template_id"],
                                         "date":day,"distance_m":residue,"reason":"TEMPLATE_DISTANCE_BOUNDS"})
                    elif item["time_fit"]["status"] != "INDIVIDUAL_WINDOW_FIT":
                        rejected.append({**item,"reason":item["time_fit"]["reason"]})
                    else:
                        item["allocation_reason"] = "Exact remaining metres in template-permitted easy volume; protected work unchanged."
                        options.append(item)
            options.sort(key=lambda r:(r["date"],r["template_id"],r["distance_m"],r["option_id"]))
        desired = event.choices.get(role)
        if desired and not any(o["option_id"] == desired for o in options):
            raise ValueError(f"The selected {role} alternative is unavailable under these exact inputs. Clear it or choose a current option.")
        candidate = next((o for o in options if o["option_id"] == desired), options[0] if options else None)
        if role == "SECOND_QUALITY" and candidate:
            if not desired:
                candidate = next((o for o in options if not second_quality_reasons(facts, o, selected, event, used, remaining)), candidate)
            why = second_quality_reasons(facts, candidate, selected, event, used, remaining)
            conditional = {"status": "OMITTED_FOR_REVIEW" if why else "CONDITIONALLY_INCLUDED", "reasons": why,
                           "minimum_spacing_s": str(event.second_quality_min_spacing_s) if event.second_quality_min_spacing_s is not None else None,
                           "readiness_state": facts["readiness"]["state"],
                           "selected_date": candidate["date"] if not why else None,
                           "explanation": "Long-run and primary-quality objectives take precedence. The second quality session is movable or replaceable with easy volume; scheduling must recheck its spacing."}
            if why:
                continue
        if candidate:
            if used + candidate["distance_m"] > (remaining or 0):
                reasons.append(role + "_DOES_NOT_FIT_REMAINING_TARGET")
                continue
            selected.append(candidate)
            used += candidate["distance_m"]
    if remaining and not alternatives["LONG_RUN"]:
        reasons.append("LONG_RUN_UNAVAILABLE")
    if remaining and not alternatives["PRIMARY_QUALITY"]:
        reasons.append("PRIMARY_QUALITY_UNAVAILABLE")
    if remaining is not None and used != remaining:
        reasons.append("EXACT_EASY_ALLOCATION_REQUIRES_SCHEDULER")
    if facts["readiness"]["state"] != "ORDINARY":
        reasons.append("READINESS_REVIEW")
    for item in selected:
        if item["exposure"]["warning"] == "SESSION_DISTANCE_REVIEW":
            reasons.append("SESSION_DISTANCE_REVIEW")
    required_templates = {role: any(t["role"] == role for t in facts["templates"]) for role in ROLES}
    impossible = (remaining or 0) > 0 and event.long_run is not None and required_templates["LONG_RUN"] and not alternatives["LONG_RUN"] and bool(rejected) and all(r["reason"] not in {"MISSING_PACE_EVIDENCE", "UNKNOWN_AVAILABILITY"} for r in rejected if r["role"] == "LONG_RUN")
    return {"status": "CONFLICT" if impossible else "REVIEW" if reasons else "CANDIDATES_PREPARED",
            "reasons": sorted(set(reasons)), "target_m": target, "original_approved_m": plan["original_approved_m"],
            "completed_m": plan["completed_m"], "remaining_m": remaining, "overage_m": plan["overrun_m"],
            "selected_total_m": used, "unallocated_m": max(0, remaining - used) if remaining is not None else None,
            "phase": event.phase, "adaptation_objective": event.adaptation_objective,
            "selected": selected, "alternatives": alternatives, "rejected": rejected,
            "long_run_alternative": next((o for o in alternatives["LONG_RUN"] if not any(s["option_id"] == o["option_id"] for s in selected)), None),
            "l30_by_date": histories, "recent_long_runs": recent, "conditional_quality": conditional,
            "readiness": facts["readiness"], "observed_classification": facts["labels"],
            "intensity": intensity(selected, template_map, config["intensity_model"]),
            "enumeration": {"budget": event.candidate_budget, "considered": considered, "exhaustive": True},
            "priority": ["LONG_RUN", "PRIMARY_QUALITY", "CONDITIONAL_SECOND_QUALITY", "EXACT_EASY_REMAINDER"],
            "tie_break": "Exact rational score, START date, template ID, distance, option ID. Undefined history terms omitted visibly.",
            "scheduling_status": "JOINT_PLACEMENT_UNVALIDATED", "activation_status": "BLOCKED",
            "limitation": "Provisional workout objectives, not a physiological optimum or clearance. An individual window fit is not proof that all sessions fit together."}


def current(db, week):
    if not wi.table(db, "workout_candidate_versions"):
        return None
    row = db.execute("SELECT payload FROM workout_candidate_versions WHERE week=? ORDER BY revision DESC LIMIT 1", (week,)).fetchone()
    return json.loads(row[0]) if row else None


def handoff_in_db(db, week, identity, expected_plan_revision):
    """P4 consumes the latest choices and exact current plan in its transaction."""
    record = current(db, week)
    plan = planner.current(db, week)
    if (not record or record["version_id"] != identity or not plan
            or plan["version_id"] != expected_plan_revision or record["plan_revision_id"] != expected_plan_revision):
        raise planner.Conflict("The workout choices or weekly plan changed. Prepare a current review before scheduling.")
    row = db.execute("SELECT inputs FROM workout_candidate_versions WHERE id=?", (identity,)).fetchone()
    facts = json.loads(row[0])
    if digest(facts) != record["input_hash"] or digest({k:v for k,v in record.items() if k != "version_id"}) != identity:
        raise ValueError("Saved workout inputs do not match their immutable identity.")
    return {"record": record, "inputs": facts}


def date_evidence(store, week, identity, proposed_date):
    first, last, _, _ = availability.week_bounds(week)
    day = availability.calendar_day(proposed_date)
    if not first <= day < last:
        raise ValueError("Choose a proposed START date within this London week.")
    with store.history() as db:
        row = db.execute("SELECT payload,inputs FROM workout_candidate_versions WHERE week=? AND id=?", (week, identity)).fetchone() if wi.table(db,"workout_candidate_versions") else None
        if row is None:
            raise KeyError("Workout candidate version not found in this week.")
        record, facts = json.loads(row[0]), json.loads(row[1])
        if record["schema_version"] != VERSION:
            return {"version_id":identity,"status":"REQUIRES_RECORDED_CODE"}
        return {"version_id":identity,"snapshot_id":record["snapshot_id"],"history":date_history(facts["snapshot"],proposed_date)}


def collect(db, week, event, at):
    plan = planner.current(db, week)
    if plan and plan["status"] == "COMPLETED":
        raise planner.Conflict("This week is closed. Its workout prescription is immutable; use an explicit closeout correction.")
    if plan is None or plan["version_id"] != event.expected_revision:
        raise planner.Conflict("The approved plan changed or is unavailable. Reopen the current week before selecting workouts.")
    row = db.execute("SELECT inputs FROM planner_revisions WHERE id=?", (plan["version_id"],)).fetchone()
    facts = json.loads(row[0])
    first, last, _, _ = availability.week_bounds(week)
    selected = []
    for choice in event.templates:
        record = wt.read_version(db, choice.template_id, version_id=choice.template_version_id, as_of=at)
        if record is None:
            raise ValueError("A selected workout template revision is unavailable at this decision.")
        if any(not first <= availability.calendar_day(day) < last for day in choice.dates):
            raise ValueError("Proposed START dates must fall within this London week.")
        if record["role"] == "LONG_RUN" and record["primary"] != "LONG_RUN":
            raise ValueError("A long-run objective requires a LONG_RUN primary category; marathon-specific work can remain a tag.")
        if record["role"] == "EASY" and (record["primary"] not in {"EASY_AEROBIC", "RECOVERY_EASY"} or any(b["kind"] == "WORK" for b in record["blocks"])):
            raise ValueError("An easy-volume role must use an easy category without protected work repetitions.")
        selected.append(record)
    snapshot = facts["snapshot"]
    if event.intensity_model and event.intensity_model.evidence_known_at > wi.utc(at):
        raise ValueError("Intensity calibration cannot be first known after this decision.")
    frozen_row = fm_snapshots.get_row(db, snapshot["header"]["id"])
    frozen = fitness.unpack(frozen_row["result"])
    prepared_readiness = readiness.evaluate_in_db(db, readiness.Request(snapshot_id=snapshot["header"]["id"],
        scope=readiness.Scope(week=week), policy_version=event.readiness_policy_version))
    query = calendar_fit.Check(week=week, availability_version_id=(facts["availability"] or {}).get("version_id", "0" * 64),
        preferences_version_id=facts["preferences"]["version_id"], sessions=[], earliest_start_utc=snapshot["header"]["event_cutoff"],
        occupied=[calendar_fit.Occupied(id=str(r["activity_id"]), kind="RUNNING", start_utc=r["start_utc"], end_utc=r["end_utc"]) for r in plan["occupied_intervals"]])
    return {"plan": plan, "snapshot": snapshot, "templates": selected, "labels": frozen["lineage"]["classification"],
            "readiness": prepared_readiness, "calendar": calendar_fit.check_calendar(db, query)}


def prepare(store, week, raw):
    availability.week_bounds(week)
    Prepare.model_validate(raw)
    with store.connect(create=True, write=True) as db:
        return prepare_in_db(db, week, raw)


def prepare_in_db(db, week, raw, *, at=None):
    """Allow P4 refresh to record new P3 facts in the same atomic transaction."""
    availability.week_bounds(week)
    event = Prepare.model_validate(raw)
    submitted = event.model_dump(mode="json")
    request_hash = digest({"week": week, "submitted": submitted})
    db.execute(SCHEMA)
    prior_request = db.execute("SELECT request_hash,payload FROM workout_candidate_versions WHERE request_id=?", (event.request_id,)).fetchone()
    if prior_request:
        if prior_request[0] != request_hash:
            raise planner.Conflict("This request ID already records different workout inputs.")
        return {"record": json.loads(prior_request[1]), "replayed": True}
    prior = current(db, week)
    if event.expected_candidates != (prior["version_id"] if prior else None):
        raise planner.Conflict("Workout choices changed. Reopen the current candidates before editing.")
    at = at or availability.now()
    facts = collect(db, week, event, at)
    result = calculate(facts, submitted)
    config = {k: submitted[k] for k in ("phase", "adaptation_objective", "long_run", "readiness_policy_version", "second_quality_min_spacing_s", "intensity_model", "candidate_budget")}
    config.update(version=VERSION, evidence_status="PROVISIONAL", distance_grid_m=100,
                  block_adjustment="Last permitted easy block first; preserve work/rest/repetition structure.")
    record = {"schema_version": VERSION, "week": week, "revision": prior["revision"] + 1 if prior else 1,
              "previous_id": prior["version_id"] if prior else None, "created_at": at, "actor": event.actor, "reason": event.reason,
              "submitted": submitted, "configuration": {**config, "version_id": digest(config)},
              "plan_revision_id": facts["plan"]["version_id"], "snapshot_id": facts["plan"]["snapshot_id"],
              "source_versions": facts["plan"]["source_versions"], "input_hash": digest(facts), "result": result,
              "interpretation_time": "Current recorded workout policy applied to the selected frozen snapshot; no earlier prescription or calibration selection is inferred.",
              "handoff": {"schema_version": "workout-candidate-handoff-v1", "plan_revision_id": facts["plan"]["version_id"],
                  "snapshot_id": facts["plan"]["snapshot_id"], "templates": facts["templates"], "calendar": facts["calendar"],
                  "target_m": facts["plan"]["active_approved_m"], "remaining_m": facts["plan"]["remaining_m"],
                  "priorities": list(ROLES), "date_specific_history": "result.l30_by_date; changed dates require a new frozen-input evaluation",
                  "alternatives": "result.alternatives", "selected": "result.selected", "activation_authority": False}}
    record["version_id"] = digest(record)
    db.execute("INSERT INTO workout_candidate_versions VALUES (?,?,?,?,?,?,?,?)", (record["version_id"], week, record["revision"],
        record["previous_id"], event.request_id, request_hash, encoded(record), encoded(facts)))
    return {"record": record, "replayed": False}

def read(store, week, identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            row = db.execute("SELECT payload FROM workout_candidate_versions WHERE week=? AND id=?", (week, identity)).fetchone() if wi.table(db, "workout_candidate_versions") else None
            return json.loads(row[0]) if row else None
        record, plan = current(db, week), planner.current(db, week)
        versions = [dict(row) for row in db.execute("SELECT id,revision,previous_id FROM workout_candidate_versions WHERE week=? ORDER BY revision DESC", (week,))] if record else []
        return {"week": week, "current": record, "versions": versions, "plan": plan,
                "current_plan_matches": bool(record and plan and record["plan_revision_id"] == plan["version_id"])}


def replay(store, week, identity):
    availability.week_bounds(week)
    with store.history() as db:
        row = db.execute("SELECT payload,inputs FROM workout_candidate_versions WHERE week=? AND id=?", (week, identity)).fetchone() if wi.table(db, "workout_candidate_versions") else None
        if row is None:
            raise KeyError("Workout candidate version not found in this week.")
        record, facts = json.loads(row[0]), json.loads(row[1])
        if record["schema_version"] != VERSION:
            return {"version_id": identity, "status": "REQUIRES_RECORDED_CODE"}
        same = (digest(facts) == record["input_hash"] and calculate(facts, record["submitted"]) == record["result"]
                and digest({k: v for k, v in record.items() if k != "version_id"}) == identity)
        return {"version_id": identity, "status": "IDENTICAL" if same else "MISMATCH"}
