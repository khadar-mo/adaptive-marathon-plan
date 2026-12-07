"""P4 transactional exact-distance scheduling, candidate consent and replay."""
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
import json
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_serializer

import availability
from availability import digest, encoded, Input
import calendar_fit
import fitness
import fm_snapshots
import planner
import progression
import schedule_solver
import workout_candidates as wc
import workout_templates as wt
import workload_inputs as wi

VERSION = "exact-scheduling-v1"
SCHEMA = """CREATE TABLE IF NOT EXISTS scheduling_versions (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, revision INTEGER NOT NULL, previous_id TEXT,
 request_id TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL, payload TEXT NOT NULL,
 inputs TEXT NOT NULL, UNIQUE(week, revision))"""


class Weights(Input):
    concentration: wt.Quantity
    spike: wt.Quantity
    hard_adjacency: wt.Quantity
    strength_adjacency: wt.Quantity
    moved: wt.Quantity

    @field_serializer("*")
    def decimal_strings(self,value):
        return format(value,"f")


class Strength(calendar_fit.Occupied):
    kind: Literal["NON_RUNNING"] = "NON_RUNNING"


class StrengthPolicy(Input):
    version: Literal["heavy-strength-proximity-v1"] = "heavy-strength-proximity-v1"
    threshold_s: wt.Quantity = Field(default=Decimal("86400"), le=604800)
    lambda_sc: wt.Quantity | None = None
    heavy_lower: dict[str, Literal["yes", "no", "unknown"]] = Field(default_factory=dict, max_length=128)

    @field_serializer("threshold_s", "lambda_sc")
    def exact(self, value):
        return format(value, "f") if value is not None else None


class Configuration(Input):
    weights: Weights | None = None
    minimum_session_spacing_s: wt.Quantity | None = Field(default=None,le=604800)
    quality_spacing_s: wt.Quantity | None = Field(default=None,le=604800)
    strength_spacing_s: wt.Quantity | None = Field(default=None,le=604800)
    maximum_easy_sessions: int = Field(default=7, ge=0, le=10)
    search_budget: int = Field(default=2000, ge=0, le=20000)
    fixed_starts: dict[wt.Key, calendar_fit.Instant] = Field(default_factory=dict, max_length=16)
    strength_sessions: list[Strength] = Field(default_factory=list, max_length=32)
    strength_policy: StrengthPolicy | None = None

    @field_serializer("minimum_session_spacing_s","quality_spacing_s","strength_spacing_s")
    def decimal_strings(self,value):
        return format(value,"f") if value is not None else None


class Reallocate(planner.Event):
    expected_schedule: planner.Hash | None
    candidates_version: planner.Hash
    config: Configuration
    note: str = Field(default="", max_length=8000)


class Approve(planner.Event):
    expected_schedule: planner.Hash
    candidate_id: planner.Hash
    warning_ids: list[planner.Hash] = Field(default_factory=list, max_length=100)
    confirm: Literal[True]


class AuthorityContext(planner.ContextEvent):
    readiness_policy_version: str


def current(db, week):
    if not wi.table(db, "scheduling_versions"):
        return None
    row=db.execute("SELECT payload FROM scheduling_versions WHERE week=? ORDER BY revision DESC LIMIT 1",(week,)).fetchone()
    return json.loads(row[0]) if row else None


def authority(db, week, facts, at, ingress_active=False):
    plan=facts["plan"]
    event=AuthorityContext(request_id="scheduling-input-check", expected_revision=plan["version_id"],
        actor="Input comparison",reason="Check material current inputs before activation",snapshot_id=plan["snapshot_id"],
        readiness_policy_version=facts["candidate"]["submitted"]["readiness_policy_version"])
    selected=json.loads(db.execute("SELECT inputs FROM planner_revisions WHERE id=?",(plan["version_id"],)).fetchone()[0])
    return progression.input_authority(db,week,event,at,selected,ingress_active)


def strength_occupancy(records, week, spacing_s, proximity_s="86400"):
    """Scope known intervals by elapsed UTC, never by the source's local date.

    An unknown instant is an interval of possible starts, not an invented
    measurement time. Unknown ends cannot prove a past session irrelevant.
    """
    _,_,lower,upper=availability.week_bounds(week)
    margin=timedelta(seconds=max(calendar_fit.whole_seconds(proximity_s),calendar_fit.whole_seconds(spacing_s or "0")))
    strength,unknown=[],[]
    for record in records:
        if record["kind"]!="strength" or record["status"]=="not_completed": continue
        seconds=calendar_fit.whole_seconds(record["duration_s"]) if record.get("duration_s") is not None else None
        start=wi.stamp(record["observed_at"]) if record.get("observed_at") else None
        if start is not None and seconds is not None:
            try: end=start+timedelta(seconds=seconds)
            except OverflowError:
                unknown.append(record["version_id"])
                continue
            if start<end and end>lower-margin and start<upper+margin:
                strength.append({"id":"strength-"+record["version_id"],"kind":"NON_RUNNING",
                    "start_utc":start.isoformat(),"end_utc":end.isoformat()})
            continue
        local_day=datetime.combine(availability.calendar_day(record["local_date"]),time(),ZoneInfo(record["timezone"]))
        possible_start=start or local_day.astimezone(timezone.utc)
        try:
            possible_end=((start or (local_day+timedelta(days=1)).astimezone(timezone.utc))+timedelta(seconds=seconds)) if seconds is not None else None
        except OverflowError:
            possible_end=None
        if possible_start<upper+margin and (possible_end is None or possible_end>lower-margin):
            unknown.append(record["version_id"])
    return strength,unknown


def collect(db, week, event, at, ingress_active=False):
    handoff=wc.handoff_in_db(db,week,event.candidates_version,event.expected_revision)
    inputs, candidate=handoff["inputs"],handoff["record"]
    plan=planner.current(db,week)
    templates={t["template_id"] for t in inputs["templates"]}
    if event.config.fixed_starts.keys()-templates:
        raise ValueError("Fixed starts must refer to a selected template ID.")
    snapshot=fm_snapshots.get_row(db,plan["snapshot_id"])
    records=fitness.unpack(snapshot["inputs"])["g5"]["context_records"]
    strength,unknown=strength_occupancy(records,week,event.config.strength_spacing_s,
        event.config.strength_policy.threshold_s if event.config.strength_policy else "86400")
    strength.extend(s.model_dump() for s in event.config.strength_sessions)
    occupied=[{"id":"actual-"+str(r["activity_id"]),"kind":"RUNNING","start_utc":r["start_utc"],"end_utc":r["end_utc"]} for r in plan["occupied_intervals"]]
    query=calendar_fit.Check(week=week, availability_version_id=plan["source_versions"]["availability"] or "0"*64,
        preferences_version_id=plan["source_versions"]["preferences"], sessions=[],
        earliest_start_utc=inputs["snapshot"]["header"]["event_cutoff"],occupied=[calendar_fit.Occupied.model_validate(o) for o in occupied+strength])
    facts={"plan":plan,"candidate":candidate,"workouts":inputs,"calendar":calendar_fit.check_calendar(db,query),
           "calendar_query":query.model_dump(),"strength_intervals":strength,"unknown_strength":unknown,
           "strength_assumption":"A supplied strength observed_at is its declared start; no date-only instant is fabricated."}
    facts["current_inputs"]=authority(db,week,facts,at,ingress_active)
    return facts


def warnings_for(facts, result, candidate_id):
    warnings=[]
    def add(code, explanation, source=None):
        value={"candidate_id":candidate_id,"code":code,"explanation":explanation,"source":source}
        warnings.append({**value,"warning_id":digest(value)})
    for s in result["sessions"]:
        exposure=s["exposure"]
        if exposure["warning"]=="SESSION_DISTANCE_REVIEW":
            add("SESSION_DISTANCE_REVIEW","This session exceeds 1.10 of the known preceding 30-day maximum. This is exposure context, not an injury probability.",s["session_id"])
        elif exposure["status"] != "CALCULABLE":
            add("SESSION_HISTORY_UNKNOWN","The proposed date's preceding 30-day census or positive denominator is not established.",s["session_id"])
    if result["score"] and any(result["score"]["lost_primary_objectives"]):
        add("PRIMARY_OBJECTIVE_LOST","Exact volume requires dropping a long-run or principal-quality objective. This significant change needs this candidate's explicit approval.")
    if result["score"] and result["score"]["altered_quality_stimulus"]:
        for change in result["score"]["quality_stimulus_changes"]:
            add("QUALITY_STIMULUS_ALTERED",
                f'{change["role"]} stimulus {change["reason"].lower()}: protected work {change["before_work_m"]:,} m → {change["after_work_m"]:,} m. '
                'The saved work/recovery/intensity alternative requires approval of this exact allocation; easy-volume adjustment alone does not grant it.',change)
    before=[s for s in facts["plan"]["sessions"] if s["actual_activity_id"] is None]
    if before and len(result["sessions"]) < len(before):
        add("CONCENTRATION_REVIEW","The same remaining metres occupy fewer sessions than the previous allocation.")
    state=facts["workouts"]["readiness"]["state"]
    if state!="ORDINARY":
        add("READINESS_REVIEW","Frozen readiness is "+state+". Missing evidence is not medical clearance.")
    if facts["unknown_strength"]:
        add("STRENGTH_TIME_UNKNOWN","Declared strength lacks a start instant or duration; temporal feasibility cannot be certified.",facts["unknown_strength"])
    for reason in facts.get("recovery_review", []):
        add(reason,"Recovery or strength placement requires review; this is not medical clearance.")
    return warnings


def disposition(facts,result,config,approved=False):
    blockers=[]
    if facts["plan"]["accounting"].get("race_accounting",{}).get("status")=="LINK_REVIEW_REQUIRED":
        blockers.append("RACE_LINK_REVIEW_REQUIRED")
    blockers.extend(facts.get("recovery_review", []))
    if result["status"]!="FEASIBLE": blockers.append("H1_H2_NOT_DEMONSTRATED")
    if not facts["plan"]["approvals"]: blockers.append("TARGET_APPROVAL_MISSING")
    if not facts["current_inputs"]["eligible"]: blockers.append(facts["current_inputs"]["state"])
    if config["weights"] is None or any(config[k] is None for k in ("minimum_session_spacing_s","quality_spacing_s","strength_spacing_s")):
        blockers.append("SCHEDULING_POLICY_UNCONFIGURED")
    policy=facts["candidate"]["submitted"]
    if facts["plan"]["remaining_m"] and (policy["phase"]=="UNKNOWN" or not policy["adaptation_objective"] or policy["long_run"] is None):
        blockers.append("WORKOUT_POLICY_UNCONFIGURED")
    if facts["unknown_strength"]: blockers.append("STRENGTH_TIME_UNKNOWN")
    if facts["workouts"]["readiness"]["state"] in ("PAIN_OR_ILLNESS_REVIEW","PERSISTENT_CONCERN"):
        blockers.append("H0_REVIEW_REQUIRED")
    if result["status"]=="IMPOSSIBLE": return "CONFLICT",blockers
    if result["status"]!="FEASIBLE": return "CONFLICT",blockers
    if blockers: return "REVIEW",blockers
    if result["warnings"] and not approved: return "PENDING_APPROVAL",[]
    return "ACTIVE",[]


def internal_sessions(plan, result):
    # Linked completed prescriptions are byte-for-byte retained by P0.
    sessions=[s["submitted"] for s in plan["sessions"] if s["actual_activity_id"] is not None]
    used={s["session_id"] for s in sessions}
    for s in result["sessions"]:
        key=s["session_id"]
        while key in used: key+="-future"
        used.add(key)
        def boundary(value):
            local=wi.stamp(value).astimezone(schedule_solver.LONDON)
            return {"local":local.replace(tzinfo=None).isoformat(),"offset":local.strftime("%z")[:3]+":"+local.strftime("%z")[3:]}
        sessions.append({"session_id":key,"category":s["category"],"purpose":s["purpose"],"distance_m":s["distance_m"],
            "start":boundary(s["start_utc"]),"end":boundary(s["end_utc"]),"upper_duration_s":s["upper_duration_s"],
            "segments":[{**b,"distance_m":s["distances_m"][b["block_id"]]} for b in s["blocks"]],"tags":s["tags"],
            "priority":wt.ROLES.index(s["role"]),"source_refs":[s["template_version_id"],"role:"+s["role"]]})
    return sessions


def persist(db,week,submitted,facts,result,prior,at,decision=None,*,cause_code="SCHEDULE_ONLY"):
    config=submitted["config"]
    status,blockers=disposition(facts,result,config,bool(decision))
    result={**result,"lifecycle_status":status,"activation_blockers":blockers}
    continuation={"schema_version":VERSION,"candidate_id":result["candidate_id"],"result":result,
                  "current_inputs":facts["current_inputs"],"decision":decision,
                  "source_candidates":facts["candidate"]["version_id"],"input_hash":digest(facts)}
    plan=facts["plan"]
    raw={"action":"EDIT_SESSIONS","request_id":"schedule-"+digest({"week":week,"request":submitted["request_id"]}),
        "expected_revision":plan["version_id"],"actor":submitted["actor"],"reason":submitted["reason"],
        "cause_code":cause_code,"snapshot_id":plan["snapshot_id"],
        "goal_version":plan["source_versions"]["goal"],"preferences_version":plan["source_versions"]["preferences"],
        "availability_version":plan["source_versions"]["availability"],"sessions":internal_sessions(plan,result)}
    saved=planner.save_in_db(db,week,raw,at=at,scheduling=continuation)["record"]
    record={"schema_version":VERSION,"week":week,"revision":prior["revision"]+1 if prior else 1,
        "previous_id":prior["version_id"] if prior else None,"created_at":at,"submitted":submitted,
        "input_hash":digest(facts),"source_plan_revision":plan["version_id"],"planner_revision_id":saved["version_id"],
        "candidate_version_id":facts["candidate"]["version_id"],"cause_code":cause_code,
        "before":plan["sessions"],"result":result,"decision":decision,
        "source_versions":plan["source_versions"],"snapshot_id":plan["snapshot_id"]}
    record["version_id"]=digest(record)
    db.execute("INSERT INTO scheduling_versions VALUES (?,?,?,?,?,?,?,?)",(record["version_id"],week,record["revision"],
        record["previous_id"],submitted["request_id"],digest({"week":week,"submitted":submitted}),encoded(record),encoded(facts)))
    return {"record":record,"replayed":False}


def prepare_in_db(db,week,raw,*,at=None,ingress_active=False):
    event=Reallocate.model_validate(raw); submitted=event.model_dump(mode="json")
    db.execute(SCHEMA)
    replay=db.execute("SELECT request_hash,payload FROM scheduling_versions WHERE request_id=?",(event.request_id,)).fetchone()
    if replay:
        if replay[0]!=digest({"week":week,"submitted":submitted}): raise planner.Conflict("Request ID already records a different scheduling decision.")
        return {"record":json.loads(replay[1]),"replayed":True}
    prior=current(db,week)
    if event.expected_schedule!=(prior["version_id"] if prior else None): raise planner.Conflict("The allocation changed. Reopen its current revision.")
    at=at or availability.now()
    # Editing an existing allocation advances P0. Its old P3 handoff remains
    # invalid; record an actual fresh P3 evaluation on that exact new P0 before
    # consuming it. This retains all explicit policy, dates and chosen options.
    candidates=wc.current(db,week)
    if (prior and prior["planner_revision_id"]==event.expected_revision and candidates
            and candidates["version_id"]==event.candidates_version
            and candidates["plan_revision_id"]!=event.expected_revision):
        fresh=wc.prepare_in_db(db,week,{**candidates["submitted"],"request_id":"schedule-p3-"+digest(submitted),
            "expected_revision":event.expected_revision,"expected_candidates":candidates["version_id"],
            "actor":event.actor,"reason":"Reevaluate saved explicit workout choices for this allocation edit."},at=at)["record"]
        event=event.model_copy(update={"candidates_version":fresh["version_id"]})
    facts=collect(db,week,event,at,ingress_active)
    result=schedule_solver.solve(facts,submitted["config"])
    # The independent fixed checker is an additional certificate, not authority
    # for our chosen dates, starts or spacing. solve() checks that exact witness.
    if result["status"]=="FEASIBLE" and result["sessions"]:
        query=calendar_fit.Check.model_validate({**facts["calendar_query"],"sessions":[{k:s[k] for k in ("session_id","template_id","template_version_id","distances_m")} for s in result["sessions"]],"search_budget":20000})
        result["fixed_calendar_check"]=calendar_fit.check_calendar(db,query)
        if result["fixed_calendar_check"]["status"]=="IMPOSSIBLE":
            raise ValueError("The independent fixed-session check contradicted the selected witness; allocation remains uncommitted.")
    else: result["fixed_calendar_check"]=None
    result["candidate_id"]=digest({"inputs":digest(facts),"allocation":result})
    result["warnings"]=warnings_for(facts,result,result["candidate_id"])
    return persist(db,week,submitted,facts,result,prior,at)


def reallocate_week(store,week,raw):
    availability.week_bounds(week)
    Reallocate.model_validate(raw)
    with store.connect(create=True,write=True) as db:
        return prepare_in_db(db,week,raw,ingress_active=bool(store.active_provider_attempts))


def approve(store,week,raw):
    availability.week_bounds(week)
    event=Approve.model_validate(raw)
    with store.connect(create=True,write=True) as db:
        if wi.table(db,"scheduling_versions"):
            replay=db.execute("SELECT payload FROM scheduling_versions WHERE request_id=?",(event.request_id,)).fetchone()
            if replay:
                record=json.loads(replay[0]); decision=record.get("decision") or {}
                if record["week"]!=week or any(decision.get(k)!=v for k,v in event.model_dump().items()):
                    raise planner.Conflict("Request ID already records a different allocation action.")
                return {"record":record,"replayed":True}
        prior=current(db,week)
        if not prior or prior["version_id"]!=event.expected_schedule or prior["result"]["candidate_id"]!=event.candidate_id:
            raise planner.Conflict("This allocation is no longer the current candidate.")
        plan=planner.current(db,week)
        if plan["version_id"]!=event.expected_revision or plan["version_id"]!=prior["planner_revision_id"]:
            raise planner.Conflict("The plan changed after this allocation.")
        if (wc.current(db,week) or {}).get("version_id")!=prior["candidate_version_id"]:
            raise planner.Conflict("Workout choices changed after this allocation. Reallocate before approving.")
        if set(event.warning_ids)!={w["warning_id"] for w in prior["result"]["warnings"]}:
            raise ValueError("Explicitly acknowledge every warning on this exact allocation.")
        facts=json.loads(db.execute("SELECT inputs FROM scheduling_versions WHERE id=?",(prior["version_id"],)).fetchone()[0])
        at=availability.now()
        checked=authority(db,week,facts,at,bool(store.active_provider_attempts))
        if not checked["eligible"]: raise planner.Conflict("Material inputs changed or are awaiting publication. Reallocate before approving.")
        facts["plan"]=plan
        facts["current_inputs"]=checked
        submitted={**prior["submitted"],**{k:getattr(event,k) for k in ("request_id","actor","reason","expected_revision","expected_schedule")}}
        decision={**event.model_dump(),"action":"APPROVE_EXACT_ALLOCATION","decided_at":at}
        status,blockers=disposition(facts,prior["result"],submitted["config"],True)
        if status!="ACTIVE": raise ValueError("Activation still requires: "+", ".join(blockers))
        return persist(db,week,submitted,facts,prior["result"],prior,at,decision)


def refresh_in_db(db,week,plan,source_ids,at,ingress_active=False):
    """Called by #56's durable transaction. Never invent an old explicit choice."""
    old=current(db,week)
    candidates=wc.current(db,week)
    if not old or not candidates:
        return {"status":"NO_SAVED_SCHEDULING_POLICY","plan_revision":plan["version_id"]}
    key=digest({"week":week,"plan":plan["version_id"],"sources":source_ids})
    p3raw={**candidates["submitted"],"request_id":"p4-refresh-"+key,"expected_revision":plan["version_id"],
        "expected_candidates":candidates["version_id"],"actor":"Automatic input reconciliation",
        "reason":"Reevaluate the prior explicit templates, dates and policy on new frozen facts; no approval granted."}
    try:
        fresh=wc.prepare_in_db(db,week,p3raw,at=at)["record"]
    except (ValueError,planner.Conflict) as error:
        return {"status":"WORKOUT_REVIEW_REQUIRED","reason":str(error),"plan_revision":plan["version_id"],"previous_candidates":candidates["version_id"]}
    raw={**old["submitted"],"request_id":"p4-auto-"+key,"expected_revision":plan["version_id"],
        "expected_schedule":old["version_id"],"candidates_version":fresh["version_id"],
        "actor":"Automatic input reconciliation","reason":"Exact approved target reallocation after committed source changes."}
    result=prepare_in_db(db,week,raw,at=at,ingress_active=ingress_active)["record"]
    return {"status":"REALLOCATED","schedule_version":result["version_id"],"plan_revision":result["planner_revision_id"],"candidate_version":fresh["version_id"]}


def read(store,week,identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            row=db.execute("SELECT payload FROM scheduling_versions WHERE week=? AND id=?",(week,identity)).fetchone() if wi.table(db,"scheduling_versions") else None
            return json.loads(row[0]) if row else None
        record=current(db,week)
        plan=planner.current(db,week)
        versions=[dict(r) for r in db.execute("SELECT id,revision,previous_id FROM scheduling_versions WHERE week=? ORDER BY revision DESC",(week,))] if record else []
        matches=bool(record and plan and record["planner_revision_id"]==plan["version_id"])
        return {"week":week,"current":record,"versions":versions,"plan":plan,"candidates":wc.current(db,week),
                "current_plan_matches":matches,"effective_status":plan["status"] if plan else "DRAFT"}


def replay(store,week,identity):
    with store.history() as db:
        row=db.execute("SELECT payload,inputs FROM scheduling_versions WHERE week=? AND id=?",(week,identity)).fetchone() if wi.table(db,"scheduling_versions") else None
        if row is None: raise KeyError("Allocation version not found.")
        record,facts=json.loads(row[0]),json.loads(row[1])
        if record["schema_version"]!=VERSION: return {"status":"REQUIRES_RECORDED_CODE","version_id":identity}
        # Approved continuations retain the solved candidate; their exact consent
        # and final P0 output are independently hashed and replayed too.
        actual={k:v for k,v in record["result"].items() if k not in ("candidate_id","warnings","fixed_calendar_check","lifecycle_status","activation_blockers")}
        same=(digest(facts)==record["input_hash"] and digest({k:v for k,v in record.items() if k!="version_id"})==identity)
        if not record["decision"]: same=same and schedule_solver.solve(facts,record["submitted"]["config"])==actual
    return {"version_id":identity,"status":"IDENTICAL" if same else "MISMATCH"}
