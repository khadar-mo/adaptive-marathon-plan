# Adaptive marathon plan

## Check Garmin or Strava

Run either command from this directory with Python 3. The provider commands use the standard library and work with the local app stopped. Set the selected provider's credentials in `.env` (see `.env.example`) or your environment.

```sh
python3 runs.py garmin --limit 1
python3 runs.py strava --limit 1
```

The default is ten runs. Use `--limit` to request 1–10. An empty list is a successful connection. To grant Strava activity access or reconnect, run `python3 runs.py strava --connect`. The example callback uses port 8000.

For Garmin, **Time** is the watch timer duration (`duration`). Calculate training pace only when timer time and distance are both positive, by dividing timer seconds by kilometres. **Elapsed Time** (`elapsedDuration`) covers the whole activity from start to save, including pauses. If a timing field is missing, its column shows a dash. [Garmin’s timing definitions](https://support.garmin.com/en-GB/?faq=k5TPjwyAWi5f4hnObUAVf7)

If Garmin rejects the token exchange with HTTP 401, the message identifies where the CLI found the key. An exported `GARMIN_PERSONAL_API_KEY` takes precedence over the value in `.env`. To try the file's value for one run, use `env -u GARMIN_PERSONAL_API_KEY python3 runs.py garmin --limit 1`. Use the raw key with no authorization prefix. You can check the key's active status and expiration on the Personal API Key page in Garmin Connect. [Garmin authentication FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq)

To verify Garmin, stop the local app, run the one-run command above and open the activity link in Garmin Connect. Compare the ID in the link, recorded local start, distance in kilometres at the same precision, and **Elapsed Time** within one second under **Stats → Timing**. The **Time** row there corresponds to the CLI's first duration column. Keep the activity and measurements private. Report only the match result.

## Sync Garmin history

From the repository directory, use Python 3.11 or newer to install the server and start one local process.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m uvicorn app:app --host 127.0.0.1 --port 8001 --no-access-log
```

Open [Imports](http://127.0.0.1:8001/imports) and select **Sync Garmin**. With both dates blank, the first sync checks 1 June 2026 through today in Europe/London. Later syncs revisit the last 14 continuously verified dates and catch up through today. The same attempt retries outstanding failures on older dates. Each retry range has its own coverage in the report.

To recheck October, enter 1 October 2026 and 31 October 2026. Garmin search covers an extra day on either side and reads every page through an empty result. The importer checks the sport and recorded local date, refreshes details for each run, and reuses good archived originals. Normal sync refreshes details when a list record changes or its detail is missing.

The report lists saved Garmin IDs, counts of inserts, updates and unchanged runs, exclusions, fully checked dates and any missing activities or originals. Each scan shows the Garmin IDs it saved, including IDs linked to the same local activity. JSON formatting changes preserve both raw responses and count as unchanged. A checked empty range has no returned runs. An unread or repeated page leaves coverage incomplete. A missing original is a warning and its summary still counts. **Recheck these dates** retries the range and preserves existing activity IDs.

The first valid submission creates `runs.sqlite3` in the working directory and archives Garmin's original response bytes in `runs-archive/` beside the database. To keep them elsewhere, set `RUNS_DB_PATH` and optionally `RUNS_ARCHIVE_PATH` before starting the server. Use a dedicated archive directory with mode `0700`. The app restricts the database, its journal files and archived sources to the owner before writing or reusing them. Stop the server and back up or restore the pair together.

To reopen a run offline, stop the process and repeat the start command with `RUNS_GARMIN_OFFLINE=1` and the same storage paths. Open the saved report and the activity's **Activity JSON** link. Startup, report refresh and activity views use local storage. An interrupted report retains its dates and any activities already committed.

The JSON endpoint accepts `{}` for normal sync or an inclusive pair such as `{"from":"2026-10-01","to":"2026-10-31"}` at `POST /api/imports/garmin`, returning HTTP 202 with `id`, `report_url` and `html_url`. `GET /api/imports` lists attempts newest first. `GET /api/imports/{id}` and `GET /api/activities/{id}` read individual reports and activities. Date validation runs before storage writes. A concurrent submission returns HTTP 409 and the running report links.

Back up the database and archive together before upgrading. On the first submission the app adds scan tracking to an existing database. Earlier one-page reports and their saved activities remain available. A new normal sync verifies coverage from June.

## Choose running data sources

Open **Sources** at `/providers` to save one of four modes. The default is
`GARMIN_ONLY`. Choices are versioned; a repeated save is idempotent and stale
edits require a reload. **Import selected sources** uses the saved revision for
that attempt, even if you change the choice while the import is running.

| Mode | Current analytical import behaviour |
|---|---|
| `GARMIN_ONLY` | Uses the existing Garmin importer; exported FIT also works without Garmin or Strava credentials. |
| `STRAVA_ONLY` | Returns `POLICY_BLOCKED` for durable provider imports. Use the personal single-player view for a request-scoped activity list. |
| `BOTH` | Imports Garmin and explicitly reports the blocked Strava branch. |
| `GARMIN_PRIMARY_FALLBACK` | Imports Garmin first. An empty relevant response or a provider failure records its own fallback cause; Strava fallback remains `POLICY_BLOCKED`. |

The [Strava API Policy](https://www.strava.com/legal/api_policy), effective
1 June 2026, restricts combined analytics and persistent storage. [Issue #33](https://github.com/khadar-mo/adaptive-marathon-plan/issues/33)
now covers a personal single-player view for the runner’s own account. Open
`/personal-strava` or call `GET /api/personal-strava?limit=1` to read recent
activities for the current request. The view does not write Strava data to the
Garmin database or archive, and it does not combine provider data. Existing
`runs.py strava --limit` and `--connect` retain their transient listing interface.
Their saved grant keeps accepted scopes and authenticated athlete ID when supplied;
older grants keep unknown metadata. Optional `request(..., response_metadata={})`
exposes read and overall rate-limit headers without changing the returned payload.
A 429 stops the request and reports reset/retry advice; the CLI does not retry quota
failures.

Mode selection controls **Import selected sources**. Explicit **Sync Garmin**
and **Upload FIT files** on Imports remain available in every mode. Changing
modes never filters or erases saved actuals. Source status shows exact canonical
versions, linked provider IDs, original checksums, unresolved matches, and observed
tiers A/B/C. Summary-only evidence remains `INSUFFICIENT` for continuous efforts;
missing timer events remain `NOT_PROVIDED`. Contextual wellness/feedback is assessed
separately, so activity ingress does not claim Tier D. Fully checked provider dates
mean the scan completed, not proof that every real-world run exists in that account.
An empty response is distinct from an outage; failed and unscanned dates remain
incomplete. Offline FIT uploads do not certify provider date coverage.

The following loopback endpoints use the same configured database/archive:

| Endpoint | Input / result |
|---|---|
| `GET /api/providers` | Current mode/revision, immutable choice history, latest 20 attempts, local capability/coverage and duplicate-review links. No provider calls. |
| `POST /api/providers/config` | `{"mode":"BOTH","expected_revision":0}`. Returns the saved revision; stale edits return 409. |
| `POST /api/providers/import` | `{}` or the existing inclusive `{"from":"2026-10-01","to":"2026-10-31"}`. Returns 202 plus attempt links, including a persisted blocked result for Strava-only. 202 accepts an attempt, not proof of data availability. |
| `GET /api/provider-attempts/{id}` | Frozen mode, provider outcomes, fallback cause, Garmin report/scans and exact canonical versions available in that import. |
| `POST /api/imports/strava` | Same date syntax; returns 403 with `POLICY_BLOCKED` before credentials, network or raw writes. |
| `GET /api/personal-strava?limit=1` | Request-scoped recent personal runs from the single-player Strava account. No database or archive writes. |

Use the local CLI without reading provider credentials:

```sh
.venv/bin/python provider_cli.py status
.venv/bin/python provider_cli.py configure GARMIN_PRIMARY_FALLBACK --revision 0
.venv/bin/python provider_cli.py sync --from 2026-10-01 --to 2026-10-31
```

Use the revision returned by `status`, and `--port 8028` before the subcommand
for a separate local demo server. The CLI connects only to `127.0.0.1` and does
not follow redirects. Garmin still uses its existing Personal API configuration;
`RUNS_GARMIN_OFFLINE=1` gives an explicit offline status. FIT remains independent.
See the [provider acceptance report](docs/specs/provider-modes-acceptance.md) for
synthetic verification and the remaining external/manual limitations.

## Read running history

Open [History](http://127.0.0.1:8001/history). Choose **Month** or **Week (Monday–Sunday)**, enter a date in the period and select **Show history**. The initial view uses the current month in Europe/London. Each activity belongs to its recorded local date, including when travelling. Undated FIT runs appear below the period totals until you confirm their dates on Imports.

For October reconciliation, open [1–31 October 2026](http://127.0.0.1:8001/history?from=2026-10-01&to=2026-10-31) and [19–25 October 2026](http://127.0.0.1:8001/history?from=2026-10-19&to=2026-10-25). The contributing runs list gives the linked Garmin IDs. Totals sum the recorded metres and seconds before rounding. Missing measurements have a known subtotal and a missing count. All runs tied at the longest unrounded distance are linked. Coverage identifies dates still to verify and links to their recheck form.

An explicitly linked recording counts once on its primary running activity’s local date. The period lists the linked running IDs dated inside it. If Garmin changes the primary to another sport, a remaining running ID supplies the date and measurements.

Open a run for its watch timer, elapsed time, timer pace, available moving measurements and recorded laps. Each available measurement names its source. Optional heart rate and GPS availability are read from the saved Garmin summaries and FIT evidence on the detail page. History and activity detail work offline with the same local database and archive.

**History JSON** opens `GET /api/history` for the displayed dates. It accepts an inclusive `from` and `to` pair, or `period=week|month` and a `date` within it. The response includes contributing activities, known totals, longest local IDs, checked ranges and gaps. The `weeks` and `months` arrays group contributing runs within the requested bounds. **Activity JSON** opens the local detail, including raw measurements, display values, metric sources, ordered laps and download warnings.

## Recover an offline FIT

On **Imports**, choose one or more exported FIT files and select **Upload FIT files**. You can do this with `RUNS_GARMIN_OFFLINE=1`. The report lists every file, including failed exports. Open an activity to see the recorded laps, watch timer and elapsed time. Uploads never contribute to Garmin date-range coverage.

A renamed FIT and the identical member of a downloaded ZIP keep the same local activity ID. A unique match on manufacturer, product, device serial, creation time and UTC session start also links recordings. A nearby start or conflicting identity appears under **Needs review**. Open the proposed activities, then choose **Link to activity** or **Keep separate**. A FIT without a recorded local offset stays undated until Garmin supplies its date or you confirm it. Decisions survive a restart and a repeated upload.

The multipart endpoint is `POST /api/imports/fit` with one or more `files` fields. The 202 response links to the saved report. To resolve a reported issue, send JSON to `POST /api/imports/{id}/issues/{issue_id}/resolve` with `{"action":"link","activity_id":1}`, `{"action":"keep_separate"}` or `{"action":"set_local_date","local_date":"2026-11-01"}`. Before upgrading a database from the first Garmin importer, stop the server and back up the database and archive together. On startup the app indexes its archived originals locally.

## Inspect an original recording

Open an activity and choose **Inspect recorded samples and events**. The view reads
its archived FIT offline and shows UTC timestamps, cumulative metres, recorded HR,
timer events and lap markers. Coverage tables identify missing fields. Choose an
original file to distinguish linked recordings or older versions, and expand
**Source and decoder provenance** for checksums and decoding settings.

Some FITs carry HR in separate messages. These have their own section and source
indices; their timing fields remain inspectable without merging readings into the
sample stream. Sample HR coverage describes only the record messages.

Sample indices start at zero in the FIT's record order. **Next samples** and
**Previous samples** preserve that order and the selected original. **Decoded
fields** exposes the SDK-decoded source values; **Recording JSON** opens the same
page of data at `GET /api/activities/{id}/recording`. The `source` query selects an
owned FIT checksum, `offset` selects the first record, and `limit` accepts 1–500
(default 200). On narrow screens, scroll tables sideways.

Missing timer events mean unknown pause history. This view does not repair traces,
assess PB eligibility or calculate fastest efforts. Session fields can differ from
the activity's Garmin summary because this view describes the selected original.

The [gate audit](docs/specs/master-v1-gate-audit.md) and
[G0 acceptance walkthrough](docs/specs/g0-acceptance.md) describe scope and checks.
Generate three made-up example files with
`python3 demo_recordings.py /tmp/marathon-g0-examples`; upload these only into a
separate demo database, as explained in the walkthrough.

## Inspect canonical trace quality

Open **Inspect canonical trace and quality** on an activity. New imports and
explicit identity/date resolutions persist a canonical version, original source
versions and versioned QC. The view shows VALID, SUSPECT, INSUFFICIENT or INVALID,
exact affected sample/event indices, calculations, timer-separated blocks,
source/header discrepancies and the original device-time evidence. Missing events
remain unknown. Separate HR streams remain separate. All distances retain the
decoder's precision in metres; elapsed, timer and moving seconds stay distinct.

Choose a historical canonical version or another owned original to compare its
evidence. The page labels which source supplies the canonical view. GET reads never
backfill, recalculate or rewrite derived data. Original bytes and earlier derived
versions remain immutable. QC is provisional engineering evidence, not scientific
validation or permission to use a PB or change training.

For already imported history, stop the app and explicitly backfill offline:

```sh
.venv/bin/python canonical.py --database /path/to/runs.sqlite3 --archive /path/to/runs-archive
```

Use `--activity 123` to process a single activity. The canonical page also offers
**Recompute offline with current QC**. `POST /api/canonical/recompute` with `{}`
backfills all saved activities; `POST /api/activities/{id}/canonical/recompute`
processes one. Omitted settings preserve each activity's selected configuration;
explicitly naming a configuration, including the default, selects it. Neither
endpoint contacts a provider. Changed settings require a new
`config_version` plus a complete `config` object (CLI: `--config-version` and
`--config /path/to/settings.json`). Existing version names cannot be redefined.

`GET /api/activities/{id}/canonical` exposes the persisted view. Optional `version`
selects a saved version ID, `source` an owned FIT checksum, and `offset`/`limit`
paginate original sample indices (`limit` 1–500). `header.end_utc` derives from the
FIT Session's start plus reported elapsed, including fractional seconds. Lap ends
use the same formula, with explicit `end_basis`. `message_timestamp_utc` is when
the summary was written and never fills a missing end. `summary.end_utc` separately
uses the activity summary's start and elapsed. Raw acquisition,
first derived-version creation and selection-history timestamps are retained
separately from activity event time; later reconstruction is not prospective proof.

Generate six made-up examples with `python3 demo_canonical.py /tmp/marathon-g1-examples`.
See the [G1 acceptance report](docs/specs/g1-acceptance.md) for the separate demo
database, exact thresholds, software checks and outstanding human comparisons.

## Verify continuous efforts

Open **Best efforts** for distinct all-time, whole-activity, internal-segment and
recent results. New imports and corrections extract efforts automatically from the
complete selected canonical trace. Configured targets retain fractional metres,
including 1609.344 m and 21097.5 m. Confirmed timer breaks split the search; interior
stationary and jogging time is retained. Flagged candidates never become PBs.

Open **Inspect continuous efforts** on an activity to choose a historical extraction
or alternate source. Each result links to exact UTC bounds, original endpoint rows,
interpolation fractions, elapsed/pace, timer coverage, pause/plateau audit and QC
flags. The excerpt is paginated; extraction always uses all original records.
**Inspect a selected interval** records an arbitrary cumulative start and target
distance for independent verification without calling it a fastest effort.

The verification page records **Accept**, **Reject** and **Annotate** with actor,
note and timestamp. Acceptance does not clear computed QC; rejection excludes the
reviewed interval from selection. **Recorded effort context** stores explicit
categories, tags and corrections separately. A race label is not maximality proof;
a verified-test declaration requires a recorded test protocol. A race's maximality
stays independent of its distance/time verification. These are recorded declarations,
not scientific validation.

**Workout labels** records planned intent, inferred completed structure and runner
corrections independently. Open it from an activity or the main navigation. The
inference uses exact configured workout-step names only where recorded laps link
to those steps; unsupported/mixed patterns stay UNKNOWN. Titles alone are hints.
Corrections retain the original evidence and require the current revision.
Upload an owned label JSON document or edit the forms; classifier mappings are
editable immutable versions. Strength remains in Context and adds no running km.

Effort verification also records separate rest/control state, explicit maximal or
nonmaximal declarations, race distance/time evidence and supporting references.
A legacy or unsupported VERIFIED_TEST/RACE label remains an unverified declaration.
ATTESTED and DOCUMENTED remain distinct; neither means independent scientific
validation. Historical context controls separate event time from knowledge time.
See [workout-label contracts](docs/specs/workout-provenance.md) and the
[acceptance record](docs/specs/workout-provenance-acceptance.md).

Recent windows use segment end inclusively in `[T−W,T]` and require the whole source
activity to end by T. The 112-day default and 56/84/168-day comparisons are provisional.
An expired PB stays all-time while recent evidence can be `MISSING_RECENT`. If a
boundary creates an unattained limiting optimum, the response reports
`REVIEW_RECENCY_LIMIT` and retains attained evidence separately. No endpoint is
shifted to make it recent. These are event-time reconstructions using currently
selected source versions, not frozen knowledge-time predictions or present capability.

Flat ranges can have eligible interior intervals even when their endpoints lack
four original records. The extractor uses a documented midpoint representative
and does not claim an earliest start in an open range. An unattained QC infimum
reports `REVIEW_ELIGIBILITY_LIMIT`; an unresolved rejected optimum reports
`REVIEW_REJECTION_LIMIT`. These diagnostics also prevent a slower activity from
being presented as the exact global best. Original records with missing timestamps
retain their QC flags wherever an interval's raw support spans them.
Limiting evidence must be approached through an eligible open interval: an endpoint
that merely touches a jump or a recent-window boundary cannot supply missing
eligibility. Rejected flat-range representatives leave other tied intervals available.
Exact rational coordinates accompany generated inspection forms so browser rounding
cannot change the reviewed interval.

For existing archives, explicitly backfill offline:

```sh
.venv/bin/python efforts.py --database /path/to/runs.sqlite3 --archive /path/to/runs-archive
```

Optional `--activity`, `--config-version` and `--config` select activities and a
complete versioned G2 configuration. `POST /api/efforts/recompute` and
`POST /api/activities/{id}/efforts/recompute` expose the same workflow. G1 QC settings
remain governed by canonical recompute. Existing configuration names are immutable.
GET requests never write or backfill. Recompute after a code update before creating
new intervals under that code; stored historical evidence remains readable.
An omitted extraction configuration preserves its current selection. Recompute also
upgrades old G0/G1 span normalization without changing selected custom QC settings.
Legacy versions show a recompute warning and are excluded from current bests until
upgraded; historical payloads and raw archives remain inspectable.

`GET /api/efforts?cutoff=<offset-aware timestamp>&days=112` returns global selection.
`GET /api/activities/{id}/efforts` accepts optional owned `version` and `source`.
`POST /api/activities/{id}/efforts/inspect` accepts `version`, `source`,
`start_distance_m` and `distance_m`. It returns a saved verification URL whose JSON
counterpart accepts `offset` and `limit` (1–500). Append `/review` or `/context` to
that JSON verification URL for the auditable POST actions. See the
[G2 acceptance report](docs/specs/g2-acceptance.md) for contracts, fixtures and checks.

Generate made-up exports with `python3 demo_efforts.py /tmp/marathon-g2-examples`;
upload them only to a separate demo database. Human Garmin comparison and scientific
validation remain unverified. Observed fastest efforts are not coaching authority.

## Edit workout templates

Open **Workout labels → Workout templates**. Enter a primary purpose, a role,
optional secondary tags and one block for each warm-up, work repetition,
active recovery, cool-down or easy-volume segment. Enter stationary rest in
seconds. Each revision shows the resulting total, work and easy metres.
The form accepts explicit adjustment bounds on easy blocks and preserves
protected work. Supplied pace bounds retain their decimal precision, source,
method, calibration, knowledge time and uncertainty. Missing evidence appears
as an unavailable duration. Device and runner zone methods retain their names.

`POST /api/workout-templates/{key}` creates or revises a template using a
request ID and the expected previous version. The first submission uses
`expected_revision: null`. Inspect a saved revision with
`GET /api/workout-templates/{key}/versions/{version_id}`. Append `/preview`
and POST a `distances_m` object keyed by block ID to calculate an allowed
adjustment. Reads support an absolute `as_of` cutoff. The library retains
each runner decision for the planner to reference.

## Record optional fueling practice

Open a recorded activity and choose **Record fueling practice and tolerance**.
Save your own strategy, practice status, timestamped notes and optional GI tolerance;
correct a saved report without losing its original revision or activity reference.
Missing practice/tolerance stays unknown and research status is `RESEARCH_PENDING`.
No intake quantity, timing, fitness or readiness recommendation is generated.
The [fueling input contract](docs/specs/fueling-inputs.md) documents JSON/CSV entry,
exact revision inspection and the read interface for later planned-session linking.

## Record wellness, feedback and strength

Open **Context** to enter wellness observations, post-run check-ins, pre-week
readiness and separate strength sessions. Sources, units, explicit rating scales,
missingness and corrections remain inspectable. Date-only observations keep their
unknown measurement time. Use **Correct this record** to retain each revision.
The forms also register new immutable input policies and rating-scale definitions.

Import owned or self-reported UTF-8 JSON/CSV in the documented
[context-export-v1 format](docs/specs/context-inputs.md), or use the offline CLI:

```sh
.venv/bin/python context_data.py --database /path/to/runs.sqlite3 import /path/to/export.json
.venv/bin/python context_data.py --database /path/to/runs.sqlite3 show
```

The same contract is available at `POST /api/context/records` and multipart
`POST /api/context/import?format=json|csv`. `GET /api/context` accepts an explicit
`as_of` timestamp; the dashboard links correction histories, source definitions and
the append-only event feed. HRV/sleep can remain missing while running calculations
continue. Strength contributes no running kilometres. No medical assessment,
recovery threshold or mileage change is performed by these input interfaces.
See the [acceptance record](docs/specs/context-ingestion-acceptance.md) for tests,
actual interface checks and unverified scientific/manual evidence.

## Record weekly availability

Open **Context → Weekly availability** to enter a Europe/London week. Keep missing
days unknown, explicitly mark unavailable days, and supply real windows plus daily
session limits. Doubles require explicit permission. Repeated autumn times need an
occurrence or offset; nonexistent spring times are rejected. Revisions preserve
original local inputs, UTC bounds and actor/time history. Overlaps count once.
Saving this calendar does not approve a target or activate a plan. See the
[API, clock policy and acceptance evidence](docs/specs/weekly-availability.md).

### Check whether fixed workouts fit

Open a saved week in **Weekly availability → Check workout time**. Select each
workout revision, enter any fixed block-distance adjustments, and supply a
midweek start cutoff or occupied intervals as needed. The result shows actual
London start/end times and the exact UTC intervals, revisions and assumptions.
This diagnostic reads the existing calendar and templates without saving a plan.

`POST /api/calendar-fit` takes `week`, `availability_version_id`, and a list
of `sessions`. Each session has a distinct `session_id`, `template_id`,
`template_version_id` and optional `distances_m` keyed by block ID. Optional
`earliest_start_utc` and occupied `{id,kind,start_utc,end_utc}` intervals use
absolute timestamps. `RUNNING` occupancy consumes a start on its actual London
start date. `NON_RUNNING` occupancy blocks time. Both retain their supplied
IDs. The browser checks the runner’s current daily preference at submission and
displays the exact revision used. Select an earlier preference revision to
replay its cap. API callers can pin `preferences_version_id` directly. When
omitted from the JSON request, the API uses the preference known when that
immutable availability revision was recorded.

`FEASIBLE` supplies a placement at each workout’s conservative upper duration.
The check rounds once after summing all moving blocks and stationary rests.
`IMPOSSIBLE` reports a limiting inequality or exhaustive search proof.
`FEASIBILITY_UNCERTAIN` identifies missing information, a pace range that
straddles feasibility, or an exhausted `search_budget`. `conservative_fit`
reports the upper-duration result for the declared windows independently.
The default budget is 10,000 placement attempts, configurable from 0 to 20,000.

## Update runner settings

Open **Runner settings** in the main navigation to see the original 2:30:00 marathon
goal for 14 March 2027 and its optional 7 February review. To revise the time,
enter the new finish time, your name and reason, then confirm the decision.
Each goal and training-preference change retains its own history. Record optional
daily session limits, strength exercise choices and dated constraints there.
Weekly availability owns the actual windows and each day’s permission for doubles.
Its daily limits link combines the selected calendar and preference revisions.
The local API serves `GET /api/runner-settings/goal` and
`GET /api/runner-settings/preferences`. Supply an absolute `as_of` timestamp
or open an exact revision from the settings history.

## Inspect a planner week and record a target decision

Open **Planner** in the main navigation and select the Monday beginning the week.
Choose a saved FitnessSnapshot and reconcile its completed runs with the selected
calendar. The page shows original source distances, whole-metre conversions,
START-week coverage, occupied daily session slots and missing information.
Older weeks remain inspectable beyond the Fitness Model's displayed history.

You can prepare a manual weekly target proposal and approve its exact option in a
separate action. The original target, later approved target, completed subtotal,
remaining distance and each prior decision stay visible. An approved target does
not activate a schedule: P0 retains unscheduled or unvalidated candidates for the
later planning stages. Reloading a page never approves anything.

`GET /api/planner/snapshots/{id}/weeks/{Monday}` inspects frozen week accounting.
`POST /api/planner/weeks/{Monday}/events` records explicit decisions with expected
revision and idempotency checks. Exact prior revisions and replay are available
under `/api/planner/weeks/{Monday}/versions/{id}`. See the
[P0 acceptance report and policy integration contract](docs/specs/p0-acceptance.md).

Existing planning weeks pick up committed runs, corrected measurements, runner
reports and calendar changes in the background, normally within 15 seconds after
an import finishes. The **Automatic input handling** section links each check to
its source and saved plan revision, including checks that leave the plan unchanged.
The approved distance stays fixed; a new input grants no approval or activation.
Incomplete running history keeps a known subtotal and an unknown remainder.
Viewing history or the planner does not create a first plan.

For local diagnostics, `POST /api/planner/input-refresh` processes pending inputs;
`GET /api/planner/input-refresh?week=YYYY-MM-DD` reads status. Exact source events
and immutable handler inputs are available under `/api/planner/input-events/{id}`
and `/api/planner/input-handlings/{id}`. Later scheduling and recovery policies can
consume the recorded expected revision without recalculating or replacing frozen
evidence. See the [automatic input handling acceptance record](docs/specs/planner-refresh-acceptance.md).

## Review a starting weekly distance

From **Planner**, open **Starting weekly distance**. Select a saved snapshot and
prepare a baseline review. It lists the preceding four calendar weeks, their
coverage, the recent median, historical three-week blocks, running frequency,
longest runs and dated recovery context. At least three complete closed weeks
are required; missing weeks are never backfilled or treated as rest.

The default alpha of zero proposes recent habitual distance. A positive alpha
offers a separate history-reclaim option alongside the recent median. You can
also enter an alternative in whole metres with a reason. When history is
insufficient, add missing evidence or explicitly choose a manual starting target;
the missing-history explanation stays visible. Prepare, approve and reject are
separate actions. Viewing, preparing or rejecting leaves approved targets intact.

Notes and exact decimal alpha values survive later edits. Each revision retains
its snapshot, policy, selected runner inputs and decision history. The optional
**Use current saved goal, preferences and availability** checkbox deliberately
reselects those inputs; otherwise edits preserve the previous selection.
If no calendar was previously selected, the new review uses any weekly calendar
now saved; the earlier review remains unchanged.

`POST /api/baseline/weeks/{Monday}/proposals` prepares the review. Current, immutable
versions and calculation replay are available below `/api/baseline/weeks/{Monday}`.
Target decisions use the existing planner event API. See the
[P1 acceptance report and API contract](docs/specs/p1-acceptance.md).

## Review weekly progression

From **Planner**, open **Weekly progression**. Save an explicit versioned policy,
then review a future week using a saved snapshot, readiness policy and concrete
workouts with supported pace bounds. The page shows completion/coverage gates,
the selected phase, calendar placements, declared spacing, alternatives and
original/current/completed/remaining/overage metres. Missing or conflicting
readiness, capacity or spacing keeps HOLD/REVIEW.

The default 0.90 completion fraction, 5% relative cap and 5 km absolute cap are
provisional. Spacing and easier-week reference/reduction must be explicitly
configured. Exact decimal values and prior revisions survive later note edits.
The review preserves selected runner input versions unless you check **Use
current saved goal, preferences and availability**.

A separate **Approve policy** action can grant routine BUILD targets for that
exact policy and approved target lineage. Only fully demonstrated gates use the
grant; the ledger names `APPLY_APPROVED_POLICY` and its real approval source.
Changing the policy requires a new grant. An existing approved target cannot be
overwritten automatically by a different value; HOLD retains the current target.
New relevant inputs must finish processing and match the review’s selected
evidence before a routine policy can apply. Harmless recaptures do not block it.
Initial baseline, manual alternatives,
recovery cuts, review requests and easier weeks require explicit target approval.
No target decision activates a schedule; P4 must validate its allocation first.

Policy routes are below `/api/progression/policies`; weekly reviews, immutable
versions and replay are below `/api/progression/weeks/{Monday}`. See the
[P2 acceptance report and API contract](docs/specs/p2-acceptance.md).

## Compare performance estimators

On **Best efforts**, choose **Compare performance estimators**. Select an event
cutoff and an immutable configuration. The achieved profile keeps all-time and
56/84/112/168-day observations separate. Riegel shows every source/target comparison;
critical speed shows signed D′, residuals, R², activity overlap, all eligible
distance subsets and leave-one-distance-out sensitivity. Three distances cannot
support leave-one-distance-out; four or more retain at least three per fit.

**Calculate and save evaluation** preserves the complete input ledger and result.
Open earlier results through **Saved evaluation history**. They retain the source
versions, original sample geometry, QC, context and review revisions captured at
creation. This is an event-time reconstruction using currently known evidence,
not a prediction known at the earlier cutoff. Human/scientific validation remains
unverified and personal predictive validity remains untested.

By default comparisons use the G2 winners for each window. Clear the relevant
**Use window bests** checkbox to select specific Riegel or CS sources, including
saved non-PB intervals from G2. Each CS scenario uses one observation per distinct
supported distance; save another evaluation to compare an alternative. No selection
means no observations when defaults are disabled. Missing recent evidence never
silently uses an old PB.

Expand **Create a configuration version** to change the provisional primary window,
Riegel exponent/targets, CS distance set or optional review thresholds. Blank review
thresholds remain UNKNOWN. A threshold is a review policy, not a physiological
calibration. Existing version names cannot be redefined.

`GET /api/estimators?cutoff=2026-01-15T00:00:00Z` reads the preview, available owned
source references, configurations and saved history without writing. Register a
configuration with `POST /api/estimators/configurations`, for example
`{"version":"three-trials","config":{"cs_distances_m":[400,800,5000]}}`.
Omitted configuration fields take the documented defaults, which are fully saved.
`POST /api/estimators` accepts
`{"cutoff":"2026-01-15T00:00:00Z","config_version":"three-trials"}` and returns
the `evaluation`, `url` and `html_url`. Optional `riegel_sources` and `cs_sources`
lists select exact `{activity_id,version_id,source_sha256,candidate_id}` references;
omission uses window bests, while an empty list explicitly selects none.
`GET /api/estimators/{id}` returns the immutable saved result.

Generate made-up T06 trial exports with
`python3 demo_estimators.py /tmp/marathon-g4-examples`. Import these only into a
separate demo database/archive. With the three-trials configuration and cutoff
above, the 400/800/5000 m observations yield CS 3 m/s and D′ 100 m. See the
[G4 acceptance record](docs/specs/g4-acceptance.md) for the ledger, interface checks
and outstanding manual/prospective evidence.

## Fitness profile

Open **Fitness profile** from History to inspect observed bests, recent windows, candidate critical speed, endurance, workload and recovery at a chosen event and knowledge cutoff. Comparison rules, run observations and wellness calibration are editable. Choose **Save fitness snapshot** to retain the exact sources and compare changed fields with the previous saved state.

Use `GET /api/fitness` to read the same evidence. `POST /api/fitness/capture` freezes it. An ordinary run can change the workload while a historical best and its source remain intact. The [fitness profile contract](docs/specs/g5-acceptance.md) documents versioned inputs, intervals, baselines, archive references and replay.

Open **Fitness snapshots and benchmarks** at `/validation` to inspect the history known at a cutoff, compare revisions, schedule a frozen forecast, and record a qualifying later result. The [snapshot and benchmark contract](docs/specs/g6-acceptance.md) describes the update, replay and scoring interfaces.

Use **Personal forecast evaluation** at `/personal-forecast` to register criteria before future benchmarks, freeze an empirical interval, and check its coverage and error on later workouts. A matching qualified marathon forecast appears on the goal page. See the [evaluation workflow and limits](docs/specs/personal-forecast-evaluation.md).

Choose **Inspect readiness for this snapshot** to interpret its frozen reports and
wellness evidence for a particular week or completed run. The read-only page shows
the applicable state, report and measurement dates, source versions, missingness,
baseline evidence and explicit policy. Personal thresholds and freshness remain
unconfigured until supplied. The policy editor saves a new immutable version; it
does not change reports or approve training. [Readiness inputs and acceptance](docs/specs/readiness-acceptance.md)
describe the five states, target applicability, API and replay.

From **Planner → Workout candidates**, choose saved workout revisions, proposed
dates and explicit provisional scoring inputs. The page explains ranked long-run
alternatives, actual time windows, historical source runs, every-session distance
warnings and the exact easy remainder. It retains quality work blocks and shows
unverified intensity instead of translating Garmin zones automatically. Preparing
or changing these choices preserves the approved target and requires later joint
scheduling before activation. [Workout candidate inputs and acceptance](docs/specs/p3-acceptance.md)
describe the API, immutable replay and handoff.

From **Planner → Exact-distance scheduling**, allocate the approved target in
the selected genuine time windows. The page shows exact before/after metres,
protected work, completed actuals, capacity proof or uncertainty, source revisions
and saved history. Explicit provisional weights and spacing are required for
activation. Warnings and any loss of a primary objective need a separate decision
on that exact allocation. Adding a calendar or actual input reuses the ordinary
background refresh path; it preserves the target and records fresh workout facts.

`POST /api/scheduling/weeks/{Monday}/reallocate` accepts current P0/P3/P4 revisions
and explicit scheduling configuration. The `/approval` route binds consent to the
exact candidate and warning IDs. Immutable `/versions/{id}` and `/replay` routes
retain the original evidence. See the [P4 acceptance and API contract](docs/specs/p4-acceptance.md).

From **Planner → Recovery and strength**, apply current readiness and post-run
feedback to the approved week. The first attempt rearranges timing or uses
supported easy volume at the same distance. An optional runner-entered lower
target appears as a separate proposal and needs exact approval. Pain, illness
and persistent concern retain review after that decision. Existing context forms
record feedback, wellness and completed strength; normal input refresh updates
the saved recovery review without changing the approved distance automatically.

Enter planned strength separately with real available windows and an explicit
yes/no/unknown heavy lower-body classification. The page compares joint running
and strength placements, shows proximity trade-offs and preserves zero running
metres for strength. Exercise selection and loading remain runner-owned. A later
context record can complete the planned session without reserving it twice.
Saved decisions, precise configuration, previous reviews and replay remain
inspectable. See the [P5 acceptance and API contract](docs/specs/p5-acceptance.md)
for configuration, missingness and approval boundaries.

From **Planner → Taper preparation**, set an explicit substantial-completion
policy and a provisional two- or three-week reduction curve. The review selects
the last three eligible approved BUILD weeks; missing evidence keeps it in
review. Each generated target needs its own exact approval. Later calendar
changes keep the approved tapered metres or expose a conflict. The separate
marathon event and its explicitly linked actual stay outside training targets.

**Goal and evidence** keeps the original 9,000-second goal, observed performances,
current estimates and training context separate. The optional review is due on
7 February 2027; only an explicit goal decision changes the target. Today's
predictors remain experimental, with no qualified gap or success odds.
**Optional planned fueling** records runner-owned practice and exact links to
completed-run reports, without generated intake doses or a missing-data penalty.
The normal background worker records due reviews once, including after restart.
See the [P6 acceptance and API contract](docs/specs/p6-acceptance.md).

## Check local storage

In another terminal, run `python3 runs.py health`. It calls only `GET http://127.0.0.1:8001/health`. The server opens SQLite read-only and reads its schema. A readable database, including an empty one, returns HTTP 200 and `{"status":"ok"}`. A missing, unreadable or invalid database returns 503. The CLI exits nonzero on failure. To check health before the first import, create an empty database with `python3 -c "from pathlib import Path; Path('runs.sqlite3').touch(mode=0o600)"` in the working directory.

To run the tests, activate the virtual environment, install `requirements-dev.txt` with pip and run `python3 -m pytest -q`. The tests use synthetic activities, temporary databases and loopback HTTP. The browser replay runs with Chrome or Chromium on PATH and is required in GitHub Actions.

### Training workload and running coverage (G3)

Open **History → Workload** to inspect completed running volume over 7/28/56 days,
longest runs, spacing, missing measurements and proposed-session L30 comparisons.
Rolling windows count whole sessions ending in `(T−W,T]`. The new week tables show
FM END-week and planner START-week accounting in Europe/London; the existing
History calendar retains recorded-local-date accounting. Fractional metres remain
unrounded. Elapsed, timer and moving durations are separate.

The page provides working running-coverage, sourced zone-profile and measured
intensity forms, JSON import, corrections and revision history. Complete running
census requires explicit evidence; no runs in a list does not prove rest. Wellness
coverage does not establish running history. Calibration evidence and native
five-zone versus research three-zone methods stay visible; no physiological zone
thresholds are supplied.

`GET /api/workload` accepts absolute `as_of` and `knowledge_cutoff` timestamps.
`mode=AS_KNOWN` selects only timestamped canonical/input evidence known by the
cutoff; it is a retrospective calculation, not an original historical forecast.
The default event-time reconstruction discloses its later knowledge cutoff.
Legacy activities without timestamped canonical selections need explicit G1
recompute; reads never backdate their knowledge or mutate the database.

For L30, supply both `proposed_start` and `proposed_distance_m`. A complete 16 km
denominator and 18 km proposal yield 1.125 (+12.5%). Unknown coverage returns
INCOMPLETE_HISTORY with a null authoritative ratio; a complete empty/nonpositive
denominator returns NOT_CALCULABLE. This is exposure context, not an injury
probability or an automatic change to mileage.

`POST /api/workload/capture` freezes exact inputs and results. Historical views and
replay are available under `/workload/snapshots/{id}` and
`/api/workload/snapshots/{id}/replay`. The offline `workload.py` CLI requires `--db`
and supports `--import-json`, `--capture` and `--replay`; it makes no provider calls.
See the [G3 interface and ten-part acceptance record](docs/specs/g3-acceptance.md)
for input schemas, time/coverage policies and verification evidence.

## Audit and completed weeks

Open `/audit?week=YYYY-MM-DD` from the weekly planner to inspect the selected
prescription, exact source evidence, approvals, warnings and immutable history.
Download the local JSON audit or run joined replay without changing a plan.
`GET /api/audit/weeks/{week}`, `/export` and `/replay` accept an exact `version`
or recorded-knowledge `as_of` cutoff.

After the week ends, choose its outcome snapshot and the session prescription
you followed. Earlier prescriptions remain selectable after automatic reallocation.
Record completed or shortened sessions by linking accepted actuals; explicitly
missed sessions and unreported outcomes remain distinct. All accepted running
actuals count once, including unlinked runs. Missing coverage leaves the verified
total unknown while displaying the known subtotal. Strength and the separate
marathon remain separate from training metres.

Saving a closeout sets the week to COMPLETED. A correction adds a revision without
reopening the prescription or restoring an earlier target. Original code/timing
metadata is retained when recorded; older missing metadata stays NOT_RECORDED.
Runtime timing measures the enclosing computation/write transaction, separately
from deterministic candidate hashes. Outcome observation does not establish
coaching benefit. See [P7 acceptance](docs/specs/p7-acceptance.md) for the public
entry contract, integration evidence and evaluation limits.

### See coaching outcomes across weeks

Choose **Coaching outcomes over time** in a weekly audit, or open
`/coaching-outcomes`. Select inclusive Monday weeks and a UTC **Known by** cutoff.
The default is 12 London weeks ending in the cutoff's current week; up to 104
weeks can be selected. Tables scroll horizontally on a narrow screen and support
keyboard focus and arrow keys. The report and its JSON download are read only.

The report shows distance and session adherence, recorded prescription changes,
committed target alternatives, warning decisions, scheduling conflicts, session
spikes and date rearrangements with their actual denominators and source links.
Only explicitly closed weeks with authoritative actual totals enter distance
adherence. Unreported sessions, missing coverage or missing feedback remain unknown.
Session revisions follow their recorded ancestry and count once. Conflicting links
or later duplicate-workout evidence are excluded from affected rates; the frozen
closeout values remain visible. Expand an evidence row to follow its exact source.
Prospective, mixed and reconstructed outcomes appear separately. Benchmark/race,
fitness-estimate and subjective observations are grouped by comparable recorded
methods or scales; differences do not establish that coaching caused improvement.
Fitness history includes **Save fitness snapshot** captures and G6 snapshots. A
race linked in taper settings is visible immediately; a later link does not rewrite
the selected closeout's training totals. Superseded or withdrawn links appear
separately as historical accounting evidence.

`GET /api/coaching-outcomes` and `/api/coaching-outcomes/export` accept
`from_week`, `to_week` and `as_of`. Keep all three returned values to reproduce
the same report; `report_hash` identifies its content. A source correction changes
the current view while an earlier knowledge cutoff keeps the earlier evidence.
See [coaching outcome acceptance](docs/specs/coaching-outcomes-acceptance.md) for
definitions, worked counts, limitations and verification.
