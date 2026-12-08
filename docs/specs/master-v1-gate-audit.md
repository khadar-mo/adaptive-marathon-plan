# Master specification gate audit — 25 November 2026

Audit baseline: `2c526958131d49e54207b3bc368d54cac664d439` (`main`).

Authority: *Marathon Coach Developer Master Implementation Specification v1.0*,
Parts 1–4 and A–C, supplied 25 November 2026. Source DOCX SHA-256:
`8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.
The earlier *Adaptive Planning Engine Specification.pages* (16 November 2026)
supplies the functional context; the master document controls technical details.
This report records implementation evidence, not changes to either specification.

## Current status — 8 December 2026

The baseline sections below retain their original dates and milestone identities.
Current software implementation covers G0–G6 and P0–P7. P7 audit/outcomes belongs
to issue #26; its PR records final independent review and full CI evidence. The
[P7 ten-item report](p7-acceptance.md) and [A/M/W requirement map](p7-requirement-map.md)
record exact source/decision replay, explicit immutable closeout, and public
API/browser evidence. P7 does not authorize deployment or release.

Follow-up #72 makes B14.3/C14.3 outcome monitoring inspectable across a selected
week range at a recorded-knowledge cutoff. The [coaching outcome report](coaching-outcomes-acceptance.md)
joins existing immutable evidence and separates prospective, mixed and
reconstructed observations. It adds no dose policy, physiological validation or
causal claim. The original ten milestone identities and historical baseline below
remain unchanged.

The runner confirmed all ten Garmin comparisons passed on 26 November 2026.
Earlier blanket manual UNVERIFIED statements are historical and no longer imply
those comparisons remain outstanding. Individual physiological validity, personal
predictive validity, athlete acceptance of each runtime choice, and causal benefit
remain separate and unverified. Original frozen snapshots keep the labels they
contained when recorded.

| Original milestone identity | Current software status |
|---|---|
| 1. Garmin connection | Delivered; recorded runner comparison passed |
| 2. Historical import | Delivered; recorded runner comparison passed |
| 3. Activity dashboard | Delivered; recorded runner comparison passed |
| 4. Fastest-effort extraction | G2 delivered, with source/QC/continuous-effort inspection |
| 5. Fitness model | G3–G6 delivered; personal physiological/predictive validity remains unverified |
| 6. Workout classification | Observed provenance/taxonomy and P3 candidate integration delivered |
| 7. Planning engine | P0–P3 delivered; explicit target approval and immutable revisions |
| 8. Flexible scheduling | P4 delivered; exact approved metres or explained conflict |
| 9. Adaptive coaching | P5 delivered; P7 closeout/audit implemented, with exact-head review/CI recorded in its PR |
| 10. Golden-path forecasting | P6 evidence/forecast boundary delivered; personal prediction stays unavailable/experimental until qualified |

A23/M08 have actual Garmin/FIT duplicate ingress and explicit identity-resolution
tests. A synthetic Garmin/Strava identity contract is not a delivered persistent
Strava integration. Live persistent Strava remains externally blocked under
provider policy in #33, so parent #15 stays open.

## Existing implementation

The Python application uses one loopback FastAPI process, SQLite and an immutable,
checksummed local archive. Garmin list/detail/original imports, resumable date-range
imports, offline FIT upload, duplicate review, recorded laps, and week/month history
are implemented. Imports retain raw bytes and distinguish elapsed, timer and moving
time. The Garmin FIT SDK already decodes records/events, but the application exposes
only summaries, laps and limited sensor availability. `runs.py` also implements
Strava REST authentication and recent-activity listing, with provider tests; it
does not persist Strava activity traces into the history/FIT pipeline. There is
no segment extractor, fitness snapshot producer or planning engine.

Existing evidence includes merged PRs #8–#12, closed issues #2–#7, automated tests,
and the runner's earlier Garmin comparisons. Private history and comparison records
remain outside the repository. That acceptance supports the existing import/history
features; it does not establish compliance with the new granular gates.

## Gate status before this change

`PASSED` requires the gate's acceptance evidence, not merely passing software tests.

| Gate | Status | Evidence | Missing work | Blockers |
|---|---|---|---|---|
| G0 — Raw access and inspection | PARTIAL | FIT upload, original archive/checksums, SDK decoding, lap detail; `fit_data.py`, `fit_import.py`, `tests/test_fit_import.py` | Inspect individual timestamp/distance/HR records and timer/lap events; report channel coverage and absent fields against actual files | None: exported FIT is sufficient under Part A §3.1/§14 |
| G1 — Canonical activities and QC | PARTIAL | Stable local/source identities, UTC start, separate durations, dedup review, raw provenance; `storage.py`, `fit_store.py`, concurrency/import tests | Canonical samples/events and end timestamps; versioned QC states, exact affected ranges and stop-state handling; complete G1 manual comparison | G0 inspection acceptance; full QC work remains |
| G2 — Fastest continuous efforts | NOT_STARTED | No extraction or segment-verification component | Part A §§4–6 algorithm, all-time/recent bests, source brackets, pause/plateau audit, T01–T05 and T16–T23 | G0/G1 incomplete |
| G3 — Training history/workload | PARTIAL | Local-date calendar week/month totals, coverage gaps; `history.py`, `tests/test_history.py` | Specified session-end rolling 7/28/56-day windows, preceding 30-day maximum, spacing and complete provenance/missingness | Canonical end timestamps and G1 acceptance |
| G4 — Candidate estimators | NOT_STARTED | No estimator implementation | Direct bests, Riegel comparator and CS/D′ with input ledger and synthetic checks | G2/G3 evidence |
| G5 — Contextual state | NOT_STARTED | Activity HR/GPS presence only; no contextual model | Separate capability, endurance, recovery and uncertainty evidence | Accepted fitness inputs; wellness/feedback where available |
| G6 — Validation/snapshots | SOFTWARE_IMPLEMENTED | Immutable T/K/C snapshots, scheduled forecasts, qualified holdouts and a common error ledger | Prospective personal validation remains open | G0–G5 and dated G1 source history |
| P0 — FitnessSnapshot adapter | SOFTWARE_IMPLEMENTED | Real G6 adapter, exact START-week accounting, immutable decisions and explicit target approval primitives | Independent final review/CI; no scheduler or baseline dose policy | G6, dated G1/G3 evidence, #38 and #46 |
| P1 — Starting volume approval | SOFTWARE_IMPLEMENTED | Frozen four-calendar-week baseline, historical sustained windows, explicit manual/approval/rejection paths, immutable option ledger | Final independent review/CI; real runner approval and prospective coaching validation remain separate | Merged P0; usable history or explicit runner-entered target |
| P2 — Weekly progression | SOFTWARE_IMPLEMENTED | Exact versioned policy, frozen readiness/completion, concrete capacity/spacing and explicit policy grants; immutable target decisions | Final independent review/CI; real policy/dose acceptance and prospective validation remain separate | Merged P0/P1, #52/#53; activation awaits P4 |

| P3 — Workout candidates | SOFTWARE_IMPLEMENTED | Frozen template choices, rational long-run ranking, dated L30, exact easy remainder and calibrated time accounting | Final independent review/CI; joint scheduling and real athlete/scientific validation remain separate | Merged P0/P1, templates and readiness; P2 is independent |
| P4 — Flexible scheduling | SOFTWARE_IMPLEMENTED | Exact integer allocation, real UTC windows, proved capacity bounds, candidate-specific activation and durable input-triggered reallocation | Final independent review/CI; athlete/scientific acceptance and global soft optimum remain separate | Merged P2/P3, #53/#56; P5 owns recovery/strength programming |
| P5 — Recovery/S&C | SOFTWARE_IMPLEMENTED | Frozen feedback response, same-distance attempt, separate exact reduction consent and joint strength alternatives; normal input-driven revisions | Final independent review/CI; actual runner consent and personal recovery/placement validity remain separate | Merged P4, #52/#56 and contextual inputs |
| P6 — Taper/fueling/forecast | NOT_STARTED | No forecasting implementation | Approved taper policy, data-only fueling stub, labelled experimental golden path | Earlier planning gates and validated input contracts |
| P7 — Audit/outcomes | NOT_STARTED | Import audit exists, but no planning audit | Immutable approvals/revisions, validation and outcome tracking | Planning decisions and outcome data |

## Mapping to the existing ten milestones

The original tracker is preserved. Its first three passed milestones cover the
delivered MVP; their narrower scope must not be equated with full G0/G1/G3 compliance.

| Existing milestone | Reported status | Verified implementation and specification mapping |
|---|---|---|
| 1. Garmin connection | Passed | Implemented and previously accepted; supplies part of G0. Live API is optional for initial G0–G2. |
| 2. Historical import | Passed | Implemented and previously accepted; supplies raw archives and part of G1/G3. |
| 3. Activity dashboard | Passed | Implemented and previously accepted; summary/lap views and calendar history supply part of G0/G3. |
| 4. Fastest-effort extraction | Not started | G2; prerequisite corrections are G0 inspection followed by G1 canonical trace/QC. |
| 5. Fitness model | Not started | G3–G6, retaining distinct observed and estimated states. |
| 6. Workout classification | Not started | Observed effort context and later P3 workout taxonomy; provider sport tags alone do not complete it. |
| 7. Planning engine | Not started | P0–P3. |
| 8. Flexible scheduling | Not started | P4. |
| 9. Adaptive coaching | Not started | P5 and P7. |
| 10. Golden-path forecasting | Not started | P6, dependent on fitness evidence and G6 validation. |

## Current software delivery and next work

The table above is the original audit baseline, not the current software state.
G0 software merged in PR #14 (issue #13), with 235 CI tests and independent review.
It exposes raw samples, separate HR, events, laps and decoder/source provenance.
The runner's detailed original-file comparison is still separate human evidence.

G1 software is delivered by issue #16 and its linked PR: additive, persisted
canonical/source/QC versions, exact source ranges, explicit offline recomputation,
timer-separated blocks, a public API and inspection UI. See
[the ten-item G1 report](g1-acceptance.md) for acceptance/test mappings, CI/review
proof and unverified comparisons. Source activity event time, raw acquisition time,
first derivation time and selection/correction availability are distinct. G1 has
no fastest-effort extractor and no physiological or planning authority.

G2 software is implemented by #17: exact first-arrival/last-departure continuous
efforts, candidate-local QC, immutable extraction lineage, all-time/recent selection,
raw endpoint verification and auditable review/context entry. See the
[ten-item G2 report](g2-acceptance.md) for normative tests, independent arithmetic,
real HTTP/browser evidence and final review/CI requirements. Whole-activity evidence
uses original samples, never silently substituted summary elapsed. Non-attained
recency, rejection and open-QC optima remain explicit review states with separate
attained evidence. Review regressions cover untimed original-record support,
decimal plateau identity after rejection, absolute-start ties across timer blocks,
and attained representatives in flat open cells without an earliest-start claim.
Limits now carry direction-specific open-cell QC and exact recency support.
Repeated rejected representatives, microsecond review-identity bins and exact
coordinate form round-trips have causal regressions and an independent QC-cell oracle.
Legacy member/lap indexing, canonical backfill and requested G2 extraction now share
one SQLite transaction; public single/mixed-batch regressions and a real HTTP retry
verify no committed heads, configuration or selections after extraction failure.
Garmin's summary-first/summary-last compatibility guidance is now reflected in G0/G1
v2: Session/Lap ends derive from start plus reported elapsed; written clocks remain
separate. Synthetic span/cutoff/conflict and upgrade regressions preserve raw data,
custom settings and immutable old versions. Legacy normalization is visibly marked
for explicit offline recompute and excluded from current G2 bests until upgraded.
The [dated G1 correction](g1-acceptance.md#4-components-and-stable-interfaces)
supersedes earlier G0/G1 wording that treated a message-written clock as a span end.

**Historical validation statement, superseded in part on 26 November:** the runner
subsequently confirmed all ten Garmin comparisons passed. Scientific and individual
predictive validation remain unverified. The current-status section separates that
human evidence from software delivery and scientific claims.

G3 software is implemented by #18: accepted canonical whole-session rolling
7/28/56-day exposure, separate FM END/planner START weeks, longest-run/L30 evidence,
UTC spacing, missing measurements and immutable running-census assertions. The
History-linked workload page supplies actual coverage/calibration/band-time entry,
import and correction forms. Historical calculations select timestamped canonical
versions and recorded identity groups without resolving today's mutable heads or
aliases. Saved bundles retain exact inputs, input/config/code hashes and replay.
Provider unavailable capability remains explicit; modes do not erase retained
actuals. See the [ten-part G3 report](g3-acceptance.md) for exact bounds, synthetic
test/API/browser evidence, manual limitations and final review/CI requirements.
Software completion does not establish physiological safety or manual acceptance;
G6 still owns prospective predictions and independent outcome validation.
G3 v2's P1 review correction freezes timestamped canonical-processing inventories
and scoped gaps separately from source census. Partial/absent backfill cannot yield
authoritative totals, frequency or L30 even with complete census; normal recompute
restores availability without rewriting snapshots or backdating identity knowledge.

## Baseline verification

On 25 November: 215 existing tests passed; the two browser tests initially skipped
because Chrome was not on PATH. An explicit replay with installed Chrome then failed
at browser launch: macOS denied the process's required services. This predates the
change. The affected new flows were checked in the Codex browser; the acceptance
report records final local/CI evidence separately.

Tests are collected from `tests/` with `--rootdir=.` and `PYTHONPATH=..` so pytest
does not traverse the private repository `.env`. No credential-file access is needed.

The user's later explicit instruction superseded the coordinator workflow's
per-gate development pause: continue all development and merge each in-scope change
after tests, CI and independent review pass. Routine engineering choices use the
recommended option consistent with the specification. This authorization does not
fabricate manual comparisons, scientific validation, or runtime athlete approvals.
Unverified outputs must not become downstream coaching authority merely because
their software is merged.

## Provider-mode software — issue #28

Supported provider orchestration adds persisted mode revisions, explicit attempt
outcomes, source/capability/coverage UI and API, and a loopback configuration CLI.
Garmin/FIT imports continue through G1 canonical identities and immutable source
versions; modes never remove saved actuals. Empty relevant data, outage, offline,
authorization, forbidden, rate-limit and unsupported response states remain
distinct. Fallback records its cause and the unavailable secondary branch.
See the [ten-item provider acceptance report](provider-modes-acceptance.md) for
synthetic contracts, duplicate/correction evidence, API/CLI/UI checks and limits.

**Live persistent Strava analytics remains EXTERNALLY BLOCKED by #33.** Official
terms effective 1 June 2026, verified 25 November 2026, conflict with the requested
combined analytical archive. #28 denies that branch with `POLICY_BLOCKED` before
fetch or raw persistence. Strava-only analytics is unavailable; Both retains
supported Garmin output with the limitation; Garmin-primary fallback exposes the
block. Synthetic eligible-secondary decisions are not live-mode verification.
The original full four-mode requirement remains visible and unfulfilled in part.

#33 does not block G2–G6 or planner software: G6 consumes supported ingress and
explicit unavailable states. A23/M08 downstream planner acceptance, manual
Garmin comparisons and prospective scientific evidence remain separate. No
provider policy or runtime athlete approval is waived by software merge.

The provider branch incorporates merged contextual-input main `e7b05cd` and
preserves both schema sets, navigation entries and runtime forms. Integration
checks passed 368 local tests (six browser replays require final CI) and a fresh
Chrome source/context save-and-return walkthrough retained exact context decimals.
An independent-review correction retains live provider-attempt ownership until
the outer result commits, preventing false interrupted pages after Garmin ends.
Barrier, worker-failure and fresh-process regressions preserve read-only GETs and
genuine interruption recovery; the corrected local suite passes 371 tests with
six browser skips pending final-head CI.

## Optional contextual inputs — issue #29

The independent ingestion prerequisite for G5 now has additive append-only wellness,
versioned post-run/pre-week feedback, strength and explicit coverage records. JSON/CSV
imports, entry/correction forms, CLI, event feed and versioned scale/policy controls
retain raw source bytes, exact decimal units, missingness and separate event/known-at
times. Activity donor redirects and canonical source reclassification do not erase
feedback targets. S&C is isolated from running totals; pain/illness reports only emit
attention signals. See [the contract](context-inputs.md) and
[ten-item software acceptance record](context-ingestion-acceptance.md).

PR #35's initial CI passed all 328 tests including five browser flows. Independent
review found browser decimal rounding and two malformed-input 500 paths. Targeted
regressions reproduced them; the fixes pass 336 local tests with five browser skips.
Latest-head CI and changed-diff approval are required before serialized merge.

This is ingestion software, not G5 recovery interpretation, G6 prospective validation,
or P5 approved recovery adaptation. Missing sources remain missing. Real Garmin
wellness mapping/manual comparison and physiological validation remain UNVERIFIED;
the generic owned-export/self-report schema does not claim a vendor-specific adapter.

## Weekly availability input — issue #38

The Context-linked calendar editor now records real London windows, explicit daily
session limits/doubles permission, unknown versus empty days/weeks and immutable
revisions. Original local inputs, offset/fold and resolved UTC bounds are retained;
spring gaps are rejected and autumn ambiguity requires an explicit choice.
Overlaps count once. Identical retries are idempotent and stale edits conflict.
Exact-version reads supply future P0/P4 without activating plans or approving targets.

The [ten-item acceptance record](weekly-availability.md) includes 34 passing focused
checks and two actual browser flows, including a precise-time note-only edit after
review exposed a native-input round-trip loss. The coordinator independently
verified the first immutable commit through HTTP against expected clock/union
results. Final integrated CI and independent review are required before merge.
This completes calendar input only; P0/P4 and their coaching/approval boundaries remain.

## Runner goal and training preferences — issue #46

1. Part 3 §3.2, Part B §§2, 3.2, 11 and 13 and Part C §9.3 define the inputs. The original goal remains 9,000 seconds on 14 March 2027 with an optional review on 7 February.
2. The runner settings page shows the goal source, separate preference state and both revision histories. An unentered preference has a distinct state from a zero daily limit or an explicitly empty constraint list.
3. An explicit runner action supplies the actor, reason, request ID and expected prior version. SQLite pins the original baseline with the first decision. Later revisions retain their original payload, source and UTC decision time.
4. Synthetic inputs cover duplicate and concurrent submissions, conflicting request IDs, stale revisions, subsecond cutoffs, both date boundaries, scoped constraints and a goal decision independent of a preference change.
5. The availability comparison reads the two selected revisions in one transaction. A larger general limit cannot add windows or increase a day’s declared session count. A smaller limit restricts that day. Missing days remain unknown.
6. API checks use current, cutoff and version URLs. The first runnable commit also passed an independent HTTP check on an older G0 database. Its saved activity, imports and sources survived the settings writes intact.
7. Real Chromium follows the main navigation, confirms an explicit time change, reads the original goal, edits preferences at mobile width and handles stale or invalid submissions. Untouched API-entered CRLF, Unicode and boundary whitespace survive a form edit.
8. The public replay tests read earlier versions after restart and on either side of a one-microsecond revision boundary. A one-second mutation in the goal save path failed the expected target assertion.
9. The settings record runner choices. Weekly prescriptions and forecast calculations belong to the consuming planner gates. Exercise choice and actual strength loading stay under runner control.
10. The issue pull request records the test run, independent review and CI result for its integrated head. These fixtures use synthetic runner decisions.

## Workout classification and effort evidence — issue #30

Separate planned, inferred and corrected labels now retain raw title/lap/step
evidence, immutable versions and event/known-at times. Editable completed-step
mappings preserve UNKNOWN for unsupported patterns. Existing G2 effort contexts
gain explicit maximality, rest/control and race verification evidence without
changing trace QC, extraction hashes or candidate IDs. Historical inputs remain
copyable; source changes and legacy identity limits stay visible. Strength remains
a separate modality with no running kilometres.

See [the contract](workout-provenance.md) and
[ten-part acceptance record](workout-provenance-acceptance.md). A synthetic database
created with the actual merged G2 source verifies retained rejection, saved
inspection, custom configuration and recent-boundary behavior after this upgrade.
Software conformance does not establish manual Garmin or scientific validation.
Final-head CI and independent review remain the merge gates.

## Editable workout templates — issue #50

1. Master Part B §7 and Part C §§6–7 define the input for APE-WK-01–04 and W2. Issues #22 and #23 own candidate selection and scheduling.
2. Workout labels links to a local template library. Every revision retains the declared purpose, role, independent tags, block order, runner and reason.
3. The form records integer metres per repetition, active recoveries, stationary rest, protected work and declared easy-volume bounds and splitting permission.
4. The W2 browser entry returned 27,000 m total, 6,000 m work and 21,000 m easy. An interval fixture keeps two 400 m repetitions distinct and counts a 150 m active recovery and 37.125 s stationary rest.
5. Exact-revision previews exercise a one-metre easy adjustment, a protected effort and invalid bounds. Storage tests cover duplicate retries, competing decisions across two running app processes and microsecond cutoffs.
6. The normal browser form stores long decimal pace bounds and preserves them through an unrelated edit. Each pace carries its supplied units, method and evidence. Missing support yields FEASIBILITY_UNCERTAIN.
7. Zone descriptions retain the declared method, band and calibration. A device band lacking calibration shows ZONE_UNVERIFIED.
8. The public library opens on a genuine synthetic G0 SQLite fixture. The coordinator independently verified W2, permitted adjustment and decimal duration through that layout. Activity, import, source and original FIT records retain their values.
9. Current and historical views expose exact JSON revisions. The Chromium checks cover keyboard entry, mobile layout, historical links, stale submissions and invalid bounds.
10. The tests establish deterministic arithmetic and source preservation. Template suitability and individual pace calibration depend on the runner's evidence. Final CI and independent review are recorded in the pull request.

## Fixed-session calendar feasibility — issue #53

Master Part B §8 and Part C §§2/7 supply H2 and APE-SCH-01/03. A read-only
consumer now places concrete workout revisions and their selected block metres
against an exact London calendar revision. The normal diagnostic retains source
window IDs, workout and daily-preference versions, occupied intervals and the
midweek cutoff. Source revisions and completed activities remain independently
readable. The three W2 sessions occupy 8,176, 7,500 and 8,400 seconds in the
5→3-day fixture, including 75.125 seconds of stationary rest.

The deterministic search tries distinct duration orders with the longest and
then session ID first, placing each at its earliest allowed instant. For a fixed
order, moving a session earlier within its start date preserves later room.
Moving it to an earlier start date also frees its original date’s allowance.
An exhaustive failure therefore covers every order. Equal-duration sessions
are interchangeable for this time check. Missing source facts or a search
cutoff can keep the result uncertain. If conservative placement fails, an
impossibility proof also has to survive any shorter supplied pace bounds and
the broadest remaining calendar allowed by unknown dates. Planning targets,
distance redistribution, warning decisions and activation are tracked in #23.

## Completed-run fueling evidence — issue #39

Optional source-linked practice, runner-entered strategy, GI tolerance and timestamped
notes reuse append-only context revisions/receipts/events. Original activity references
survive redirects and source reclassification. Status remains RESEARCH_PENDING; no
nutritional quantities, running metres, fitness/readiness scores or planning decisions
are generated. #25 retains planned-session integration and the remaining P6 criteria.

The coordinator's early G0-database comparison found a missing-canonical-table read
failure. A genuine G0-generated synthetic fixture reproduces it and verifies the
read-only fallback, entry, correction and replay; the G2 fixture verifies unchanged
saved effort state. See [the contract](fueling-inputs.md) and
[acceptance evidence](fueling-acceptance.md). Latest-head CI and independent review
remain required. Nutrition research and runner-specific tolerance validation remain open.

## Candidate estimator software — issue #27

G4 adds the achieved distance profile, separate Riegel source/target comparisons,
centered OLS CS/D′, residuals/R², source-activity overlap, all supported subsets,
three-versus-four-distance leave-one-out behavior and 56/84/112/168-day sensitivity.
Signed D′ and uncomputable diagnostics remain inspectable. Undefined scientific
cutoffs are editable immutable review policies; defaults remain UNKNOWN.

The Best efforts entry opens actual cutoff/configuration/source controls,
calculate/save and history. Saved non-PB G2 inspections can be selected. Each
saved evaluation copies observations, full source geometry/samples, versions,
QC, reviews, context/optional qualification and exclusions in one transaction.
Later labels/rejections/recomputations do not rewrite earlier evaluations.
Event cutoff, unknown retrospective knowledge cutoff and creation time remain
separate; these are event-time reconstructions, not prospective predictions.
See the [ten-item G4 acceptance record](g4-acceptance.md) for tests and API/UI proof.

G4 software awaits final independent review and CI in its focused PR. Human and
physiological validation remain **UNVERIFIED**, personal predictive validity
**UNTESTED**, and prescription authority false. No personal CS-to-marathon
regression, combined model or calibrated confidence interval is supplied.

## Source acquisition and identity history · issue #45

1. **Scope.** The G6 input now records source discovery, ownership and identity reviews on the existing Garmin/FIT paths. #32 owns the complete fitness snapshot and its prediction ledger.
2. **Storage.** Raw staging keeps its own receipt. Accepted membership and review decisions commit alongside canonical updates. Equivalent retries keep the first receipt and previous group revision.
3. **Clocks.** Reports distinguish claimed activity start, claimed acquisition, earliest supported source evidence and earliest supported ownership. Strict cutoff reads normalize explicit offsets to UTC microseconds.
4. **Legacy evidence.** Immutable canonical versions and selection events, recorded workload inventories, decoded source versions and sealed import reports support only the facts they contain. A coarse terminal clock becomes usable at its conservative upper bound or an earlier recorded inventory witness. Historical ownership can be UNKNOWN.
5. **Caller interface.** `source_history.read_in_db(db, knowledge_cutoff)` returns groups, acquisition receipts and review history in the caller's transaction. `canonical.load_version(db, version_id)` loads the retained payload and QC configuration independently of the current owner.
6. **Normal routes.** From an activity, open **Inspect source and identity history**. The page and its JSON link use the same cutoff. `GET /api/source-history` includes unassigned receipts. `GET /api/canonical/versions/{version_id}` loads an exact version.
7. **Fixtures.** Tests cover ordinary FIT, two equivalent device recordings, an explicitly merged donor, a pre-FIT schema, and the synthetic SQLite export produced at the merged G2 commit. The coordinator separately checked older local history through the normal API.
8. **Replay and recovery.** Checks cover cutoffs one microsecond apart, byte-equivalent responses after reimport and restart, an earlier claimed acquisition time, an interrupted ownership transaction and staging/retry without a second actual.
9. **Browser and integration.** Chromium exercises actual upload, activity navigation, keyboard cutoff editing, narrow-screen layout and the historical JSON link. The integrated app retains availability, fueling, workload and estimator routes.
10. **Acceptance boundary.** The focused pull request records exact-head CI and independent review. The ledger supplies software provenance. Manual source comparisons and prospective physiological or predictive validation have their own evidence requirements.

Review corrections for #45 cover an actual pre-#45 Garmin ZIP imported at `ba3ed18` and captured through the workload API. A partial inventory preserves its previously evidenced embedded FIT until a complete ownership decision supersedes it. New Garmin original and member bytes receive independent archive receipts before decoding and assignment. A rolled-back assignment preserves both receipts across retry, including damaged members and invalid containers.

## Contextual fitness software — issue #31

The Fitness profile combines supported all-time and recent observations, provisional G4 candidates, source-linked endurance, G3 workload, wellness/feedback/strength and six quality dimensions. T13 keeps running evidence available when sleep or HRV is missing. Editable descriptor versions can produce real matched-run medians, sustained segments and late blocks. Each saved state retains separate event, knowledge and creation times with raw references, original context and explained changes.

The first runnable version passed independent existing-input API checks. A later review of an old interval initially left a rejected observation visible during retrospective calculation. The corrected selector applies quality decisions known by K to the observed interval at T. Earlier K and saved results remain reproducible. The [ten-item acceptance record](g5-acceptance.md) describes scope, synthetic browser/API cases, lineage and prospective evidence still required by G6.


## Fitness snapshots and validation — issue #32

The G6 API and dashboard freeze eligible inputs, source/configuration selections, completed-run actuals, dated coverage and calibrated intensity. The scheduled update records explained changes, while a separate ledger appends frozen forecasts, observed benchmarks and identity exclusions. Replays and walk-forward reconstructions use explicit cutoffs. Prospective performance and physiological validity remain unestablished. The runner confirmed ten matching original-file and highlighted-trace reviews on 26 November 2026 for the project G0–G2 manual gate. This project-level result is distinct from per-source verification and predictive authority. See the [ten-item G6 acceptance report](g6-acceptance.md).

## Scoped readiness interpretation — issue #52

The G6 inspector now links to a read-only interpretation of a saved snapshot for
one target week or completed run. Five provisional states preserve subjective
reports separately from compatible G5 wellness streams and expose source versions,
T/K, observed days, MAD/epsilon and exclusions. Explicit immutable policies define
ordinary and concerning rating ranges, adverse direction, freshness and persistence.
Unspecified personal thresholds stay unknown. Applicable explicit pain or illness
takes priority; text is not guessed into a medical classification.

An early independent normal-HTTP check found that a current illness could otherwise
propagate to a distant week. The corrected target-relative lookback was retested:
a November 25 synthetic illness applies to its November 23 week and completed-run
scope, while the distant March 8 week is UNKNOWN. Exact targeted pre-week reports,
late corrections, immutable classification retries and old replay also passed.
The [ten-item readiness acceptance report](readiness-acceptance.md) records the
synthetic API and actual Chromium precision, keyboard and responsive checks.
This supplies interpretation for #21 and #24; it does not complete their decisions,
change distance or schedules, record athlete approval, or establish clinical validity.

## Planner foundation — issue #19

P0 consumes the real G6 artifact and exact goal/preferences/availability revisions. It validates temporal and source lineage, converts each precise distance half up once, reconciles by London start week and keeps known subtotal separate from uncertain history. Current-week coverage to the cutoff, full closed-week coverage and unstarted future weeks have separate meanings. Older frozen history is not truncated by the FM display window. Explicit immutable target proposals, approvals, acknowledgements and session revisions retain original targets, sources and prior decisions. No unscheduled or unvalidated plan becomes ACTIVE. The coordinator's first independent existing-input checks passed; final review and CI are recorded in the PR. See the [ten-item P0 acceptance report and P1 interface](p0-acceptance.md). P1 dose policy, P4 scheduling and scientific validation remain separate gates.

## Automatic input handling — issue #56

Existing P0 weeks now consume committed ingress and immutable calendar/settings
revisions through a restart-safe source/handling ledger. The normal 15-second
worker uses saved G6 inputs, preserves exact approved distance, original linked
sessions and approvals, and records material changes separately from no-ops.
Corrections can change current actual membership without rewriting old revisions.
Unrelated later weeks and new capture timestamps alone do not change a candidate.
Unknown census never becomes complete merely because the import finished.

The coordinator's first independent normal HTTP check passed on an existing
42-FIT synthetic corpus: a 1,234.50 m upload changed 28,001 to 29,236 completed
metres, leaving 50,764 of the approved 80,000; duplicate delivery, restart and old
replay preserved their exact results. An availability-only edit on a saved week
with no running history also pinned the new calendar and retained its target.
The author verified the production interval on an empty install still creates
neither a database nor a plan, and exercised API correction/retry/concurrency
plus actual Chromium source inspection and a lossless calendar note edit.

The read-only handling contract supplies later P4/P5/P6 consumers with frozen
inputs and an expected revision. It applies none of their policy and grants no
target approval, warning override, medical clearance or schedule activation.
See the [ten-item acceptance and integration contract](planner-refresh-acceptance.md)
for the full evidence; final independent review and CI remain recorded on the PR.

The merged P1 integration now proves that a new relevant report or prior-week
completeness evidence supersedes an unapproved baseline candidate, preserves the
old review/replay, rejects its stale approval and allows a fresh explicit review.
Approved targets remain fixed. Review regressions also cover source arrivals and
G6 publication between discovery and application: the final writer includes every
consumed source in the material handling. Re-delivered context citations alone
remain a no-op while their raw provenance stays retained.

Prior-run feedback, wellness baseline days and preceding strength exposures are
also retained conservatively as input evidence for a later planning week, without
inventing a coaching lookback or selecting a readiness policy. The cross-week
regressions verify pending-candidate supersession, old review/replay, stale
approval rejection and preservation of an already approved target. Exact weekly
report targets and truly later measurements remain scoped; repeated citations
remain provenance rather than material change.

## Starting-volume proposals — issue #20

P1 calculates a provisional median from at least three complete closed weeks in
the preceding four calendar weeks. It exposes excluded weeks, historical
consecutive three-week medians throughout frozen history, consistency, longest
runs and recovery context. Default alpha zero does not reclaim old capacity.
Exact decimal configuration, manual alternatives and the source evidence are
immutable. An insufficient review supplies no inferred number; a runner-entered
target needs its own reason and separate explicit approval. Rejection, stale
edits and retries preserve the target and event history. P0 continues to block
activation without a validated schedule.

The coordinator's first normal-HTTP checks matched an independent 42-FIT oracle,
including June history beyond the display limit and decimal values either side
of a half-up boundary. An isolated older-format history retained its missingness
and sources through explicit manual approval and replay. Only aggregate results
are recorded here. The [ten-item P1 acceptance report](p1-acceptance.md) covers
API, real browser precision and decision checks. Human acceptance of an actual
training dose and personal scientific validation remain open.

## Weekly progression — issue #21

P2 records exact, provisional policy revisions and frozen evidence for BUILD,
HOLD, PLANNED_EASIER, RECOVERY_REVIEW, TAPER and INSUFFICIENT. Completion uses the
latest eligible prescribed week; three complete weeks must occur within the
preceding four calendar weeks. BUILD requires ordinary readiness, policy/phase
support and concrete #53 placements covering the proposed metres, including the
declared gap from the last completed run. Unproven capacity or spacing holds for
review. No day-count shortcut or unconfigured physiological threshold is used.

An actual runner action grants only a specific policy and established approved
target lineage. Supported routine choices record APPLY_APPROVED_POLICY with that
grant; they never fabricate athlete approval. Baseline, deliberate easier or
recovery cuts, alternatives and warning/review decisions remain explicit.
Original/current targets, deduplicated actuals, remaining and overage stay
distinct. #56 input refresh preserves approved targets and supersedes stale
pending candidates. A differing destination-week target always needs explicit
replacement approval; HOLD retains the current target. Known superseding inputs
or pending G6 publication block routine application, while an identical recapture
does not. The v2 controller retains genuine v1/P0/P1 replay, and P4 activation
stays blocked.

Independent normal-HTTP checks matched W1 and the explicit policy lineage. A
separate completed-run spacing counterexample was corrected and independently
rerun successfully. The [ten-item P2 report](p2-acceptance.md) records API, exact
browser editing, concurrency, replay and CI/review requirements. Actual runner
acceptance of a policy or dose and personal coaching validity remain unverified.

## Workout candidates — issue #22

P3 reads the exact approved P0 revision and frozen G6 sources, then records
provisional long-run, quality and easy alternatives without changing the target
or activating a schedule. Explicit policy controls exact rational score terms,
normalization and duration pressure. Each proposed date carries its own G3 L30
census and uncertainty. Work/repetition/rest structure remains protected while
permitted easy blocks absorb individual metres. Calibrated intensity counts time,
not sessions, and unsupported zone translation remains unverified.

The first runnable source-to-candidate path passed an independent normal-HTTP
check against an existing synthetic FIT corpus, including score oracles,
all-session exposure warnings, date moves and immutable replay. The
[ten-item P3 acceptance report and scheduler contract](p3-acceptance.md) record
API/UI checks and the remaining P4 placement/activation and scientific boundaries.

## Exact-distance scheduling — issue #23

P4 preserves the approved target and completed actuals while allocating the exact
integer remainder. Protected quality work cannot absorb extra mileage. It reuses
the fixed calendar checker, and additionally validates its own selected dates,
fixed starts, daily starts and explicit running/quality/S&C spacing. A separate
fastest-supported-pace bound uses the free UTC union once; unknown pace and bounded
search failure cannot establish physical impossibility. Feasible incumbents survive
unproved soft ranking. Weights and missing policy are explicit.

Activation requires current material inputs, real feasibility and exact candidate
consent for warnings or primary-objective loss. #56's normal durable background
path records a fresh P3 evaluation before reallocation after material changes.
Previous prescriptions, source evidence, approvals, exact policy strings and replay
remain inspectable. Independent normal-HTTP W3 evidence matched 80,000 approved,
28,001 completed, 51,999 remaining and a proven capacity ≤35,000. A separate
five-to-three-day calendar edit retained all 80,000 metres through the real timer.
The [ten-item P4 acceptance record](p4-acceptance.md) details API, Chromium,
background ingress, retry and final CI/review gates. This is software evidence;
actual athlete approval and physiological/coaching validity remain unverified.

Final P4 review corrections retain the selected quality stimulus ahead of
disruption and require exact consent for a changed authored alternative; charge
rejected structural cores to the search budget; reject malformed approval weeks
before opening storage; and scope known strength by actual UTC intervals across
source timezones/week boundaries. Twelve focused regressions and the independent
3,564-case interval oracle passed. All 21 affected API/Chromium/background/retry
checks passed. Existing-input W2/W3, background/replay and exact approval/retry
checks also passed on corrected `3d7cd30`; final-head CI/review remain merge gates.

## Recovery and strength response — issue #24

P5 reuses the shared readiness interpretation and existing pre-week, post-run,
wellness and strength records. It records timing/structure/intensity attempts at
the unchanged approved target before an optional explained lower-target proposal.
Only exact current candidate consent changes the current target; original targets
and actuals remain distinct. New evidence invalidates stale consent, and an old
successful retry cannot overwrite a later pain/illness review. Persistent concern
and pain retain P4's activation block after target approval.

Planned strength has stable identities, actual availability, runner-owned loading
and separate completion links. Joint alternatives preserve running metres and
running-start limits. Heavy lower-body classification, proximity weight and the
provisional elapsed-UTC window are explicit; missing timing/classification keeps
review. A completion whose known or possible source-date UTC interval is wholly
outside the target week cannot remove its reservation; UTC-crossing intervals and
genuine missing-time uncertainty remain distinguished. Bounded
placement ranking is not a global optimum or physiological safety claim.

Independent normal-HTTP checks on an existing synthetic 42-FIT/80,000 m plan
confirmed a same-volume easy substitution, a separate pending 60,000 m proposal,
exact consent, stale/repeated decision behavior and unchanged historical replay.
Thursday/Sunday gym alternatives selected the lower-proximity fit, with an
explicit trade-off when only Sunday remained. Production background illness
entry, no-op delivery and restart preserved the 60,000 current/80,000 original
targets and caution. Actual Chromium checks cover precise unrelated edits,
keyboard consent, mobile/desktop widths and read-only history. The
[ten-item P5 acceptance record](p5-acceptance.md) maps the normative fixtures and
API contract. Final-head review and CI remain merge gates; actual athlete consent,
personal scientific validity and recovery benefit remain unverified.

## Taper, fueling and goal evidence — issue #25

P6 freezes an explicit qualification policy and the last three eligible approved,
substantially completed BUILD weeks before calculating the median and exact
two/three-week reduction curve. Missing completion policy or reliable reference
keeps review. Separate exact consent changes a target under TAPER; subsequent
calendar handling protects that approved target. Existing P5 cached BUILD policy
cannot overwrite the taper phase, and the normal P4/P5 continuation cannot erase
its own pending taper. W4 retains 48,000 m after a three-to-two-day edit, or reports
a conflict. The separate nominal marathon and explicitly linked race actual are
excluded from training accounting while canonical totals and old replay remain.

Optional planned fueling reuses #39 actual reports through exact week/session,
prescription and actual-source links. Future reports are withheld and distinct
report families remain uncertain; no current alias establishes historical identity.
No nutritional doses, attendance or negative readiness scores are invented.
The goal-evidence view retains the original 9,000-second goal and immutable
explicit revisions. It separates PBs, estimates and factual workload; current
forecasts remain FORECAST_UNAVAILABLE/EXPERIMENTAL and NOT_VALIDATED, with no odds.

Unique due sources in #56 retain scheduled date and discovery time. A real
15-second timer check consumed the Sunday goal checkpoint without new ingress,
new plans or a refresh POST. Due-only/no-op handling, absent target weeks,
rollback, retry and restart do not create duplicate consent or change the goal.
Independent normal-HTTP checks on an existing synthetic 42-FIT/P5 database
preserved 28 old decisions and replay; a separate explicit historical reference
produced median 49,000 m and 36,800/29,400/24,500 m targets. Existing P5 race-week
calendar/timer/restart handling retained 24,500 current/80,000 original metres.
The [ten-item P6 acceptance record](p6-acceptance.md) maps normative fixtures,
API/Chromium evidence and remaining limits. Final-head review and CI remain merge
gates; athlete acceptance, personal prediction validity, nutritional research and
causal coaching benefit remain unverified.

Independent P6 review identified a later-week authority gap despite the first
PR head's 1,002 passing CI tests. Calculation v2 now checks all proposed weeks'
source authority and readiness, binds their current warning IDs to consent and
shows selected/current weekly evidence. Public March 1/March 8 pain-correction
regressions reject stale snapshots and require the current warning. A negative
control reproduces the original stale approval. Explicit legacy calculation
dispatch preserves genuine v1 replay; an isolated normal-HTTP upgrade preserved
and replayed 68 saved decisions and the 24,500/80,000 m target distinction. Old
pending v1 consent requires a fresh review, while successful old retries remain
receipt-only. Corrected-commit review and CI are still merge gates.
