# P4 exact-distance scheduling acceptance

1. **Authority and boundary.** Issue #23 implements Master v1.0 Part B §8,
   Part C §7 and Appendix A; APE-SCH-01–03, APE-VOL-03, LOCK-03/04/07,
   A10–A13, M16–M22/M36, W2/W3 and M33. Authoritative source DOCX SHA-256:
   `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.
   It consumes merged P0/P2/P3, #53 and #56. Recovery interpretation remains
   sourced from #52; recovery policy and strength programming remain P5 work.

2. **Exact accounting and protected work.** SCHEDULE_ONLY retains the current
   approved integer target P. Completed canonical metres C remain independent
   and immutable; the future allocation equals `max(0,P-C)`. An overage has zero
   future metres and a separate positive difference. Integer easy-volume
   intervals absorb individual metres without target-grid rounding. W2 preserves
   27,000 / 25,000 / 28,000 m; its quality-purpose session contains 6,000 m of
   protected work. Work repetitions/rest structure cannot grow to absorb the
   remainder within that workout. Substituting another authored quality template
   compares its ordered protected work, recovery, rests and sourced intensity
   against P3 before considering context or disruption. If the original 6 km work
   stimulus can absorb 3 km in permitted cooldown, it wins over a 12 km work
   alternative. A necessary authored alternative is identified explicitly and
   requires that candidate's specific quality-stimulus warning consent. Linked
   completed prescriptions are retained through P0's existing
   immutable session contract. S&C contributes occupied time and zero metres.

3. **Calendar and duration witness.** The solver reads one pinned calendar,
   preferences, workout review and P0 revision in a transaction. #53 produces
   genuine UTC union/free intervals and remaining daily starts, including
   completed runs, cross-week occupancy and explicit doubles. Each chosen
   session retains its P3 allowed START date, explicit option, optional fixed
   start and full contiguous interval. The exact final witness additionally
   checks declared running/quality/S&C spacing; the independent #53 witness
   cannot substitute a different day. Supported moving blocks, including jog
   recoveries, contribute metres and pace time; stationary rests contribute
   time only. The sum is rounded upward once per session. A 1.1-second session
   requires two scheduling seconds. Known strength relevance uses actual UTC
   start/end plus the configured spacing/proximity window, including sessions
   beginning earlier and crossing week bounds. Source-local dates cannot discard
   a relevant Hawaii or Kiritimati interval. Date-only inputs retain their possible
   UTC interval and uncertainty; no measurement instant is fabricated.

4. **Search and objective.** `exact-schedule-enumeration-v1` enumerates configured
   long-run grid options, protected quality objectives, permitted easy copies,
   unique same-day orders and actual windows. Integer interval allocation tries
   original-dose and ordered capacity distributions. Independent windows use
   the complete sum-of-minimums/sum-of-maximums interval test. Shared windows
   can couple distances: failure of the bounded search is not a physical proof.
   Structural core combinations, including cores rejected before easy-session
   enumeration, unique orders and window assignments spend the recorded budget.
   A zero budget skips option/allocation enumeration. Identical copies are
   generated as multiset orders, avoiding
   factorial duplicate work. A feasible incumbent survives budget exhaustion.
   Soft ranking remains explicitly `NOT_PROVEN`. Relevant S&C proximity
   boundaries are considered as movable starts. Ranking is lexicographic:
   long-run loss, principal-quality loss, altered quality stimulus, rational
   context score, then disruption and a stable UTC/template/metre/ID tie-break.
   The five nonnegative weights are explicit, versioned decimal strings. Missing
   weights or spacing policy keeps REVIEW. No physiological limit is invented.

5. **Capacity proof and conflict.** A separate necessary bound divides the
   exact free UTC union by the fastest supported moving-block pace, ignoring
   rests, objectives, day limits and spacing. Those relaxations can only increase
   capacity. Unknown pace or windows makes this bound UNKNOWN. Thus a failed
   conservative fit cannot establish physical impossibility from slow pace
   alone. The response distinguishes `FEASIBLE`, `IMPOSSIBLE` with a proof, and
   `FEASIBILITY_UNCERTAIN`; the latter two retain a CONFLICT lifecycle and the
   approved target. It exposes completed/remaining metres, real windows, proof
   assumptions, deficit, search status and explicit alternatives to add time,
   permit another start, or separately review a target change. These choices
   do not authorize a hidden reduction. A found allocation is never labelled a
   capacity upper bound.

6. **Activation and consent.** Only the internal validated P4 continuation can
   replace P0's conservative activation gate. H1/H2 require exact sum and real
   intervals; H3 retains actuals/linked prescriptions; H4 requires a genuine
   approved target and candidate-specific warning/significant-change consent.
   Loss of either primary objective requires a specific warning acknowledgement
   even if all metres fit. Target approval, a generic P0 acknowledgement, or
   REQUEST_ACTIVATION cannot grant that authority. Pain/illness and persistent
   concern remain H0 REVIEW; unknown readiness/history is explained, never
   medical clearance. Relevant material evidence is compared with the latest
   fully published G6 inputs and current settings. Pending ingress/publication,
   changed facts, a new workout choice or a stale plan/candidate blocks approval.
   Unchanged evidence recaptures do not manufacture a change.

7. **Persistence and automatic reallocation.** Reallocation and approval are
   append-only, optimistic and idempotent, with frozen inputs, source hashes,
   solver configuration, before/after sessions and causes. Approval retry returns
   its original decision without another revision. #56's existing 15-second
   background path invokes P4 inside the same durable source-event transaction.
   A refreshed P0 invalidates the old P3 handoff: P4 records a fresh P3 evaluation
   using the prior explicit templates, dates, choices and policy before solving.
   Invalidated explicit choices produce WORKOUT_REVIEW_REQUIRED. There is no
   stale-handoff bypass. An interruption rolls back P0/P3/P4 together, leaves
   source work retryable and preserves the latest explicit edit. No-op delivery
   and restart retain the same effective allocation. Reads and invalid public
   submissions do not create a plan or an empty database.

8. **Public/API and independent evidence.** The API tests cover exact W2 and
   one-metre residuals, `[2000,4000]+[3000,6001]`, forbidden/permitted doubles,
   unknown pace, fastest/conservative distinction, duplicate overlapping windows,
   exhausted search with/without an incumbent, final fixed-start/S&C spacing,
   structural budget work, moved-date L30, overage, specific approvals, new pain,
   stale requests, immutable replay and transaction rollback. The coordinator's
   independent normal-HTTP check used an existing 42-FIT input and a separately
   frozen P3/W3 case: P=80,000, C=28,001, R=51,999; 10,500 union seconds at
   300 s/km prove capacity ≤35,000 and deficit ≥16,999. Old/new P0/P4 replay
   matched and retry did not revise it. A separate existing-input five-to-three
   calendar edit went through the real background trigger: the 25 km easy run
   moved from Monday to Thursday, 27 km quality retained only 6 km hard work,
   and the 28 km long run remained Sunday. Total 80 km and microsecond window
   boundaries were preserved. Only aggregate results are recorded here.
   Independent final review additionally checked 3,564 disjoint-window integer
   and ceiling-duration cases. Its core-product probe now reports zero generated
   products at budget zero. Public regressions cover invalid approval paths before
   any database is created, changed quality dose versus permitted easy extension,
   and the UTC strength-spacing correction across source timezones.

9. **Real UI and ingress proof.** `/scheduling` reuses the availability editor
   and displays before/after allocation, exact totals, conflicts, source revisions,
   score decomposition, saved versions and replay. Actual Chromium checks
   keyboard saves/approval, 375/1280 widths without hiding overflow, expected
   422/409 errors, console/network failures and read-only history. An existing
   30-decimal weight and leading-LF/CRLF note survive unrelated edits exactly;
   fields are initialized on render, and same-URL saves wait for the specific
   committed revision. A normal HTTP FIT import is picked up by the production
   background timer: 5,000.5 source metres become 5,001 planner metres once,
   leaving 74,999 against 80,000. Closed-week windows correctly yield a conflict
   rather than future time; duplicate delivery and server restart preserve it.

10. **Delivery and limits.** A 105-test set of scheduling, calendar, P0, refresh
    scope/cross-week and P3 regressions passed locally on Python 3.14. The separate
    real Chromium/background/retry run passed four checks, followed by four
    focused exact-target/consent/empty-store/generic-activation checks. A negative
    control rounded the remaining metres down to 100 m in memory: the public
    80,001 m regression failed with the accounting mismatch, while the actual
    implementation passed. `git diff --check` passed. The complete suite runs
    in GitHub CI. The pre-correction head `df713089` passed all 920 CI tests.
    The four final-review corrections passed 12 focused regressions, plus the
    unchanged 3,564-case interval oracle. All 21 affected scheduling API, Chromium
    and background/retry checks passed on `3d7cd30`. Independent existing-input
    W2/W3 and exact approval/retry probes also passed on that correction head.
    Independent final review
    and CI are required on the ready
    PR's final head; the coordinator owns merge. Local and deterministic evidence
    establishes software behavior, not actual athlete consent, physiological
    safety, a globally optimal allocation, predictive validity or coaching benefit.
    Those human/scientific outcomes remain unverified.

## Public contract

`POST /api/scheduling/weeks/{Monday}/reallocate`:

```json
{
  "request_id": "allocate-1",
  "expected_revision": "<current P0 version>",
  "expected_schedule": null,
  "candidates_version": "<current P3 version>",
  "actor": "Runner",
  "reason": "Use the exact approved target in these windows",
  "config": {
    "weights": {
      "concentration": "0", "spike": "0", "hard_adjacency": "0",
      "strength_adjacency": "0", "moved": "1"
    },
    "minimum_session_spacing_s": "0",
    "quality_spacing_s": "0",
    "strength_spacing_s": "0",
    "maximum_easy_sessions": 7,
    "search_budget": 2000,
    "fixed_starts": {},
    "strength_sessions": []
  },
  "note": ""
}
```

The zero spacings and weights above are explicit arithmetic examples, not
recommended training policy. Omitted weights/spacings stay null and REVIEW.
`fixed_starts` maps a selected template ID to an absolute instant.
`strength_sessions` accepts explicit `{id,kind:"NON_RUNNING",start_utc,end_utc}`
intervals; P4 does not prescribe them. `maximum_easy_sessions` bounds search
representation; all actual daily limits/doubles and template split permissions
still apply. Distances are strict integer metres; decimals remain strings.

The response is `{record,replayed}`. The record contains `result`,
`planner_revision_id`, `candidate_version_id`, frozen `input_hash`, source
versions, submitted policy, cause, previous version and before/after sessions.
After a P4 allocation edit, the old P3 handoff is stale; the same transaction
records a fresh evaluation of its saved explicit policy before reuse.

`POST /api/scheduling/weeks/{Monday}/approval` takes `request_id`,
`expected_revision` (current P0), `expected_schedule` (current P4), exact
`candidate_id`, all exact `warning_ids`, `actor`, `reason` and JSON boolean
`confirm:true`. It cannot change metres, override H0 or accept stale inputs.

GET the week route for current allocation, P0/P3 and history. Immutable reads
are `/versions/{id}`; calculation replay is `/versions/{id}/replay`.
Browser history is `/scheduling?week={Monday}&version={id}` and is read only.

## Issue acceptance mapping

| Criterion from #23 | Evidence |
|---|---|
| “SCHEDULE_ONLY always retains the previously approved target P.” | Public exact W2/one-metre fixtures; #56 calendar/actual trigger and prior replay |
| “Never rewrite canonical actuals.” | Existing-input independent oracle; immutable before/after snapshot/P0 replay; duplicate/restart ingress |
| “Respect genuine timezone-aware windows, non-overlap, session/day limits, explicit permission for doubles and duration constraints.” | #53 reuse plus exact selected-witness checks, disconnected interval/doubles, fixed-date/S&C, DST/cross-week adjacent tests |
| “Missing or unsupported pace yields FEASIBILITY_UNCERTAIN rather than an invented fast pace.” | Missing pace and fastest/conservative API cases |
| “Record solver version, nonnegative weights, score decomposition and a stable deterministic tie-break.” | Saved configuration/result, rational score and deterministic replay tests |
| “Only a feasible plan with all required approvals may become ACTIVE under H0–H4.” | Exact-candidate consent, primary loss, new pain, stale/retry tests and separate public/internal authority |
| “Warnings requiring acknowledgement must bind to the exact revision.” | Candidate-hashed warning IDs; stale plan/P3/candidate rejection and real browser approval |
| “CONFLICT retains the approved target and shows completed/remaining metres, real windows, demonstrated capacity or a justified upper bound, violated constraints and feasible alternatives.” | W3 necessary UTC-union proof, explicit uncertainty/alternatives and conflict UI; alternatives require their own changed inputs/target approval |
| “Show before/after allocations with immutable cause and revision information.” | UI, immutable API versions, old/new replay and background handling/source links |
| “Use #56’s source-event and replay path to trigger relevant exact reallocation when a new actual or a changed calendar affects a saved week.” | Real timer FIT ingress and independent calendar edit, transactional fresh P3, retry/no-op/restart |
