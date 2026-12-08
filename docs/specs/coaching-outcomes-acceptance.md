# Coaching outcomes over time — issue #72

Authority: *Marathon Coach Developer Master Implementation Specification v1.0*,
B14.3 (monitoring and outcome measures), C14.1 V3–V4 (as-of and prospective
observation) and C14.3 (personal evaluation and limitations). Source DOCX SHA-256:
`8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.
This follows the immutable P7 contracts in [P7 acceptance](p7-acceptance.md).

## Use

Open **Coaching outcomes over time** from `/audit?week=YYYY-MM-DD`, or open
`/coaching-outcomes`. The audit link carries its selected knowledge cutoff. Choose
inclusive Monday dates and a UTC **Known by** timestamp. Defaults are the twelve
London weeks ending in the cutoff's current week; the maximum is 104 weeks.
Future knowledge cutoffs and invalid ranges are rejected. The page, source links,
`GET /api/coaching-outcomes` and `/api/coaching-outcomes/export` are read only.
The JSON routes accept `from_week`, `to_week`, `as_of`; their returned range,
`knowledge_as_of` and `report_hash` identify the reproducible view. Tables remain
readable by horizontal scrolling, including focus and arrow-key navigation.
Expand an evidence row and follow **Inspect source** to its exact decision. A
comparable performance links to a frozen observation page with elapsed time,
protocol and qualification, plus the supporting workout and exact observation JSON.

## Meaning of the measures

| Measure | Observation and denominator |
|---|---|
| Distance adherence | Sum of completed integer metres / approved metres in explicitly closed weeks with authoritative actual totals. Incomplete and unclosed weeks are excluded with reasons; known subtotals remain visible. A zero approved denominator is undefined, not 0% or 100%. |
| Closed weeks | Explicit closeouts / approved weeks that ended by the cutoff. An unclosed week is not a missed week. |
| Changed weeks | Weeks with an actual approved-target or stored session-prescription change / approved weeks. Includes duration, priority and explicit role changes. Initial publication, unchanged refresh, mere relinking and closeout corrections are not changes. Proposed allocations are included and carry their activation/decision state. |
| Target alternatives/overrides | Distinct committed approvals of documented P1/P2 runner-entered alternatives or explicit USER_EDIT replacements / distinct explicit target approvals. Raw options, reason, actor and approval are retained. Rejected targets and standing-policy applications are separate; no unrecorded intent or safety override is inferred. |
| Warning decisions | Approved weeks with an explicit warning acknowledgement / approved weeks. Specific module approvals retain their exact warning IDs. Ordinary target approval or viewing a page is not acknowledgement. |
| Conflicts | Distinct P4 candidates recorded CONFLICT or IMPOSSIBLE / candidates with an assessed FEASIBLE, CONFLICT or IMPOSSIBLE result. Uncertain feasibility and P0's unscheduled placeholder are not assessed failures. |
| Distance reconciliation | Failed exact remaining-metre equalities / FEASIBLE candidates with known target, actual and allocated metres. |
| Session spikes | Distinct week + stored session ancestry with a SESSION_DISTANCE_REVIEW flag / such session lineages with calculable preceding history. Unknown history is excluded; repeat approval/retry is not another spike. Flags without proven ancestry remain inspectable outside the rate. |
| Missed sessions | Explicit MISSED / reported independent closed-session lineages. The latest explicitly submitted direct descendant counts once; generated UNREPORTED placeholders do not replace the runner's report. Superseded raw rows remain inspectable. UNREPORTED, ambiguous ancestry and conflicting actual links remain unknown. |
| Rearranged sessions | Distinct stored session lineages with a recorded London-date change / dated lineages with complete ancestry. The nearest earlier dated ancestor is compared through intervening unplaced revisions, which remain explicit. Previous/current versions and activation state are retained. Proposals are included. This is separate from linked completion on a date different from its chosen prescription. |
| Long/principal completion | COMPLETED / reported outcomes with the stored LONG_RUN or PRIMARY_QUALITY role. No role is inferred from generic quality categories. Shortened, missed and unreported remain distinct; completion is not proof of the intended intensity. |
| Comparable performance | One latest frozen qualified whole-workout observation per recorded workout identity. Separate groups use distance, category, protocol and rest/control declarations; the report shows N, first/last/range/difference and sources. A race link alone does not qualify performance. |
| Fitness stability | Latest saved G5 capture or G6-embedded state per event-cutoff week and configuration; separate model code, lookback and snapshot kind. Matching saved CS evidence and estimator inputs retain both sources and count once. CS values and flags are saved unvalidated candidates, not newly fitted or measured physiology. |
| Subjective response | Latest known report revision, then latest reported rating per independent workout/preweek, source, metric and scale. RPE, fatigue and soreness remain separate. Accepted-workout or selected-week denominators expose absent ratings. An explicit missing report is not observed feedback. |
| Computation time | Original recorded enclosing computation/write transactions, deduplicated by transaction ID. Missing legacy timing stays unknown; no retrospective runtime is substituted. |

Weekly and aggregate results distinguish prospective, mixed, retrospective or
unestablished chronology using the frozen P7 target/session/acquisition evidence.
Combined rates are labelled and separate chronology strata expose their own
numerators/denominators. Strength and explicitly linked races are outside training
metres according to the link recorded with the selected plan or closeout. Applicable
as-of taper-policy race links also appear without requiring planner refresh; their
relation to the selected accounting is explicit. Superseded or withdrawn race links
remain in a separate historical-accounting list, outside the current linked-race
list. Original closeout rows remain unchanged. If later frozen identity evidence proves that selected closed rows
overlap one workout within or across weeks, affected weeks are excluded from
distance aggregation and affected session outcomes remain unknown. The report does
not invent a corrected authoritative amount from ambiguous old rows.

Only evidence stored by the knowledge cutoff is selected. A later accepted source
or identity correction can change current performance selection but not an older
cutoff. Qualification is not inherited by a corrected recording. This report
does not invoke a forecast fit, recalibrate a model, change goals, prescribe or
grant consent. Forecast qualification/error-ledger work belongs to the existing
validation interface and separate #71.

## Acceptance evidence

The following ticket requirements are quoted verbatim; all fixtures are synthetic.

| Requirement | Proof |
|---|---|
| “Implement a read-only local API and browser report reachable from the weekly audit.” | Empty-store route test creates no database; browser follows the audit link by keyboard, filters and downloads matching JSON. Legacy read test retains exact database bytes. |
| “Include a selectable week range and knowledge cutoff, interpretable measures of changes/overrides, meaningful conflicts and distinct flagged sessions, planned vs completed metres and distance reconciliation, reported missed or rearranged sessions, completed long runs and principal workouts, and the available comparable benchmark/race, fitness estimate stability and subjective difficulty/soreness observations.” | `test_coaching_outcomes.py` numerical/rate cases and `test_coaching_observations.py` comparable-performance, race, fitness and rating cases. |
| “Expose existing per-week monitoring in the weekly audit.” | `audit_web.py` now renders the stored `monitoring` object in its own section, alongside evidence validity. Existing P7 audit/browser checks remain applicable. |
| “Use real recorded categories, timestamps, approvals, revision ancestry and source links.” | Actual P1 manual alternative versus rejected target/warning-only decision; session date movement follows exact previous/current versions; qualified G6 and context source links return 200. |
| “Count independent events/weeks/sessions; show actual numerators, documented denominators, unknowns and exclusions where the record cannot establish the answer.” | Worked multieweek oracle below; P4 receipt/approval dedup, explicit public donor merge, report-revision selection, zero denominator and uncertain-feasibility cases. |
| “Show prospectively prescribed weeks distinctly from reconstructions or mixed chronology.” | An ACTIVE plan published before its workout, later unchanged refresh, and posthoc target replacement produce separate prospective/mixed strata; old-cutoff report remains exact. |
| “Historic cutoffs, corrections, aliases and repeated closeouts must not count future knowledge or duplicate observations.” | Closeout-note correction preserves counts and previous cutoff; source correction removes stale qualification; donor merge changes two accepted identities to one only in the newer report; duplicate FIT/retry do not increase N. |
| “Missing coverage/feedback is unknown.” | Incomplete week retains known 5,000 m but no authoritative total; explicit missing check-in stays outside feedback numerator; absent ratings, unsupported roles and zero comparable N are labelled. |
| “Present recorded differences and patterns as observations; causal benefit requires a suitable comparison and follow-up.” | API `causal_benefit=NOT_ESTABLISHED`, visible explanation and per-measure definitions; no inference of physiological benefit or individual injury probability. |
| “Prove rates and evidence links against an independently calculated multi-week synthetic history, including missing data, empty/legacy histories, revisions and mixed chronology. Verify the normal API and real browser with accessible narrow and wide layouts.” | Public FIT, census, plan, context and closeout entry; actual Chromium at 1280/375 px, keyboard/scroll/filter/error/download/history and exact 39-place rating. Baseline route-removal negative control fails as expected. |

Independent numerical examples:

- Three closed weeks plus an empty week: 10,501/80,000 m; 18,000/20,000 m;
  5,000 known metres with unknown coverage against 15,000 m. Aggregate eligible
  distance is **28,501/100,000 m**, with two excluded weeks. Two of six reported
  sessions are missed; two others are unreported. Long-run completion is **1/2**;
  principal-workout completion is **0/2**.
- P4's Monday 28,000 m long run versus the preceding 24,000 m maximum is one flag
  in one assessed lineage. The Wednesday/Sunday histories are unknown because the
  census ends Monday; they are not two unflagged controls. IMPOSSIBLE contributes
  one conflict; uncertain capacity contributes no assessed denominator.
- A documented manual alternative, an earlier ordinary target approval, a later
  rejected alternative and a warning-only acknowledgement give **1/2** committed
  target alternatives, one separate rejection and one acknowledged week.
- Moving Tuesday's stored session to Monday, then linking Monday's actual, gives
  **1/1** rearranged lineage and **0/1** completion-date mismatch. Unchanged refresh
  adds neither another lineage nor another movement.
- Two qualified 1,000 m whole-workout observations at 300/320 seconds produce
  **N=2, +20 seconds**. Correcting the first original requires new qualification;
  the current eligible N becomes one while the old cutoff remains N=2.
- Exact RPE `4.500000000000000000000000000000000000001` to `6.25` differs by
  `1.749999999999999999999999999999999999999`. Two ratings among three accepted
  workouts mean one unknown. Soreness, preweek fatigue and a different source/scale
  form their own groups.
- Explicit race linkage yields **52,195/40,000 training metres** and a separately
  displayed 42,195 m race. No verified-race benchmark is invented by that link.
- A direct shorter successor completed after an older MISSED or implicit UNREPORTED
  row gives **0/1 missed** and two unrelated unknown sessions, not two observations
  of the revised session. Distinct actual workouts on the same lineage are flagged
  as conflicting and excluded from session rates.
- A later public donor merge joins two closed 5,001/5,000 m recordings. The frozen
  **10,001 m** remains visible; current aggregate distance is excluded and the two
  affected long-run outcomes are unknown. The earlier cutoff stays 10,001 m and 2/2.
- Two public **Save fitness snapshot** captures produce two weekly G5 CS observations
  per matching window. A G6 snapshot with the same estimator evidence adds a source,
  not a third observation. Exact frozen observation links show the qualified 1 km,
  301-second trial's protocol and qualification ID.
- A taper-policy race link appears immediately with no plan, an open plan or a closed
  plan. A subsequent refresh deduplicates the race; a closed plan's totals are unchanged.
- Closing against the newest prescription with only an explicit older MISSED or
  SHORTENED report retains that one observed outcome despite the newer generated
  UNREPORTED row. A deliberate newer UNREPORTED entry or later closeout correction
  remains effective. Missing legacy submission provenance is labelled, not invented.
- Correcting a frozen run-2 race link to run 3 yields only run 3 in current race
  observations, with run 2 marked superseded in historical accounting. Withdrawing
  the link leaves no current race observation. All three cutoffs retain the original
  **52,195/40,000 m** closed-week accounting and the exact saved closeout.

Focused verification command (Chrome available on PATH):

```sh
python -m pytest -q tests/test_coaching_outcomes.py tests/test_coaching_observations.py tests/test_coaching_review.py tests/test_coaching_outcomes_browser.py tests/test_outcomes_browser.py tests/test_plan_audit.py
```

The new empty-report test run against an immutable `5ec5559` source archive fails
on the expected absent route (404), establishing that it detects removal of this
feature. Independent coordinator checks also exercised copies of existing-format
synthetic histories: no closeout gives no adherence denominator; closeout revisions
retain 10,501/80,000 m while explicit missed counts change from 1/2 to 2/3; a
35-revision, nine-planned-week history counts its single 50,000/50,000 m closeout.
Existing records remained identical. Final exact-head review and full CI results
are recorded in this issue's PR; no deployment or release is included.

## Interpretation limits

Software verification establishes arithmetic, provenance, temporal selection and
read-only behavior. It does not establish personal physiological validity,
prediction calibration, safety, athlete acceptance or causal coaching benefit.
More observed closed weeks and qualified comparable performances will populate
currently unknown values. Assessing causal benefit also needs a suitable comparison
design and longer follow-up. Persistent Strava remains blocked separately in #33.
