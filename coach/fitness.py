"""Work out current fitness and training paces from past runs. Pure functions.

Fitness is read from the runner's fastest recorded 5k (a 5k inside a longer run
counts) and any tune-up race result, converted with the Daniels–Gilbert VDOT
equations: the oxygen cost of a velocity, and the fraction of VO2max that can be
held for a duration. The marathon figure is the VDOT-equivalent time, which
assumes marathon-level endurance behind that speed.
"""
from datetime import timedelta
import math

MARATHON_M = 42195.0
PB_DISTANCES = [("1k", "1 km", 1000.0), ("1 mile", "1 mile", 1609.34), ("5k", "5 km", 5000.0), ("10k", "10 km", 10000.0),
                ("half-marathon", "Half marathon", 21097.5), ("marathon", "Marathon", MARATHON_M)]
RECENT_FORM_DAYS = 42


def oxygen_cost(metres_per_min):
    return -4.60 + 0.182258 * metres_per_min + 0.000104 * metres_per_min ** 2


def sustainable_fraction(minutes):
    return 0.8 + 0.1894393 * math.exp(-0.012778 * minutes) + 0.2989558 * math.exp(-0.1932605 * minutes)


def vdot(distance_m, seconds):
    minutes = seconds / 60
    return oxygen_cost(distance_m / minutes) / sustainable_fraction(minutes)


def velocity_at(vo2):
    """Metres per minute whose oxygen cost is `vo2` (inverse of oxygen_cost)."""
    a, b, c = 0.000104, 0.182258, -(vo2 + 4.60)
    return (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)


def pace_at(vdot_value, fraction):
    """Seconds per km at a fraction of VDOT."""
    return 60000 / velocity_at(vdot_value * fraction)


def race_time(vdot_value, distance_m=MARATHON_M):
    """Seconds to race a distance at a VDOT (bisection: faster time ⇒ higher VDOT)."""
    low, high = distance_m / 10, distance_m / 0.8   # 10 m/s … 0.8 m/s
    for _ in range(60):
        mid = (low + high) / 2
        if vdot(distance_m, mid) > vdot_value:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def vdot_for_marathon(seconds):
    return vdot(MARATHON_M, seconds)


def paces(vdot_value, goal_s=None):
    """Training paces in s/km at current fitness."""
    result = {
        "easy_slow": pace_at(vdot_value, 0.62), "easy_fast": pace_at(vdot_value, 0.72),
        "marathon": race_time(vdot_value) / (MARATHON_M / 1000), "threshold": pace_at(vdot_value, 0.88),
        "interval": pace_at(vdot_value, 0.98),
    }
    if goal_s:
        result["goal"] = goal_s / (MARATHON_M / 1000)
    return result


def monday(day):
    return day - timedelta(days=day.weekday())


def weekly_km(runs, last_week_start, count):
    """Totals for `count` Monday-weeks ending with the week starting `last_week_start`, oldest first."""
    starts = [last_week_start - timedelta(weeks=i) for i in range(count - 1, -1, -1)]
    totals = dict.fromkeys(starts, 0.0)
    for run in runs:
        week = monday(run.day)
        if week in totals:
            totals[week] += run.km
    return [(start, totals[start]) for start in starts]


def capacity(runs, week_start):
    """Weekly km the runner is currently used to, judged from complete weeks before `week_start`.

    The biggest of the last three weeks, so one light or missed week does not drag
    the plan down, but capped at 1.2× the four-week mean so one freak week does not
    inflate it either.
    """
    totals = [km for _, km in weekly_km(runs, week_start - timedelta(weeks=1), 4)]
    return min(max(totals[1:]), sum(totals) / 4 * 1.2)


def longest_recent(runs, before, days=30):
    cutoff = before - timedelta(days=days)
    return max((run.km for run in runs if cutoff <= run.day < before), default=0.0)


def typical_runs_per_week(runs, week_start):
    counts = sorted(sum(1 for run in runs if week_start - timedelta(weeks=i) <= run.day < week_start - timedelta(weeks=i - 1))
                    for i in range(1, 5))
    return counts[2]   # upper median of four weeks


def _plausible(metres, seconds):
    return seconds > 0 and 150 <= seconds / (metres / 1000) <= 600


def efforts_at(runs, efforts, name, metres):
    """Every recorded effort over a distance: Strava best efforts, or a whole run of about that distance."""
    found = []
    for run in runs:
        best = next((seconds for label, _, seconds in efforts.get(run.strava_id, ()) if label.lower() == name), None)
        if best is None and run.moving_s and metres <= run.km * 1000 <= metres * 1.12:
            best = run.moving_s * metres / (run.km * 1000)     # a run of 5.0–5.6 km stands in for a 5k
        if best and _plausible(metres, best):
            found.append({"day": run.day, "seconds": best, "name": run.name, "strava_id": run.strava_id})
    return sorted(found, key=lambda e: e["day"])


def fastest(found, until=None, since=None):
    window = [e for e in found if (until is None or e["day"] <= until) and (since is None or e["day"] >= since)]
    return min(window, key=lambda e: e["seconds"], default=None)


def estimate(runs, efforts, today, goal_s=None, results=()):
    """Everything the plan needs to know about the runner right now.

    results: tune-up race results [{"distance_m", "seconds", "day", "name"}].
    """
    week_start = monday(today)
    best_5k = fastest(efforts_at(runs, efforts, "5k", 5000.0), until=today)
    candidates = []
    if best_5k:
        candidates.append({**best_5k, "distance_m": 5000.0, "label": "Fastest 5 km"})
    for result in results:
        if result["day"] <= today and _plausible(result["distance_m"], result["seconds"]):
            candidates.append({**result, "strava_id": None, "label": result["name"]})
    for candidate in candidates:
        candidate["vdot"] = vdot(candidate["distance_m"], candidate["seconds"])
    basis = max(candidates, key=lambda c: c["vdot"], default=None)
    score = basis["vdot"] if basis else None
    return {
        "vdot": score, "basis": basis, "marathon_s": race_time(score) if score else None,
        "five_k_s": best_5k["seconds"] if best_5k else None,
        "paces": paces(score, goal_s) if score else None,
        "capacity_km": capacity(runs, week_start),
        "last_week_km": weekly_km(runs, week_start - timedelta(weeks=1), 1)[0][1],
        "longest_recent_km": longest_recent(runs, today + timedelta(days=1)),
        "runs_per_week": typical_runs_per_week(runs, week_start), "run_count": len(runs),
    }


def pb_board(runs, efforts):
    """Fastest time at each distance, and every date it was improved."""
    board = []
    for name, label, metres in PB_DISTANCES:
        found = efforts_at(runs, efforts, name, metres)
        improvements, best = [], None
        for effort in found:
            if best is None or effort["seconds"] < best:
                best = effort["seconds"]
                improvements.append(effort)
        if improvements:
            board.append({"label": label, "distance_m": metres, **improvements[-1],
                          "previous_s": improvements[-2]["seconds"] if len(improvements) > 1 else None,
                          "improvements": improvements})
    return board


def prediction_series(runs, efforts, today, weeks=30):
    """Week by week: predicted marathon from the fastest 5k so far, and from recent form (last six weeks)."""
    found = efforts_at(runs, efforts, "5k", 5000.0)
    if not found:
        return []
    start = max(monday(found[0]["day"]), monday(today) - timedelta(weeks=weeks - 1))
    series = []
    week = start
    while week <= monday(today):
        end = min(week + timedelta(days=6), today)
        best = fastest(found, until=end)
        recent = fastest(found, until=end, since=end - timedelta(days=RECENT_FORM_DAYS))
        if best:
            series.append({"week": week, "best_s": race_time(vdot(5000.0, best["seconds"])),
                           "recent_s": race_time(vdot(5000.0, recent["seconds"])) if recent else None,
                           "five_k_s": best["seconds"]})
        week += timedelta(weeks=1)
    return series
