"""The JSON API end to end: pinning weeks, editing sessions, check-ins, races and progress."""
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

import app
from coach import api, db as store
from conftest import add_run, seed_weeks

pytestmark = pytest.mark.anyio
HOST = "http://127.0.0.1:8001"
SAME = {"Origin": HOST}
MONDAY = date(2026, 12, 14)
GOAL = {"name": "Spring <Marathon>", "race_date": "2027-03-14", "goal": "3:10:00", "approach": "standard",
        "max_days": 6, "long_run_day": 6, "strength_per_week": 2, "peak_km": None}


@asynccontextmanager
async def server():
    async with app.app.router.lifespan_context(app.app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url=HOST, headers=SAME) as client:
            yield client


@pytest.fixture
def today(plan_db, monkeypatch):
    """Tests move the calendar by assigning `today.day`."""
    class Clock:
        day = MONDAY
    monkeypatch.setattr(api, "today", lambda: Clock.day)
    return Clock


async def week(client, start=None):
    return (await client.get("/api/state", params={"week": start} if start else None)).json()["week"]


def titles(view):
    return {day["name"][:3]: [s["title"] for s in day["sessions"]] for day in view["days"] if day["sessions"]}


def sessions(view, sport="run"):
    return [s for day in view["days"] for s in day["sessions"] if s["sport"] == sport]


async def ok(response):
    result = await response
    assert result.status_code == 200, result.text
    return result.json()


async def refused(response, text, status=422):
    result = await response
    assert result.status_code == status and text in result.json()["detail"], result.text


async def test_first_visit_sets_a_goal_then_shows_this_week(plan_db, today):
    async with server() as client:
        assert (await client.get("/")).text.startswith("<!doctype html>")
        assert "act(" in (await client.get("/static/app.js")).text
        assert (await client.get("/health")).json() == {"status": "ok"}
        empty = (await client.get("/api/state")).json()
        assert empty["race"] is None and set(empty["approaches"]) == {"cautious", "standard", "aggressive"}
        await refused(client.post("/api/races", json={**GOAL, "goal": "fast"}), "hours:minutes:seconds")
        await refused(client.post("/api/races", json={**GOAL, "race_date": "2026-01-01"}), "in the past")
        await refused(client.post("/api/races", json={**GOAL, "max_days": 9}), "Running days")
        await ok(client.post("/api/races", json=GOAL))
        seed_weeks(plan_db, MONDAY)
        add_run(plan_db, 900, MONDAY - timedelta(days=9), 5.0, 1250)
        state = (await client.get("/api/state")).json()
    assert state["race"]["name"] == "Spring <Marathon>" and state["race"]["goal_pace"] == "4:30/km" and state["race"]["weeks_left"] == 13
    assert state["fitness"]["basis"]["time"] == "20:50" and state["fitness"]["paces"]["easy"].endswith("/km")
    current = state["week"]
    assert current["current"] and current["pinned"] and current["number"] == 1 and current["total"] == 13
    assert titles(current) == {"Tue": ["Easy run", "Strength: legs and hips"], "Wed": ["Easy run"],
                               "Thu": ["Tempo run", "Strength: core and stability"], "Sat": ["Easy run"], "Sun": ["Long run"]}
    assert all(s["id"].startswith("s") and s["status"] == "planned" for s in sessions(current))
    assert len(state["weeks"]) == 13 and state["weeks"][-1]["is_race_week"] and len(state["history"]) == 8
    assert state["comparison"]["columns"][0] == "A 3:10 marathoner" and state["comparison"]["rows"][0]["now"] == "51 km"
    assert state["verdict"]["headline"] == "Last week" and "46.0 km in 4 runs." in state["verdict"]["lines"]


async def test_a_week_first_opened_midweek_keeps_what_happened_and_plans_the_rest(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    add_run(plan_db, 901, MONDAY + timedelta(days=1), 9.0)
    today.day = MONDAY + timedelta(days=2)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        view = await week(client)
    assert view["days"][1]["runs"][0]["km"] == 9.0 and not view["days"][1]["sessions"] and view["done_km"] == 9.0
    assert all(not day["sessions"] for day in view["days"][:2]) and view["days"][6]["sessions"][0]["kind"] == "long"
    assert view["planned_km"] == pytest.approx(52, abs=1)                      # 46 km habit + 13%, run so far included


async def test_runs_tick_sessions_off_and_a_missed_key_session_gets_a_new_day(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        before = await week(client)
        add_run(plan_db, 901, MONDAY + timedelta(days=1), 9.2)
        today.day = MONDAY + timedelta(days=4)                                 # Friday: Tuesday done, Thursday tempo missed
        view = await week(client)
        tuesday, thursday = view["days"][1]["sessions"][0], view["days"][3]["sessions"][0]
        assert (tuesday["status"], thursday["status"], thursday["title"]) == ("done", "missed", "Tempo run")
        proposal, = view["proposals"]
        assert proposal["session_id"] == thursday["id"] and proposal["to"] == "2026-12-18"
        assert "Move it to Friday?" in proposal["text"]
        await ok(client.post(f"/api/sessions/{thursday['id']}/move", json={"date": proposal["to"]}))
        moved = await week(client)
        assert not moved["proposals"] and moved["days"][4]["sessions"][0]["title"] == "Tempo run"
        assert moved["days"][4]["sessions"][0]["status"] == "planned" and moved["days"][4]["sessions"][0]["edited"]
        assert not [s for s in moved["days"][3]["sessions"] if s["sport"] == "run"]
        # Skipping instead also clears the suggestion.
        strength = sessions(moved, "strength")[1]
        assert strength["status"] == "missed"                                  # nothing ticks strength off automatically
        await ok(client.post(f"/api/sessions/{strength['id']}/status", json={"status": "skipped"}))
        assert sessions(await week(client), "strength")[1]["status"] == "skipped"
    assert before["planned_km"] == 52                                           # 46 km habit + 13% (standard)


async def test_sessions_can_be_moved_changed_added_removed_and_logged(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        view = await week(client)
        easy, tempo = view["days"][1]["sessions"][0], view["days"][3]["sessions"][0]
        long_run = view["days"][6]["sessions"][0]
        await ok(client.post(f"/api/sessions/{easy['id']}/move", json={"date": "2026-12-16"}))       # to an empty day
        await ok(client.post(f"/api/sessions/{tempo['id']}/move", json={"date": "2026-12-20"}))      # swaps with the long run
        after = await week(client)
        assert after["days"][2]["sessions"][0]["id"] == easy["id"] and after["days"][3]["sessions"][0]["id"] == long_run["id"]
        assert after["days"][6]["sessions"][0]["id"] == tempo["id"] and after["edited"]
        await refused(client.post(f"/api/sessions/{easy['id']}/move", json={"date": "2026-12-22"}), "within their own week")
        today.day = MONDAY + timedelta(days=1)
        await refused(client.post(f"/api/sessions/{easy['id']}/move", json={"date": "2026-12-14"}), "already gone")
        await ok(client.patch(f"/api/sessions/{easy['id']}", json={"kind": "intervals", "km": 10}))
        changed = (await week(client))["days"][2]["sessions"][0]
        assert (changed["title"], changed["km"], changed["hard"]) == ("Intervals", 10, True)
        assert any("× 1 km" in line for line in changed["lines"])
        await refused(client.patch(f"/api/sessions/{easy['id']}", json={"kind": "swim", "km": 5}), "type of run")
        await refused(client.patch(f"/api/sessions/{easy['id']}", json={"kind": "easy", "km": 99}), "between 1 and 60")
        await ok(client.post(f"/api/sessions/{easy['id']}/status", json={"status": "done", "feel": "hard", "note": " heavy legs "}))
        logged = (await week(client))["days"][2]["sessions"][0]
        assert (logged["status"], logged["feel"], logged["note"]) == ("done", "hard", "heavy legs")
        await refused(client.post(f"/api/sessions/{easy['id']}/status", json={"status": "done", "feel": "great"}), "feel")
        await ok(client.post("/api/sessions", json={"date": "2026-12-18", "kind": "easy", "km": 6}))
        await refused(client.post("/api/sessions", json={"date": "2026-12-18", "kind": "easy", "km": 6}), "already has a run")
        added = (await week(client))["days"][4]["sessions"][0]
        assert (added["title"], added["km"]) == ("Easy run", 6)
        await ok(client.delete(f"/api/sessions/{added['id']}"))
        assert not (await week(client))["days"][4]["sessions"]
        await refused(client.post("/api/sessions/s9999/move", json={"date": "2026-12-18"}), "no longer exists")


async def test_how_much_can_i_train_rebuilds_the_days_ahead_and_resets(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        standard = titles(await week(client))
        await ok(client.put("/api/weeks/2026-12-14/input", json={"days": [1, 5], "runs": None, "total_km": None}))
        fewer = await week(client)
        assert [day["unavailable"] for day in fewer["days"]] == [True, False, True, True, True, False, True]
        assert [s["title"] for s in sessions(fewer)] == ["Tempo run", "Long run"] and fewer["adjusted"]
        await ok(client.put("/api/weeks/2026-12-14/input", json={"days": None, "runs": None, "total_km": 70}))
        bigger = await week(client)
        assert bigger["planned_km"] == 70 and bigger["input"] == {"days": None, "runs": None, "total_km": 70.0}   # above the plan is allowed
        await ok(client.put("/api/weeks/2026-12-14/input", json={"days": None, "runs": 3, "total_km": 70}))
        squeezed = await week(client)
        assert squeezed["run_count"] == 3 and squeezed["planned_km"] < 70 and "without overloading single runs" in squeezed["note"]
        await refused(client.put("/api/weeks/2026-12-14/input", json={"runs": 0}), "between 1 and 7")
        await refused(client.put("/api/weeks/2026-12-14/input", json={"total_km": "lots"}), "must be a number")
        await refused(client.put("/api/weeks/2026-11-30/input", json={"runs": 3}), "not part of the current plan")
        # Midweek: what is done stays, days gone cannot be un-ticked, the rest is rebuilt.
        await ok(client.delete("/api/weeks/2026-12-14/input"))
        assert titles(await week(client)) == standard
        add_run(plan_db, 901, MONDAY + timedelta(days=1), 9.0)
        today.day = MONDAY + timedelta(days=2)
        await ok(client.put("/api/weeks/2026-12-14/input", json={"days": [5, 6], "runs": None, "total_km": None}))
        midweek = await week(client)
        assert midweek["input"]["days"] == [0, 1, 5, 6] and midweek["days"][1]["sessions"][0]["status"] == "done"
        # Only Saturday and Sunday left: no hard session the day before the long run, so Saturday is easy.
        assert [s["title"] for day in midweek["days"][2:] for s in day["sessions"] if s["sport"] == "run"] == ["Easy run", "Long run"]


async def test_a_future_week_is_recomputed_until_it_is_edited(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        ahead = await week(client, "2026-12-28")
        first = sessions(ahead)[0]
        assert not ahead["pinned"] and first["id"] == "v:2026-12-28:1:run"
        await ok(client.put("/api/weeks/2026-12-28/input", json={"days": None, "runs": 3, "total_km": None}))
        assert (await week(client, "2026-12-28"))["run_count"] == 3 and not (await week(client, "2026-12-28"))["pinned"]
        await ok(client.post("/api/sessions/v:2026-12-28:1:run/move", json={"date": "2026-12-30"}))
        pinned = await week(client, "2026-12-28")
        assert pinned["pinned"] and pinned["edited"] and pinned["days"][2]["sessions"][0]["title"] == "Easy run"
        assert all(s["id"].startswith("s") for s in sessions(pinned))
        await ok(client.delete("/api/weeks/2026-12-28/input"))
        again = await week(client, "2026-12-28")
        assert not again["pinned"] and titles(again) == titles(ahead)
        await refused(client.post("/api/sessions/v:2026-12-28:9:run/move", json={"date": "2026-12-30"}), "no longer exists")


async def test_check_ins_adjust_the_coming_days_and_can_be_undone(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        normal = await week(client)
        await ok(client.post("/api/checkins", json={"kind": "niggle", "from": "2026-12-14", "to": "2026-12-20", "note": "left calf"}))
        state = (await client.get("/api/state")).json()
        eased = state["week"]
        assert not eased["hard"] and eased["planned_km"] < normal["planned_km"] and not sessions(eased, "strength")
        assert eased["why"] == ["Niggle: easy running only, less distance"] and all(day["easy_only"] for day in eased["days"])
        check, = state["checkins"]
        assert (check["label"], check["note"], check["active"]) == ("Niggle", "left calf", True)
        await ok(client.delete(f"/api/checkins/{check['id']}"))
        assert titles(await week(client)) == titles(normal)
        await ok(client.post("/api/checkins", json={"kind": "away", "from": "2026-12-19", "to": "2026-12-21"}))
        away = await week(client)
        assert away["days"][5]["unavailable"] and away["days"][6]["unavailable"] and "Long run" in sum(titles(away).values(), [])
        assert (await week(client, "2026-12-21"))["days"][0]["unavailable"]
        await refused(client.post("/api/checkins", json={"kind": "bored", "from": "2026-12-19"}), "Choose what")
        await refused(client.post("/api/checkins", json={"kind": "ill", "from": "2026-12-19", "to": "2026-12-18"}), "before the start")


async def test_tune_up_race_is_scheduled_and_its_result_updates_fitness(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    add_run(plan_db, 900, MONDAY - timedelta(days=9), 5.0, 1300)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        before = (await client.get("/api/state")).json()["fitness"]
        await refused(client.post("/api/events", json={"name": "Half", "date": "2027-03-07", "distance_km": 21.1}), "two weeks before")
        await ok(client.post("/api/events", json={"name": "City half", "date": "2027-01-31", "distance_km": 21.1}))
        state = (await client.get("/api/state", params={"week": "2027-01-25"})).json()
        event, = state["events"]
        assert (event["name"], event["date"], event["result"]) == ("City half", "2027-01-31", None)
        race_day = state["week"]["days"][6]["sessions"][0]
        assert (race_day["title"], race_day["km"], race_day["fixed"]) == ("City half", 21.1, True)
        assert state["week"]["event"] == {"name": "City half", "date": "2027-01-31"} and not state["week"]["long_km"]
        await refused(client.post(f"/api/sessions/{race_day['id']}/move", json={"date": "2027-01-30"}), "Race day cannot be moved")
        await ok(client.put(f"/api/events/{event['id']}", json={"name": "City half", "date": "2027-01-31", "distance_km": 21.1, "result": "1:25:00"}))
        today.day = date(2027, 2, 1)
        after = (await client.get("/api/state")).json()
        assert after["fitness"]["basis"]["label"] == "City half" and after["fitness"]["basis"]["time"] == "1:25:00"
        assert after["fitness"]["marathon"] < before["marathon"] and after["events"][0]["typed_result"]
        await ok(client.delete(f"/api/events/{event['id']}"))
        assert (await client.get("/api/state")).json()["fitness"]["basis"]["label"] == "Fastest 5 km"


async def test_goal_settings_rebuild_the_plan_and_marathons_can_be_switched(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        await ok(client.post("/api/sessions/v:2026-12-28:1:run/move", json={"date": "2026-12-30"}))
        standard = (await client.get("/api/state")).json()
        await ok(client.put("/api/races/1", json={**GOAL, "goal": "2:59:30", "approach": "aggressive", "peak_km": 90, "strength_per_week": 0}))
        pushed = (await client.get("/api/state")).json()
        assert pushed["race"]["goal"] == "2:59:30" and pushed["race"]["approach"] == "aggressive"
        assert pushed["week"]["planned_km"] > standard["week"]["planned_km"] and pushed["plan"]["peak_km"] == 90
        assert not sessions(pushed["week"], "strength") and not (await week(client, "2026-12-28"))["pinned"]
        await ok(client.post("/api/races", json={**GOAL, "name": "Autumn", "race_date": "2027-10-10", "goal": "2:50"}))
        autumn = (await client.get("/api/state")).json()
        assert autumn["race"]["name"] == "Autumn" and autumn["week"]["total"] == 43 and len(autumn["races"]) == 2
        await ok(client.post("/api/races/1/activate"))
        assert (await client.get("/api/state")).json()["week"]["total"] == 13
        await ok(client.delete("/api/races/2"))
        await refused(client.delete("/api/races/1"), "Add another marathon")
        await refused(client.put("/api/races/7", json=GOAL), "no longer exists")


async def test_progress_shows_prediction_bests_and_a_streak_after_a_full_week(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    add_run(plan_db, 900, MONDAY - timedelta(days=30), 5.0, 1400, [("5K", 5000, 1380), ("1K", 1000, 250)])
    add_run(plan_db, 901, MONDAY - timedelta(days=9), 5.0, 1300, [("5K", 5000, 1290)])
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        view = await week(client)
        for day in view["days"]:
            for session in day["sessions"]:
                if session["sport"] == "run":
                    add_run(plan_db, 1000 + day["weekday"], day["date"], session["km"])
        today.day = MONDAY + timedelta(days=7)
        progress = (await client.get("/api/progress")).json()
        state = (await client.get("/api/state")).json()
    planned, count = view["planned_km"], view["run_count"]
    assert progress["streak"] == 1 and progress["weeks"][-1]["sessions_done"] == progress["weeks"][-1]["sessions_planned"] == count
    assert progress["weeks"][-1]["planned_km"] == progress["weeks"][-1]["done_km"] == planned
    assert progress["prediction"][-1]["five_k"] == "21:30" and progress["prediction"][0]["best_s"] > progress["prediction"][-1]["best_s"]
    bests = {row["label"]: row for row in progress["pbs"]}
    assert bests["5 km"]["time"] == "21:30" and bests["5 km"]["previous"] == "23:00" and bests["1 km"]["time"] == "4:10"
    assert state["verdict"]["headline"] == "Week done in full"
    assert f"{planned:.1f} km run against {planned:.0f} km planned, {count} of {count} sessions." in state["verdict"]["lines"]
    assert state["history"][-1] == {"start": "2026-12-14", "done_km": planned, "planned_km": planned}
    assert state["week"]["number"] == 2 and state["week"]["total"] == 13 and state["week"]["planned_km"] > planned


async def test_workout_file_downloads_for_pinned_and_future_sessions(plan_db, today):
    from garmin_fit_sdk import Decoder, Stream
    seed_weeks(plan_db, MONDAY)
    add_run(plan_db, 900, MONDAY - timedelta(days=9), 5.0, 1300)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        tempo = (await week(client))["days"][3]["sessions"][0]
        for session_id in (tempo["id"], "v:2027-01-11:3:run"):
            reply = await client.get(f"/api/sessions/{session_id}/workout.fit")
            assert reply.status_code == 200 and reply.headers["content-disposition"].endswith('.fit"')
            messages, errors = Decoder(Stream.from_byte_array(bytearray(reply.content))).read()
            assert not errors and messages["workout_mesgs"][0]["sport"] == "running"
        strength = sessions(await week(client), "strength")[0]
        assert (await client.get(f"/api/sessions/{strength['id']}/workout.fit")).status_code == 404
        assert (await client.get("/api/sessions/v:2027-01-11:0:run/workout.fit")).status_code == 404


async def test_only_the_apps_own_pages_can_change_things(plan_db, today):
    async with server() as client:
        outside = {"Origin": "https://evil.example"}
        assert (await client.post("/api/races", json=GOAL, headers=outside)).status_code == 403
        assert (await client.post("/api/races", json=GOAL, headers={**SAME, "Sec-Fetch-Site": "cross-site"})).status_code == 403
        assert (await client.post("/api/races", json=GOAL, headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"})).status_code == 403
        assert (await client.delete("/api/races/1", headers=outside)).status_code == 403
        assert (await client.get("/api/state", headers=outside)).status_code == 200          # reading is harmless
        assert (await client.get("/api/state", headers={"Host": "evil.example"})).status_code == 400
        await ok(client.post("/api/races", json=GOAL, headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"}))
        runs = (await client.get("/api/runs")).json()
        assert runs == {"count": 0, "runs": []}


async def test_summary_compares_with_what_the_week_asked_for_even_after_a_rebuild(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json={**GOAL, "approach": "aggressive"}))
        asked = (await week(client))["planned_km"]
        add_run(plan_db, 901, MONDAY + timedelta(days=1), 12.0)              # more than the easy run planned
        add_run(plan_db, 902, MONDAY + timedelta(days=2), 10.0)              # on a rest day
        today.day = MONDAY + timedelta(days=3)
        await ok(client.put("/api/weeks/2026-12-14/input", json={"days": None, "runs": None, "total_km": None}))
        rebuilt = await week(client)
        assert rebuilt["planned_km"] == asked                                  # the week still asks for the same
        kept = [s["kind"] for d in rebuilt["days"][3:] for s in d["sessions"] if s["sport"] == "run"]
        assert "long" in kept and "tempo" in kept
        for d in rebuilt["days"][3:]:
            for s in d["sessions"]:
                if s["sport"] == "run":
                    add_run(plan_db, 910 + d["weekday"], d["date"], s["km"])
        today.day = MONDAY + timedelta(days=7)
        verdict = (await client.get("/api/state")).json()["verdict"]
    done = 22 + sum(s["km"] for d in rebuilt["days"][3:] for s in d["sessions"] if s["sport"] == "run")
    assert f"{done:.1f} km run against {asked:.0f} km planned" in verdict["lines"][0]
    assert verdict["headline"] == ("You ran more than planned" if done >= 1.1 * asked else "Week done in full")


async def test_a_week_first_opened_midweek_and_run_in_full_reads_done_in_full(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        for d in (await week(client))["days"]:                                 # week 1 run as planned
            for s in d["sessions"]:
                if s["sport"] == "run":
                    add_run(plan_db, 800 + d["weekday"], d["date"], s["km"])
        today.day = date(2026, 12, 20)
        shown = await week(client, "2026-12-21")                              # looked at ahead on Sunday, not pinned
        tuesday = next(s for s in shown["days"][1]["sessions"] if s["sport"] == "run")
        add_run(plan_db, 901, date(2026, 12, 22), tuesday["km"])
        today.day = date(2026, 12, 23)                                        # first opened on Wednesday
        pinned = await week(client)
        assert pinned["planned_km"] == shown["planned_km"]
        for d in pinned["days"][2:]:
            for s in d["sessions"]:
                if s["sport"] == "run":
                    add_run(plan_db, 920 + d["weekday"], d["date"], s["km"])
        today.day = date(2026, 12, 28)
        verdict = (await client.get("/api/state")).json()["verdict"]
    assert verdict["headline"] == "Week done in full", verdict


async def test_check_ins_keep_your_own_changes_and_feeling_great_changes_nothing(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        await week(client)
        nxt = await week(client, "2026-12-21")
        easy = next(s for s in nxt["days"][1]["sessions"] if s["sport"] == "run")
        await ok(client.post(f"/api/sessions/{easy['id']}/move", json={"date": "2026-12-21"}))   # pins next week
        moved = titles(await week(client, "2026-12-21"))
        await ok(client.post("/api/checkins", json={"kind": "niggle", "from": "2026-12-18", "to": "2026-12-20"}))
        assert titles(await week(client, "2026-12-21")) == moved               # the niggle ends before that week
        before = titles(await week(client))
        await ok(client.post("/api/checkins", json={"kind": "great", "from": "2026-12-15", "to": "2026-12-20"}))
        assert titles(await week(client)) == before


async def test_a_run_done_today_counts_and_today_is_not_planned_again(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json=GOAL))
        await week(client)
        today.day = MONDAY + timedelta(days=3)                                 # Thursday, tempo day
        add_run(plan_db, 901, today.day, 20.0)                                 # a long run instead of the tempo
        await ok(client.put("/api/weeks/2026-12-14/input", json={"days": None, "runs": None, "total_km": None}))
        view = await week(client)
    runs = [(d["weekday"], s["kind"]) for d in view["days"] for s in d["sessions"] if s["sport"] == "run" and s["status"] == "planned"]
    assert all(day > 3 for day, _ in runs)                                      # nothing more today
    assert ("long" not in [k for _, k in runs])                               # the 20 km counted as the long run


async def test_a_future_week_you_edited_is_brought_up_to_date_when_it_starts(plan_db, today):
    seed_weeks(plan_db, MONDAY)
    async with server() as client:
        await ok(client.post("/api/races", json={**GOAL, "approach": "aggressive"}))
        await week(client)
        ahead = await week(client, "2026-12-21")
        easy = next(s for s in ahead["days"][1]["sessions"] if s["sport"] == "run")
        await ok(client.post(f"/api/sessions/{easy['id']}/move", json={"date": "2026-12-21"}))
        stale = await week(client, "2026-12-21")
        for d in (await week(client))["days"]:                                   # run this week far beyond the plan
            for s in d["sessions"]:
                if s["sport"] == "run":
                    add_run(plan_db, 930 + d["weekday"], d["date"], s["km"] * 1.5)
        today.day = date(2026, 12, 21)
        fresh = await week(client)
    assert fresh["planned_km"] > stale["planned_km"]                           # refreshed from what was run
    assert fresh["days"][0]["sessions"][0]["edited"]                            # your moved session is still there
