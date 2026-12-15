# Adaptive marathon plan

Enter a marathon date and goal time and get a plan built from your own Strava and Garmin
history. It is one screen: what to run this week, adjustable by how much you can train, with
sessions you can move, change and tick off. It runs on your computer and keeps your data there.

## Run it

```sh
python3 -m venv .venv && source .venv/bin/activate      # first time
python3 -m pip install -r requirements.txt               # first time
python3 -m uvicorn app:app --host 127.0.0.1 --port 8001
```

Open <http://127.0.0.1:8001/>. Python 3.11 or newer.

## Connect your runs

Copy `.env.example` to `.env` and fill it in.

- **Strava** uses OAuth. Create an app at <https://www.strava.com/settings/api> with the callback
  domain `localhost`, put its client ID and secret in `.env`, then press **Connect Strava** in
  Settings. Your run history is read into `plan.sqlite3`; later syncs happen when you open the app
  (at most every three hours) or from the sync button. Tokens are kept in
  `~/.config/adaptive-marathon-plan/`.
- **Garmin** has no sign-in for individuals; it uses a personal API key in `.env`. It is optional
  if your Garmin runs upload to Strava. A run that arrives from both is counted once.
- **FIT files** exported from a watch can be uploaded in Settings.

This is a single-person tool. Don't host it for others or share its data.

## What it does

- **This week** — each day's run with distance, pace and structure, plus strength sessions. Runs
  tick themselves off as they sync. Tap a session to mark it done or skipped with how it felt,
  change its type or distance, or move it; drag a session to another day. If you miss a key session
  the app offers to move it.
- **How much can you train** — untick days, set a number of runs or a total for the week, and the
  days still ahead are rebuilt.
- **Check-ins** — niggle, ill, tired or away, for a range of dates; the coming days adjust.
- **Plan** — every week to race day, and a typical week for your goal next to your own.
- **Progress** — predicted marathon time, personal bests, planned against done, and a verdict on
  the week just finished.
- **Settings** — goal, how hard to push (cautious, standard, aggressive), most days a week,
  biggest week, long-run day, a tune-up race, and further marathons, each with its own plan.
- **Watch** — every run downloads as a Garmin workout file. Copy it to the watch's
  `GARMIN/NewFiles` folder over USB (on a Mac, with OpenMTP and Garmin Express closed). Garmin
  only lets registered businesses push workouts automatically.

## How the plan is worked out

- **Fitness and paces** come from your fastest recorded 5 km (a 5 km inside a longer run counts)
  and any tune-up race result, using the Daniels–Gilbert VDOT equations. The marathon figure is
  the equivalent time, which assumes endurance to match that speed.
- **Weekly distance** starts from what you have actually been running and grows three weeks in
  four at the rate of your chosen approach, up to your biggest week.
- **The long run** grows from your longest run of the last 30 days. A single-run jump of more
  than 10% was the load measure most linked to injury in a 5,200-runner study (Frandsen et al.,
  BJSM 2025); the standard and aggressive approaches go past that on purpose.
- **Most running is easy**, with one or two harder sessions a week, and the last weeks taper
  (Bosquet et al. 2007).
- Weeks ahead are recomputed from your real runs every time. The current week, and any week you
  edit, stays as you left it; only the days still ahead are re-planned.

## Code

| Path | What it holds |
|---|---|
| `app.py` | The FastAPI app: static page, API router, same-origin check for writes |
| `coach/engine.py` | Plan rules: approaches, phases, sessions, tune-up race, check-ins, strength |
| `coach/fitness.py` | VDOT maths, paces, personal bests, prediction series |
| `coach/planner.py` | Pins weeks down, applies edits, proposals, verdict, the page's state |
| `coach/api.py` | JSON endpoints under `/api`, sync, Strava OAuth callback |
| `coach/strava_sync.py`, `coach/garmin_sync.py` | Reading runs; FIT upload |
| `coach/workout_fit.py` | Watch workout files |
| `coach/static/` | The single-page front end (plain JavaScript, no build step) |
| `runs.py` | Provider client and terminal checks: `python3 runs.py strava --limit 3`, `garmin`, `health` |

Set `PLAN_DB_PATH` to keep the database elsewhere and `COACH_AUTOSYNC=0` to stop automatic syncs.

## Tests

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m pytest
```

The browser test needs `google-chrome` or `chromium` on `PATH` and is skipped otherwise.
