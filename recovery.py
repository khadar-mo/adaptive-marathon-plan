"""P5: frozen feedback responses, separate reduction consent and joint S&C slots."""
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from itertools import product
import json
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_serializer, model_validator

import availability
from availability import Input, digest, encoded
import calendar_fit as cf
import context_data
import fitness
import fm_snapshots
import planner
import readiness
import schedule_solver as solver
import scheduling
import workout_candidates as wc
import workout_templates as wt
import workload_inputs as wi

VERSION="recovery-adaptation-v1"
SCHEMA="""CREATE TABLE IF NOT EXISTS recovery_versions (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, revision INTEGER NOT NULL, previous_id TEXT,
 request_id TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL, payload TEXT NOT NULL,
 inputs TEXT NOT NULL, UNIQUE(week,revision))"""
CONCERNS={"MIXED","PERSISTENT_CONCERN","PAIN_OR_ILLNESS_REVIEW"}


class ReviewRequired(ValueError):
    """Recorded policy cannot be applied to changed inputs without user review."""


class Window(Input):
    start_utc: cf.Instant
    end_utc: cf.Instant

    @model_validator(mode="after")
    def ordered(self):
        if wi.stamp(self.end_utc)<=wi.stamp(self.start_utc):
            raise ValueError("Strength availability must have a positive elapsed duration.")
        return self


class PlannedStrength(Input):
    session_id: wt.Key
    name: wt.ShortText
    duration_s: wt.Quantity = Field(gt=0, le=604800)
    heavy_lower: Literal["yes","no","unknown"] = "unknown"
    windows: list[Window] = Field(default_factory=list,max_length=21)
    completed_record_id: wt.Hash | None = None
    exercises: list[context_data.Exercise] = Field(default_factory=list,max_length=100)
    note: str = Field(default="",max_length=5000)

    @field_serializer("duration_s")
    def exact(self,value): return format(value,"f")


class Configuration(Input):
    readiness_policy_version: str = Field(default=readiness.DEFAULT_POLICY,min_length=1,max_length=120)
    response: Literal["REARRANGE","EASY_INSTEAD_OF_QUALITY"] = "REARRANGE"
    lower_target_m: wt.Metres | None = None
    lower_target_reason: wt.Text | None = None
    lambda_sc: wt.Quantity | None = None
    h_sc_s: wt.Quantity = Field(default=Decimal("86400"),le=604800)
    placement_budget: int = Field(default=24,ge=1,le=128)
    planned_strength: list[PlannedStrength] = Field(default_factory=list,max_length=4)
    observed_heavy_lower: dict[wt.Hash,Literal["yes","no","unknown"]] = Field(default_factory=dict,max_length=100)

    @field_serializer("lambda_sc","h_sc_s")
    def exact(self,value): return format(value,"f") if value is not None else None

    @model_validator(mode="after")
    def coherent(self):
        if self.lower_target_m is not None and not self.lower_target_reason:
            raise ValueError("Explain the proposed lower target; no reduction dose is inferred.")
        if len({s.session_id for s in self.planned_strength})!=len(self.planned_strength):
            raise ValueError("Each planned strength session needs a distinct identity.")
        links=[s.completed_record_id for s in self.planned_strength if s.completed_record_id]
        if len(set(links))!=len(links):
            raise ValueError("One completed strength record cannot complete two planned sessions.")
        return self


class Apply(planner.Event):
    expected_recovery: planner.Hash | None
    expected_schedule: planner.Hash
    config: Configuration
    scheduling_config: scheduling.Configuration | None = None
    replace_workout_policy: bool = False
    note: str = Field(default="",max_length=8000)


class Approve(planner.Event):
    expected_recovery: planner.Hash
    candidate_id: planner.Hash
    warning_ids: list[planner.Hash] = Field(default_factory=list,max_length=100)
    confirm: Literal[True]


def current(db,week):
    row=db.execute("SELECT payload FROM recovery_versions WHERE week=? ORDER BY revision DESC LIMIT 1",(week,)).fetchone() if wi.table(db,"recovery_versions") else None
    return json.loads(row[0]) if row else None


def retry(db,week,request_id,payload,operation):
    row=db.execute("SELECT request_hash,payload FROM recovery_versions WHERE request_id=?",(request_id,)).fetchone() if wi.table(db,"recovery_versions") else None
    if row:
        if row[0]!=digest({"week":week,"operation":operation,"request":payload}):
            raise planner.Conflict("Request ID already records a different recovery decision.")
        return {"record":json.loads(row[1]),"replayed":True}


def overlap(a,b):
    return wi.stamp(a["start_utc"])<wi.stamp(b["end_utc"]) and wi.stamp(b["start_utc"])<wi.stamp(a["end_utc"])


def completion_timing(actual,week):
    """Reject definite non-overlap; a possible source-day overlap stays unknown."""
    _,_,lower,upper=availability.week_bounds(week)
    observed=actual.get("observed_at")
    if observed:
        start=wi.stamp(observed)
    else:
        if not actual.get("local_date") or not actual.get("timezone"):return "UNKNOWN"
        local=datetime.combine(availability.calendar_day(actual["local_date"]),time(),ZoneInfo(actual["timezone"]))
        start=local.astimezone(timezone.utc)
    if start>=upper:
        raise ReviewRequired("The completed strength session starts after the selected London week and cannot overlap it.")
    if actual.get("duration_s") is None:
        return "UNKNOWN"
    try:
        duration=timedelta(microseconds=solver.ceil_microseconds(actual["duration_s"]))
        latest_start=start if observed else (local+timedelta(days=1)).astimezone(timezone.utc)
        latest_end=latest_start+duration
    except OverflowError:
        return "UNKNOWN"
    if duration<=timedelta() or latest_end<=lower:
        raise ReviewRequired("The completed strength interval or possible source-date interval must overlap the selected London week to complete its planned session.")
    return "OVERLAPS_WEEK" if observed else "UNKNOWN"


def strength_inputs(db,week,config,facts,base_config):
    """Freeze observed classification, completion links and bounded real slots."""
    snapshot=fm_snapshots.get_row(db,facts["plan"]["snapshot_id"])
    records=fitness.unpack(snapshot["inputs"])["g5"]["context_records"]
    observed={r["record_id"]:r for r in records if r["kind"]=="strength"}
    classification={"strength-"+r["version_id"]:config["observed_heavy_lower"].get(key,"unknown") for key,r in observed.items()}
    linked=[];pending=[];unknown_completions=[]
    for s in config["planned_strength"]:
        link=s["completed_record_id"]
        if link:
            actual=observed.get(link)
            if not actual or actual["status"] not in ("completed","partial"):
                raise ReviewRequired("A completion link requires a frozen completed or partial strength record in this snapshot.")
            timing=completion_timing(actual,week)
            if timing=="UNKNOWN":unknown_completions.append(actual["version_id"])
            classification["strength-"+actual["version_id"]]=config["observed_heavy_lower"].get(link,s["heavy_lower"])
            linked.append({"planned_session_id":s["session_id"],"record_id":link,"version_id":actual["version_id"],"status":actual["status"],"timing":timing})
        else: pending.append(s)
    first,last,lower,upper=availability.week_bounds(week)
    cutoff=wi.stamp(facts["calendar_query"]["earliest_start_utc"])
    occupied=facts["calendar_query"]["occupied"]
    options=[]
    for s in pending:
        duration=timedelta(microseconds=solver.ceil_microseconds(s["duration_s"]))
        values={}
        for window in s["windows"]:
            a,b=wi.stamp(window["start_utc"]),wi.stamp(window["end_utc"])
            if a<lower or b>upper: raise ValueError("Planned strength windows must lie in the selected London week.")
            start=max(a,cutoff);latest=b-duration
            starts={start,latest}
            for item in occupied:
                starts.add(wi.stamp(item["end_utc"]))
                starts.add(wi.stamp(item["start_utc"])-duration)
            for item in facts["plan"]["sessions"]:
                if item["start"] and item["end"]:
                    starts.add(wi.stamp(item["end"]["utc"]))
                    starts.add(wi.stamp(item["start"]["utc"])-duration)
                    starts.add(wi.stamp(item["start"]["utc"])-duration-timedelta(microseconds=solver.ceil_microseconds(config["h_sc_s"])))
            for instant in sorted(starts):
                if instant<start or instant>latest: continue
                interval={"id":"planned-strength-"+s["session_id"],"kind":"NON_RUNNING","start_utc":instant.isoformat(),"end_utc":(instant+duration).isoformat()}
                if any(overlap(interval,o) for o in occupied): continue
                gap=wc.numeric(base_config["strength_spacing_s"] or "0")
                if any(o["kind"]=="RUNNING" and min(abs(solver.elapsed(wi.stamp(o["end_utc"]),instant)),
                    abs(solver.elapsed(instant+duration,wi.stamp(o["start_utc"]))))<gap for o in occupied): continue
                values[(interval["start_utc"],interval["end_utc"])]=interval
            classification["planned-strength-"+s["session_id"]]=s["heavy_lower"]
        options.append(list(values.values()))
    cases=[];nodes=0;exhausted=False
    # product pools only small per-session candidate lists (4 sessions ×21 slots).
    for combination in product(*options):
        if nodes>=config["placement_budget"]:
            exhausted=True;break
        nodes+=1
        if any(overlap(a,b) for i,a in enumerate(combination) for b in combination[i+1:]): continue
        query={**facts["calendar_query"],"occupied":[*occupied,*combination]}
        calendar=cf.check_calendar(db,cf.Check.model_validate(query))
        cases.append({"planned":list(combination),"calendar_query":query,"calendar":calendar})
    unresolved=bool(pending and not cases)
    if not cases:
        cases=[{"planned":[],"calendar_query":facts["calendar_query"],"calendar":facts["calendar"]}]
    relevant={s["id"] for s in facts["strength_intervals"]}
    relevant.update(s["id"] for case in cases for s in case["planned"])
    unknown=sorted(key for key in relevant if classification.get(key,"unknown")=="unknown")
    return {"cases":cases,"classification":classification,"links":linked,"unknown_heavy":unknown,"unknown_completions":unknown_completions,
        "placement_search":{"nodes":nodes,"budget":config["placement_budget"],"exhausted":exhausted,"ranking":"NOT_PROVEN",
            "explanation":"Bounded concrete starts inside runner-declared strength windows; an unsuccessful search is not a global impossibility proof."},
        "unresolved":unresolved,"required_planned_ids":[s["session_id"] for s in pending]}


def calculate(inputs):
    config=inputs["config"];strength=inputs["strength"];base=inputs["facts"]
    results=[]
    for index,case in enumerate(strength["cases"]):
        facts={**base,"calendar":case["calendar"],"calendar_query":case["calendar_query"],
               "strength_intervals":[*base["strength_intervals"],*case["planned"]]}
        cfg={**inputs["schedule_config"],"strength_sessions":[*inputs["schedule_config"]["strength_sessions"],*case["planned"]],
             "strength_policy":{"version":"heavy-strength-proximity-v1","threshold_s":config["h_sc_s"],"lambda_sc":config["lambda_sc"],"heavy_lower":strength["classification"]}}
        result=solver.solve(facts,cfg)
        score=result["score"]
        key=(result["status"]!="FEASIBLE",*(score["lost_primary_objectives"] if score else [1,1]),
             score["altered_quality_stimulus"] if score else 999,
             Fraction(int(score["context"]["numerator"]),int(score["context"]["denominator"])) if score else Fraction(),
             Fraction(int(score["disruption"]["numerator"]),int(score["disruption"]["denominator"])) if score else Fraction(),
             tuple((s["start_utc"],s["id"]) for s in case["planned"]),index)
        results.append((key,index,result))
    _,chosen,allocation=min(results,key=lambda r:r[0])
    return {"selected_index":chosen,"allocation":allocation,"alternatives":[{
        "index":i,"strength":strength["cases"][i]["planned"],"status":r["status"],"running_m":r["future_m"],
        "proximity_pairs":r["score"]["strength_adjacency"] if r["score"] else None,"score":r["score"],"search":r["search"]} for _,i,r in results],
        "joint_status":"FEASIBILITY_UNCERTAIN" if strength["unresolved"] or (inputs["config"]["planned_strength"] and allocation["status"]!="FEASIBLE") else allocation["status"]}


def prepare_in_db(db,week,raw,*,at=None,ingress_active=False,decision=None,operation="APPLY_FEEDBACK",request_payload=None):
    event=Apply.model_validate(raw);submitted=event.model_dump(mode="json");payload=request_payload or submitted
    previous=retry(db,week,event.request_id,payload,operation)
    if previous:return previous
    at=at or availability.now();prior=current(db,week);plan=planner.current(db,week);old_schedule=scheduling.current(db,week);candidate=wc.current(db,week)
    if not plan or plan["active_approved_m"] is None or not old_schedule or not candidate:
        raise ValueError("Prepare an approved weekly target, workout choices and scheduling policy before applying feedback.")
    if event.expected_revision!=plan["version_id"] or event.expected_recovery!=(prior["version_id"] if prior else None) or event.expected_schedule!=old_schedule["version_id"]:
        raise planner.Conflict("The plan, allocation or recovery review changed. Reopen the current revision.")
    if prior and candidate["version_id"]!=prior["candidate_version_id"] and not event.replace_workout_policy:
        raise planner.Conflict("Workout choices changed. Explicitly use the current workout policy before applying feedback.")
    source=deepcopy(candidate["submitted"] if not prior or event.replace_workout_policy else prior["base_workout_policy"])
    if plan.get("taper_lineage"):
        source["phase"]="TAPER"
        source["adaptation_objective"]="Recovery at the explicitly approved taper target; preserve supported intensity and explicit template choices, with separate review of any quality substitution."
    config=submitted["config"]
    state=readiness.evaluate_in_db(db,readiness.Request(snapshot_id=plan["snapshot_id"],policy_version=config["readiness_policy_version"],scope=readiness.Scope(week=week)))
    base_config=submitted["scheduling_config"] or (prior["base_schedule_config"] if prior else old_schedule["submitted"]["config"])
    base_config=scheduling.Configuration.model_validate(base_config).model_dump(mode="json")
    source["readiness_policy_version"]=config["readiness_policy_version"]
    changed=state["state"] in CONCERNS and config["response"]=="EASY_INSTEAD_OF_QUALITY"
    chosen=deepcopy(source)
    removed=[]
    if changed:
        templates={t["template_id"]:wt.read_version(db,t["template_id"],version_id=t["template_version_id"]) for t in source["templates"]}
        removed=[key for key,t in templates.items() if t["role"] in ("PRIMARY_QUALITY","SECOND_QUALITY")]
        chosen["templates"]=[t for t in source["templates"] if t["template_id"] not in removed]
        chosen["choices"]={k:v for k,v in source.get("choices",{}).items() if k not in ("PRIMARY_QUALITY","SECOND_QUALITY")}
        chosen["phase"]="RECOVERY_REVIEW"
        chosen["adaptation_objective"]="Replace principal/second quality with supported easy volume at the unchanged approved target; long-run objective retained for review."
    try:
        fresh=wc.prepare_in_db(db,week,{**chosen,"request_id":"recovery-p3-"+digest({"week":week,"request":event.request_id}),
            "expected_revision":plan["version_id"],"expected_candidates":candidate["version_id"],"actor":event.actor,"reason":event.reason},at=at)["record"]
    except ValueError as error:
        raise ReviewRequired(str(error)) from error
    effective={**base_config,"fixed_starts":{k:v for k,v in base_config["fixed_starts"].items() if k not in removed},
        "strength_policy":{"version":"heavy-strength-proximity-v1","threshold_s":config["h_sc_s"],"lambda_sc":config["lambda_sc"],"heavy_lower":{}}}
    allocation_request={"request_id":"recovery-allocation-"+digest({"week":week,"request":event.request_id}),"expected_revision":plan["version_id"],
        "expected_schedule":old_schedule["version_id"],"candidates_version":fresh["version_id"],"config":effective,"actor":event.actor,"reason":event.reason,"note":event.note}
    facts=scheduling.collect(db,week,scheduling.Reallocate.model_validate(allocation_request),at,ingress_active)
    strength=strength_inputs(db,week,config,facts,effective)
    review=[]
    if strength["unresolved"]:review.append("STRENGTH_PLACEMENT_UNRESOLVED")
    if strength["unknown_heavy"]:review.append("STRENGTH_HEAVINESS_UNKNOWN")
    if (facts["strength_intervals"] or config["planned_strength"]) and config["lambda_sc"] is None:review.append("STRENGTH_WEIGHT_UNCONFIGURED")
    facts={**facts,"recovery_review":review,"unknown_strength":sorted(set(facts["unknown_strength"]+strength["unknown_completions"]))}
    inputs={"schema_version":VERSION,"facts":facts,"config":config,"schedule_config":effective,"strength":strength,"readiness":state,"removed_quality_templates":removed}
    evaluation=calculate(inputs);index=evaluation["selected_index"];case=strength["cases"][index]
    selected_facts={**facts,"calendar":case["calendar"],"calendar_query":case["calendar_query"],"strength_intervals":[*facts["strength_intervals"],*case["planned"]]}
    selected_config={**effective,"strength_sessions":[*effective["strength_sessions"],*case["planned"]],
        "strength_policy":{**effective["strength_policy"],"heavy_lower":strength["classification"]}}
    result=deepcopy(evaluation["allocation"])
    result["fixed_calendar_check"]=None
    result["candidate_id"]=digest({"inputs":digest(selected_facts),"allocation":result})
    result["warnings"]=scheduling.warnings_for(selected_facts,result,result["candidate_id"])
    schedule=scheduling.persist(db,week,{**allocation_request,"config":selected_config},selected_facts,result,old_schedule,at,cause_code="RECOVERY_PROPOSAL")["record"]
    after=planner.current(db,week);target=after["active_approved_m"];proposal=None
    lower=config["lower_target_m"]
    if state["state"] in ("PERSISTENT_CONCERN","PAIN_OR_ILLNESS_REVIEW") and lower is not None and lower<target:
        proposal=planner.save_in_db(db,week,{"action":"PROPOSE_TARGET","cause_code":"RECOVERY_PROPOSAL","request_id":"recovery-target-"+digest({"week":week,"request":event.request_id}),
            "expected_revision":after["version_id"],"snapshot_id":after["snapshot_id"],"actor":event.actor,"reason":config["lower_target_reason"],
            "goal_version":after["source_versions"]["goal"],"preferences_version":after["source_versions"]["preferences"],"availability_version":after["source_versions"]["availability"],
            "options":[{"option_id":"recovery-lower","label":"Explicit recovery reduction for review","target_m":lower}],
            "evidence":[{"reference":state["snapshot_id"],"tier":"OBSERVATION","explanation":state["reason"]},{"reference":schedule["version_id"],"tier":"PROVISIONAL","explanation":"Same-volume structure/timing attempt recorded first; the reduction dose is runner-entered, not inferred."}],
            "policy_version":VERSION,"policy_parameters":{"recovery_input_hash":digest(inputs),"same_volume_schedule":schedule["version_id"]}},at=at)["record"]["proposal"]
        after=planner.current(db,week)
    warnings=[{"code":w["code"],"explanation":w["explanation"],"source_warning_id":w["warning_id"]} for w in schedule["result"]["warnings"]]
    warnings.append({"code":"RECOVERY_NOT_MEDICAL_CLEARANCE","explanation":"An accepted target is not medical clearance. Pain, illness and persistent concern retain review; seek appropriate professional advice for concerning or worsening symptoms."})
    basis={"input_hash":digest(inputs),"schedule":schedule["version_id"],"proposal":proposal["candidate_id"] if proposal else None}
    warnings=[{**w,"warning_id":digest({**basis,**w})} for w in warnings]
    before=[(s['category'],s['distance_m'],(s['start'] or {}).get('utc')) for s in plan['sessions'] if s['actual_activity_id'] is None]
    later=[(s['category'],s['distance_m'],s['start_utc']) for s in schedule['result']['sessions']]
    outcome='NO_JOINT_WITNESS' if evaluation['joint_status']!='FEASIBLE' else 'CHANGED' if before!=later else 'UNCHANGED_REVIEW'
    response={"readiness_state":state["state"],"action":"QUALITY_TO_EASY" if removed else "REARRANGEMENT_ATTEMPT" if state["state"] in CONCERNS else "FOLLOW_EXISTING_TARGET_WITH_LIMITATIONS",
        "attempt_outcome":outcome,"attempt_explanation":"An unchanged or infeasible candidate is not a successful recovery adjustment; review the permitted templates, dates and strength slots.",
        "target_before_m":plan["active_approved_m"],"target_after_m":target,"same_volume_attempt":schedule["version_id"],
        "joint_status":evaluation["joint_status"],"allocation_status":schedule["result"]["lifecycle_status"],"proposal":proposal,
        "strength":{"selected":case["planned"],"completed_links":strength["links"],"unknown_heavy":strength["unknown_heavy"],"unknown_times":facts["unknown_strength"],
            "required_planned_ids":strength["required_planned_ids"],"search":strength["placement_search"],"alternatives":evaluation["alternatives"],
            "lambda_sc":config["lambda_sc"],"h_sc_s":config["h_sc_s"],"gap_basis":"STRENGTH_END_TO_KEY_RUN_START_ELAPSED_UTC","running_metres":0},
        "warnings":warnings,"baseline_strength_recommendation":{"sessions_per_week":1,"status":"PROVISIONAL_REPORTED_BASELINE","explanation":"About one weekly session is a starting context, not a completed session or mandatory quota. Exercise selection and loading remain runner-owned."},
        "reduction_status":"PENDING_APPROVAL" if proposal else "NO_REDUCTION_PROPOSED",
        "reason":state["reason"],"limitations":["No medical clearance, injury probability or causal recovery benefit is established.","Strength and running placement ranking is bounded and not proven globally optimal."]}
    record={"schema_version":VERSION,"week":week,"revision":prior["revision"]+1 if prior else 1,"previous_id":prior["version_id"] if prior else None,
        "created_at":at,"operation":operation,"submitted":submitted,"request_payload":payload,"decision":decision,"input_hash":digest(inputs),
        "source_plan_revision":plan["version_id"],"planner_revision_id":after["version_id"],"candidate_version_id":fresh["version_id"],"schedule_version_id":schedule["version_id"],
        "snapshot_id":plan["snapshot_id"],"base_workout_policy":source,"base_schedule_config":base_config,"readiness":state,"result":response,
        "evaluation_hash":digest(evaluation)}
    record["version_id"]=digest(record)
    db.execute(SCHEMA)
    db.execute("INSERT INTO recovery_versions VALUES (?,?,?,?,?,?,?,?)",(record["version_id"],week,record["revision"],record["previous_id"],event.request_id,
        digest({"week":week,"operation":operation,"request":payload}),encoded(record),encoded(inputs)))
    return {"record":record,"replayed":False}


def apply_feedback(store,week,raw):
    availability.week_bounds(week);Apply.model_validate(raw)
    if not store.path.exists():raise ValueError("Save a plan before applying recovery feedback.")
    with store.connect(write=True) as db:
        return prepare_in_db(db,week,raw,ingress_active=bool(store.active_provider_attempts))


def approve(store,week,raw):
    availability.week_bounds(week);event=Approve.model_validate(raw);payload=event.model_dump(mode="json")
    if not store.path.exists():raise ValueError("No saved recovery review is awaiting approval.")
    with store.connect(write=True) as db:
        repeated=retry(db,week,event.request_id,payload,"APPROVE_REDUCTION")
        if repeated:return repeated
        old=current(db,week);plan=planner.current(db,week)
        if not old or old["version_id"]!=event.expected_recovery or not plan or plan["version_id"]!=event.expected_revision or plan["version_id"]!=old["planner_revision_id"]:
            raise planner.Conflict("The recovery candidate is no longer current.")
        proposal=old["result"]["proposal"]
        if not proposal or proposal["candidate_id"]!=event.candidate_id or (plan.get("proposal") or {}).get("candidate_id")!=event.candidate_id:
            raise planner.Conflict("This exact recovery reduction is not awaiting approval.")
        if set(event.warning_ids)!={w["warning_id"] for w in old["result"]["warnings"]}:
            raise ValueError("Acknowledge every warning on this exact recovery candidate.")
        facts=json.loads(db.execute("SELECT inputs FROM recovery_versions WHERE id=?",(old["version_id"],)).fetchone()[0])["facts"]
        at=availability.now()
        if not scheduling.authority(db,week,{**facts,"plan":plan},at,bool(store.active_provider_attempts))["eligible"]:
            raise planner.Conflict("Material evidence changed or is awaiting publication. Apply feedback again before deciding.")
        if (scheduling.current(db,week) or {}).get("version_id")!=old["schedule_version_id"] or (wc.current(db,week) or {}).get("version_id")!=old["candidate_version_id"]:
            raise planner.Conflict("Workout choices or scheduling changed after the recovery review.")
        approved=planner.save_in_db(db,week,{"action":"APPROVE_TARGET","request_id":"recovery-consent-"+digest(payload),"expected_revision":plan["version_id"],
            "candidate_id":event.candidate_id,"option_id":"recovery-lower","confirm":True,"actor":event.actor,"reason":event.reason},at=at,recovery_approval=True)["record"]
        decision={**payload,"action":"APPROVE_RECOVERY_REDUCTION","decided_at":at,"target_approval_revision":approved["version_id"]}
        return prepare_in_db(db,week,{**old["submitted"],"request_id":event.request_id,"expected_revision":approved["version_id"],
            "expected_recovery":old["version_id"],"expected_schedule":old["schedule_version_id"],"actor":event.actor,"reason":event.reason},
            at=at,ingress_active=bool(store.active_provider_attempts),decision=decision,operation="APPROVE_REDUCTION",request_payload=payload)


def refresh_in_db(db,week,plan,source_ids,at,ingress_active=False):
    prior=current(db,week)
    if prior is None:return None
    if (wc.current(db,week) or {}).get('version_id')!=prior['candidate_version_id']:
        return {'status':'RECOVERY_REVIEW_REQUIRED','reason':'Workout choices changed; explicitly adopt the current workout policy.','plan_revision':plan['version_id']}
    raw={**prior["submitted"],"request_id":"recovery-auto-"+digest({"week":week,"plan":plan["version_id"],"sources":source_ids}),
        "expected_revision":plan["version_id"],"expected_recovery":prior["version_id"],"expected_schedule":scheduling.current(db,week)["version_id"],
        "replace_workout_policy":False,"actor":"Automatic input reconciliation","reason":"New feedback or training inputs; preserve target before separately proposing any reduction."}
    db.execute('SAVEPOINT recovery_response')
    try:
        record=prepare_in_db(db,week,raw,at=at,ingress_active=ingress_active)["record"]
    except ReviewRequired as error:
        db.execute('ROLLBACK TO recovery_response');db.execute('RELEASE recovery_response')
        return {'status':'RECOVERY_REVIEW_REQUIRED','reason':str(error),'plan_revision':plan['version_id']}
    db.execute('RELEASE recovery_response')
    return {"status":"RECOVERY_RESPONSE_RECORDED","recovery_version":record["version_id"],"plan_revision":record["planner_revision_id"],"schedule_version":record["schedule_version_id"]}


def read(store,week,identity=None):
    availability.week_bounds(week)
    with store.history() as db:
        if identity:
            row=db.execute("SELECT payload FROM recovery_versions WHERE week=? AND id=?",(week,identity)).fetchone() if wi.table(db,"recovery_versions") else None
            return json.loads(row[0]) if row else None
        record=current(db,week)
        return {"week":week,"current":record,"plan":planner.current(db,week),"schedule":scheduling.current(db,week),
            "versions":[dict(r) for r in db.execute("SELECT id,revision FROM recovery_versions WHERE week=? ORDER BY revision DESC",(week,))] if record else []}


def replay(store,week,identity):
    availability.week_bounds(week)
    with store.history() as db:
        row=db.execute("SELECT payload,inputs FROM recovery_versions WHERE week=? AND id=?",(week,identity)).fetchone() if wi.table(db,"recovery_versions") else None
        if not row:raise KeyError("Recovery version not found in this week.")
        record,inputs=json.loads(row[0]),json.loads(row[1])
        if record["schema_version"]!=VERSION:return {"status":"REQUIRES_RECORDED_CODE","version_id":identity}
        same=(digest(inputs)==record["input_hash"] and digest({k:v for k,v in record.items() if k!="version_id"})==identity and digest(calculate(inputs))==record["evaluation_hash"])
    # Public replay helpers acquire the store's process lock themselves.
    for module,key in ((planner,"planner_revision_id"),(scheduling,"schedule_version_id")):
        if module.replay(store,week,record[key])["status"]!="IDENTICAL":same=False
    return {"status":"IDENTICAL" if same else "MISMATCH","version_id":identity}
