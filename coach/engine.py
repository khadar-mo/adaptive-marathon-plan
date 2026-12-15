"""Build the plan from today to race day. Pure functions, no storage.

The plan is recomputed from the runner's actual history, so it adapts by itself.
How hard it pushes is the runner's choice (`APPROACHES`). Where the rules come from:

* Weekly volume starts from what the runner is used to (`fitness.capacity`) and
  grows three weeks out of four. "Cautious" is the conventional 10%.
* The long run grows from the longest run of the last 30 days. A single-session
  spike of more than 10% was the load measure that tracked injury in a 5,200-runner
  cohort (Frandsen et al., BJSM 2025); week-to-week change was not. The faster
  approaches knowingly exceed that.
* Most running is easy; faster marathoners differ mainly by more easy volume
  (Muniz-Pumares et al., Sports Med 2024).
* Taper: volume falls 40–60% over the last weeks while intensity and frequency
  stay (Bosquet et al. 2007; Smyth & Lawlor 2021).
"""
from datetime import timedelta

from coach.fitness import monday

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MIN_WEEK_KM = 15.0
RACE_KM = 42.2
HALF_KM = 21.1
# `credit` is how much of a week bigger than your recent level carries into the next one:
# 0 keeps the damped four-week rule, 1 builds the next week from what you actually ran.
APPROACHES = {
    "cautious": {"label": "Cautious", "ramp": 1.10, "step": 4.0, "cutback": 0.80, "spike": 1.10, "long_step": 2.0,
                 "credit": 0.25,
                 "about": "Weekly distance up about 10% (at least 4 km), long run up 10% (or 2 km). A bigger week than "
                          "planned only nudges the next one. Lowest injury risk, slowest build."},
    "standard": {"label": "Standard", "ramp": 1.13, "step": 5.0, "cutback": 0.82, "spike": 1.12, "long_step": 2.5,
                 "credit": 0.5,
                 "about": "Weekly distance up about 13% (at least 5 km), long run up about 12% (or 2.5 km). Half of any "
                          "extra distance you run carries into the next week."},
    "aggressive": {"label": "Aggressive", "ramp": 1.18, "step": 7.0, "cutback": 0.85, "spike": 1.15, "long_step": 3.0,
                   "credit": 1.0,
                   "about": "Weekly distance up about 18% (at least 7 km), long run up 15% (or 3 km). Extra distance "
                            "counts in full: the next week builds from what you actually ran. Fastest build and clearly "
                            "higher injury risk: check in at the first niggle."},
}
TAPER = {2: (0.78, 0.70), 1: (0.58, 0.50)}   # weeks to race → (share of peak volume, share of peak long run)
RACE_WEEK_SHARE = 0.30
# Typical peak weekly km for a goal time (minutes → km), interpolated. A guide, not a rule.
PEAK_GUIDE = [(150, 140), (165, 120), (180, 100), (195, 88), (210, 78), (240, 65), (270, 55), (300, 48)]
EFFORT = {
    "easy": "Easy — you could hold a conversation",
    "long": "Easy and steady — finish feeling you could go further",
    "tempo": "Comfortably hard — an effort you could hold for about an hour",
    "threshold": "Comfortably hard — an effort you could hold for about an hour",
    "intervals": "Hard — about your 5k race effort",
    "marathon": "Marathon effort — controlled, not straining",
    "race": "Race day — start at goal pace, not faster",
    "tuneup": "Race it properly — the result sets your paces and your start pen",
    "strength": "Controlled and strong — stop each set with two reps in hand",
}
TITLES = {"easy": "Easy run", "long": "Long run", "tempo": "Tempo run", "threshold": "Threshold reps",
          "intervals": "Intervals", "marathon": "Marathon-pace run", "race": "Race day", "tuneup": "Tune-up race",
          "strength": "Strength"}
HARD = ("tempo", "threshold", "intervals", "marathon")
KEY = HARD + ("long", "race", "tuneup")
RUN_KINDS = ("easy", "long", "tempo", "threshold", "intervals", "marathon")
STRENGTH = {
    "A": {"name": "Legs and hips", "minutes": 25, "exercises": [
        "Squat or goblet squat — 3 × 8", "Single-leg Romanian deadlift — 3 × 8 each side",
        "Walking lunge — 3 × 10 each side", "Calf raise off a step — 3 × 15", "Glute bridge — 3 × 12"]},
    "B": {"name": "Core and stability", "minutes": 20, "exercises": [
        "Front plank — 3 × 45 s", "Side plank — 3 × 30 s each side", "Dead bug — 3 × 10 each side",
        "Bird dog — 3 × 10 each side", "Single-leg calf raise — 3 × 12 each side", "Step-up — 3 × 10 each side"]},
}


def pace_text(seconds_per_km):
    seconds = round(seconds_per_km)
    return f"{seconds // 60}:{seconds % 60:02d}/km"


def clamp(value, low, high):
    return max(low, min(high, value))


def guide_peak_km(goal_s):
    minutes = goal_s / 60
    if minutes <= PEAK_GUIDE[0][0]:
        return PEAK_GUIDE[0][1]
    for (m0, k0), (m1, k1) in zip(PEAK_GUIDE, PEAK_GUIDE[1:]):
        if minutes <= m1:
            return k0 + (k1 - k0) * (minutes - m0) / (m1 - m0)
    return PEAK_GUIDE[-1][1]


def phase_lengths(total_weeks):
    taper = min(total_weeks, 3 if total_weeks >= 12 else 2 if total_weeks >= 6 else 1)
    rest = total_weeks - taper
    base = round(rest * 0.3) if rest >= 8 else 0
    peak = max(1, round(rest * 0.3)) if rest else 0
    return {"base": base, "build": rest - base - peak, "peak": peak, "taper": taper}


def phase_of(index, lengths):
    for name in ("base", "build", "peak", "taper"):
        if index < lengths[name]:
            return name
        index -= lengths[name]
    return "taper"


def quality_kinds(phase, weeks_to_race):
    if phase == "base":
        return ["tempo"]
    if phase == "build":
        return ["threshold", "intervals"]
    if phase == "peak":
        return ["marathon", "threshold"]
    return ["threshold", "marathon"] if weeks_to_race >= 2 else ["marathon"]


def auto_runs_per_week(target_km):
    return 3 if target_km < 30 else 4 if target_km < 45 else 5 if target_km < 65 else 6 if target_km < 100 else 7


# ---------------------------------------------------------------- sessions

def _run(kind, km, steps, work_km=0.0):
    return {"sport": "run", "kind": kind, "title": TITLES[kind], "km": km, "steps": steps, "work_km": work_km,
            "effort": EFFORT[kind]}


def session_of(kind, km):
    """A session of a given kind and total distance; its structure is fitted inside that distance."""
    if kind == "race":
        return _run(kind, RACE_KM, [{"type": "race", "km": RACE_KM, "pace": "goal"}], RACE_KM)
    if kind == "tuneup":
        return _run(kind, km, [{"type": "warmup", "km": 2, "pace": "easy"}, {"type": "race", "km": km, "pace": "race"}], km)
    km = max(1, round(km))
    if kind in ("easy", "long"):
        return _run(kind, km, [{"type": "run", "km": km, "pace": "easy"}])
    warm, cool = (3, 2) if km >= 12 else (2, 1)
    body = max(2.0, km - warm - cool)
    if kind in ("tempo", "marathon"):
        work = max(2, round(body))
        steps = [{"type": "work", "km": work, "pace": "threshold" if kind == "tempo" else "marathon"}]
        total = warm + work + cool
    else:
        rep_km, jog_s, jog_km, pace = (2, 90, 0.25, "threshold") if kind == "threshold" and body >= 4.5 else \
                                      (1, 60, 0.15, "threshold") if kind == "threshold" else (1, 120, 0.35, "interval")
        reps = max(2 if rep_km == 2 else 3, round(body / (rep_km + jog_km)))
        work = reps * rep_km
        steps = [{"type": "repeat", "count": reps, "steps": [{"type": "work", "km": rep_km, "pace": pace},
                                                             {"type": "recover", "seconds": jog_s}]}]
        total = warm + reps * (rep_km + jog_km) + cool
    steps = [{"type": "warmup", "km": warm, "pace": "easy"}, *steps, {"type": "cooldown", "km": cool, "pace": "easy"}]
    return _run(kind, max(km, round(total)), steps, work)


def quality_session(kind, week_km, scale=1.0):
    """Size a hard session from the week it sits in."""
    share, low, high = {"tempo": (0.07, 3, 8), "threshold": (0.10, 4, 12), "intervals": (0.07, 3, 8),
                        "marathon": (0.15, 5, 18)}[kind]
    work = max(2, round(clamp(share * week_km, low, high) * scale))
    body = work + {"threshold": 0.125 * work, "intervals": 0.35 * work}.get(kind, 0)
    return session_of(kind, body + (5 if body + 3 >= 12 else 3))


def strength_session(routine):
    spec = STRENGTH[routine]
    return {"sport": "strength", "kind": "strength", "title": f"Strength: {spec['name'].lower()}", "km": 0,
            "minutes": spec["minutes"], "routine": routine,
            "steps": [{"type": "exercise", "text": text} for text in spec["exercises"]],
            "work_km": 0, "effort": EFFORT["strength"]}


def pace_range(paces, key):
    """(fast, slow) seconds per km for a pace key, or None."""
    if not paces or not key:
        return None
    if key == "easy":
        return paces["easy_fast"], paces["easy_slow"]
    value = {"threshold": paces["threshold"], "interval": paces["interval"], "marathon": paces["marathon"],
             "goal": paces.get("goal", paces["marathon"])}.get(key)
    return (value, value) if value else None


def pace_label(paces, key):
    span = pace_range(paces, key)
    if not span:
        return None
    return pace_text(span[0]) if span[0] == span[1] else f"{pace_text(span[0])[:-3]}–{pace_text(span[1])}"


def describe(session, paces):
    """Readable lines for a session's structure, with today's paces filled in."""
    lines = []

    def at(step):
        label = pace_label(paces, step.get("pace"))
        return f" at {label}" if label else ""

    for step in session["steps"]:
        kind = step["type"]
        if kind == "warmup":
            lines.append(f"Warm up {step['km']:g} km easy")
        elif kind == "cooldown":
            lines.append(f"Cool down {step['km']:g} km easy")
        elif kind == "run":
            lines.append(f"{step['km']:g} km{at(step)}")
        elif kind == "work":
            name = {"threshold": " tempo", "marathon": " marathon pace", "interval": " hard"}.get(step["pace"], "")
            lines.append(f"{step['km']:g} km{name}{at(step)}")
        elif kind == "race":
            lines.append(f"Race {step['km']:g} km{at(step)}")
        elif kind == "strides":
            lines.append(f"{step['count']} × {step['seconds']} s relaxed fast strides, walking back between")
        elif kind == "exercise":
            lines.append(step["text"])
        elif kind == "repeat":
            work, rest = step["steps"]
            jog = f"{rest['seconds'] // 60} min" if rest["seconds"] % 60 == 0 else f"{rest['seconds']} s"
            lines.append(f"{step['count']} × {work['km']:g} km{at(work)}, {jog} jog between")
    return lines


def headline_pace(session, paces):
    """The one pace to show on a session card."""
    key = {"easy": "easy", "long": "easy", "tempo": "threshold", "threshold": "threshold", "intervals": "interval",
           "marathon": "marathon", "race": "goal"}.get(session["kind"])
    return pace_label(paces, key)


def _place(sessions, available, long_day, easy_only=(), fixed=None):
    """Put sessions on days: long run first, hard days spread out, rest after the long run.

    Returns (placed, dropped): hard sessions with no suitable day are dropped by the caller.
    """
    fixed = fixed or {}
    free = [d for d in available if d not in fixed]
    placed = dict(fixed)
    hard_days = [long_day - 7] + [d for d, s in placed.items() if s["kind"] in KEY]   # last week's long run counts
    long = next((s for s in sessions if s["kind"] == "long"), None)
    if long and free:
        day = long_day if long_day in free else max(free)
        placed[day] = long
        free.remove(day)
        hard_days.append(day)
    preference = [1, 3, 2, 4, 5, 0, 6]
    dropped = []
    for session in (s for s in sessions if s["kind"] in HARD):
        options = [d for d in free if d not in easy_only and min(abs(d - h) for h in hard_days) >= 2]
        if not options:
            dropped.append(session)
            continue
        day = max(options, key=lambda d: (min(min(abs(d - h) for h in hard_days), 3), -preference.index(d)))
        placed[day] = session
        free.remove(day)
        hard_days.append(day)
    # Easy runs fill the biggest gaps first. Ties go to the day before the long run, then midweek;
    # the day after the long run is the last to be used.
    order = [(long_day - 1) % 7, (long_day - 4) % 7, (long_day - 2) % 7, (long_day - 5) % 7,
             (long_day - 3) % 7, (long_day + 1) % 7, long_day]
    run_days = list(hard_days)
    for session in sorted((s for s in sessions if s["kind"] == "easy"), key=lambda s: -s["km"]):
        if not free:
            break
        day = max(free, key=lambda d: (min(abs(d - r) for r in run_days), -order.index(d)))
        placed[day] = session
        free.remove(day)
        run_days.append(day)
    return placed, dropped


def week_sessions(target_km, long_km, kinds, runs, available, long_day, *, strides=False, scale=1.0,
                  easy_only=(), fixed=None, week_km=None, easy_cap=None, strict=False):
    """Run sessions for one ordinary week, keyed by weekday. Returns (sessions, note).

    `fixed` sessions (a tune-up race and its shake-out) stay where they are and count
    towards `target_km`. `week_km` sizes the hard sessions and run lengths when only part
    of a week is being planned; it defaults to `target_km`. With `strict`, `target_km` is a limit the
    runner set: a hard session goes in only if it fits.
    """
    fixed = dict(fixed or {})
    week_km = week_km or target_km
    available = sorted(set(available) | set(fixed))
    runs = max(min(runs, len(available)), len(fixed))
    target_km -= sum(s["km"] for s in fixed.values())
    slots = runs - len(fixed)
    if slots <= 0 or target_km < 3:
        return fixed, None
    sessions = []
    long_km = round(min(long_km, target_km))
    if long_km >= 5 or (long_km and slots == 1):
        sessions.append(session_of("long", long_km))
    else:
        long_km = 0
    hard = []
    for kind in kinds[:max(0, slots - len(sessions))]:
        candidate = quality_session(kind, week_km, scale)
        # Keep hard sessions a minority of the week; the first one always goes in, unless it does not fit a limit.
        if strict and sum(s["km"] for s in sessions + hard) + candidate["km"] > target_km:
            continue
        if not hard or sum(s["km"] for s in hard) + candidate["km"] <= 0.40 * week_km:
            hard.append(candidate)
    hard = hard[:2 if runs >= 5 else 1]
    # A hard session with nowhere suitable to go (easy-only days, race week spacing) becomes easy distance.
    _, dropped = _place(sessions + hard, available, long_day, easy_only, fixed)
    sessions += [s for s in hard if not any(s is d for d in dropped)]
    left = target_km - sum(s["km"] for s in sessions)
    count = slots - len(sessions)
    note = None
    if count > 0 and left >= 3:
        while count > 1 and left / count < 4:
            count -= 1
        ceiling = easy_cap or (max(8.0, 0.75 * long_km) if long_km else max(8.0, 0.4 * week_km))
        each = min(left / count, ceiling)
        if each * count < left - max(3.0, 0.1 * week_km):
            note = (f"These days fit about {round(sum(s['km'] for s in sessions) + each * count)} km of the "
                    f"{round(target_km)} km target without overloading single runs.")
        sizes = [each] * count
        if count >= 3 and 11 <= each < ceiling:
            medium = min(each * 1.4, ceiling)
            sizes = [medium] + [(each * count - medium) / (count - 1)] * (count - 1)
        easy = [session_of("easy", max(3, round(size))) for size in sizes]
        if each < ceiling:   # nothing was capped, so make the week add up exactly, on the run with most room
            drift = round(target_km) - sum(s["km"] for s in sessions + easy)
            index = min(range(len(easy)), key=lambda i: easy[i]["km"]) if drift > 0 else \
                max(range(len(easy)), key=lambda i: easy[i]["km"])
            easy[index] = session_of("easy", max(3, min(round(ceiling), easy[index]["km"] + drift)))
        sessions += easy
    placed, _ = _place(sessions, available, long_day, easy_only, fixed)
    if strides:   # relaxed fast strides on one easy day that allows faster running
        easy_days = [d for d, s in sorted(placed.items()) if s["kind"] == "easy" and not s.get("fixed") and d not in easy_only]
        if easy_days:
            placed[easy_days[-1]]["steps"].append({"type": "strides", "count": 6, "seconds": 20})
    return placed, note


def race_week_sessions(pre_race_km, race_day, available):
    """The last week: short, sharp, rested. Days after the race are recovery."""
    plan = {race_day: session_of("race", RACE_KM)}
    km = clamp(pre_race_km, 8, 40)
    shape = {1: ("easy", clamp(round(0.15 * km), 3, 6)), 3: ("easy", round(0.25 * km)), 4: ("marathon", 6 if km >= 18 else 5),
             5: ("easy", round(0.30 * km)), 6: ("easy", round(0.15 * km) if km >= 25 else 0)}
    for before, (kind, size) in shape.items():
        day = race_day - before
        if day < 0 or day not in available or size < 3:
            continue
        plan[day] = session_of(kind, size)
        if before == 1:
            plan[day]["steps"].append({"type": "strides", "count": 4, "seconds": 20})
    return plan


def place_strength(run_days, count, long_day, blocked=()):
    """Strength goes on hard-run days first (keep easy days easy), never the day before a key session."""
    key_days = {d for d, s in run_days.items() if s["kind"] in KEY}

    def score(day):
        session = run_days.get(day)
        if day in blocked or (day + 1) in key_days or (day == 6 and long_day == 0):
            return 0
        if session and session["kind"] in ("long", "race", "tuneup"):
            return 0
        return 3 if session and session["kind"] in HARD else 2 if session else 1

    chosen = []
    for _ in range(max(0, count)):
        options = [d for d in range(7) if score(d) and all(abs(d - c) >= 2 for c in chosen)]
        if not options:
            break
        chosen.append(max(options, key=lambda d: (score(d), -d)))
    return {day: strength_session("AB"[index % 2]) for index, day in enumerate(sorted(chosen))}


# ---------------------------------------------------------------- check-ins and events

def days_between(first, last):
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def modifiers(checkins, events):
    """Turn check-ins and tune-up races into day rules.

    Returns (blocked dates, easy-only dates, {week_start: volume factor}, {week_start: [reasons]}).
    """
    blocked, easy, factors, reasons = set(), set(), {}, {}

    def touch(day, factor, reason):
        week = monday(day)
        factors[week] = min(factors.get(week, 1.0), factor)
        if reason not in reasons.setdefault(week, []):
            reasons[week].append(reason)

    for check in checkins:
        days = days_between(check["from_date"], check["to_date"])
        kind = check["kind"]
        if kind == "away":
            blocked.update(days)
            for day in days:
                touch(day, 1.0, "Away: no running on those days")
        elif kind == "ill":
            blocked.update(days)
            after = days_between(days[-1] + timedelta(days=1), days[-1] + timedelta(days=3))
            easy.update(after)
            for week in {monday(day) for day in days}:
                lost = sum(1 for day in days if monday(day) == week)
                touch(week, max(0.3, 1 - lost / 7) * 0.9, "Ill: rest, then easy running only for three days")
            touch(after[-1], 0.85, "Coming back from illness")
        elif kind == "niggle":
            easy.update(days)
            for day in days:
                touch(day, 0.8, "Niggle: easy running only, less distance")
        elif kind == "tired":
            easy.update(days + [days[-1] + timedelta(days=1)])
            for day in days:
                touch(day, 0.9, "Tired: hard sessions eased")
    for event in events:
        easy.update(days_between(event["event_date"] + timedelta(days=1), event["event_date"] + timedelta(days=3)))
    return blocked, easy, factors, reasons


# ---------------------------------------------------------------- the plan

def starting_level(fit, rules, previous=None):
    """Weekly km to build this week from, and whether to hold it there rather than add to it.

    `previous` is last week as the plan set it ({"planned_km", "level_km", "adjusted"}), when there was one.
    * Ran last week as planned (an easier or taper week counts): carry on from the plan's level.
    * Ran more: the approach's share of the extra is added (aggressive all of it).
    * Ran less, or chose a smaller week: build from your recent four weeks instead, and hold that level
      for a week rather than adding to it straight away.
    With no plan last week, your recent four weeks are the level and anything above them is the extra.
    """
    last, recent, credit = fit.get("last_week_km", 0.0), fit["capacity_km"], rules.get("credit", 0.0)
    if previous and previous.get("level_km"):
        level, planned = previous["level_km"], previous.get("planned_km") or previous["level_km"]
        if last >= 0.9 * level or (last >= 0.9 * planned and not previous.get("adjusted")):
            base, hold = level, False
        else:
            base, hold = min(recent, level), True
        extra = max(0.0, last - max(planned, level))
    else:
        base, hold = recent, False
        extra = max(0.0, last - recent)
    return max(base + credit * extra, MIN_WEEK_KM), hold


def build_plan(race, fit, inputs, checkins, events, today, previous=None):
    """Weeks from this Monday to race week.

    race: {"race_date", "goal_s", "approach", "max_days", "long_run_day", "peak_km", "strength_per_week",
           "plan_start" (the Monday the plan began; phases, easier weeks and the taper are counted from it)}
    fit: fitness.estimate(...); inputs: {week_start: {"days", "runs", "total_km"}}
    checkins: [{"kind", "from_date", "to_date"}]; events: [{"event_date", "distance_m", "name"}]
    previous: last week as the plan set it, see starting_level()
    """
    first, race_week = monday(today), monday(race["race_date"])
    guide = guide_peak_km(race["goal_s"])
    if race_week < first:
        return {"weeks": [], "finished": True, "notes": [], "guide_peak_km": guide}
    # Weeks are numbered and given their phase from the start of the plan, so the easier weeks
    # and the taper land where the plan first showed them, whichever Monday the plan is rebuilt on.
    plan_start = min(monday(race.get("plan_start") or first), first)
    offset = (first - plan_start).days // 7
    total = (race_week - plan_start).days // 7 + 1
    rules = APPROACHES[race.get("approach") or "standard"]
    lengths = phase_lengths(total)
    level, hold = starting_level(fit, rules, previous)
    start_km = level
    # Without a biggest-week setting the ceiling is what the goal usually takes, or your recent level if
    # that is already higher; one huge week does not lift it.
    cap = race["peak_km"] or max(guide, fit["capacity_km"])
    max_days = race.get("max_days") or 7
    long_day = race["long_run_day"]
    floor_long = max(6.0, min(10.0, 0.4 * level))
    recent_longs = [fit["longest_recent_km"]]     # rolling ~4 weeks of longest runs
    peak_long = fit["longest_recent_km"]
    paces = fit["paces"]
    three_hours = 180 * 60 / paces["easy_slow"] if paces else 30.0
    blocked, easy_dates, factors, reasons = modifiers(checkins, events)
    # The plan adds running days as distance grows and never takes one away again, starting
    # from how often you have actually been running.
    auto_runs = min(fit.get("runs_per_week") or 0, max_days)
    weeks = []
    for index in range(total - offset):
        start = first + timedelta(weeks=index)
        dates = [start + timedelta(days=i) for i in range(7)]
        position = offset + index                # weeks since the plan started
        to_race = total - 1 - position
        phase = phase_of(position, lengths)
        given = inputs.get(start) or {}
        event = next((e for e in events if start <= e["event_date"] <= dates[-1]), None) if to_race else None
        cutback = phase != "taper" and (to_race - lengths["taper"]) % 4 == 3 and position > 0
        why = list(reasons.get(start, []))
        if phase != "taper":
            if cutback:
                target = min(level, cap) * rules["cutback"]
                why.append("Easier week to absorb the training")
            elif hold and index == 0:
                level = min(cap, level)          # back to your level after a short week, before building again
                target = level
                why.append("Back to your usual distance after a shorter week")
            else:
                level = min(cap, max(level * rules["ramp"], level + rules["step"]))
                target = level
        elif to_race:
            target = min(level, cap) * (TAPER[min(to_race, 2)][0] if lengths["taper"] == 3 else 0.62)
        else:
            target = min(level, cap) * RACE_WEEK_SHARE
        target *= factors.get(start, 1.0)
        if event:
            target *= 1.0 if cutback else 0.85     # an easier week is already eased; do not cut twice
            why.append(f"Tune-up race: {event['name']}")
        if given.get("total_km") is not None:
            target = given["total_km"]
        if phase != "taper":
            wanted = min(35.0 if target >= 110 else 32.0, 0.45 * target, three_hours)
            longest = max(recent_longs[-4:])
            long_km = min(wanted, max(longest * rules["spike"], longest + rules["long_step"], floor_long))
            if cutback and recent_longs[-1]:
                long_km = min(long_km, 0.8 * recent_longs[-1])
            peak_long = max(peak_long, long_km)
        elif to_race:
            long_share = TAPER[min(to_race, 2)][1] if lengths["taper"] == 3 else 0.55
            long_km = min(max(peak_long, floor_long) * long_share, 0.5 * target)
        else:
            long_km = 0.0
        # Easier weeks and the taper cut distance, not frequency.
        auto_runs = max(auto_runs, clamp(auto_runs_per_week(target), min(3, max_days), max_days))
        runs_wanted = given.get("runs") or auto_runs
        days = given.get("days")
        open_days = sorted(days) if days is not None else list(range(7))
        available = [d for d in open_days if dates[d] not in blocked]
        easy_only = {d for d in range(7) if dates[d] in easy_dates}
        kinds = quality_kinds(phase, to_race)
        scale = {2: 0.7, 1: 0.5}.get(to_race, 1.0) if phase == "taper" else 1.0
        fixed = {}
        if event:
            race_wd = event["event_date"].weekday()
            fixed[race_wd] = {**session_of("tuneup", round(event["distance_m"] / 1000, 1)), "title": event["name"], "fixed": True}
            if race_wd >= 1 and dates[race_wd - 1] not in blocked:
                shake = session_of("easy", 5)
                shake["steps"].append({"type": "strides", "count": 4, "seconds": 20})
                fixed[race_wd - 1] = {**shake, "fixed": True}
            kinds, long_km = kinds[:1], 0.0
            easy_only |= {d for d in range(7) if d > race_wd}
        options = {"strides": phase == "base", "scale": scale}
        note = None
        if to_race == 0:
            planned = race_week_sessions(target, race["race_date"].weekday(), available)
        else:
            extra = {**options, "easy_only": easy_only, "fixed": fixed}
            planned, note = week_sessions(target, long_km, kinds, runs_wanted, available, long_day, **extra)
            while note and not given.get("runs") and runs_wanted < min(max_days, len(available)):
                runs_wanted += 1    # the distance needs another day rather than longer single runs
                planned, note = week_sessions(target, long_km, kinds, runs_wanted, available, long_day, **extra)
            if days is None and not given.get("runs"):
                auto_runs = max(auto_runs, runs_wanted)
        long_planned = max((s["km"] for s in planned.values() if s["kind"] == "long"), default=0.0)
        if phase != "taper":
            recent_longs.append(max(long_planned, HALF_KM if event else 0.0))
        strength_count = 0 if to_race == 0 else min(race.get("strength_per_week") or 0, 1 if phase == "taper" or event else 9)
        strength = place_strength(planned, strength_count, long_day,
                                  blocked={d for d in range(7) if dates[d] in blocked or dates[d] in easy_dates})
        day_rows = []
        for weekday in range(7):
            sessions = [s for s in (planned.get(weekday), strength.get(weekday)) if s]
            day_rows.append({"date": dates[weekday], "name": DAY_NAMES[weekday], "sessions": sessions,
                             "unavailable": weekday not in available, "easy_only": weekday in easy_only})
        run_km = sum(s["km"] for s in planned.values())
        weeks.append({
            "start": start, "end": dates[-1], "number": position + 1, "total": total, "weeks_to_race": to_race,
            "phase": phase, "cutback": cutback, "days": day_rows, "planned_km": run_km,
            "running_km": run_km - (RACE_KM if to_race == 0 else 0), "long_km": long_planned,
            "adjusted": bool(given), "note": note, "why": why, "event": event, "level_km": level,
            "build": {"target": target, "long_km": long_km, "kinds": kinds, "runs": runs_wanted, "long_day": long_day,
                      "race_week": to_race == 0, "max_days": max_days, "total_given": given.get("total_km") is not None,
                      **options},
        })
    notes = []
    peak = max(week["running_km"] for week in weeks)
    if peak < 0.9 * guide:
        notes.append(f"Runners targeting this time typically peak near {round(guide)} km a week. "
                     f"This build reaches about {round(peak)} km.")
    return {"weeks": weeks, "finished": False, "notes": notes, "guide_peak_km": guide, "peak_km": peak, "phases": lengths,
            "start_km": start_km, "credit": rules.get("credit", 0.0), "plan_start": plan_start}


def remaining_sessions(week, from_weekday, *, done_km, long_done, hard_done, runs_done, keep=None):
    """Re-plan the rest of a week that is already under way, keeping what has happened.

    keep: {weekday: session} run sessions the runner placed themselves, which stay where they are.
    Returns ({weekday: [sessions]}, note) for weekdays from `from_weekday` on.
    """
    build, days = week["build"], week["days"]
    strength = {d: [s for s in days[d]["sessions"] if s["sport"] == "strength"] for d in range(from_weekday, 7)}
    if build["race_week"]:
        runs = {d: [s for s in days[d]["sessions"] if s["sport"] == "run"] for d in range(from_weekday, 7)}
        return {d: runs[d] + strength[d] for d in range(from_weekday, 7)}, None
    easy_only = {d for d in range(7) if days[d]["easy_only"]}
    fixed = {d: s for d in range(from_weekday, 7) for s in days[d]["sessions"] if s.get("fixed")}
    for d, session in (keep or {}).items():
        if d >= from_weekday and not (session["kind"] in HARD and d in easy_only):
            fixed[d] = {**session, "fixed": True}
    long_done = long_done or any(s["kind"] == "long" for s in fixed.values())
    hard_done += sum(1 for s in fixed.values() if s["kind"] in HARD)
    available = [d for d in range(from_weekday, 7) if not days[d]["unavailable"] or d in fixed]
    hard_limit = 2 if build["runs"] >= 5 else 1
    kinds_left = build["kinds"][hard_done:][:max(0, hard_limit - hard_done)]
    if not any(d not in easy_only and d not in fixed for d in available):
        kinds_left = []                          # nowhere left that allows a hard session
    long_left = 0.0 if long_done else build["long_km"]
    # A run count the runner set, and the most running days a week, still hold.
    days_left = max(0, build.get("max_days", 7) - runs_done)
    fixed_km = sum(s["km"] for s in fixed.values())
    if build.get("total_given"):
        # The runner said how much this week can hold: that wins over keeping any session.
        target = max(0.0, build["target"] - done_km)
    else:
        # Running more early in the week must not cost the sessions that matter: the long run and the next
        # hard session stay, and only the easy distance shrinks.
        key_km = (long_left if long_left >= 5 else 0) + sum(quality_session(k, build["target"], build["scale"])["km"]
                                                             for k in kinds_left)
        target = max(build["target"] - done_km, key_km + fixed_km)
    key_runs = (1 if long_left >= 5 else 0) + len(kinds_left)
    runs = min(max(len(fixed) + key_runs, build["runs"] - runs_done), max(days_left, len(fixed)))
    easy_cap = max(8.0, 0.75 * build["long_km"]) if build["long_km"] else None
    planned, note = week_sessions(
        target, long_left, kinds_left, runs, available, build["long_day"], strides=build["strides"],
        scale=build["scale"], easy_only=easy_only, fixed=fixed, week_km=build["target"], easy_cap=easy_cap,
        strict=bool(build.get("total_given")))
    for d in fixed:                              # placed by the runner: written back as they were
        planned[d] = {k: v for k, v in planned[d].items() if k != "fixed"} if d in (keep or {}) else planned[d]
    return {d: ([planned[d]] if d in planned else []) + strength[d] for d in range(from_weekday, 7)}, note
