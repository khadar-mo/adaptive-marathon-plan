"""Deterministic bounded exact-metre allocation over frozen planner facts.

Every incumbent is a concrete conservative-duration witness. Failure of this
search is not a proof of impossibility. Only separately established necessary
bounds may establish that; soft optimality is reported independently.
"""
from collections import Counter
from datetime import datetime, time, timedelta
from fractions import Fraction
from itertools import product, combinations_with_replacement, groupby
from zoneinfo import ZoneInfo

import availability
import calendar_fit as cf
import workout_candidates as wc
import workout_templates as wt
import workload_inputs as wi

VERSION = "exact-schedule-enumeration-v1"
LONDON = ZoneInfo(availability.ZONE)
QUALITY = {"PRIMARY_QUALITY", "SECOND_QUALITY", "LONG_RUN"}


def elapsed(start, end):
    value=end-start
    return Fraction(value.days*86400+value.seconds)+Fraction(value.microseconds,1000000)


def ceil_microseconds(seconds):
    value=wc.numeric(seconds)*1000000
    return -(-value.numerator//value.denominator)


def unique_orders(items):
    """Yield multiset orders directly: ten identical easy slots have one order."""
    values={}
    counts=Counter()
    for item in items:
        key=(item["template"]["version_id"],item["date"],item["low"],item["high"],item["preferred"],item["fixed_start"])
        values[key]=item;counts[key]+=1
    keys=sorted(values,key=str)
    def walk(prefix):
        if len(prefix)==len(items):
            yield prefix
            return
        for key in keys:
            if counts[key]:
                counts[key]-=1
                yield from walk([*prefix,values[key]])
                counts[key]+=1
    yield from walk([])


def bounds(template):
    return tuple(sum(b.get(key) if b.get(key) is not None else b["distance_m"] for b in template["blocks"])
                 for key in ("min_m", "max_m"))


def duration(template, distance, fastest=False):
    adjustment = wc.adjust(template["blocks"], distance)
    if adjustment is None:
        return None
    return cf.whole_seconds(wt.account(template["blocks"], adjustment)["duration_lower_s" if fastest else "duration_upper_s"])


def capacity_bound(facts):
    """Relax all objectives, rests and day limits; even that cannot exceed T/p.

    Use the fastest supported moving pace, not a found allocation or the slow
    endpoint. Ignoring constraints can only increase this physical upper bound.
    Unknown windows or any potentially positive block without pace invalidate it.
    """
    calendar = facts["calendar"]
    if calendar.get("unknown_dates") or not facts["plan"]["availability"]:
        return {"status": "UNKNOWN", "reason": "UNKNOWN_AVAILABILITY"}
    rates = []
    for t in facts["workouts"]["templates"]:
        for b in t["blocks"]:
            if (b["max_m"] if b["max_m"] is not None else b["distance_m"]) == 0:
                continue
            p = b["pace"]
            if not p or p["status"] != "SUPPORTED":
                return {"status": "UNKNOWN", "reason": "MISSING_PACE_EVIDENCE"}
            rates.append(wc.numeric(p["lower"]) * {"s/km": Fraction(1, 1000), "min/km": Fraction(3, 50), "s/m": 1}[p["unit"]])
    if not rates:
        return {"status": "UNKNOWN", "reason": "NO_SUPPORTED_TEMPLATES"}
    intervals = cf.merge((wi.stamp(w["start_utc"]), wi.stamp(w["end_utc"])) for w in calendar.get("free_intervals", []))
    seconds = sum((Fraction((b-a)//timedelta(microseconds=1), 1000000) for a, b in intervals), Fraction())
    upper = int(seconds // min(rates))
    remaining = facts["plan"]["remaining_m"]
    return {"status": "PROVEN_UPPER_BOUND", "upper_m": upper,
            "available_union_seconds": wc.fraction_record(seconds), "fastest_supported_s_per_m": wc.fraction_record(min(rates)),
            "duration_basis": "FASTEST_SUPPORTED", "deficit_at_least_m": max(0, remaining-upper) if remaining is not None else None,
            "proof": "Every running metre requires at least the fastest supported block pace. Non-overlapping sessions use the UTC union once. Ignoring rests, starts, spacing and template restrictions relaxes capacity.",
            "utc_union": [{"start_utc": a.isoformat(), "end_utc": b.isoformat()} for a, b in intervals]}


def make_options(facts, config):
    record, inputs = facts["candidate"], facts["workouts"]
    submitted = record["submitted"]
    templates = {t["version_id"]: t for t in inputs["templates"]}
    selected = {s["role"]: s for s in record["result"]["selected"]}
    result = {role: [] for role in wt.ROLES}
    fixed = config.get("fixed_starts", {})
    for chosen in submitted["templates"]:
        t = templates[chosen["template_version_id"]]
        role = t["role"]
        if role == "SECOND_QUALITY" and role not in selected:
            # P3's conditional readiness/spacing decision has no automatic
            # permission to introduce a second hard workout at scheduling time.
            continue
        low, high = bounds(t)
        original = selected.get(role)
        desired = submitted["choices"].get(role)
        if desired and original and original["template_version_id"] != t["version_id"]:
            continue
        distances = [None]
        if role == "LONG_RUN":
            policy = submitted["long_run"]
            if not policy:
                continue
            distances = range(((max(low, policy["minimum_m"])+99)//100)*100, min(high, policy["maximum_m"])+1, 100)
        for day in chosen["dates"]:
            for distance in distances:
                if desired and original and (day != original["date"] or distance is not None and distance != original["distance_m"]):
                    continue
                lo, hi = (distance, distance) if distance is not None else (max(1, low), high)
                if desired and original:
                    lo = hi = original["distance_m"]
                if lo > hi:
                    continue
                preferred = original["distance_m"] if original and original["template_version_id"] == t["version_id"] else t["accounting"]["total_m"]
                result[role].append({"template": t, "date": day, "low": lo, "high": hi,
                    "preferred": max(lo, min(hi, preferred)), "original_m":preferred, "original_date": original["date"] if original else day,
                    "fixed_start": fixed.get(t["template_id"]),
                    "split": role == "EASY" and all(b["allow_split"] for b in t["blocks"] if b["distance_m"] or b["max_m"])})
    for role in result:
        result[role].sort(key=lambda s: (abs(s["preferred"]-s["low"]) if role == "LONG_RUN" else 0,
                                      s["date"] != s["original_date"], s["date"], s["template"]["template_id"], s["low"]))
    return result


def layout(items, distances, windows, config, facts):
    """Verify this exact chosen order/date/window; never borrow another witness."""
    cursor, placed, counts = None, [], Counter()
    caps = {d["date"]: d["remaining_starts"] or 0 for d in facts["calendar"].get("start_day_limits", [])}
    last_quality = None
    gap = cf.whole_seconds(config.get("minimum_session_spacing_s") or "0")
    quality_gap = cf.whole_seconds(config.get("quality_spacing_s") or "0")
    strength_gap = cf.whole_seconds(config.get("strength_spacing_s") or "0")
    completed = [wi.stamp(r["end_utc"]) for r in facts["plan"]["occupied_intervals"]]
    for item, distance, window in zip(items, distances, windows):
        t, day = item["template"], item["date"]
        seconds = duration(t, distance)
        if seconds is None or seconds <= 0:
            return None
        midnight = datetime.combine(availability.calendar_day(day), time(), LONDON)
        midnight_end = midnight + timedelta(days=1)
        a, b = window
        start = max(a, midnight.astimezone(a.tzinfo))
        if cursor is not None:
            start = max(start, cursor + timedelta(seconds=gap))
        elif completed:
            start = max(start, max(completed) + timedelta(seconds=gap))
        if t["role"] in QUALITY and last_quality is not None:
            start = max(start, last_quality + timedelta(seconds=quality_gap))
        # Explicit spacing moves a key run past a declared S&C interval. An
        # earlier placement remains possible if its complete gap fits before it.
        if t["role"] in QUALITY:
            for strength in facts["strength_intervals"]:
                sa, sb = wi.stamp(strength["start_utc"]), wi.stamp(strength["end_utc"])
                if start < sb+timedelta(seconds=strength_gap) and start+timedelta(seconds=seconds+strength_gap) > sa:
                    start = max(start, sb+timedelta(seconds=strength_gap))
        if item["fixed_start"]:
            fixed = wi.stamp(item["fixed_start"])
            if fixed < start:
                return None
            start = fixed
        end = start + timedelta(seconds=seconds)
        if t["role"] in QUALITY and any(
                start < wi.stamp(s["end_utc"])+timedelta(seconds=strength_gap)
                and end+timedelta(seconds=strength_gap) > wi.stamp(s["start_utc"])
                for s in facts["strength_intervals"]):
            return None
        counts[day] += 1
        if start >= midnight_end or end > b or counts[day] > caps.get(day, 0):
            return None
        placed.append((start, end))
        cursor = end
        if t["role"] in QUALITY:
            last_quality = end
    return placed


def distribute(items, windows, target, config, facts):
    """Try exact integer interval allocations, including preferred and fast-first.

    Independent windows yield a complete interval test: sum(min)<=R<=sum(max).
    Shared intervals additionally couple durations; failure remains unproven.
    """
    minimum = [s["low"] for s in items]
    if sum(minimum) > target or sum(s["high"] for s in items) < target:
        return []
    if layout(items, minimum, windows, config, facts) is None:
        return []
    n = len(items)
    orders = [list(range(n)), list(reversed(range(n))),
              sorted(range(n), key=lambda i: (Fraction(duration(items[i]["template"], items[i]["high"]) or 10**20, max(1, items[i]["high"])), i))]
    answers = []
    for order in orders:
        distances = list(minimum)
        left = target-sum(distances)
        for prefer in (True, False):
            for i in order:
                ceiling = min(items[i]["preferred"] if prefer else items[i]["high"], distances[i]+left)
                lo, hi = distances[i], max(distances[i], ceiling)
                while lo < hi:
                    mid = (lo+hi+1)//2
                    probe = list(distances); probe[i] = mid
                    if layout(items, probe, windows, config, facts) is not None:
                        lo = mid
                    else:
                        hi = mid-1
                left -= lo-distances[i]
                distances[i] = lo
        if left == 0:
            intervals = layout(items, distances, windows, config, facts)
            answers.append((distances, intervals))
    return answers


def score(sessions, facts, config, lost):
    target = facts["plan"]["active_approved_m"] or 1
    concentration = sum((Fraction(s["distance_m"], target)**2 for s in sessions), Fraction())
    spike = Fraction()
    omitted = []
    for s in sessions:
        history = s["history"]
        if history["status"] == "CALCULABLE" and history["denominator_m"] is not None:
            spike += max(Fraction(), Fraction(s["distance_m"])/wc.numeric(history["denominator_m"])-Fraction(11,10))**2
        else:
            omitted.append(s["session_id"])
    quality = [s for s in sessions if s["role"] in QUALITY]
    hard_adjacency = sum(abs((availability.calendar_day(a["date"])-availability.calendar_day(b["date"])).days)<=1
                         for i,a in enumerate(quality) for b in quality[i+1:])
    strength_policy = config.get("strength_policy")
    if strength_policy:
        threshold = wc.numeric(strength_policy["threshold_s"])
        sc_adjacency = sum(strength_policy["heavy_lower"].get(r["id"],"unknown")=="yes"
            and 0 <= elapsed(wi.stamp(r["end_utc"]),wi.stamp(s["start_utc"])) < threshold
            for s in quality for r in facts["strength_intervals"])
    else:
        # Recorded P4 v1 allocations keep their original scoring semantics.
        sc_adjacency = sum(0 <= (wi.stamp(s["start_utc"])-wi.stamp(r["end_utc"])).total_seconds() < 86400
                           for s in quality for r in facts["strength_intervals"])
    moved = sum(s["date"] != s["original_date"] for s in sessions)
    metres = sum(abs(s["distance_m"]-s["original_m"]) for s in sessions)
    weights = config.get("weights") or {k:"0" for k in ("concentration","spike","hard_adjacency","strength_adjacency","moved")}
    context = (wc.numeric(weights["concentration"])*concentration+wc.numeric(weights["spike"])*spike
               +wc.numeric(weights["hard_adjacency"])*hard_adjacency
               +wc.numeric((strength_policy["lambda_sc"] or "0") if strength_policy else weights["strength_adjacency"])*sc_adjacency)
    disruption = metres+wc.numeric(weights["moved"])*moved
    changes = quality_changes(sessions, facts)
    altered = len(changes)
    components = {"lost_primary_objectives": list(lost), "altered_quality_stimulus": altered,
        "quality_stimulus_changes": changes,
        "concentration":wc.fraction_record(concentration),"spike":wc.fraction_record(spike),"hard_adjacency":hard_adjacency,
        "strength_adjacency":sc_adjacency,"context":wc.fraction_record(context),"distance_disruption_m":metres,
        "moved_sessions":moved,"disruption":wc.fraction_record(disruption),"omitted_unknown_history":omitted}
    tie = tuple((s["start_utc"], s["template_id"], s["distance_m"], s["session_id"]) for s in sessions)
    return (*lost, altered, context, disruption, tie), components


def stimulus(template, distances):
    """Compare protected work, recovery and intensity, independent of easy metres.

    Template identity alone is not a dose difference, and an allowed warm-up or
    cool-down extension is not extra hard work. Ordered work/recovery blocks,
    their exact dose, stationary rests and sourced intensity remain significant.
    """
    return {"primary":template["primary"],"blocks":[{
        **{key:block[key] for key in ("kind","protected","intensity","intensity_method","pace","zone","rest_after_s")},
        "distance_m":distances[block["block_id"]] if block["protected"] or block["kind"] in ("WORK","ACTIVE_RECOVERY") else None
    } for block in template["blocks"]]}


def quality_changes(sessions, facts):
    templates={t["version_id"]:t for t in facts["workouts"]["templates"]}
    original={s["role"]:s for s in facts["candidate"]["result"]["selected"] if s["role"] in QUALITY}
    chosen={s["role"]:s for s in sessions if s["role"] in QUALITY}
    completed={ref.removeprefix("role:") for s in facts["plan"]["sessions"] if s["actual_activity_id"] is not None
               for ref in s["source_refs"] if ref.startswith("role:")}
    changes=[]
    for role in ("LONG_RUN","PRIMARY_QUALITY","SECOND_QUALITY"):
        if role in completed: continue
        before,after=original.get(role),chosen.get(role)
        if before is None and after is None: continue
        # Losing a principal objective already has the higher-priority loss term.
        if after is None and role in ("LONG_RUN","PRIMARY_QUALITY"): continue
        old=stimulus(templates[before["template_version_id"]],before["distances_m"]) if before else None
        new=stimulus(templates[after["template_version_id"]],after["distances_m"]) if after else None
        # A purely easy long-run alternative does not introduce quality work.
        if role=="LONG_RUN" and before is None and after["accounting"]["work_m"]==0: continue
        if old==new: continue
        changes.append({"role":role,"reason":"OMITTED" if after is None else "ADDED" if before is None else "CHANGED",
            "before_template_version":before["template_version_id"] if before else None,
            "after_template_version":after["template_version_id"] if after else None,
            "before_work_m":before["accounting"]["work_m"] if before else 0,
            "after_work_m":after["accounting"]["work_m"] if after else 0,
            "before_stimulus_hash":availability.digest(old),"after_stimulus_hash":availability.digest(new)})
    return changes


def solve(facts, config):
    plan = facts["plan"]
    bound = capacity_bound(facts)
    result = {"solver_version": VERSION, "target_m":plan["active_approved_m"], "completed_m":plan["completed_m"],
        "remaining_m":plan["remaining_m"],"overage_m":plan["overrun_m"],"sessions":[],"future_m":0,
        "capacity":bound,"available_windows":(plan["availability"] or {}).get("union_windows",[]),
        "status":"FEASIBILITY_UNCERTAIN","reasons":[],"search":{"budget":config["search_budget"],"nodes":0,
            "feasibility_proof":"NOT_FOUND","ranking_proof":"NOT_PROVEN","exhausted":False},
        "configuration":config,"score":None,
        "tie_break":"Long-run loss, principal-quality loss, altered quality, exact rational context, disruption, UTC start/template/metres/session ID.",
        "alternatives":["Add genuine time windows", "Permit a further same-day run explicitly", "Review an explicit target-change proposal separately"],
        "limitation":"Provisional allocation preferences; no medical clearance or demonstrated coaching benefit."}
    remaining = plan["remaining_m"]
    if remaining is None or plan["active_approved_m"] is None:
        result["reasons"]=["APPROVED_OR_COMPLETED_DISTANCE_UNKNOWN"]
        return result
    if remaining == 0:
        result.update(status="FEASIBLE",reasons=["OVERAGE"] if plan["overrun_m"] else [])
        result["search"].update(feasibility_proof="ZERO_REMAINING",ranking_proof="TRIVIAL")
        return result
    if bound["status"] == "PROVEN_UPPER_BOUND" and bound["upper_m"] < remaining:
        result.update(status="IMPOSSIBLE",reasons=["UTC_UNION_CAPACITY_BOUND"])
        result["search"]["feasibility_proof"]="PROVEN_UPPER_BOUND"
        return result
    if config["search_budget"]==0:
        result["reasons"]=["SEARCH_BUDGET"]
        result["search"].update(exhausted=True,explanation="The configured search budget is zero; no options or allocations were enumerated.")
        return result
    options=make_options(facts,config)
    free=[(wi.stamp(w["start_utc"]),wi.stamp(w["end_utc"])) for w in facts["calendar"].get("free_intervals",[])]
    max_starts=sum(d["remaining_starts"] or 0 for d in facts["calendar"].get("start_day_limits",[]))
    completed_roles={ref.removeprefix("role:") for s in plan["sessions"] if s["actual_activity_id"] is not None for ref in s["source_refs"] if ref.startswith("role:")}
    best, best_key, nodes, stopped = None,None,0,False
    def spend():
        nonlocal nodes,stopped
        if nodes>=config["search_budget"]:
            stopped=True
            return False
        nodes+=1
        return True
    # Each fallback is visited only after configurations preserving the higher
    # objective; its loss is an explicit significant-change approval requirement.
    def shapes():
        for lost_long,lost_quality in product((0,1),repeat=2):
            longs=[None] if lost_long or "LONG_RUN" in completed_roles else options["LONG_RUN"]
            qualities=[None] if lost_quality or "PRIMARY_QUALITY" in completed_roles else options["PRIMARY_QUALITY"]
            for long,quality,second in product(longs,qualities,[*options["SECOND_QUALITY"],None]):
                # Rejected cores still consume structural work, including when
                # too few starts make the following easy-count range empty.
                if not spend(): return
                core=[s for s in (long,quality,second) if s]
                for count in range(min(max_starts-len(core),config["maximum_easy_sessions"])+1):
                    for easy in combinations_with_replacement(options["EASY"],count):
                        if not spend(): return
                        keys=[s["template"]["template_id"] for s in easy]
                        if any(keys.count(s["template"]["template_id"])>1 and not s["split"] for s in easy):
                            continue
                        yield core+list(easy),(int(lost_long and "LONG_RUN" not in completed_roles),int(lost_quality and "PRIMARY_QUALITY" not in completed_roles))
    for shape,lost in shapes():
        if best_key is not None and lost > best_key[:2]:
            break
        if not shape or sum(s["low"] for s in shape)>remaining or sum(s["high"] for s in shape)<remaining:
            continue
        counts=Counter(s["date"] for s in shape)
        caps={d["date"]: d["remaining_starts"] or 0 for d in facts["calendar"].get("start_day_limits",[])}
        if any(count>caps.get(day,0) for day,count in counts.items()):
            continue
        # Chronological dates are mandatory. Permutations within a date explore
        # shared windows and quality order; dates never escape their P3 domain.
        distinct={}
        groups=[list(rows) for _,rows in groupby(sorted(shape,key=lambda s:s["date"]),key=lambda s:s["date"])]
        # product() would eagerly pool factorial iterators before observing the
        # budget. Compose them lazily and generate each multiset order only once.
        def combined(index=0,prefix=()):
            if index==len(groups):
                yield list(prefix)
                return
            for ordering in unique_orders(groups[index]):
                if not spend(): return
                yield from combined(index+1,(*prefix,*ordering))
        for items in combined():
            key=tuple((s["template"]["version_id"],s["date"],s["low"],s["high"]) for s in items)
            if key in distinct:
                continue
            distinct[key]=True
            window_choices=[]
            for s in items:
                day=datetime.combine(availability.calendar_day(s["date"]),time(),LONDON)
                choices=[w for w in free if w[0]<day+timedelta(days=1) and w[1]>day]
                # Relevant soft-penalty boundaries are candidate movable starts.
                # The primary earliest-placement witness remains in the search.
                if s["template"]["role"] in QUALITY:
                    for strength in facts["strength_intervals"]:
                        policy=config.get("strength_policy")
                        if policy and policy["heavy_lower"].get(strength["id"],"unknown")!="yes": continue
                        later=wi.stamp(strength["end_utc"])+timedelta(microseconds=ceil_microseconds(policy["threshold_s"])) if policy else wi.stamp(strength["end_utc"])+timedelta(days=1)
                        choices.extend((later,b) for a,b in list(choices) if a<later<b and day<=later<day+timedelta(days=1))
                window_choices.append(sorted(set(choices)))
            for windows in product(*window_choices):
                if not spend(): break
                for distances,intervals in distribute(items,windows,remaining,config,facts):
                    sessions=[]
                    for index,(item,distance,(a,b)) in enumerate(zip(items,distances,intervals)):
                        t=item["template"]; changes=wc.adjust(t["blocks"],distance)
                        history=wc.date_history(facts["workouts"]["snapshot"],item["date"])
                        sessions.append({"session_id":f"{t['template_id']}-{index+1}","template_id":t["template_id"],
                            "template_version_id":t["version_id"],"role":t["role"],"category":t["primary"],"purpose":t["name"],
                            "distance_m":distance,"distances_m":changes,"blocks":t["blocks"],"accounting":wt.account(t["blocks"],changes),
                            "date":item["date"],"start_utc":a.isoformat(),"end_utc":b.isoformat(),
                            "upper_duration_s":int((b-a).total_seconds()),"original_date":item["original_date"],
                            "original_m":item["original_m"],"history":history,"exposure":wc.exposure(distance,history),"tags":t["tags"]})
                    key,components=score(sessions,facts,config,lost)
                    if best_key is None or key<best_key:
                        best,best_key=(sessions,components),key
            if stopped: break
        if stopped: break
    result["search"].update(nodes=nodes,exhausted=stopped,
        explanation="Bounded deterministic order/window/interval allocations. Shared-window distance alternatives and movable-start soft ranking may remain unexplored; a failure is not an impossibility proof.")
    if best is not None:
        result.update(status="FEASIBLE",sessions=best[0],future_m=sum(s["distance_m"] for s in best[0]),score=best[1])
        result["search"]["feasibility_proof"]="CONCRETE_EXACT_INTERVALS"
    else:
        result["reasons"]=["SEARCH_BUDGET" if stopped else "NO_CONSERVATIVE_ALLOCATION_DEMONSTRATED"]
    return result
