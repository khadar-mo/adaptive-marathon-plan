# P6 taper, fueling and goal evidence acceptance

1. **Authority and scope.** Issue #25 implements Master v1.0 Part B
   §§10/12/13.1 and Part C §§9–11, APE-TAP-01/02, APE-FUEL-01–03,
   APE-GP-01 and LOCK-01/02/08. Source DOCX SHA-256:
   `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.
   It extends the existing P0/P3/P4/P5 decisions, G6 evidence, #39 completed-run
   fueling ledger and #56 durable input path. It introduces no nutritional dose,
   physiological threshold, pre-taper overload requirement or personal forecast
   validation claim.

2. **Qualified reference.** “The reference is the median of the last three
   eligible, approved and substantially completed build weeks. Version the
   qualification policy.” `approved-build-completion-v1` selects weeks before
   taking the median; each week counts once. The current BUILD decision must
   reference the same target approval lineage, and the frozen accounting must
   have a closed week, complete census and positive approved target. The
   substantial-completion fraction is explicitly configured; its absent default
   yields REVIEW. Completion is an exact fraction of approved metres, preserving
   P0's per-activity half-up conversion. At a 50,001 m target and fraction .90,
   45,000 m fails and 45,001 m qualifies; 22,499.50 + 22,500.50 source metres
   independently round to 22,500 + 22,501. An open week cannot qualify from its
   known subtotal. Retrospectively entered approvals require an explicit
   `allow_retrospective_approvals=true` choice; they remain labelled historical
   reconstructions, not prospective prescriptions or validation outcomes. This
   distinction is an explicit qualification-policy interpretation, not a claim
   that the master prescribed a numerical completion cutoff.

3. **Exact provisional curve.** “Reductions of 25%/40%/50% are an explicitly
   provisional example: 80 → 60/48/40 km. They are not a universal optimum.
   Missing reference evidence yields REVIEW.” Two or three nondecreasing
   reductions in `[0,1)` apply independently to the median reference. Decimal
   strings become exact rational products, rounded once to 100 m with HALF_UP;
   binary floating-point and the default Decimal context do not choose the
   boundary. For 49,000 m, .35 yields 31,900 m while .3500000000000001 yields
   31,800 m. Zero/equal reductions are allowed; negative, decreasing, one or
   more, and one/four-week curves are rejected. Missing reference records a
   review without replacing an existing target.

4. **Taper consent and protected rescheduling.** “A TAPER event may deliberately
   change a future target under the approval rules. A later schedule-only edit
   preserves the exact approved tapered metres or returns CONFLICT.” Dedicated
   consent binds the current P6 review, policy, source evidence, P0 revision,
   candidate and complete warning set. Calculation v2 checks source authority
   and readiness separately for every proposed week. A later week's correction
   invalidates old evidence even when the first week is unchanged; current
   concerns appear as dated warnings bound to the exact consent. A general P0
   approval or a P2 BUILD grant
   cannot approve this generated taper proposal. Old successful retries return
   their original receipt without reapplying it. Target approval continues P3/P4
   and an existing P5 policy in the same transaction; cached BUILD choices are
   replaced by an explicit TAPER phase. The accompanying normal refresh runs
   P4/P5 before creating a new pending taper, so it cannot erase its own proposal.
   Original targets, supported protected work and actuals remain distinct.
   Shorter authored templates, calibrated intensity and any session-count or
   objective loss use the existing P3/P4 explanation and consent path. P6 does
   not invent a shorter physiological dose. W4 uses a real 80,000 m P5-managed
   middle taper week, approves 48,000 m, then removes one of three available
   days: the result retains 48,000 m or an explicit conflict.

5. **Race accounting.** “Race-week training distance excludes the separate
   42,195-m marathon event.” The nominal marathon is a separate zero-training-
   metre event. Once recorded, only an explicit activity, canonical/source
   revision, frozen identity and race-date link removes its actual metres from
   current training accounting. Exact recorded race distance need not equal
   nominal course distance. A different 42,195 m training activity remains
   training. The canonical START-week total, immutable actuals, old versions,
   physical occupancy and running-start counts remain available. A changed or
   unavailable race link produces review and does not silently exclude another
   run. The public fixture retains canonical 94,390 m while separating race
   actuals of 42,195 m from 52,195 m of training; old P0 replay is identical.

6. **Optional fueling hand-off.** “Support NOT_PLANNED, OFFERED, PLANNED,
   COMPLETED and UNKNOWN, with a session link, user-entered strategy, tolerance,
   notes and RESEARCH_PENDING status.” Exact anchors include week, P0/policy
   revision, local session ID and immutable session version; repeated template
   IDs in other weeks do not share notes. A moved/changed prescription presents
   a new offer and retains old practice history without silently copying it.
   Completion deliberately links a #39 report version, an actual activity and
   its accepted source snapshot. Current aliases are not historical identity
   proof. Corrections project through the original report family; distinct
   eligible reports remain MULTIPLE_REPORTS/UNKNOWN. Future reports are withheld.
   Link-time knowledge is recorded separately from the actual snapshot's event
   and knowledge cutoffs, so retrospective notes do not become evidence known
   at the run's earlier cutoff. No carbohydrate/fluid/sodium quantities are
   generated; all strategy and tolerance text is runner-entered. Absence neither
   establishes completion nor changes a readiness score or running metres.

7. **Fixed goal and honest forecast.** “Show the fixed 9,000-second goal on
   2027-03-14 and the 2027-02-07 review checkpoint. Goal changes require an
   explicit user decision and immutable history.” The existing runner-settings
   ledger remains the only goal writer; an explicit REVISE_GOAL preserves the
   original 9,000-second version. Current and historical evidence views bind to
   the selected goal version. Positive `goal_seconds - predicted_seconds` means
   faster, negative means slower. It is exposed only when the predictor has
   explicit personal validation, matching model/validation provenance and a
   usable calibrated interval. No current G6 writer supplies that contract:
   production remains FORECAST_UNAVAILABLE/EXPERIMENTAL with NOT_VALIDATED
   qualification, factual PBs, current estimates, workload and missingness.
   G6 QUALIFIED observed outcomes or low backtest errors do not qualify a
   predictor. There is no fabricated success probability or mileage-to-
   capability conversion. Signed exact arithmetic is tested with a future
   adapter fixture, not presented as scientific validation of today's model.

8. **Durable scheduled reviews.** “Use the input-driven revision path in #56
   for a due taper or the five-week review. Repeated openings or background
   checks must not produce duplicate events, change a goal, or manufacture
   consent.” Unique sources retain scheduled local date, timezone, goal/policy
   revision and first discovery time. Sunday 2027-02-07 is independent of
   Monday week routing. The production 15-second timer detects a clock crossing
   with no new run, source edit, plan or refresh POST. Due-only delivery runs P6
   even if P0's material projection is NO_OP; a missing future plan can be
   created for review after the due source arrives. Goal review freezes the
   then-available evidence; taper delivery creates pending proposals only.
   Target/source/receipt writes roll back together, retry once, and survive
   restart without duplicate consent. Optional fueling sources have their own
   provenance and do not become absent-readiness penalties.

9. **Reachable UI and immutable history.** Planner links to `/taper`,
   `/goal-forecast` and `/planned-fueling?week=...`. The pages separate factual
   performances, current estimates and the goal, show uncertainties and sources,
   and link to existing workout, scheduling, context and explicit goal controls.
   Forms are initialized on the server. Unrelated edits preserve accepted exact
   decimal strings, empty versus missing optional text, leading newlines and
   CRLF in strategy/notes; activity IDs avoid JavaScript floating-point coercion.
   Actual Chromium checks cover keyboard use, 1280/375 px layouts, console and
   request errors, 422 input rejection, 409 stale edits, exact consent and
   read-only older versions. Same-URL saves wait for the specific saved revision.

10. **Evidence and remaining limits.** Synthetic public API tests cover each
    fixture below, exact decimal boundaries, missingness, retries, concurrency,
    real timer discovery, transaction interruption, source corrections and old
    replay. Reverting eligible-week filtering makes the main reference test fail
    (80,000 instead of the independent 42,000 m oracle); the implementation was
    restored. The coordinator independently tested immutable first version
    `6a560b6` against a genuine pre-P6 42-FIT/P5 database: all 28 old P0/P3/P4/P5
    records stayed unchanged and replayed identically. No BUILD reference kept
    the existing 80,000 m target and 9,000 s goal in review. A separate explicitly
    retrospective synthetic history produced median 49,000 m and exact
    36,800/29,400/24,500 m targets. A genuine pre-P6 P5 race week retained its
    80,000 m original target after deliberate 24,500 m taper approval; normal
    calendar ingress, the production timer and restart kept that target and
    TAPER phase. All worker/GitHub inputs are synthetic. Final-head independent
    review and CI remain merge gates. Actual athlete acceptance of this taper,
    personal prediction validity, fueling research and causal coaching benefit
    remain unverified.

## Normative fixture mapping

| Required fixture | Expected contract | Executable evidence |
|---|---|---|
| A18, M26, APE-TAP-01 | Configurable 2–3-week deliberate TAPER; no inferred approval | `test_taper.py`: curve/qualification boundaries, public consent and W4 |
| M27, W4 | 80 → 60/48/40; later three-to-two-day change protects 48 km or conflicts | `test_w4_80_to_60_48_40_and_existing_recovery_policy_survives_calendar_edit` |
| A19, M30, APE-FUEL-01–03, LOCK-08 | Optional states and exact practice/source links; no generated doses or absent-input penalty | `test_preparation_fueling.py`, existing `test_fueling.py`, Chromium practice flow |
| A21, M31, APE-TAP-02, LOCK-01/02 | Sunday five-week review; unchanged goal without explicit decision | `test_preparation_events.py`, `test_policy_or_goal_changes_reject_stale_consent_without_writes`, existing runner-settings tests |
| A22, M32, APE-GP-01 | Unvalidated predictor unavailable/experimental; no fabricated odds | `test_goal_forecast.py`, missing-reference public test, Chromium goal view |
| Part C §9.2 | Race event excluded from training, actuals/history preserved | `test_explicit_race_link_separates_training_and_preserves_canonical_actuals_and_fueling` |

## Public contract

- `GET /api/taper` returns current policy/review, exact P0 heads, available
  published snapshot and immutable histories. `POST /api/taper/policy` saves
  explicit `config`, optional exact `race_activity_id`/`race_snapshot_id`, notes,
  request ID, expected revision, actor and reason. `config` carries two/three
  decimal `reductions`, nullable `completion_fraction`, the explicit
  `allow_retrospective_approvals` flag and `readiness_policy_version`.
- `POST /api/taper/proposals` requires the current policy, snapshot, P6 expected
  revision and a map of all taper weeks to expected P0 revisions/null. It grants
  no target consent. `POST /api/taper/weeks/{week}/approval` additionally requires
  the exact review/candidate, all warning IDs and JSON boolean `confirm: true`.
- `GET /api/taper/policies/{version}` and `/api/taper/versions/{version}` retain
  original source/configuration decisions; the latter has `/replay`.
- `GET /api/planned-fueling/weeks/{week}` exposes offers, saved versions and
  current exact-report projections. `POST .../sessions/{session_id}` saves a
  deliberate state/note version against an exact `plan_revision` and expected
  practice revision. Completion additionally supplies `completed_report_version`,
  `actual_snapshot_id` and `actual_activity_id`. `GET .../versions/{version}` is
  scoped to the original week and remains immutable.
- `GET /api/goal-forecast` accepts optional `snapshot_id`, `goal_version` and
  historical `at` cutoff. No read changes the goal. Future/unavailable cutoffs
  and versions are rejected. `GET /api/preparation/receipts/{source_id}` reads
  the immutable due/input receipt; #56 status lists the latest receipts.

## Check record

The focused P6 suite and actual Chromium flows passed; the affected predecessor
suite is the local regression gate. GitHub Actions runs the complete repository
suite with Python 3.14 and requires browser execution. A dependency emits the
existing OpenTelemetry deprecation warning; there are no application console
errors in the successful browser flows. Runtime services use owned random
loopback ports and temporary synthetic stores and are stopped after checks.

The first PR head `d34547b` passed 280 affected local tests and all 1,002 CI
tests. Independent review then found that v1 checked only the first taper
week's source authority/readiness. The v2 correction has public regressions for
both 1 March and 8 March: an older snapshot is REVIEW and cannot authorize the
target; the current snapshot exposes the later pain report and requires its
specific warning. Reverting to first-week-only checks reproduces the defect
(HTTP 200 instead of the required 409). The UI shows selected and current
readiness and source authority for each week.

Version dispatch retains genuine v1 frozen material/calculation hashes. The
portable `tests/fixtures/taper-v1-6a560b6.json.gz` contains synthetic inputs
captured before the correction, not inputs rewritten as v1 by new code. A
normal-HTTP upgrade check on a read-only backup of the coordinator's genuine
v1/P5 fixture preserved and replayed all 68 saved P0/P3/P4/P5/P6 records. Its
24,500 m current/80,000 m original race-week targets stayed unchanged; generic
old-v1 approval returned 422, stale dedicated approval returned 409, and the
previous successful approval retry returned its old receipt without reapplying.
New reviews use `taper-preparation-v2`; both v1 and v2 generated proposals retain
the dedicated approval guard. Final v2 review and CI remain required.

Correction validation: 50 tests passed with actual Chromium and the production
timer using `python -m pytest -q tests/test_taper.py
tests/test_preparation_events.py tests/test_preparation_browser.py
tests/test_planner.py tests/test_recovery_refresh.py`. The genuine v1 upgrade
check and the first-week-only negative control also passed their expected
oracles. Only the existing dependency deprecation warning was emitted.
