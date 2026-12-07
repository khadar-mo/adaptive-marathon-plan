# P3 workout candidates and scheduler input

Issue #22 implements Master v1.0 Part B §§6–7 and Part C §§5–6,
APE-LR-01–04, APE-WK-01–04, LOCK-01/04, A03/A07–09/A13–14,
M10–15 and W2. The source document SHA-256 is
`8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.

1. **Entry and authority.** From Planner, open **Workout candidates**. The page
   reads the current immutable plan, approved distance, accepted G6 snapshot and
   its exact availability/preferences. Preparing candidates never changes P0,
   approves a target, rewrites actuals or activates a schedule. Missing approval
   or uncertain completed distance produces REVIEW. Overage prescribes no
   negative or additional running.

2. **Explicit policy.** Select preparation phase, adaptation objective, template
   revisions and allowed START dates. Long-run bounds, nonnegative weights,
   positive normalization, duration reference/power and comparable-history
   lookback must be deliberately supplied. The only numerical coaching references
   provided by default are the specified provisional 0.30 weekly share, 100 m
   enumeration grid and soft 0.80 low-time preference. Missing scoring policy is
   unavailable, not an invented dose. A bounded enumeration that exhausts its
   budget returns REVIEW without selecting a partially ranked result.

3. **Score and alternative.** Candidate distances are enumerated on the 100 m
   grid and checked against block bounds and real continuous calendar windows at
   the conservative duration. Score terms use exact rational arithmetic before
   deterministic comparison: normalized weekly share, most recent comparable
   long run, time pressure and authoritative L30 spike. Time pressure is the
   explicitly selected `(upper duration / reference seconds) ** power`.
   Missing history terms are omitted and identified. Display includes metres,
   kilometres, expected seconds, weekly share, each term/weight/normalization,
   source records and a different selectable alternative when available.

4. **Completed history.** `L_recent` is the latest positive completed actual
   with supported or corrected LONG_RUN classification in the configured
   lookback. Planned labels do not establish completed exposure. All source
   classification layers, prior long runs, elapsed time and observed occurrence
   counts remain inspectable. This is an explicit software comparison policy,
   not a claim that every equally named run is physiologically interchangeable.

5. **Every-session L30.** G3 census and processing semantics are applied to the
   same frozen G6 actuals for each proposed START date. Membership is canonical
   END local date in `[date − 30 days, date)`, with source event/knowledge cutoffs
   retained. Cross-midnight activities count once; London DST boundaries are
   resolved in UTC. Complete positive history supports a ratio; incomplete
   history has no authoritative ratio, and complete empty/nonpositive history
   is NOT_CALCULABLE. An observed ratio may be shown separately. Future days
   after the snapshot cutoff cannot prove history completeness. The strict
   `> 1.10` warning applies to long, quality and easy sessions. Neither equality
   nor a lower ratio establishes safety or a personal injury probability.

6. **Dose and priority.** Long run precedes principal quality, conditional
   second quality and exact remaining easy volume. Templates retain all original
   ordered blocks, protected work/repetitions, explicit rests, tags, integer
   min/max bounds, split permissions and supported pace units/source/calibration/
   knowledge time. Only permitted unprotected easy blocks absorb metre changes,
   working backward through the original order. W2's 27,000 m quality-purpose
   session retains 6,000 m of work and 21,000 m of other running. Selection of a
   28,100 m long option changes the easy residual to 24,900 m without changing
   the 80,000 m target or quality dose. Easy alternatives are evaluated at that
   exact residual after the higher-priority choices, rather than at the original
   template dose: a 5 km remainder can use an adjustable 25 km template when
   5 km fits the real window. An explicitly selected alternative that no longer
   fits is rejected; its date is never silently replaced. Second quality needs
   an explicit spacing policy, ordinary scoped readiness and a supported date; an alternative date
   is tried before omission. Joint placement remains P4's responsibility.

7. **Intensity and labels.** All seven running categories are retained from
   saved templates. LONG_RUN can retain MARATHON_SPECIFIC segments/tags, and
   BENCHMARK_TAG is independent of category or maximality. Planned purpose,
   frozen observed classification and runner corrections stay separate. Only an
   explicitly sourced/calibrated method-to-research-zone mapping can accumulate
   low/mid/high running-time bounds. Stationary rest stays in elapsed duration
   but not running-zone time. No automatic Garmin five-zone translation exists.
   Unsupported mappings remain ZONE_UNVERIFIED. Soft intensity preferences do
   not alter the distance or work blocks.

8. **Immutable decisions and scheduler contract.** Request keys are globally
   idempotent; changed-key content and stale plan/candidate revisions conflict.
   Each saved review contains the complete submitted policy, source versions,
   frozen inputs/hash, exact template revisions, output and previous ID. Replay
   uses only those inputs. `handoff_in_db` lets the scheduler validate the latest
   candidate and expected current plan in its own transaction. The handoff has
   all template bounds, alternatives, selected objectives, frozen calendar,
   remaining metres and priorities. Its activation authority is false.

9. **Verification.** Public-entry fixtures import synthetic FITs, census,
   classifications, calendars, P1 targets and templates before generating
   candidates. The coordinator independently tested the first runnable commit
   against an existing 42-FIT corpus through real HTTP, with an exact Fraction
   score oracle including a 30-decimal weight, strict 1.10 boundary, all-session
   warnings, a date move that changed the observed maximum, exact easy residual
   and immutable retries/replays. Focused checks additionally cover missing
   evidence, later-known classification, London boundaries, budget exhaustion,
   overage, conditional quality, calibrated time, failed/stale writes and
   actual Chromium save/alternate/precision/keyboard/mobile workflows. Unrelated
   edits preserve accepted multiline objectives, calibration names/source
   references and notes exactly, including leading newlines and CRLF, while
   deliberate edits are retained. Browser tests wait for the specific saved
   revision at the unchanged URL. The final PR records the exact test and
   independent review results.

10. **Acceptance boundary.** This is software conformance with explicit
    provisional inputs. Actual athlete dose approval, physiological usefulness,
    personal predictive validity and prospective coaching benefit are not
    established by these fixtures. No universal 30–32 km minimum, goal-derived
    pace, medical clearance or nutrition dose is generated. P4 owns exact joint
    scheduling and activation, including conflicts and specific warning consent.

## API

`POST /api/workout-candidates/weeks/{Monday}/proposals` accepts `request_id`,
`expected_revision` (current P0 ID), `expected_candidates` (current P3 ID or null),
`actor`, `reason`, `phase`, `adaptation_objective`, `long_run`, `templates`, optional
`choices`, `readiness_policy_version`, `second_quality_min_spacing_s`,
`intensity_model`, `note` and `candidate_budget`. Each template choice names its
`template_id`, exact `template_version_id` and allowed `dates`.

`long_run` holds `minimum_m`, `maximum_m`, `fraction_reference`, `weights` and
`normalization` (each with `fraction`, `history`, `time`, `spike`),
`duration_reference_s`, `duration_pressure_power` (1 or 2) and
`recent_lookback_days`. Exact decimal strings are preserved. `choices` maps a
role to an available option ID. Changed inputs can invalidate a previous choice,
which must then be cleared or selected again explicitly.

`GET /api/workout-candidates/weeks/{Monday}` returns current/history/plan and
whether the current P0 revision still matches. Exact saved versions and replay
are at `/versions/{id}` and `/versions/{id}/replay`.
`/versions/{id}/dates/{YYYY-MM-DD}` explains that week's alternative date using
the same frozen history, never the current database's newer actuals.
The page at `/workout-candidates?week={Monday}` provides the same editor and
history, with immutable versions read only. Fields are initialized on the server;
there is no later asynchronous initializer that can erase user input.
