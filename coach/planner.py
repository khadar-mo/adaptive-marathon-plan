"""The plan the runner sees and edits.

`engine` computes every week fresh from history. This layer pins a week down once
it starts (or once the runner edits it), so sessions can be moved, changed and
ticked off, and re-plans only the days still ahead when something changes.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from coach import db as store, engine, fitness, training_log
from coach.engine import pace_text
from coach.fitness import monday

CHECKIN_KINDS = {
    "niggle": "Niggle", "ill": "Ill", "tired": "Tired", "great": "Feeling great", "away": "Away",
}
CHECKIN_EFFECT = {
    "niggle": "Easy running only and about 20% less distance on those days' weeks.",
    "ill": "No running on those days, then three easy days.",
    "tired": "Hard sessions become easy and the week is about 10% shorter.",
    "great": "Logged. The plan already pushes; nothing is added.",
    "away": "No sessions on those days; the rest of the week is rebuilt around them.",
}
FEELS = ("easy", "ok", "hard")


class Problem(ValueError):
    """Something the runner asked for that cannot be done; the message is shown to them."""


@dataclass
class Context:
    race: dict
    runs: list
    efforts: dict
    events: list
    fit: dict
    checkins: list
    week_rows: dict
    plan: dict
    today: date


def clock(seconds):
    seconds = round(seconds)
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def short_clock(seconds):
    seconds = round(seconds)
    return clock(seconds) if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


def event_result(event, runs):
    """A tune-up's result: typed in, or read from a run of the right length on the day."""
    if event["result_s"]:
        return event["result_s"]
    km = event["distance_m"] / 1000
    run = next((r for r in runs if r.day == event["event_date"] and r.km >= 0.97 * km and r.moving_s), None)
    return run.moving_s * km / run.km if run else None


def load(db, today):
    race = store.active_race(db)
    if not race:
        return None
    runs = training_log.load(db)
    efforts = training_log.best_efforts(db)
    events = store.events(db, race["id"])
    results = []
    for event in events:
        event["result"] = event_result(event, runs)
        if event["result"]:
            results.append({"distance_m": event["distance_m"], "seconds": event["result"], "day": event["event_date"],
                            "name": event["name"]})
    fit = fitness.estimate(runs, efforts, today, race["goal_s"], results)
    checkins = store.checkins(db, monday(today) - timedelta(days=7))
    week_rows = store.week_rows(db, race["id"])
    inputs = {start: row for start, row in week_rows.items()
              if row["days"] is not None or row["runs"] or row["total_km"] is not None}
    plan = engine.build_plan(race, fit, inputs, checkins, events, today)
    return Context(race, runs, efforts, events, fit, checkins, week_rows, plan, today)


def plan_week(ctx, start):
    return next((week for week in ctx.plan["weeks"] if week["start"] == start), None)


def is_materialised(ctx, start):
    return ctx.week_rows.get(start, {}).get("materialised", False)


# ---------------------------------------------------------------- pinning weeks down

def _runs_in(ctx, start):
    return [run for run in ctx.runs if start <= run.day < start + timedelta(weeks=1)]


def _fill(db, ctx, week, cutoff):
    """Write sessions for the days from `cutoff` on, counting what already happened before it."""
    start, race_id = week["start"], ctx.race["id"]
    from_weekday = max(0, (cutoff - start).days)
    rows = [row for row in store.sessions(db, race_id, start)]
    kept = {(row["day"], row["sport"]) for row in rows if row["day"] >= cutoff}
    ran = {}
    for run in _runs_in(ctx, start):
        if run.day < cutoff:
            ran[run.day] = ran.get(run.day, 0.0) + run.km
    run_rows = [row for row in rows if row["sport"] == "run" and row["status"] != "skipped"]
    for row in run_rows:      # ticked off by hand with no recording behind it
        if row["status"] == "done" and row["day"] not in ran:
            ran[row["day"]] = row["km"]
    long_km = week["build"]["long_km"]
    hard_days = {row["day"] for row in run_rows if row["kind"] in engine.HARD}   # a long workout is not the long run
    if from_weekday == 0 and not ran and not kept:
        by_weekday = {weekday: day["sessions"] for weekday, day in enumerate(week["days"])}
    else:
        by_weekday, _ = engine.remaining_sessions(
            week, from_weekday, done_km=sum(ran.values()),
            long_done=bool(long_km) and (any(km >= 0.8 * long_km and day not in hard_days for day, km in ran.items())
                                         or any(row["kind"] == "long" and row["day"] in ran for row in run_rows)),
            hard_done=sum(1 for row in run_rows if row["kind"] in engine.HARD and row["day"] in ran),
            runs_done=len(ran))
    for weekday, sessions in by_weekday.items():
        day = start + timedelta(days=weekday)
        for session in sessions:
            if day >= cutoff and (day, session["sport"]) not in kept:
                store.add_session(db, race_id, start, day, session)
    store.set_week(db, race_id, start, materialised=1)


def ensure_current_week(db, ctx):
    """The week in progress is pinned the first time it is looked at."""
    if ctx.plan["weeks"] and not is_materialised(ctx, ctx.plan["weeks"][0]["start"]):
        _fill(db, ctx, ctx.plan["weeks"][0], ctx.today)
        return load(db, ctx.today)
    return ctx


def replan(db, ctx, start):
    """Rebuild the days still ahead in a pinned week; days gone and anything ticked off stay."""
    week = plan_week(ctx, start)
    if week and is_materialised(ctx, start):
        cutoff = max(ctx.today, start)
        store.delete_planned(db, ctx.race["id"], start, cutoff)
        _fill(db, ctx, week, cutoff)


def replan_between(db, today, first, last):
    """After a check-in, event or setting change: refresh pinned weeks touching [first, last]."""
    ctx = load(db, today)
    for week in ctx.plan["weeks"] if ctx else ():
        if week["end"] >= max(first, today) and week["start"] <= last:
            replan(db, ctx, week["start"])


# ---------------------------------------------------------------- what the page shows

def _session_view(session, ctx, day, runs_today, session_id):
    paces = ctx.fit["paces"]
    status = session.get("status", "planned")
    if status == "planned" and session["sport"] == "run" and runs_today:
        status = "done"
    elif status == "planned" and day < ctx.today:
        status = "missed"
    return {
        "id": session_id, "date": day.isoformat(), "sport": session["sport"], "kind": session["kind"],
        "title": session["title"], "km": session["km"], "minutes": session.get("minutes"),
        "pace": engine.headline_pace(session, paces) if session["sport"] == "run" else None,
        "lines": engine.describe(session, paces), "effort": session["effort"], "status": status,
        "feel": session.get("feel"), "note": session.get("note"), "edited": session.get("edited", False),
        "fixed": bool(session.get("fixed")) or session["kind"] in ("race", "tuneup"),
        "key": session["kind"] in engine.KEY, "hard": session["kind"] in engine.HARD,
    }


def _run_view(run):
    return {"km": round(run.km, 2), "pace": pace_text(run.pace) if run.pace else None, "name": run.name,
            "time": short_clock(run.moving_s) if run.moving_s else None, "source": run.source,
            "strava_id": run.strava_id}


def week_view(db, ctx, week):
    start = week["start"]
    pinned = is_materialised(ctx, start)
    rows = store.sessions(db, ctx.race["id"], start) if pinned else []
    week_runs = _runs_in(ctx, start)
    days, planned_km, done_km = [], 0.0, sum(run.km for run in week_runs)
    for weekday, plan_day in enumerate(week["days"]):
        day = plan_day["date"]
        runs_today = [run for run in week_runs if run.day == day]
        if pinned:
            sessions = [_session_view(row, ctx, day, runs_today, f"s{row['id']}") for row in rows if row["day"] == day]
        else:
            sessions = [_session_view(session, ctx, day, runs_today, f"v:{start.isoformat()}:{weekday}:{session['sport']}")
                        for session in plan_day["sessions"]]
        sessions.sort(key=lambda s: s["sport"] != "run")
        run_session = next((s for s in sessions if s["sport"] == "run" and s["status"] != "skipped"), None)
        if run_session and run_session["status"] == "planned":
            planned_km += run_session["km"]
        elif runs_today:
            planned_km += sum(run.km for run in runs_today)
        elif run_session:
            planned_km += run_session["km"]
        days.append({"date": day.isoformat(), "name": plan_day["name"], "weekday": weekday, "today": day == ctx.today,
                     "past": day < ctx.today, "unavailable": plan_day["unavailable"], "easy_only": plan_day["easy_only"],
                     "sessions": sessions, "runs": [_run_view(run) for run in runs_today]})
    run_sessions = [s for day in days for s in day["sessions"] if s["sport"] == "run" and s["status"] != "skipped"]
    given = ctx.week_rows.get(start, {})
    view = {
        "start": start.isoformat(), "end": week["end"].isoformat(), "number": week["number"], "total": week["total"],
        "weeks_to_race": week["weeks_to_race"], "phase": week["phase"], "cutback": week["cutback"],
        "current": start <= ctx.today <= week["end"], "pinned": pinned,
        "edited": any(row["edited"] for row in rows), "adjusted": week["adjusted"], "why": week["why"], "note": week["note"],
        "planned_km": round(planned_km, 1), "done_km": round(done_km, 1),
        "is_race_week": week["weeks_to_race"] == 0,
        "long_km": max((s["km"] for s in run_sessions if s["kind"] == "long"), default=0),
        "run_count": len(run_sessions), "hard": [s["title"] for s in run_sessions if s["hard"]],
        "strength_count": sum(1 for day in days for s in day["sessions"] if s["sport"] == "strength"),
        "event": {"name": week["event"]["name"], "date": week["event"]["event_date"].isoformat()} if week["event"] else None,
        "input": {"days": given.get("days"), "runs": given.get("runs"), "total_km": given.get("total_km")},
        "days": days, "proposals": [],
    }
    if view["current"] and pinned:
        view["proposals"] = _proposals(view, ctx)
    return view


def _proposals(view, ctx):
    """A missed key session gets one suggested new home later this week."""
    days = view["days"]
    key_days = {d["weekday"] for d in days for s in d["sessions"] if s["key"] and s["status"] in ("planned", "done")}
    proposals = []
    for day in days:
        for session in day["sessions"]:
            if not (session["key"] and session["status"] == "missed" and not session["fixed"]):
                continue
            options = []
            for target in days:
                if target["past"] or target["unavailable"] or (session["hard"] and target["easy_only"]):
                    continue
                there = next((s for s in target["sessions"] if s["sport"] == "run"), None)
                if there and (there["key"] or there["status"] != "planned"):
                    continue
                gap = min((abs(target["weekday"] - d) for d in key_days), default=7)
                options.append((gap >= 2, gap >= 1, bool(there), -target["weekday"], target, there))
            if options:
                *_, target, there = max(options, key=lambda option: option[:4])
                swap = f" in place of the {there['km']:g} km easy run" if there else ""
                proposals.append({"session_id": session["id"], "to": target["date"], "title": session["title"],
                                  "text": f"You missed {session['title'].lower()} on {day['name']}. "
                                          f"Move it to {target['name']}{swap}?"})
                key_days.add(target["weekday"])
    return proposals


def summary(db, ctx, week):
    view = week_view(db, ctx, week)
    return {key: view[key] for key in ("start", "end", "number", "phase", "cutback", "current", "adjusted", "edited",
                                       "planned_km", "done_km", "long_km", "run_count", "hard", "event", "is_race_week",
                                       "strength_count")}


def comparison(ctx, summaries):
    """A typical week for the goal next to the runner's week now and their biggest planned week."""
    goal_s, fit = ctx.race["goal_s"], ctx.fit
    guide = ctx.plan["guide_peak_km"]
    goal_vdot = fitness.vdot_for_marathon(goal_s)
    ideal, mine = fitness.paces(goal_vdot, goal_s), fit["paces"]
    peak = max((s for s in summaries if not s["is_race_week"]), key=lambda s: s["planned_km"], default=None)
    now = summaries[0] if summaries else None

    def easy(p):
        return f"{pace_text(p['easy_fast'])[:-3]}–{pace_text(p['easy_slow'])}" if p else "—"

    def one(p, key):
        return pace_text(p[key]) if p else "—"

    runs_ideal = "7+ with some doubles" if guide >= 120 else "6–7" if guide >= 90 else "5–6" if guide >= 65 else "4–5"
    rows = [
        ("Weekly distance", f"{round(guide)} km", f"{round(fit['capacity_km'])} km", f"{round(peak['planned_km'])} km" if peak else "—"),
        ("Runs a week", runs_ideal, str(fit["runs_per_week"]), str(peak["run_count"]) if peak else "—"),
        ("Long run", "32–35 km" if guide >= 100 else "28–32 km", f"{round(fit['longest_recent_km'])} km",
         f"{round(max((s['long_km'] for s in summaries), default=0))} km"),
        ("Hard sessions a week", "2, plus the long run", str(len(now["hard"])) if now else "—", str(len(peak["hard"])) if peak else "—"),
        ("5 km time", short_clock(fitness.race_time(goal_vdot, 5000.0)), short_clock(fit["five_k_s"]) if fit["five_k_s"] else "—", ""),
        ("Easy pace", easy(ideal), easy(mine), ""),
        ("Threshold pace", one(ideal, "threshold"), one(mine, "threshold"), ""),
        ("Interval pace", one(ideal, "interval"), one(mine, "interval"), ""),
        ("Marathon pace", one(ideal, "marathon"), one(mine, "marathon"), ""),
    ]
    return {"columns": [f"A {clock(goal_s)[:-3]} marathoner", "You now", "Your biggest week"],
            "rows": [{"label": label, "ideal": a, "now": b, "peak": c} for label, a, b, c in rows]}


def verdict(db, ctx):
    """Plain-language review of the week just finished, and what it changes."""
    last = monday(ctx.today) - timedelta(weeks=1)
    rows = [row for row in store.sessions(db, ctx.race["id"], last) if row["sport"] == "run"]
    runs = _runs_in(ctx, last)
    if not rows and not runs:
        return None
    done_km = sum(run.km for run in runs)
    ran_days = {run.day for run in runs}
    lines = []
    planned_km = 0.0
    if rows:
        planned = [row for row in rows if row["status"] != "skipped"]
        planned_km = sum(row["km"] for row in planned)          # what the plan asked for, not what was run
        hit = [row for row in planned if row["day"] in ran_days or row["status"] == "done"]
        missed = [row for row in planned if row not in hit]
        share = done_km / planned_km if planned_km else 1
        if share >= 1.10:
            headline = "You ran more than planned"
        elif share >= 0.95 and not missed:
            headline = "Week done in full"
        elif share >= 0.75:
            headline = "Most of the week done"
        else:
            headline = "A short week"
        lines.append(f"{done_km:.1f} km run against {planned_km:.0f} km planned, {len(hit)} of {len(planned)} sessions.")
        key_missed = [engine.TITLES[row["kind"]].lower() for row in missed if row["kind"] in engine.KEY]
        key_hit = [engine.TITLES[row["kind"]].lower() for row in hit if row["kind"] in engine.KEY]
        if key_hit:
            lines.append("Key sessions done: " + ", ".join(key_hit) + ".")
        if key_missed:
            lines.append("Missed: " + ", ".join(key_missed) + ".")
        feels = [row["feel"] for row in rows if row["feel"]]
        if feels.count("hard") >= 2:
            lines.append("You marked two or more runs as hard. If that carries on, check in as tired.")
    else:
        headline = "Last week"
        lines.append(f"{done_km:.1f} km in {len(runs)} runs.")
    for best in fitness.pb_board(ctx.runs, ctx.efforts):
        if last <= best["day"] < last + timedelta(weeks=1):
            lines.append(f"New fastest {best['label']}: {short_clock(best['seconds'])}.")
    plan = ctx.plan
    base = ctx.fit["capacity_km"]
    if done_km > base + 1 and done_km > planned_km * 1.05:
        credit = plan.get("credit", 0.0)
        if credit >= 1:
            lines.append(f"Your {done_km:.0f} km counts in full: this week builds from it.")
        elif credit > 0:
            lines.append(f"Half of the extra counts: this week builds from {plan.get('start_km', base):.0f} km. "
                         "Aggressive in Settings counts it all.")
        else:
            lines.append(f"Cautious keeps the build steady: this week builds from {plan.get('start_km', base):.0f} km, "
                         "your level over the last four weeks.")
    this = plan["weeks"][0] if plan["weeks"] else None
    if this:
        change = f"This week: {this['planned_km']:.0f} km"
        if this["long_km"]:
            change += f", long run {this['long_km']:.0f} km"
        lines.append(change + ("." if not this["why"] else f" ({'; '.join(this['why']).lower()})."))
    return {"week_start": last.isoformat(), "headline": headline, "lines": lines}


def state(db, today, week_start=None):
    """Everything the main screen needs, as plain JSON types."""
    ctx = load(db, today)
    races = [{**race, "race_date": race["race_date"].isoformat(), "goal": clock(race["goal_s"])} for race in store.races(db)]
    base = {"today": today.isoformat(), "races": races, "approaches": {
        key: {"label": value["label"], "about": value["about"]} for key, value in engine.APPROACHES.items()},
        "checkin_kinds": [{"kind": kind, "label": label, "effect": CHECKIN_EFFECT[kind]} for kind, label in CHECKIN_KINDS.items()],
        "run_kinds": [{"kind": kind, "label": engine.TITLES[kind]} for kind in engine.RUN_KINDS]}
    if not ctx:
        return {**base, "race": None}
    ctx = ensure_current_week(db, ctx)
    race, fit, plan = ctx.race, ctx.fit, ctx.plan
    summaries = [summary(db, ctx, week) for week in plan["weeks"]]
    chosen = next((week for week in plan["weeks"] if week["start"].isoformat() == week_start), None) or \
        (plan["weeks"][0] if plan["weeks"] else None)
    paces = fit["paces"]
    basis = fit["basis"]
    history = []
    for start, km in fitness.weekly_km(ctx.runs, monday(today) - timedelta(weeks=1), 8):
        planned = sum(row["km"] for row in store.sessions(db, race["id"], start) if row["sport"] == "run" and row["status"] != "skipped")
        history.append({"start": start.isoformat(), "done_km": round(km, 1), "planned_km": round(planned, 1) or None})
    days_left = (race["race_date"] - today).days
    return {
        **base,
        "race": {**race, "race_date": race["race_date"].isoformat(), "goal": clock(race["goal_s"]),
                 "goal_pace": pace_text(race["goal_s"] / 42.195), "days_left": days_left,
                 "weeks_left": max(0, -(-days_left // 7))},
        "fitness": {
            "marathon": clock(fit["marathon_s"]) if fit["marathon_s"] else None,
            "gap_min": round((fit["marathon_s"] - race["goal_s"]) / 60) if fit["marathon_s"] else None,
            "basis": {"label": basis["label"], "time": short_clock(basis["seconds"]), "date": basis["day"].isoformat(),
                      "name": basis["name"], "strava_id": basis.get("strava_id")} if basis else None,
            "capacity_km": round(fit["capacity_km"]), "longest_recent_km": round(fit["longest_recent_km"]),
            "run_count": fit["run_count"],
            "paces": {"easy": f"{pace_text(paces['easy_fast'])[:-3]}–{pace_text(paces['easy_slow'])}",
                      "marathon": pace_text(paces["marathon"]), "threshold": pace_text(paces["threshold"]),
                      "interval": pace_text(paces["interval"])} if paces else None,
        },
        "plan": {"finished": plan["finished"], "notes": plan["notes"], "peak_km": round(plan.get("peak_km", 0)),
                 "guide_peak_km": round(plan["guide_peak_km"]), "phases": plan.get("phases")},
        "week": week_view(db, ctx, chosen) if chosen else None,
        "weeks": summaries, "history": history,
        "comparison": comparison(ctx, summaries) if summaries else None,
        "verdict": verdict(db, ctx),
        "checkins": [{"id": c["id"], "kind": c["kind"], "label": CHECKIN_KINDS[c["kind"]], "from": c["from_date"].isoformat(),
                      "to": c["to_date"].isoformat(), "note": c["note"], "active": c["to_date"] >= today}
                     for c in ctx.checkins if c["to_date"] >= today - timedelta(days=3)],
        "events": [{"id": e["id"], "name": e["name"], "date": e["event_date"].isoformat(), "distance_km": round(e["distance_m"] / 1000, 1),
                    "result": short_clock(e["result"]) if e["result"] else None, "typed_result": bool(e["result_s"])}
                   for e in ctx.events],
    }


def progress(db, today):
    ctx = load(db, today)
    if not ctx:
        return {"race": None}
    series = fitness.prediction_series(ctx.runs, ctx.efforts, today)
    board = fitness.pb_board(ctx.runs, ctx.efforts)
    weeks, streak, counting = [], 0, True
    for back in range(1, 13):
        start = monday(today) - timedelta(weeks=back)
        rows = [row for row in store.sessions(db, ctx.race["id"], start) if row["sport"] == "run" and row["status"] != "skipped"]
        runs = _runs_in(ctx, start)
        ran_days = {run.day for run in runs}
        planned = sum(row["km"] for row in rows)
        done = sum(run.km for run in runs)
        weeks.append({"start": start.isoformat(), "planned_km": round(planned, 1) or None, "done_km": round(done, 1),
                      "sessions_planned": len(rows), "sessions_done": sum(1 for row in rows if row["day"] in ran_days or row["status"] == "done")})
        if counting and rows and done >= 0.9 * planned:
            streak += 1
        elif rows or not runs:
            counting = False
    return {
        "race": {"goal_s": ctx.race["goal_s"], "goal": clock(ctx.race["goal_s"])},
        "prediction": [{"week": p["week"].isoformat(), "best_s": round(p["best_s"]), "best": clock(p["best_s"]),
                        "recent_s": round(p["recent_s"]) if p["recent_s"] else None,
                        "recent": clock(p["recent_s"]) if p["recent_s"] else None, "five_k": short_clock(p["five_k_s"])}
                       for p in series],
        "pbs": [{"label": b["label"], "time": short_clock(b["seconds"]), "date": b["day"].isoformat(), "name": b["name"],
                 "strava_id": b["strava_id"], "previous": short_clock(b["previous_s"]) if b["previous_s"] else None,
                 "improvements": len(b["improvements"])} for b in board],
        "weeks": list(reversed(weeks)), "streak": streak, "verdict": verdict(db, ctx),
    }


# ---------------------------------------------------------------- changes

def _plan_week_or_fail(ctx, start):
    week = plan_week(ctx, start) if ctx else None
    if not week or week["end"] < ctx.today:
        raise Problem("That week is not part of the current plan.")
    return week


def set_week_input(db, today, start, days, runs, total_km):
    ctx = load(db, today)
    _plan_week_or_fail(ctx, start)
    if days is not None:
        days = sorted({int(d) for d in days if int(d) in range(7)})
        if start <= today:      # days already gone stay as they were
            days = sorted(set(days) | set(range((today - start).days)))
        if len(days) == 7:
            days = None
    if runs is not None and not 1 <= runs <= 7:
        raise Problem("Runs this week must be between 1 and 7.")
    if total_km is not None and not 0 <= total_km <= 250:
        raise Problem("Total for the week must be between 0 and 250 km.")
    store.set_week(db, ctx.race["id"], start, days=days, runs=runs, total_km=total_km)
    replan(db, load(db, today), start)


def reset_week(db, today, start):
    ctx = load(db, today)
    week = _plan_week_or_fail(ctx, start)
    store.set_week(db, ctx.race["id"], start, days=None, runs=None, total_km=None)
    if week["start"] > today:       # a future week goes back to being recomputed from history
        store.delete_week(db, ctx.race["id"], start)
        store.set_week(db, ctx.race["id"], start, materialised=0)
    else:
        replan(db, load(db, today), start)


def resolve(db, today, session_id):
    """Find a session by id. Editing a not-yet-pinned week pins it first."""
    ctx = load(db, today)
    if not ctx:
        raise Problem("Set a goal first.")
    if isinstance(session_id, str) and session_id.startswith("v:"):
        try:
            _, start_text, weekday, sport = session_id.split(":")
            start, day = date.fromisoformat(start_text), date.fromisoformat(start_text) + timedelta(days=int(weekday))
        except ValueError:
            raise Problem("Unknown session.") from None
        week = _plan_week_or_fail(ctx, start)
        if not is_materialised(ctx, start):
            _fill(db, ctx, week, start)
        row = next((r for r in store.sessions(db, ctx.race["id"], start) if r["day"] == day and r["sport"] == sport), None)
    else:
        try:
            row = store.get_session(db, int(str(session_id).lstrip("s")))
        except ValueError:
            row = None
    if not row:
        raise Problem("That session no longer exists. Refresh and try again.")
    return row


def move_session(db, today, session_id, to_day):
    row = resolve(db, today, session_id)
    start = row["week_start"]
    if not start <= to_day <= start + timedelta(days=6):
        raise Problem("Sessions can be moved within their own week.")
    if to_day < today:
        raise Problem("That day has already gone.")
    if row.get("fixed") or row["kind"] in ("race", "tuneup"):
        raise Problem("Race day cannot be moved here. Change its date in settings.")
    if to_day == row["day"]:
        return
    other = next((r for r in store.sessions(db, row_race(db, row), start)
                  if r["day"] == to_day and r["sport"] == row["sport"]), None)
    if other:
        if other.get("fixed") or other["kind"] in ("race", "tuneup"):
            raise Problem("That day is taken by a race.")
        if row["day"] >= today:
            store.update_session(db, other["id"], day=row["day"], edited=1)     # swap the two days
        elif other["kind"] == "easy" or other["sport"] == "strength":
            store.delete_session(db, other["id"])                               # a missed key session replaces an easy day
        else:
            raise Problem("That day already has a key session.")
    store.update_session(db, row["id"], day=to_day, status="planned", edited=1)


def row_race(db, row):
    return db.execute("SELECT race_id FROM sessions WHERE id=?", (row["id"],)).fetchone()[0]


def edit_session(db, today, session_id, kind, km):
    row = resolve(db, today, session_id)
    if row["sport"] != "run" or row.get("fixed") or row["kind"] in ("race", "tuneup"):
        raise Problem("This session cannot be changed.")
    if kind not in engine.RUN_KINDS:
        raise Problem("Choose a type of run.")
    if not 1 <= km <= 60:
        raise Problem("Distance must be between 1 and 60 km.")
    session = engine.session_of(kind, km)
    store.update_session(db, row["id"], kind=kind, km=session["km"], spec=session, edited=1)


def add_session(db, today, day, kind, km):
    ctx = load(db, today)
    week = _plan_week_or_fail(ctx, monday(day))
    if day < today:
        raise Problem("That day has already gone.")
    if kind not in engine.RUN_KINDS or not 1 <= km <= 60:
        raise Problem("Choose a type of run and a distance between 1 and 60 km.")
    if not is_materialised(ctx, week["start"]):
        _fill(db, ctx, week, week["start"])
    if any(r["day"] == day and r["sport"] == "run" for r in store.sessions(db, ctx.race["id"], week["start"])):
        raise Problem("That day already has a run. Change it instead.")
    store.add_session(db, ctx.race["id"], week["start"], day, engine.session_of(kind, km), edited=True)


def remove_session(db, today, session_id):
    row = resolve(db, today, session_id)
    if row.get("fixed") or row["kind"] in ("race", "tuneup"):
        raise Problem("Race day cannot be removed here. Remove the race in settings.")
    store.delete_session(db, row["id"])


def set_status(db, today, session_id, status, feel, note):
    row = resolve(db, today, session_id)
    if status not in ("planned", "done", "skipped"):
        raise Problem("Unknown status.")
    if feel not in (None, *FEELS):
        raise Problem("Unknown feel.")
    store.update_session(db, row["id"], status=status, feel=feel, note=(note or "").strip()[:500] or None)


def add_checkin(db, today, kind, first, last, note):
    if kind not in CHECKIN_KINDS:
        raise Problem("Choose what you are checking in about.")
    if last < first:
        raise Problem("The end date is before the start date.")
    if last < today - timedelta(days=7) or (last - first).days > 60:
        raise Problem("Check-ins cover up to 60 days and cannot be entirely in the past.")
    store.add_checkin(db, kind, first, last, (note or "").strip()[:500] or None)
    replan_between(db, today, first, last + timedelta(days=3))


def remove_checkin(db, today, checkin_id):
    check = store.get_checkin(db, checkin_id)
    if check:
        store.delete_checkin(db, checkin_id)
        replan_between(db, today, check["from_date"], check["to_date"] + timedelta(days=3))


def save_event(db, today, event_id, name, event_date, distance_km, result_s):
    ctx = load(db, today)
    if not ctx:
        raise Problem("Set a goal first.")
    if not name.strip():
        raise Problem("Give the race a name.")
    if not 1 <= distance_km <= 50:
        raise Problem("Tune-up distance must be between 1 and 50 km.")
    if event_date >= ctx.race["race_date"] - timedelta(days=13):
        raise Problem("A tune-up race needs to be at least two weeks before the marathon.")
    old = store.get_event(db, event_id) if event_id else None
    store.save_event(db, event_id, ctx.race["id"], name.strip()[:80], event_date, distance_km * 1000, result_s)
    for when in {event_date, old["event_date"] if old else event_date}:
        replan_between(db, today, monday(when), monday(when) + timedelta(days=13))


def remove_event(db, today, event_id):
    old = store.get_event(db, event_id)
    if old:
        store.delete_event(db, event_id)
        replan_between(db, today, monday(old["event_date"]), monday(old["event_date"]) + timedelta(days=13))


def settings_changed(db, today):
    """Goal or training settings changed: future weeks go back to being computed, this week is re-planned."""
    ctx = load(db, today)
    if not ctx:
        return
    for start, row in ctx.week_rows.items():
        if row["materialised"] and start > today:
            store.delete_week(db, ctx.race["id"], start)
            store.set_week(db, ctx.race["id"], start, materialised=0)
    if ctx.plan["weeks"]:
        replan(db, ctx, ctx.plan["weeks"][0]["start"])
