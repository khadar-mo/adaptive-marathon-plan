# P1 starting weekly-volume proposal and explicit decisions

1. **Authority and scope.** Issue #20 implements Master v1.0 Part B §5.1, Part C §3 and Appendix A; APE-VOL-01, LOCK-01/06, A01/A02, M01–M04 and W1. Source DOCX SHA-256: `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`. It consumes merged P0 and genuine G6 inputs; it does not derive mileage from the fixed marathon goal, implement progression or activate a schedule.
2. **Calendar and numerical contract.** `baseline-calendar-median-v1` selects complete closed weeks only within the four calendar weeks immediately preceding the target Monday in Europe/London. At least three must qualify. There is no older-week backfill. It reuses P0 canonical START accounting, including its per-activity Decimal half-up whole-metre conversion and retained original value/delta. The baseline median and alpha formula use Decimal; the final calculated proposal rounds half up to 100 m. Original alpha strings, unrounded proposal, rounding delta and configuration hash are retained. Manual targets are exact whole metres and are not silently rounded to a 100 m increment.
3. **Historical evidence.** The sustained descriptor is the largest median across consecutive three-complete-week windows before the target week throughout the frozen input history, including dates older than the 17-week display. All windows, ties and gaps remain inspectable. Without a valid triplet, the formula substitutes the recent median only for evaluation and keeps `HISTORICAL_CAPACITY_UNKNOWN`. Known empty weeks can be zero; unknown census, unassigned measurements, unfinished weeks and processing gaps cannot. Consistency defaults to the same four-calendar-week descriptive window, independently configurable from 1–520 weeks; changing it never changes baseline eligibility. Incomplete coverage keeps its observed-week fraction explicitly a lower bound.
4. **Review and choices.** Alpha defaults to the exact string `0.00`. Positive alpha offers a deliberate reclaim option and a separate recent-median option. A runner-entered alternative requires its own reason. Longest runs, elapsed time, running frequency, feedback, recovery missingness and supplied restart/conflict explanations remain review evidence without numerical dose multipliers. Recorded attention retains its original date and target; scoped readiness is a separate linked view. Sparse history produces `BASELINE_INSUFFICIENT` with no inferred option. The UI offers adding/correcting evidence or entering a target; manual approval never removes the insufficiency explanation.
5. **Persistence and decisions.** Additive `baseline_proposals` revisions and the corresponding P0 proposal or review event commit in one write transaction. Each request requires both the expected baseline revision and expected planner revision, an actor and reason. Identical retries return the original result even after later revisions or process restart; changed-key contents and stale edits conflict. Exact snapshot, runner-input versions, configuration, analysis and ordered options form the candidate. Separate `APPROVE_TARGET` selects its exact option with explicit confirmation; `REJECT_TARGET` records the candidate, actor, time and reason while preserving approved targets. Original and current approved metres remain distinct. Preparation, viewing and rejection never approve a target. No unscheduled plan becomes ACTIVE.
6. **Public API fixtures.** `tests/test_baseline.py` covers W1, historical June capacity, exactly three of four versus two, one-week manual input, no-triplet fallback, known zero versus END-only/unknown census, per-activity fractions, precise alpha and half-up boundaries, malformed/stale/repeated decisions, source cutoffs, immutable history, original/current targets and replay. Two Uvicorn processes test concurrent same-key retries and competing edits against one synthetic database, then restart and replay. A negative control substitutes maximum for median in memory: the W1 assertion fails at 50,000 rather than 48,500 m; the actual implementation passes.
7. **Actual browser evidence.** The Chromium workflow imports synthetic FIT files through the normal UI-facing API, navigates History → Planner → Starting weekly distance, prepares a proposal and inspects source links. It exercises explicit rejection and approval, failed validation and stale edits, keyboard use and 375/1280-pixel layout. An API-seeded long decimal alpha and 47,001 m manual option survive an unrelated browser note edit exactly, with the earlier revision unchanged and replayable. Ordinary `0.00` also survives. Same-URL saves wait for the specific committed baseline or planner revision. Forms are server-rendered ready; no asynchronous initialization replaces input. A second browser flow confirms the visible insufficient-history/manual approval path. Only deliberate 422/409 errors occur; unexpected console and request failures fail the test.
8. **Independent normal-entry checks.** On the first runnable immutable commit, the coordinator checked an independently constructed 42-FIT corpus through actual Uvicorn. Recent 44/48/49/50 km produced 48.5 km; June 70.5/71/71.5 km produced a 71 km sustained descriptor beyond the display table. Alpha `0.5` produced 59,800 m; `0.499999999999999999999999999999` produced 59,700 m against an independent Fraction oracle. An approved 48,500 m target with 28,001 completed retained 20,499 remaining. Three eligible calendar weeks produced 49,000 m; only two produced no inferred option despite older history. A coordinator-only isolated older-format history preserved source headlines, insufficient coverage, exact manual metres, blocked activation and replay. No personal data or paths are included here.
9. **Limitations and manual acceptance.** This is a provisional engineering proposal with complete evidence and explicit decisions, not an optimal dose, physiological validation, medical clearance or race forecast. Missing recovery data remain missing. The development authorization is not runtime athlete approval. The real runner's acceptance of an actual starting dose and prospective coaching effectiveness remain **UNVERIFIED**. P2 progression, P3 workouts and P4 scheduling remain separate gates; target approval alone cannot prove feasibility.
10. **Review and CI.** Focused public API and real Chromium checks run locally, including adjacent P0 and merged readiness integration. `git diff --check` must pass. The ready PR records the exact final head, independent review and full GitHub suite. The coordinator owns merge after those checks; this record does not claim a pending check has passed.

## Public contract

`POST /api/baseline/weeks/{Monday}/proposals` accepts:

```json
{
  "request_id": "review-1",
  "expected_baseline": null,
  "expected_revision": null,
  "snapshot_id": "<saved G6 SHA-256 ID>",
  "actor": "Runner",
  "reason": "Review a starting distance",
  "alpha": "0.00",
  "consistency_lookback_weeks": 4,
  "note": "",
  "review_reason": null,
  "manual_target_m": null,
  "manual_target_reason": null
}
```

On later edits, `expected_baseline` is the current baseline `version_id`, and
`expected_revision` is the current planner `version_id`, which may have advanced
through approval or a refresh. Optional exact `goal_version`,
`preferences_version` and `availability_version` pin runner inputs. Omitted/null
selections resolve current saved inputs once. The browser preserves the previous
selection unless the runner explicitly requests current inputs.
If the earlier review had no selected calendar, its null selection still resolves
current saved availability on a new review; the form states this explicitly.

The returned `record` includes configuration, source versions, analysis, options,
`candidate_id` and `planner_revision_id`. An insufficient review with no manual
target has no candidate. Approval goes to
`POST /api/planner/weeks/{Monday}/events` with:

```json
{
  "action": "APPROVE_TARGET",
  "request_id": "approve-review-1",
  "expected_revision": "<current planner version ID>",
  "candidate_id": "<exact candidate ID>",
  "option_id": "calculated",
  "confirm": true,
  "actor": "Runner",
  "reason": "I choose this specific provisional target"
}
```

Options are `calculated`, optional `recent` for a positive configured alpha, and
optional `manual`. `REJECT_TARGET` uses the same fields except `option_id`.
These are actual runtime decisions, never made automatically by the application.
The exact proposal event and candidate hash link every decision to the snapshot,
full configuration, option target, actor and time.

`GET /api/baseline/weeks/{Monday}` returns the current review, revisions and current
planner state. `GET .../versions/{id}` reads an immutable review; append `/replay`
to recalculate from its frozen P0 inputs. Original source and date-boundary evidence
remain available through the linked G6 and P0 week routes. No GET creates a review.

## Issue acceptance mapping

| Criterion from #20 | Evidence |
|---|---|
| “Use eligible complete weeks within the preceding four calendar weeks, requiring at least three complete weeks.” | W1, three-of-four, future target and closed-week/cutoff API tests; independent source oracle |
| “Do not fill recent missing weeks from older history.” | June history plus two-of-four future target remains insufficient |
| “If no complete historical three-week window exists, use B_recent solely to evaluate the formula and retain HISTORICAL_CAPACITY_UNKNOWN.” | No-triplet API fixture |
| “Expose eligible and excluded weeks, sustained-history windows, consistency, long runs, recovery and missingness, candidate options, and approve/reject controls.” | Actual browser workflow, source links, API evidence and responsive screenshots |
| “Reclaiming historical capacity with alpha > 0 is a deliberate, explicitly approved option with a reason.” | Exact alpha/reclaim API fixture and separate confirmation form; no passive target changes |
| “Keep decisions immutable, idempotent and replayable.” | Stale/changed-key tests, two-process concurrency, restart and old-version replay |
| “Let the runner add missing evidence or enter and explicitly confirm a runner-supplied starting target.” | One-week API and insufficient browser paths preserve exact 32,123 m and the missing-history explanation |
| “An empty proposal cannot be approved as an inferred number.” | No inferred candidate or approval form for insufficient evidence; attempted approval rejected |
