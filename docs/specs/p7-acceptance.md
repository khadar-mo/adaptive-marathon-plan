# P7 audit, replay and outcomes acceptance

1. **Scope and authority.** Issue #26 implements Master v1.0 Part B §§13.2–16,
   APE-EXP-01/APE-APP-01, Part C §§12/14 and the separate closeout in B4.2/C7.5.
   Source DOCX SHA-256 is
   `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.
   The [complete A01–A24/M01–M36/W1–W4 map](p7-requirement-map.md) preserves
   the normative scenarios and expected results and names their executable tests.
   No training dose, medical clearance, nutrition formula or calibrated success
   probability is introduced.

2. **Explanation and original evidence.** `explain_plan` joins the prescribed
   sessions, purposes, original/current approved targets, actual/subtotal/remaining
   metres, rules, uncertainty, alternatives, approvals, specific warning decisions,
   source versions and ordered events. P4/P5/P6 warning acknowledgements appear
   alongside P0 decisions with the original warning payload. Snapshot inputs retain
   source/canonical IDs, raw hashes, observed and known times and frozen identity
   groups. Historical queries never substitute current aliases or latest inputs.
   A version permalink fixes its evidence horizon; `as_of` selects records by their
   recorded creation time. Later corrections remain absent from an earlier report.
   New transaction metadata also freezes an artifact sequence boundary, so a later
   record with the identical timestamp cannot alter a version permalink. Legacy
   sequence metadata remains explicitly unrecorded rather than being backfilled.

3. **Joined replay and export.** The local audit export contains the exact P0
   event/revision chain, relevant P1–P6 records and inputs, G6 bundles, predictions,
   outcomes and #56 sources/receipts. Replay checks event ordering and identities,
   module calculations, snapshot and prediction replay, frozen evaluation identity,
   predecessor chain and observed source values. It verifies recorded transaction
   hashes where present. A missing engine or mismatched dependency cannot produce
   an aggregate IDENTICAL result. Corrupting a saved outcome from 320 to 9,999 seconds
   while retaining its ID makes joined replay MISMATCH. Export and replay are
   read-only, including on an old database.
   A later source-selection exclusion includes its distinct revision snapshot and
   selection evidence; corrupting that dependency also produces MISMATCH. Existing
   P6 preparation receipts join due sources to taper decisions and optional goal
   reviews. Their recorded goal, prediction and snapshot are replayed without
   substituting current goals or granting approval.

4. **Code, configuration and timing.** New artifacts record a source-file manifest,
   code SHA-256, frozen record hash and elapsed nanoseconds in the same transaction
   as their decision. The clock covers the enclosing computation/write transaction;
   several artifacts may share it. It is not a separate solver benchmark. Runtime
   timing stays outside candidate hashes and replay never overwrites it. Old
   artifacts without this metadata say NOT_RECORDED; their existing embedded
   configuration and G6 code provenance remain in the original record. The current
   reconstruction engine and its timing are labelled separately. An injected failure
   after decision/provenance writes rolls back all rows, and concurrent identical
   retries return one saved result.

5. **Explicit week completion.** `POST /api/outcomes/weeks/{week}` requires an
   exact current planner revision, an explicit confirmation, a closed-week G6
   snapshot and a selected prescription from the same week. A prior published
   prescription remains selectable after #56 regenerates the remaining schedule.
   Its session anchors are distinct from the current approved prescription at
   closeout. Selecting old sessions cannot restore a superseded weekly target.
   Each outcome is COMPLETED, SHORTENED, explicitly MISSED or UNREPORTED. Omitted
   entries stay UNREPORTED. All accepted training actuals count once, including
   unlinked runs; missing coverage/measurements retain a known subtotal and unknown
   authoritative total. A future week cannot close. No shortfall becomes a new
   prescription after COMPLETED.

6. **Corrections and identity.** Corrections append a closeout and P0 revision.
   They preserve the first closeout, the selected session prescriptions, and
   current/original approved targets. Exact week, plan revision and session version
   distinguish repeated session IDs. A donor merge can resolve an old actual ID
   through the chosen snapshot's recorded identity group, while retaining the
   original prescription link; mutable live aliases are not used. One canonical
   workout cannot complete multiple sessions. Cross-week links are unsupported;
   canonical START-week accounting remains authoritative, including DST and runs
   ending in another week. Strength and the explicitly linked race stay separate.
   The independent source oracle is 7,999.50 + 2,500.50 -> 10,501 rounded metres;
   correcting the first source to 8,000.50 appends 10,502 while preserving 10,501.
   An unchanged session version appearing in two plan revisions counts once;
   conflicting duplicate submissions are rejected. Arbitrary provider provenance
   keys such as `snapshot_id` remain opaque; actual local G6 dependencies are
   resolved by their schema and a missing dependency prevents successful replay.

7. **Prospective outcome limits.** The audit reuses G6's dated predictions,
   whole-workout qualifications and later identity-overlap exclusions. Original
   forecasts never become recalculated originals. The supplementary qualification
   requires a prospective prediction to predate the recorded outcome acquisition
   as well as the workout; an already acquired future-dated FIT cannot become an
   unseen holdout. Earlier as-of reports retain their original qualified outcome
   when later identity evidence excludes it. Retrospective prescription/outcome
   records remain labelled reconstructions. Benchmarks, fatigue/feedback, adherence,
   conflicts, spikes, overrides and computation timing are inspectable without
   asserting personal predictive validity or causal coaching benefit.
   Whole-closeout prospectivity requires the effective target approval and every
   selected session to predate their outcomes and recorded acquisition. A target
   chosen after completion or a late per-entry session makes the combined report
   retrospective, with per-target/session reasons. A later unchanged refresh keeps
   the original session issue and target approval times.

8. **Normal integration and existing-format proof.** The P7 lifecycle test starts
   with physical synthetic FITs, canonical/effort/workload/G6 evidence, baseline
   approval, P3 choices and an ACTIVE 80,000 m P4 allocation. A new 8,000 m actual
   and START census trigger ordinary #56 processing and a 72,000 m remaining
   allocation. At closeout, original shortened/missed/unreported session identities
   remain reportable and the whole audit replays. Public Garmin/FIT imports and
   explicit duplicate resolution supply the identity/source correction cases.
   A second joined walkthrough changes five available days to three at exactly
   25,000 + 27,000 + 28,000 = 80,000 m, then imports a 28,000 m actual and feedback.
   A 35,000 m remaining capacity yields an explicit 17,000 m deficit against the
   52,000 m remaining target. Duplicate delivery counts the workout once, preserves
   the 80,000 m target and goal, and replays the entire saved chain. Joined P5/P6
   checks cover stale feedback consent, pending proposal lifetime, taper followed
   by calendar changes, and due taper/five-week review receipts across restart.
   On `705c9fe`, `f8d557a` and `64d9f9a`, the coordinator independently ran real
   HTTP against an existing P0–P6 synthetic database: all 68 saved decisions and
   replays, 42 raw/canonical/effort/source records, five G6 snapshots and 50 archive
   hashes were preserved. The race week retained 80,000 original / 24,500 current
   metres; a historical 50,000 m closeout counted all four unlinked runs without
   inventing session outcomes. A real process restart across an 18-second production
   refresh interval retained the closeout and metadata; old approvals were
   receipt-only and closed prescription writers returned 409.

9. **Browser and public API.** `/audit?week=YYYY-MM-DD` exposes the local report,
   historical revisions, snapshot/prescription selection and deliberate closeout
   entry. Server-rendered initial values are ready before editing. Chromium checks
   keyboard submission, 1280/375-pixel layouts, visible validation errors,
   read-only history, exact saved-revision waits and unchanged earlier records.
   Editing an unrelated note retains original line breaks, source distance and
   activity ID 9,007,199,254,740,993, using exact integer JSON serialization.
   Strict unique-key/finite JSON, bounded bodies, source/week validation and local
   origin checks cover the API. Passive page/API visits grant no approval.

10. **Delivery and evaluation status.** The final focused run passed 27 API,
    integration, Chromium and joined P5/P6 cases in 78.38 seconds; 128 affected
    existing-module cases also passed. The final full CI result is recorded in the PR.
    Independent review and green CI on the
    final head are merge gates; there is no deployment or release. The runner
    confirmed all ten Garmin comparisons passed on 26 November 2026. Individual
    physiological/predictive validity and prospective causal evaluation remain
    unverified. Persistent live Strava is externally blocked under provider policy
    in #33. The original ten milestone identities remain in the gate audit and
    parent #15 remains open.

## Public contract

`GET /api/audit/weeks/{week}`, `/export` and `/replay` accept `version` (an exact
P0 revision) or `as_of` (UTC recorded-knowledge cutoff). The export has an attachment
filename and stable content hash for its fixed horizon. It contains local athlete
evidence and does not upload anything.

`POST /api/outcomes/weeks/{week}` accepts `request_id`, `expected_revision`,
`expected_closeout` (null for first closeout), `plan_revision`, `snapshot_id`,
`actor`, `reason`, `confirm: true`, optional `note`, and `entries`. An entry has
`session_id`, optional exact `plan_revision`, `outcome`, optional
`actual_activity_id` and `note`. Completed/shortened entries require an accepted
actual; missed/unreported entries cannot link one. A shorter measured actual
requires SHORTENED. Unknown measured distance cannot establish completion.

The response contains the immutable closeout and its P0 COMPLETED revision.
`GET /api/outcomes/weeks/{week}`, `/versions/{id}` and `/versions/{id}/replay`
provide current/history/replay access. The same request returns its original
receipt; changed content under a reused key or a stale revision returns 409.
Corrections retain the original closeout's selected prescription and cannot rewind
its evidence cutoffs. New target/edit/activation/scheduling actions cannot reopen
the closed prescription.

## Trigger and receipt coverage

| Trigger | Normal entry and evidence | Duplicate, retry and restart proof |
|---|---|---|
| New/corrected actual or snapshot | FIT/Garmin ingress, G6 publication, #56 source ID, changed actual/input hashes and resulting P0/P4 revisions; P7 lifecycle/source-correction tests | `test_normal_background_actual_reallocation_restart_and_noop`; coordinator existing-format/restart proof |
| Post-run feedback | `/api/context/records`; frozen activity/source scope; P5 recorded response | `test_new_feedback_background_pending_lifetime_stale_consent_and_retry` |
| Weekly readiness | Exact preweek target and dated report; current warning blocks stale consent | `test_calendar_context_precision_correction_and_handler_history`; `test_prior_context_refreshes_pending_baseline_and_preserves_approved_target` |
| Calendar | Immutable availability version; exact preserved target, reallocation or conflict | `test_w4_80_to_60_48_40_and_existing_recovery_policy_survives_calendar_edit`; `test_automatic_refresh_sources_precise_calendar_mobile_and_keyboard` |
| Strength | Context source plus exact planned/actual link; UTC placement and zero running metres | `test_completed_strength_replaces_plan_and_uses_actual_interval_once`; `test_unrelated_old_completion_cannot_remove_this_weeks_planned_session` |
| Explicit edit | Expected P0 revision, actor/reason, new immutable event | `test_original_prescription_after_normal_actual_refresh`; `test_earlier_session_anchor_cannot_restore_superseded_target` |
| Taper start | Unique scheduled/discovered due source, P6 receipt and pending target; no consent from timer | `test_due_taper_creates_missing_weeks_even_when_frozen_inputs_are_unchanged`; `test_due_discovery_failure_rolls_back_targets_and_recovers_once` |
| Five-week goal review | 2027-02-07 due source, optional review receipt; 9,000-second goal unchanged | `test_sunday_goal_review_without_planning_weeks_or_training_has_one_durable_receipt`; `test_clock_crossing_alone_is_consumed_by_production_timer` |

Pending recovery/taper proposals survive their own scheduling continuation.
Material new evidence invalidates stale consent; old successful retries never
reapply it. The existing P5/P6 tests exercise these rules through the actual
handlers. Closed weeks retain `CLOSED_OUTCOME_PRESERVED` input receipts and accept
only explicit outcome corrections.

## Local verification commands

Run from `tests/` with `PYTHONPATH=..` and the repository's installed dependencies.
The browser cases use an actual Chromium executable.

```sh
python -m pytest --rootdir=.. test_outcomes.py test_plan_audit.py test_outcomes_browser.py test_p7_lifecycle.py test_p7_integration.py test_p7_identity.py test_p7_worked.py test_taper.py::test_w4_80_to_60_48_40_and_existing_recovery_policy_survives_calendar_edit test_recovery.py::test_new_feedback_background_pending_lifetime_stale_consent_and_retry test_preparation_events.py::test_due_taper_creates_missing_weeks_even_when_frozen_inputs_are_unchanged -q
```

Result: 27 passed. A FastAPI/OpenTelemetry dependency deprecation warning was the
only warning. The earlier affected-module run covered planner guards, #56 scope
and cross-week behavior, scheduling, recovery, taper, due events and concurrent
storage: 128 passed. CI runs the complete suite once the PR is ready.
