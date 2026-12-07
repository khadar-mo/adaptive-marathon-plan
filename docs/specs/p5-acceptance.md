# P5 recovery and strength acceptance

1. **Authority and scope.** Issue #24 implements Master v1.0 Part B §§9/11,
   Part C §§8/10.1, APE-REC-01–03, APE-SC-01–04 and LOCK-05/08. Source DOCX
   SHA-256: `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.
   It reuses the existing context forms and immutable records, G5/G6 evidence,
   #52 readiness interpretation, P0 target decisions, P3 templates, P4 scheduling
   and #56 input handling. It adds no physiological cutoff, automatic reduction
   dose, exercise prescription, composite risk probability or medical clearance.

2. **Evidence and interpretation.** Pre-week reports and post-run RPE, fatigue,
   soreness, pain and notes remain separate from dated device/wellness data.
   Source, actor, activity/week scope, scale, observation time, knowledge time
   and missingness remain inspectable through the existing context/readiness
   routes. The response consumes all five #52 states: ORDINARY, MIXED,
   PERSISTENT_CONCERN, PAIN_OR_ILLNESS_REVIEW and UNKNOWN. Existing #52 tests
   retain the optional 28-day median/MAD descriptive calculation, at least 14
   observed baseline days, explicit epsilon/direction/source compatibility,
   disagreement and missing-report interruption of persistence. P5 does not
   introduce a competing readiness model.

3. **Same-distance response first.** `apply_feedback` records a fresh P3/P4
   attempt at the current approved integer target before any reduction proposal.
   REARRANGE preserves the authored objectives; EASY_INSTEAD_OF_QUALITY removes
   principal/second quality choices for concerning evidence and uses supported
   easy volume. Long-run objectives remain visible for review. Templates retain
   their explicit allowed dates, split permissions, calibrated pace and protected
   blocks; no date or dose is invented. A runner can explicitly adopt revised P3
   choices. CHANGED, UNCHANGED_REVIEW and NO_JOINT_WITNESS distinguish an actual
   adjustment from a retained or unsuccessful attempt. Unchanged work is not
   presented as successful recovery treatment. Ordinary/unknown inputs cannot
   turn a schedule-only event into a mileage reduction.

4. **Separate target consent.** Persistent concern or pain/illness may produce
   an explained, explicitly entered lower target after the same-volume attempt.
   It is a separate PENDING_APPROVAL proposal; the approved target, original
   target and actuals are unchanged. The dedicated approval route requires the
   current P0/P3/P4/P5 lineage, exact candidate and all current warning IDs.
   Generic P0 approval cannot bypass it. New material evidence, pending source
   publication or concurrent policy changes reject stale consent. Exact retries
   return their original receipt without applying it over later concerns.
   Accepted reductions append target and schedule revisions while preserving
   original targets and actuals. Persistent concern and pain/illness continue to
   block automatic activation under P4 H0; target consent is not exercise or
   medical clearance.

5. **Planned versus completed strength.** Stable planned session IDs, declared
   availability and duration are separate from actual context records. The
   runner owns exercises, sets/loading, duration, RPE and later soreness. A later
   completion links the stable context record ID and uses its frozen actual
   interval once, rather than reserving a second physical session. One record
   cannot complete two planned sessions in a configuration. A known actual
   interval wholly outside the target London week is rejected; a UTC interval
   crossing into or out of the week remains eligible. A date-only record uses
   its source timezone's possible UTC start range and known duration to reject
   definite non-overlap. An earliest possible start at or after the week end is
   rejected independently of duration. Possible overlap with an unknown end
   stays explicitly uncertain and blocks activation. Approximately one session per week
   is labelled provisional reported context, never a fabricated actual or quota.

6. **Joint placement and exact proximity.** P5 searches bounded concrete starts
   inside runner-declared strength windows, rechecks real occupied/free time and
   solves the running allocation for each alternative. Required strength intent
   cannot disappear when no slot fits: FEASIBILITY_UNCERTAIN/REVIEW records it.
   Strength contributes zero running metres and consumes no running-start count.
   The explicit versioned soft term is `lambda_sc × heavy proximity pairs`;
   provisional `h_sc_s=86400` is a review heuristic. A pair requires explicit
   heavy_lower=yes and `0 <= strength END → key-run START elapsed UTC < h_sc_s`.
   A lower-body flag alone does not imply heaviness; yes/no/unknown are runner
   choices. Unknown classification or missing weight retains REVIEW. Exact
   rational arithmetic preserves decimal weights and submicrosecond threshold
   boundaries; the old generic P4 strength weight is not counted again. Explicit
   hard S&C spacing remains a separate constraint. The response shows selected
   placements, alternatives, pair counts, score decomposition, search budget and
   NOT_PROVEN ranking; it does not claim global optimality or recovery benefit.

7. **Atomic automatic feedback and replay.** The existing #56 15-second worker
   consumes normal post-run, pre-week, wellness and strength updates. Within its
   existing source transaction P5 refreshes P3/P4 first, then records the optional
   reduction, so routine target-preserving edits cannot immediately supersede
   that pending proposal. Material changes invalidate old authority; no-op
   delivery and restart preserve current revisions. Fault injection rolls back
   planner, candidate, schedule and recovery writes together. A recorded policy
   that no longer applies returns RECOVERY_REVIEW_REQUIRED instead of bypassing
   explicit choices. Frozen source/configuration inputs, immutable before/after
   targets, separate causes and replay remain available. Original P4 artifacts
   without the new strength policy retain their genuine v1 scoring behavior.

8. **Independent existing-input evidence.** The coordinator exercised normal
   Uvicorn routes on an existing synthetic 42-FIT, three-day 80,000 m plan. With
   explicit Tuesday EASY availability, persistent concern produced a feasible
   80,000 m attempt with zero quality-work metres; a separate 60,000 m proposal
   stayed pending while current/original targets stayed 80,000 m. Exact consent
   changed only the current target to 60,000 m and retained REVIEW. Generic,
   stale and repeated decisions could not bypass the contract. Offered Thursday
   and Sunday gym slots selected Thursday with zero proximity pairs; only Sunday
   available moved the long run after gym and exposed one pair. Both retained
   80,000 running metres, three running starts, zero strength metres, no overlap
   and exact `lambda_sc=2.5000000000000000000000001`. A normal illness correction
   was consumed by the production timer; retry, no-op and a fresh server retained
   the 60,000/80,000 m distinction and caution. Six genuine pre-P5 schedules and
   old/new P0/P4/P5 replay stayed identical. Only aggregate synthetic evidence is
   recorded here; personal training data is not used by workers or GitHub.
   The joint alternatives and saved pain-review restart checks also passed on
   corrected code `5398445`, with identical P0/P5 replay.

9. **Reachable UI and precision.** Planner links to `/recovery`; the page links
   to existing context entry, scheduling and read-only history. It exposes the
   retained target, proposed lower target, evidence, warnings, provisional
   configuration, joint placements and replay. All editable values initialize
   on render. Actual Chromium exercises keyboard navigation/save/consent,
   375/1280 widths, expected 422/409 failures and console/network errors. A
   leading-LF/CRLF note, 30-decimal weight and unquoted high-precision exercise
   load survive unrelated edits; previous versions remain exact. Same-URL saves
   wait for the specific new version. Browser consent is an explicit synthetic
   action in tests, not evidence of actual athlete approval.

10. **Checks and remaining limits.** The correction head passed 26 P5 API,
    completion-boundary and actual Chromium checks. The real timer/restart check
    passed separately. In-memory negative controls removed the pending proposal,
    known-completion guard, source-date range guard and missing-duration start
    check; each corresponding
    public regression failed as expected, without changing the checkout.
    All 161 adjacent scheduling, P0, input-refresh, P3, readiness, context and
    production timer/restart regressions passed on `5398445`. The final date-only
    completion correction passed all 27 affected completion tests, including
    source-timezone range rejection, duration-independent later starts and genuine
    uncertainty. `git diff --check`
    passed. Full GitHub CI and two
    independent exact-head reviews gate the coordinator's merge. Software
    correctness does not establish physiological safety, causal recovery
    effectiveness, optimal placement, personal scientific validity or actual
    runner acceptance of a target. Those outcomes remain unverified. Taper and
    forecasting are separate P6 work.

## Required fixture evidence

The criterion text below is preserved from the normative master matrices.

| Criterion | Required behavior | Evidence |
|---|---|---|
| A15 — Bad sleep metric but normal subjective feedback | Describe evidence disagreement; no automatic clinical classification. | `test_readiness.py::test_frozen_g5_baseline_and_contradictory_device_report`; P5 consumes that frozen interpretation. |
| A16 — Persistent fatigue reported, no injury | Try session restructuring first; proposed distance reduction is PENDING_APPROVAL. | `test_recovery.py::test_quality_response_uses_explicit_easy_dates_and_retains_workout_history` and `test_persistent_same_volume_first_separate_reduction_approval_and_replay`; independent 80,000/60,000 m HTTP check. |
| A17 — S&C lower-body load before important long run | Flag possible interference and propose alternate slot or recorded rationale. | `test_heavy_strength_alternative_joint_feasibility_exact_weight_and_zero_metres`; independent forced-Sunday trade-off. |
| M07 — Recovery metric absent | UNKNOWN state; never silently mark recovered. | `test_unknown_keeps_target_and_no_inferred_reduction`; existing readiness missingness tests. |
| M23 — First ordinary fatigue concern | Restructure timing/intensity at unchanged weekly volume. | `test_new_feedback_background_pending_lifetime_stale_consent_and_retry` records MIXED with 80,000 m and no cut; supported quality replacement test. |
| M24 — Persisting fatigue suggests reduced volume | Proposed reduction PENDING_APPROVAL; no automatic change. | Persistent same-volume/explicit-consent test and real timer/restart test. |
| M25 — Runner reports concerning pain / illness | No automatic medical clearance; emit REVIEW/caution. | New-pain stale-consent regression; independent normal illness-entry and old approval retry. |
| M28 — S&C hard lower-body session precedes long run | Show proximity penalty and alternative placement when available. | Joint strength test; exact threshold, heavy-only, DST and submicrosecond scoring cases; independent Thursday/Sunday alternatives. |
| M29 — S&C 60 minutes completed | No conversion of S&C into running kilometres. | Existing `test_context.py::test_strength_isolation_and_later_soreness_availability`; P5 completed-link and one-hour joint-placement tests preserve metres/actual separation. |

The issue's additional verification requirements are covered by
`test_readiness_wellness.py` (14-day baseline, directions, compatible units,
freshness and missing days), `test_readiness_scope.py` (persistence, missing
reports and scoped pain), `test_recovery.py` (approval, stale/repeated feedback,
atomic failure, exact strength accounting/replay), `test_recovery_browser.py`
(normal browser entry/edit/consent/history), and `test_recovery_refresh.py`
(normal background delivery and restart).

## Public contract

`POST /api/recovery/weeks/{Monday}/apply-feedback`:

```json
{
  "request_id": "recovery-1",
  "expected_revision": "<current P0 version>",
  "expected_recovery": null,
  "expected_schedule": "<current P4 version>",
  "actor": "Runner",
  "reason": "Review these inputs at the approved target",
  "config": {
    "readiness_policy_version": "<saved explicit readiness policy>",
    "response": "EASY_INSTEAD_OF_QUALITY",
    "lower_target_m": 60000,
    "lower_target_reason": "An explicit proposed target for review",
    "lambda_sc": "1",
    "h_sc_s": "86400",
    "placement_budget": 24,
    "planned_strength": [{
      "session_id": "gym-1", "name": "Runner-owned strength",
      "duration_s": "3600", "heavy_lower": "yes",
      "windows": [{"start_utc": "2026-12-15T08:00:00Z", "end_utc": "2026-12-15T10:00:00Z"}],
      "completed_record_id": null, "exercises": [], "note": ""
    }],
    "observed_heavy_lower": {}
  },
  "replace_workout_policy": false,
  "note": ""
}
```

The numbers and classifications above are synthetic API examples, not a training
recommendation. `scheduling_config` may optionally supply an explicit P4 policy;
otherwise the original policy is retained. Changed P3 templates/dates require
`replace_workout_policy:true`. Planned windows must lie in the selected London
week. `observed_heavy_lower` maps frozen context record IDs to yes/no/unknown;
completed links use those stable IDs, not revision hashes. Omitted lower target
means no proposed cut. Omitted weight/readiness policy retains the relevant
unconfigured/review state. No data is created by viewing the page.

The returned `record.result` includes `target_before_m`, `target_after_m`,
`same_volume_attempt`, `attempt_outcome`, `joint_status`, strength alternatives,
warnings and `proposal`. The latter is either null or the separate P0 proposal
with `candidate_id`, `status:"PENDING_APPROVAL"` and
`options:[{option_id:"recovery-lower",target_m,...}]`.

`POST /api/recovery/weeks/{Monday}/approval` requires `request_id`,
`expected_revision`, `expected_recovery`, exact `candidate_id`, every current
`warning_id` in `warning_ids`, `confirm:true`, `actor` and `reason`. Consent only
applies to that candidate. `GET /api/recovery/weeks/{Monday}` returns the current
P5/P0/P4 state and versions. `/versions/{id}` and `/versions/{id}/replay` read
immutable artifacts. Invalid input is 422; stale/concurrent authority is 409.
