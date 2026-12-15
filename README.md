# Adaptive marathon plan

Enter a marathon date and goal time and get a plan built from your own Strava and Garmin
history. It is one screen: what to run this week, adjustable by how much you can train, with
sessions you can move, change and tick off. It runs on your computer, or on a small server you own
so your phone can reach it anywhere.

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
  Settings. Your run history is read into `plan.sqlite3`. After that the server keeps it current
  by itself: every 15 minutes it checks, and fetches new runs when the last sync is three hours old
  (or press sync). Tokens are kept in `~/.config/adaptive-marathon-plan/`.
- **Live updates.** An open page holds a connection to the server and redraws the moment something
  changes, such as new runs synced or an edit made on another device. Nothing needs reloading, and
  if you are typing in a form the redraw waits until you leave the field.
- **Garmin** has no sign-in for individuals; it uses a personal API key in `.env`. It is optional
  if your Garmin runs upload to Strava. A run that arrives from both is counted once.
- **FIT files** exported from a watch can be uploaded in Settings.

This is a single-person tool. Don't host it for others or share its data.

## Use it on your phone, anywhere (Fly.io)

One always-on machine in London with a 1 GB disk. It fits inside Fly's free $5 monthly allowance
(about $2.64 a month of usage at list price, so about $0 billed; UK VAT may apply), but Fly needs a
card on file. Add the card before the first deploy, or the machine is stopped after a few minutes.

1. `brew install flyctl`, then `fly auth signup` (or `fly auth login`) and add a card in the Fly
   dashboard.
2. `deploy/fly.sh setup <name>` from this folder. It creates `<name>.fly.dev`, a 1 GB disk with
   14 days of daily snapshots, copies only `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET` and
   `GARMIN_PERSONAL_API_KEY` from `.env` into Fly secrets, asks you for a password (stored only as a
   hash) and deploys. The name is public, so pick one you are happy to see in a web address.
3. At <https://www.strava.com/settings/api> set **Authorization Callback Domain** to
   `<name>.fly.dev` (this computer's `localhost` keeps working).
4. `deploy/fly.sh copy-data` copies this computer's plan, settings and run history up.
5. Open `https://<name>.fly.dev` on your phone, sign in, and press **Connect Strava** in Settings.
   On iPhone use Share → **Add to Home Screen**; on Android, **Install app** in the browser menu.
   An installed app signs in once on its own (it does not share Safari's sign-in).

After that the hosted copy is the main one: Strava replaces the old sign-in token when you
connect there, so the copy on this computer stops syncing Strava until you reconnect it.

- `deploy/fly.sh deploy` ships *code* changes only, like an app update (a few seconds of downtime
  while the machine restarts). Your runs and plan never need a deploy: the server syncs and
  recalculates them by itself and pushes the result to any open page.
- `deploy/fly.sh backup` downloads a consistent copy of the data to `backups/`. Do this now and
  then: Fly's snapshots live on the same single disk's platform, so keep your own copy too.
- Sign-in: one password, a 30-day session that renews while you use the app, at most 5 wrong
  attempts per address (30 overall) per 15 minutes. To change the password, run
  `python3 -m coach.auth` and `fly secrets set COACH_PASSWORD_HASH='<new hash>'`.
- Settings for any host: `COACH_PUBLIC_URL` (the https address; with it set, the app will not start
  without `COACH_PASSWORD_HASH`), `PLAN_DB_PATH` and `COACH_TOKEN_DIR` on a persistent disk, and
  exactly one running copy (SQLite and the background syncs assume one). The `Dockerfile` runs as a
  non-root user and keeps no data or secrets in the image.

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
- **What you actually ran carries forward.** Run the plan and the next week follows the plan as
  shown, easier weeks and taper included. Run more and the approach decides how much counts:
  aggressive all of it, standard half, cautious a quarter. Run less, or check in ill or injured,
  and the next week returns to your recent level and holds there for a week before building again.
- The current week, and any week you edit, stays as you left it; only the days still ahead are
  re-planned, keeping the sessions you moved or changed. Hard sessions never go on back-to-back
  days.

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
| `coach/auth.py`, `coach/backup.py` | Hosted sign-in; consistent database copies |
| `coach/live.py` | Change counter and the live-update stream open pages listen to |
| `Dockerfile`, `deploy/` | Container, Fly.io settings and the setup/deploy/copy/backup script |
| `coach/static/` | The single-page front end (plain JavaScript, no build step) |
| `runs.py` | Provider client and terminal checks: `python3 runs.py strava --limit 3`, `garmin`, `health` |

Set `PLAN_DB_PATH` to keep the database elsewhere and `COACH_AUTOSYNC=0` to stop automatic syncs.

## Tests

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m pytest
```

The browser test needs `google-chrome` or `chromium` on `PATH` and is skipped otherwise.
