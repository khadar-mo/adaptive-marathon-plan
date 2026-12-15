"""Fitness maths, the plan engine and the watch-workout encoder: pure functions on synthetic runs."""
from datetime import date, datetime, time, timedelta, timezone

import pytest

from coach import engine, fitness, workout_fit
from coach.training_log import Run, merge

TODAY = date(2026, 12, 14)   # a Monday
RACE = {"race_date": date(2027, 3, 14), "goal_s": 3 * 3600, "approach": "standard", "max_days": 6,
        "long_run_day": 6, "peak_km": None, "strength_per_week": 2}
HALF = {"event_date": date(2027, 1, 31), "distance_m": 21097.5, "name": "City half"}


def run(day, km, pace=300, **extra):
    return Run(day, datetime.combine(day, time(7)), km, km * pace, "Run", "strava", **extra)


def history(weekly=(10, 10, 10, 20), weeks=16, pace=300):
    runs = []
    for back in range(1, weeks + 1):
        start = TODAY - timedelta(weeks=back)
        runs += [run(start + timedelta(days=offset), km, pace) for offset, km in zip((1, 3, 5, 6), weekly)]
    return sorted(runs, key=lambda r: r.day)


def fit_of(runs=None, efforts=None, results=()):
    return fitness.estimate(history() if runs is None else runs, efforts or {}, TODAY, RACE["goal_s"], results)


def plan(runs=None, inputs=None, checkins=(), events=(), **race):
    return engine.build_plan({**RACE, **race}, fit_of(runs), inputs or {}, list(checkins), list(events), TODAY)


def runs_of(week):
    return {i: next((s for s in day["sessions"] if s["sport"] == "run"), None) for i, day in enumerate(week["days"])}


def kinds(week):
    return [s["kind"] if s else None for s in runs_of(week).values()]


# ---------------------------------------------------------------- fitness

def test_vdot_matches_published_table_values():
    assert fitness.vdot(5000, 19 * 60 + 57) == pytest.approx(50, abs=0.15)
    assert fitness.race_time(50) == pytest.approx(3 * 3600 + 10 * 60 + 49, abs=20)
    assert fitness.pace_at(50, 0.88) == pytest.approx(255, abs=2)         # threshold 4:15/km
    assert fitness.vdot_for_marathon(fitness.race_time(42.5)) == pytest.approx(42.5, abs=0.01)


def test_fitness_comes_from_the_fastest_recorded_5k():
    runs = history()
    runs[10].strava_id, runs[40].strava_id = 7, 8
    old_best = {7: [("5K", 5000, 1200), ("400m", 400, 60)], 8: [("5k", 5000, 1260)]}
    fit = fit_of(runs, old_best)
    assert fit["five_k_s"] == 1200 and fit["basis"]["label"] == "Fastest 5 km" and fit["basis"]["day"] == runs[10].day
    assert fit["marathon_s"] == pytest.approx(fitness.race_time(fitness.vdot(5000, 1200)))
    paces = fit["paces"]
    assert paces["interval"] < paces["threshold"] < paces["marathon"] < paces["easy_fast"] < paces["easy_slow"]
    assert paces["goal"] == pytest.approx(RACE["goal_s"] / 42.195)
    assert fit["capacity_km"] == pytest.approx(50) and fit["longest_recent_km"] == 20 and fit["runs_per_week"] == 4


def test_a_run_of_about_5k_stands_in_when_strava_has_no_best_effort():
    runs = history() + [run(TODAY - timedelta(days=3), 5.2, 250)]
    assert fit_of(runs)["five_k_s"] == pytest.approx(1250)                # 5.2 km at 4:10/km, scaled to 5 km
    assert fit_of(history())["basis"] is None and fit_of(history())["paces"] is None


def test_a_tune_up_result_can_raise_fitness_but_a_slow_one_cannot_lower_it():
    runs = history() + [run(TODAY - timedelta(days=3), 5.0, 240)]
    base = fit_of(runs)
    fast = fit_of(runs, results=[{"distance_m": 21097.5, "seconds": 85 * 60, "day": TODAY, "name": "City half"}])
    slow = fit_of(runs, results=[{"distance_m": 21097.5, "seconds": 120 * 60, "day": TODAY, "name": "City half"}])
    assert fast["vdot"] > base["vdot"] and fast["basis"]["label"] == "City half"
    assert slow["vdot"] == base["vdot"] and slow["basis"]["label"] == "Fastest 5 km"


def test_capacity_ignores_one_light_week_but_not_three():
    runs = history()
    last_week = TODAY - timedelta(weeks=1)
    assert fitness.capacity([r for r in runs if not (last_week <= r.day and r.km == 20)], TODAY) == pytest.approx(50)
    assert fitness.capacity([r for r in runs if r.day < TODAY - timedelta(weeks=3)], TODAY) == 0


def test_pb_board_and_prediction_series_track_improvements():
    runs = history(weeks=6)
    for index, seconds in ((0, 1500), (8, 1400), (16, 1450), (23, 1300)):
        runs[index].strava_id = index + 1
    efforts = {1: [("5K", 5000, 1500), ("1K", 1000, 280)], 9: [("5K", 5000, 1400)], 17: [("5K", 5000, 1450)],
               24: [("5K", 5000, 1300), ("1K", 1000, 240)]}
    board = {row["label"]: row for row in fitness.pb_board(runs, efforts)}
    assert board["5 km"]["seconds"] == 1300 and board["5 km"]["previous_s"] == 1400 and len(board["5 km"]["improvements"]) == 3
    assert board["1 km"]["seconds"] == 240 and "10 km" in board              # whole 10 km runs count for 10 km
    series = fitness.prediction_series(runs, efforts, TODAY)
    assert [round(p["five_k_s"]) for p in series][:1] == [1500] and series[-1]["five_k_s"] == 1300
    assert all(a["best_s"] >= b["best_s"] for a, b in zip(series, series[1:]))  # fastest-so-far only improves
    assert series[-1]["recent_s"] == pytest.approx(series[-1]["best_s"])


# ---------------------------------------------------------------- the plan

def test_plan_spans_today_to_race_week_with_phases_and_race_day():
    weeks = plan()["weeks"]
    assert len(weeks) == 13 and weeks[0]["start"] == TODAY and weeks[-1]["end"] == RACE["race_date"]
    assert [w["phase"] for w in weeks] == ["base"] * 3 + ["build"] * 4 + ["peak"] * 3 + ["taper"] * 3
    race_day = runs_of(weeks[-1])[6]
    assert race_day["kind"] == "race" and race_day["km"] == 42.2
    assert runs_of(weeks[-1])[5]["km"] <= 6 and runs_of(weeks[-1])[4] is None
    assert plan(race_date=TODAY - timedelta(days=1))["finished"]


@pytest.mark.parametrize("approach", list(engine.APPROACHES))
def test_each_approach_ramps_at_its_own_rate_with_easier_weeks_and_a_taper(approach):
    rules = engine.APPROACHES[approach]
    weeks = plan(approach=approach)["weeks"]
    loading = [w for w in weeks if w["phase"] != "taper"]
    high = 50.0
    for week in loading:
        if week["cutback"]:
            assert week["planned_km"] < high and "Easier week to absorb the training" in week["why"]
        else:
            assert week["planned_km"] <= max(high * rules["ramp"], high + rules["step"]) + 1
            assert week["planned_km"] > high - 1
            high = week["planned_km"]
    assert sum(w["cutback"] for w in loading) == 2
    peak = max(w["planned_km"] for w in loading)
    assert weeks[-3]["planned_km"] < peak and weeks[-2]["planned_km"] < weeks[-3]["planned_km"]
    assert 0.38 <= 1 - weeks[-2]["planned_km"] / peak <= 0.60           # Bosquet: 41–60% reduction
    longest = [20.0]
    for week in weeks[:-1]:
        allowed = max(max(longest[-4:]) * rules["spike"], max(longest[-4:]) + rules["long_step"])
        assert week["long_km"] <= round(allowed) + 0.5
        longest.append(week["long_km"])


def test_pushing_harder_builds_further_and_ceilings_are_respected():
    low = history(weekly=(5, 5, 5, 10))      # from 25 km a week nobody reaches the goal's ceiling
    peaks = {name: plan(low, approach=name)["peak_km"] for name in engine.APPROACHES}
    assert peaks["cautious"] < peaks["standard"] < peaks["aggressive"]
    capped = plan(approach="aggressive", peak_km=70, max_days=5)
    assert capped["peak_km"] <= 70
    assert max(sum(1 for s in runs_of(w).values() if s) for w in capped["weeks"]) <= 5
    six = plan(approach="aggressive", peak_km=100)["weeks"]
    assert max(sum(1 for s in runs_of(w).values() if s) for w in six) == 6


def test_weeks_add_up_and_hard_days_are_spread():
    for week in plan(approach="aggressive")["weeks"][:-1]:
        sessions = {d: s for d, s in runs_of(week).items() if s}
        assert sum(s["km"] for s in sessions.values()) == week["planned_km"]
        key = sorted(d for d, s in sessions.items() if s["kind"] in engine.KEY)
        assert all(b - a >= 2 for a, b in zip(key, key[1:]))
        assert sessions[6]["kind"] == "long"
        assert sum(s["km"] for s in sessions.values() if s["kind"] in engine.HARD) <= 0.45 * week["planned_km"]
        assert len([s for s in sessions.values() if s["kind"] in engine.HARD]) <= 2


def test_the_week_can_be_set_by_days_number_of_runs_or_total():
    by_days = plan(inputs={TODAY: {"days": [1, 5], "runs": None, "total_km": None}})["weeks"][0]
    assert kinds(by_days) == [None, "tempo", None, None, None, "long", None]
    assert [d["unavailable"] for d in by_days["days"]] == [True, False, True, True, True, False, True]
    by_runs = plan(inputs={TODAY: {"days": None, "runs": 3, "total_km": None}})["weeks"][0]
    assert sum(1 for k in kinds(by_runs) if k) == 3 and by_runs["adjusted"]
    lower = plan(inputs={TODAY: {"days": None, "runs": None, "total_km": 30}})
    higher = plan(inputs={TODAY: {"days": None, "runs": None, "total_km": 75}})
    assert lower["weeks"][0]["planned_km"] == 30 and higher["weeks"][0]["planned_km"] == 75   # above the plan is allowed
    assert lower["weeks"][1]["build"]["target"] == plan()["weeks"][1]["build"]["target"]      # one week only
    assert plan(long_run_day=5)["weeks"][0]["days"][5]["sessions"][0]["kind"] == "long"


def test_plan_follows_what_was_actually_run():
    strong = plan(history(weekly=(14, 14, 14, 24)))["weeks"][0]["planned_km"]
    after_break = plan([r for r in history() if r.day < TODAY - timedelta(weeks=4)])["weeks"][0]["planned_km"]
    assert strong > plan()["weeks"][0]["planned_km"] > after_break
    starter = plan([])
    assert starter["weeks"][0]["planned_km"] <= 25 and starter["notes"]
    assert engine.headline_pace(runs_of(starter["weeks"][0])[6], None) is None   # no paces without a 5 km


def test_tune_up_race_week_eases_in_and_recovers_after():
    weeks = plan(events=[HALF])["weeks"]
    race_week = next(w for w in weeks if w["event"])
    sessions = runs_of(race_week)
    assert sessions[6]["kind"] == "tuneup" and sessions[6]["km"] == 21.1 and sessions[6]["title"] == "City half"
    assert sessions[5]["kind"] == "easy" and sessions[5]["km"] == 5 and not race_week["long_km"]
    hard = [d for d, s in sessions.items() if s and s["kind"] in engine.HARD]
    assert len(hard) <= 1 and all(d <= 3 for d in hard)
    assert sum(s["km"] for s in sessions.values() if s) == race_week["planned_km"]
    assert race_week["planned_km"] < plan()["weeks"][race_week["number"] - 1]["planned_km"]
    assert "Tune-up race: City half" in race_week["why"]
    after = runs_of(weeks[race_week["number"]])
    assert all(not after[d] or after[d]["kind"] == "easy" for d in range(3))


def test_check_ins_reshape_the_days_they_cover():
    def week_with(kind, first, last):
        check = {"kind": kind, "from_date": TODAY + timedelta(days=first), "to_date": TODAY + timedelta(days=last)}
        return plan(checkins=[check])["weeks"]

    normal = plan()["weeks"]
    away = week_with("away", 5, 6)[0]
    assert kinds(away)[5:] == [None, None] and "long" in kinds(away) and away["days"][6]["unavailable"]
    ill = week_with("ill", 1, 3)
    assert kinds(ill[0])[1:4] == [None, None, None] and ill[0]["planned_km"] < 0.7 * normal[0]["planned_km"]
    assert all(k in (None, "easy", "long") for k in kinds(ill[0])[4:])        # three easy days after
    niggle = week_with("niggle", 0, 6)[0]
    assert not any(k in engine.HARD for k in kinds(niggle)) and niggle["planned_km"] == pytest.approx(0.8 * normal[0]["planned_km"], abs=1)
    assert not any(s["sport"] == "strength" for d in niggle["days"] for s in d["sessions"])
    tired = week_with("tired", 3, 3)[0]
    assert kinds(tired)[3] != "tempo" and "tempo" in kinds(tired)              # the hard session moves off the tired day
    assert week_with("great", 0, 6)[0]["planned_km"] == normal[0]["planned_km"]


def test_strength_sits_around_the_runs():
    weeks = plan()["weeks"]
    for week in weeks[:-1]:
        strength = [d for d, day in enumerate(week["days"]) if any(s["sport"] == "strength" for s in day["sessions"])]
        key = [d for d, s in runs_of(week).items() if s and s["kind"] in engine.KEY]
        assert len(strength) == (1 if week["phase"] == "taper" else 2)
        assert not any(d + 1 in key for d in strength) and 6 not in strength
    assert not any(s["sport"] == "strength" for day in weeks[-1]["days"] for s in day["sessions"])
    assert not any(s["sport"] == "strength" for w in plan(strength_per_week=0)["weeks"] for day in w["days"] for s in day["sessions"])


def test_rest_of_a_week_is_replanned_around_what_already_happened():
    week = plan()["weeks"][0]
    rest, _ = engine.remaining_sessions(week, 3, done_km=20, long_done=False, hard_done=1, runs_done=2)
    planned = {d: [s["kind"] for s in sessions if s["sport"] == "run"] for d, sessions in rest.items()}
    assert set(planned) == {3, 4, 5, 6} and planned[6] == ["long"]
    assert not any(k in engine.HARD for ks in planned.values() for k in ks)      # the hard session is already done
    assert sum(s["km"] for sessions in rest.values() for s in sessions) == pytest.approx(week["build"]["target"] - 20, abs=1)
    done, _ = engine.remaining_sessions(week, 5, done_km=60, long_done=True, hard_done=1, runs_done=4)
    assert not any(s["sport"] == "run" for sessions in done.values() for s in sessions)


# ---------------------------------------------------------------- sessions and the watch file

@pytest.mark.parametrize("kind,km", [("easy", 8), ("long", 24), ("tempo", 9), ("threshold", 14), ("threshold", 7),
                                     ("intervals", 10), ("marathon", 18)])
def test_a_session_of_any_kind_fits_its_distance_and_reads_clearly(kind, km):
    session = engine.session_of(kind, km)
    paces = fitness.paces(50, RACE["goal_s"])
    total = 0
    for step in session["steps"]:
        if step["type"] == "repeat":
            work, rest = step["steps"]
            total += step["count"] * (work["km"] + rest["seconds"] / 360)
        else:
            total += step["km"]
    assert total == pytest.approx(session["km"], abs=1.0) and abs(session["km"] - km) <= 1
    lines = engine.describe(session, paces)
    assert lines and all("None" not in line for line in lines)
    assert "/km" in engine.headline_pace(session, paces)
    if kind in engine.HARD:
        assert lines[0].startswith("Warm up") and lines[-1].startswith("Cool down") and session["work_km"] > 0


def test_watch_workout_file_decodes_to_the_same_structure():
    from garmin_fit_sdk import Decoder, Stream
    paces = fitness.paces(50, RACE["goal_s"])
    session = engine.session_of("threshold", 14)
    session["steps"].append({"type": "strides", "count": 4, "seconds": 20})
    when = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
    data = workout_fit.encode(session, paces, when)
    messages, errors = Decoder(Stream.from_byte_array(bytearray(data))).read()
    assert not errors and messages["file_id_mesgs"][0]["type"] == "workout"
    assert messages["workout_mesgs"][0] == {"wkt_name": "Threshold reps 14 km", "sport": "running", "num_valid_steps": 8}
    steps = messages["workout_step_mesgs"]
    assert [s["message_index"] for s in steps] == list(range(8))
    warm, rep, jog, repeat, cool, stride, walk, again = steps
    assert (warm["intensity"], warm["duration_distance"]) == ("warmup", 3000.0)
    assert rep["duration_distance"] == 2000.0 and rep["target_type"] == "speed"
    threshold = 1000 / paces["threshold"]
    assert rep["custom_target_speed_low"] < threshold < rep["custom_target_speed_high"]
    assert rep["custom_target_speed_high"] / rep["custom_target_speed_low"] == pytest.approx(1.03 / 0.97, abs=0.01)
    assert (jog["duration_time"], jog["intensity"]) == (90.0, "recovery")
    assert (repeat["duration_type"], repeat["duration_step"], repeat["repeat_steps"]) == ("repeat_until_steps_cmplt", 1, 4)
    assert cool["intensity"] == "cooldown" and (stride["duration_time"], again["duration_step"], again["repeat_steps"]) == (20.0, 5, 4)
    assert workout_fit.encode(session, paces, when) != workout_fit.encode(engine.session_of("easy", 8), paces, when)
    assert workout_fit.encode(engine.session_of("easy", 8), None, when)             # no paces yet: open targets
    with pytest.raises(ValueError):
        workout_fit.encode(engine.strength_session("A"), paces, when)


def test_the_same_run_from_two_sources_counts_once():
    day = TODAY - timedelta(days=3)
    strava = [run(day, 10.0, strava_id=1), run(day - timedelta(days=1), 8.0, strava_id=2)]
    garmin = [Run(day, strava[0].start + timedelta(seconds=40), 10.05, 3000, "Garmin", "garmin", other_id="g9"),
              Run(day, strava[0].start + timedelta(hours=9), 5.0, 1500, "Evening", "garmin", other_id="g10"),
              Run(day, strava[0].start + timedelta(seconds=20), 10.02, 3000, "file.fit", "fit", other_id="fit:1")]
    merged = merge(strava, garmin)
    assert [r.source for r in merged] == ["strava", "strava+garmin+fit", "garmin"]
    assert merged[1].other_id == "g9" and merged[1].strava_id == 1


# ---------------------------------------------------------------- the plan as it is actually handed out, week by week

def roll(approach, runs, factor=1.0, first_week_factor=None, events=None, **race):
    """Rebuild the plan every Monday from what was run, run that week's sessions (scaled), and step on.

    Returns (weeks as shown on the first Monday, weeks as actually handed out each Monday).
    """
    settings = {**RACE, "approach": approach, "plan_start": TODAY, **race}
    runs, day = list(runs), TODAY
    events = events or []
    shown = engine.build_plan(settings, fitness.estimate(runs, {}, day, RACE["goal_s"]), {}, [], events, day)["weeks"]
    given, previous = [], None
    while True:
        plan = engine.build_plan(settings, fitness.estimate(runs, {}, day, RACE["goal_s"]), {}, [], events, day, previous)
        if not plan["weeks"]:
            return shown, given
        week = plan["weeks"][0]
        given.append({**week, "start_km": plan["start_km"]})
        previous = {"planned_km": week["planned_km"], "level_km": week["level_km"], "adjusted": False}
        scale = first_week_factor if (first_week_factor and len(given) == 1) else factor
        for d in week["days"]:
            for s in d["sessions"]:
                if s["sport"] == "run" and s["kind"] != "race":
                    runs.append(run(d["date"], round(s["km"] * scale, 1)))
        day += timedelta(weeks=1)


@pytest.mark.parametrize("approach", list(engine.APPROACHES))
def test_following_the_plan_exactly_gets_the_plan_that_was_shown(approach):
    shown, given = roll(approach, history())
    assert len(given) == len(shown) == 13
    assert [w["number"] for w in given] == list(range(1, 14)) and {w["total"] for w in given} == {13}
    assert [w["phase"] for w in given] == [w["phase"] for w in shown]
    assert [w["cutback"] for w in given] == [w["cutback"] for w in shown] and sum(w["cutback"] for w in given) == 2
    for handed, promised in zip(given, shown):
        assert handed["planned_km"] == pytest.approx(promised["planned_km"], abs=max(3, 0.06 * promised["planned_km"]))
        assert handed["long_km"] == pytest.approx(promised["long_km"], abs=3)


@pytest.mark.parametrize("approach", list(engine.APPROACHES))
def test_the_taper_and_easier_weeks_really_arrive(approach):
    _, given = roll(approach, history())
    peak = max(w["planned_km"] for w in given[:-3])
    peak_long = max(w["long_km"] for w in given[:-3])
    two_out, one_out, race_week = given[-3:]
    assert [w["phase"] for w in (two_out, one_out, race_week)] == ["taper"] * 3
    assert two_out["planned_km"] <= 0.82 * peak and one_out["planned_km"] <= 0.62 * peak
    assert one_out["long_km"] <= 0.55 * peak_long                       # no 28 km long run a week before the race
    assert race_week["days"][6]["sessions"][0]["kind"] == "race"
    for index, week in enumerate(given[1:-3], start=1):
        if week["cutback"]:
            assert week["planned_km"] < given[index - 1]["planned_km"]
            assert "Easier week to absorb the training" in week["why"]
    # Marathon-pace work arrives in the peak weeks it was shown for, not at the very end.
    peak_weeks = [w for w in given if w["phase"] == "peak"]
    assert peak_weeks and all(any(s["kind"] == "marathon" for d in w["days"] for s in d["sessions"]) for w in peak_weeks)


def test_a_bigger_week_carries_forward_by_approach():
    runs = history() + [run(TODAY + timedelta(days=d), km) for d, km in ((1, 15), (3, 15), (5, 15), (6, 30))]
    monday = TODAY + timedelta(weeks=1)                                   # last week: 75 km against a recent 50
    fit = fitness.estimate(runs, {}, monday, RACE["goal_s"])
    assert fit["last_week_km"] == 75 and fit["capacity_km"] == pytest.approx(min(75, 1.2 * (50 * 3 + 75) / 4))
    nxt = {name: engine.build_plan({**RACE, "approach": name, "plan_start": TODAY}, fit, {}, [], [], monday)
           for name in engine.APPROACHES}
    assert nxt["aggressive"]["start_km"] == 75                            # counted in full
    assert nxt["aggressive"]["weeks"][0]["planned_km"] == pytest.approx(75 * 1.18, abs=2)
    assert nxt["standard"]["start_km"] == pytest.approx(fit["capacity_km"] + 0.5 * (75 - fit["capacity_km"]))
    assert nxt["cautious"]["start_km"] == pytest.approx(fit["capacity_km"] + 0.25 * (75 - fit["capacity_km"]))
    # Running less than planned for one week does not shrink the next one.
    short = history() + [run(TODAY + timedelta(days=d), km) for d, km in ((1, 5), (6, 10))]
    short_fit = fitness.estimate(short, {}, monday, RACE["goal_s"])
    assert engine.starting_level(short_fit, engine.APPROACHES["aggressive"])[0] == pytest.approx(50, abs=1)


@pytest.mark.parametrize("approach,credit", [("cautious", 0.25), ("standard", 0.5), ("aggressive", 1.0)])
def test_with_last_weeks_plan_known_the_level_follows_the_plan(approach, credit):
    rules = engine.APPROACHES[approach]
    fit = {"capacity_km": 30.0, "last_week_km": 50.0}                 # uneven history lags behind the plan
    on_plan = {"planned_km": 50.0, "level_km": 50.0, "adjusted": False}
    assert engine.starting_level(fit, rules, on_plan) == (50.0, False)  # followed exactly: carry on as shown
    eased = {"planned_km": 42.5, "level_km": 50.0, "adjusted": False}   # an easier week, run as planned
    assert engine.starting_level({**fit, "last_week_km": 42.5}, rules, eased) == (50.0, False)
    more = engine.starting_level({**fit, "last_week_km": 70.0}, rules, on_plan)
    assert more == (pytest.approx(50 + credit * 20), False)
    less = engine.starting_level({**fit, "last_week_km": 20.0}, rules, on_plan)
    assert less == (30.0, True)                                         # back to recent level, held for a week
    chosen_small = {"planned_km": 25.0, "level_km": 50.0, "adjusted": True}
    assert engine.starting_level({**fit, "last_week_km": 25.0}, rules, chosen_small) == (30.0, True)


def test_after_a_short_week_the_plan_holds_before_building_again():
    fit = {**fit_of(), "capacity_km": 40.0, "last_week_km": 20.0}
    previous = {"planned_km": 55.0, "level_km": 55.0, "adjusted": False}
    week = engine.build_plan({**RACE, "approach": "aggressive", "plan_start": TODAY - timedelta(weeks=1)},
                             fit, {}, [], [], TODAY, previous)["weeks"][0]
    assert week["build"]["target"] == pytest.approx(40) and "Back to your usual distance after a shorter week" in week["why"]


def test_doing_more_than_planned_every_week_reaches_the_peak_sooner():
    _, exact = roll("aggressive", history(weekly=(5, 5, 5, 10)), peak_km=100)
    _, extra = roll("aggressive", history(weekly=(5, 5, 5, 10)), factor=1.2, peak_km=100)
    first_peak = lambda weeks: next(i for i, w in enumerate(weeks) if w["planned_km"] >= 99)
    assert first_peak(extra) < first_peak(exact)
    assert max(w["planned_km"] for w in extra) <= 101                     # the biggest week setting still holds
    assert all(w["planned_km"] <= 0.86 * 100 + 1 for w in extra if w["cutback"] and w["phase"] != "base")
    _, once = roll("aggressive", history(weekly=(5, 5, 5, 10)), first_week_factor=1.5, peak_km=100)
    assert once[1]["planned_km"] > exact[1]["planned_km"] + 4             # one big week lifts the next one


def test_rebuilding_after_running_extra_keeps_the_long_run_and_key_session():
    week = plan(approach="aggressive")["weeks"][0]
    target = week["build"]["target"]
    rest, _ = engine.remaining_sessions(week, 3, done_km=target + 10, long_done=False, hard_done=0, runs_done=2)
    kinds = [s["kind"] for sessions in rest.values() for s in sessions if s["sport"] == "run"]
    assert "long" in kinds and any(k in engine.HARD for k in kinds)
    assert max(s["km"] for ss in rest.values() for s in ss if s["kind"] == "long") == pytest.approx(week["build"]["long_km"], abs=1)
    done_all, _ = engine.remaining_sessions(week, 3, done_km=target + 10, long_done=True, hard_done=1, runs_done=4)
    assert not any(s["kind"] in engine.KEY for ss in done_all.values() for s in ss)


def test_week_numbers_count_from_the_start_of_the_plan():
    settings = {**RACE, "plan_start": TODAY}
    later = TODAY + timedelta(weeks=4)
    weeks = engine.build_plan(settings, fit_of(), {}, [], [], later)["weeks"]
    assert weeks[0]["number"] == 5 and weeks[0]["total"] == 13 and len(weeks) == 9
    assert [w["phase"] for w in weeks] == [w["phase"] for w in plan()["weeks"][4:]]


UNEVEN = (29.5, 0, 33.9, 0, 10.0, 24.3, 5.0, 37.8)      # the runner's real last eight weeks, oldest first


def uneven_history():
    runs = []
    for back, km in zip(range(len(UNEVEN), 0, -1), UNEVEN):
        start = TODAY - timedelta(weeks=back)
        if km:
            runs += [run(start + timedelta(days=1), round(km * 0.3, 1)), run(start + timedelta(days=3), round(km * 0.3, 1)),
                     run(start + timedelta(days=6), round(km * 0.4, 1))]
    return runs


@pytest.mark.parametrize("approach", list(engine.APPROACHES))
def test_following_the_plan_on_an_uneven_history_still_gets_the_plan_shown(approach):
    shown, given = roll(approach, uneven_history(), events=None)
    for handed, promised in zip(given, shown):
        assert handed["planned_km"] == pytest.approx(promised["planned_km"], abs=max(3, 0.06 * promised["planned_km"]))
    assert [w["cutback"] for w in given] == [w["cutback"] for w in shown]


def test_no_hard_sessions_on_consecutive_days_even_after_a_tune_up():
    weeks = plan(approach="aggressive", peak_km=100, events=[HALF])["weeks"]
    for week in weeks[:-1]:
        key = sorted(d for d, s in runs_of(week).items() if s and s["kind"] in engine.KEY)
        assert all(b - a >= 2 for a, b in zip(key, key[1:])), (week["number"], kinds(week))


def test_rest_of_week_rebuild_respects_limits():
    week = plan(approach="aggressive", peak_km=100)["weeks"][9]          # a big peak week
    long_km = week["build"]["long_km"]
    # Long run already done on Monday: no easy run may be longer than three quarters of the long run.
    rest, _ = engine.remaining_sessions(week, 4, done_km=40, long_done=True, hard_done=0, runs_done=2)
    easy = [s["km"] for ss in rest.values() for s in ss if s["kind"] == "easy"]
    assert easy and max(easy) <= round(max(8, 0.75 * long_km))
    # Six days already run with max_days 6: nothing more is added, not even the long run.
    week6 = {**week, "build": {**week["build"], "max_days": 6}}
    rest, _ = engine.remaining_sessions(week6, 6, done_km=60, long_done=False, hard_done=2, runs_done=6)
    assert not [s for ss in rest.values() for s in ss if s["sport"] == "run"]
    # A total the runner set wins over keeping sessions: 42 of 45 done leaves room for 3 km, not a 20 km long run.
    capped = {**week, "build": {**week["build"], "target": 45.0, "total_given": True}}
    rest, _ = engine.remaining_sessions(capped, 3, done_km=42, long_done=False, hard_done=0, runs_done=3)
    assert sum(s["km"] for ss in rest.values() for s in ss if s["sport"] == "run") <= 3


def test_strides_never_land_on_an_easy_only_day():
    check = {"kind": "niggle", "from_date": TODAY + timedelta(days=4), "to_date": TODAY + timedelta(days=6)}
    week = plan(checkins=[check])["weeks"][0]
    for d, day in enumerate(week["days"]):
        for s in day["sessions"]:
            if any(step["type"] == "strides" for step in s["steps"]):
                assert not day["easy_only"]


def test_without_a_biggest_week_one_huge_week_does_not_lift_the_ceiling():
    fit = {**fit_of(), "capacity_km": 50.0, "last_week_km": 170.0}
    weeks = engine.build_plan({**RACE, "approach": "aggressive", "plan_start": TODAY}, fit, {}, [], [], TODAY)["weeks"]
    assert max(w["planned_km"] for w in weeks) <= engine.guide_peak_km(RACE["goal_s"]) + 1
