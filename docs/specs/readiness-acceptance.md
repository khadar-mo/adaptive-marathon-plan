# Scoped readiness — issue #52

## Acceptance evidence

1. **Authority and boundary.** Master v1.0 Part B §9 and C §§8.1–8.2 govern this interpretation. A05/A15–A16 and M06/M23–M25 apply only to its evidence states. #21 owns progression; #24 owns restructuring, approved reductions and S&C; #19 owns using a snapshot for a plan. No readiness route writes a target, schedule, approval or fitness source. The source DOCX SHA-256 remains `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`.
2. **Runner-facing result.** “From a saved G6 FitnessSnapshot and the relevant runner/week or completed-run scope, show the applicable readiness state and the observations that explain it.” “Provide a read-only API and a reachable inspection view.” `readiness.py` reads the saved G6 input/result bundle; `readiness_web.py` exposes the API and the link from `/validation`. `test_readiness_browser.py` enters an actual pre-week report, creates its snapshot and follows that link. Direct API tests exercise both week and completed-run scope.
3. **Five states.** “The five states are ORDINARY, MIXED, PERSISTENT_CONCERN, PAIN_OR_ILLNESS_REVIEW and UNKNOWN.” Empty or unconfigured evidence is UNKNOWN. Explicit ordinary ranges can produce ORDINARY. A single concerning compatible signal or contradictory supplied signals produces MIXED. Repeated compatible fatigue/soreness reports or configured sustained adverse daily deviations produce PERSISTENT_CONCERN. Applicable explicit pain, illness or worsening-symptom flags take priority. `test_readiness.py`, `test_readiness_scope.py` and `test_readiness_wellness.py` verify all five through existing context/snapshot entry points. Unclassified symptom text remains visible and prevents an ordinary interpretation; it is not interpreted by keyword guessing.
4. **Scope and clocks.** “A past resolved report or a check-in targeting a different week must not automatically classify all future weeks as ill or recovered.” “Show the report time, target, and any explicit lookback or provenance rule used.” An explicit pre-week report matches its Monday target, independently of the report time. Post-run evidence matches frozen completed identities within the configured target-relative lookback. The reference is T clamped into the target week, or the selected run’s finish. A future week therefore uses its Monday, not today. Report freshness applies at T; wellness freshness applies at T and at the target reference date. A newer measurement outside a historical target stays excluded with its frozen evidence. `test_current_postrun_illness_does_not_classify_distant_or_historical_week` and `test_minimum_days_units_freshness_and_target_relevance` check these boundaries. No later current redirect or context correction is read into an old snapshot.
5. **Explicit policy and G5 reuse.** “Reuse dated G5 streams and their observed-days/MAD/epsilon rules.” “Relevant thresholds, adverse direction, compatible symptom scales, and persistence or freshness choices must be explicit, versioned, and editable where needed.” A policy stores actor, reason, server known-at time, original raw hash, exact-decimal ranges and named immutable scale definitions. A wellness rule matches the entire G5 stream, including source, unit, method, calibration, origin, interpretation, timezone and aggregation policy. It must use G5’s configured adverse direction. Historical daily descriptors reuse frozen rows and G5’s algorithm/configuration; unavailable recorded code yields an explicit unknown reason. The baseline excludes the assessment day. The independent synthetic fixture has 14 prior values of 48, MAD 0, epsilon 0.125 and current 49.000000000000000000001: the exact descriptive deviation is 8.000000000000000000008. The separate normal runner report makes this MIXED under the supplied synthetic policy. Those fixture numbers are not recommendations.
6. **Persistence and missingness.** “The two-consecutive-reports example is provisional and runner-relative.” “Show device and athlete reports separately.” “An absent check-in is not a positive readiness observation.” Two is the provisional default count, but no personal concern range or run lookback is supplied by default. Persistence requires one compatible source report for each of the last N distinct completed runs; missing or ambiguous reports break the proof. Daily persistence needs an explicit number of consecutive calendar days, and a missing day breaks it. Tests cover 13 versus 14 baseline days, missing current days, stale reports, incompatible units/scales/directions and partial-day uncertainty. The output retains excluded reports, unlinked feedback, unconfigured streams and uncertain date-only evidence. No observation timestamp or whole-day completeness is invented.
7. **Frozen revisions and restart.** “Cover unknown scales, missing/stale/future/late-corrected evidence, replay of the old snapshot and policy, and persistence across restart.” `test_readiness_scope.py` proves future report exclusion, backdated corrections becoming known later, exact K replay and frozen donor identity after merging sources. `test_readiness_policy.py` proves immutable policy conflicts, identical save retries, old policy replay and a real application lifespan restart. A policy registered after the snapshot’s K is labelled LATER_POLICY_REANALYSIS. The built-in unconfigured policy has no invented historical receipt. GET inspection leaves SQLite bytes unchanged. A saved classification is an additional immutable artifact with its own creation time and code identity, not a rewrite of G6.
8. **Independent first-run comparison.** “The first runnable version should be checked against an independently expected result.” The coordinator exercised an immutable copy of the first working commit through real Uvicorn HTTP. Targeted pre-week pain, later correction, unrelated target, immutable interpretation retry and later-policy provenance passed. That check found an overly broad future-week lookback. On corrected commit `c498afcf72741c70e9f68dafb6de26097336ef2e`, the independently expected November 25 synthetic illness applied to week November 23 and the completed run, while distant March 8 returned UNKNOWN. The original targeted reports and record replay stayed correct. The automated public-route regression preserves that case. This check uses synthetic data only.
9. **Browser and precise edits.** “Use synthetic data for GitHub and include working API/UI proof, an independent review and the normal acceptance report.” The real Chromium replay navigates existing context entry and G6 capture, inspects readiness, then sends an unquoted JSON threshold of `1.123456789012345678901234567890` through the production policy form. It opens that existing policy, changes unrelated metadata, saves another immutable version and checks both exact stored values. Editing is available immediately from server-rendered data; there is no asynchronous initialization that can erase input. The test waits for the specific new selected version, checks the preserved runner rating, follows the corresponding JSON route, saves a classification and replays it. It checks keyboard operation, 1280/390 px widths, no document overflow and no browser/console/request errors; it writes desktop/mobile screenshots to its temporary evidence directory.
10. **Checks and limits.** Run `PYTHONPATH=. .venv/bin/python -m pytest tests/test_readiness*.py -q` with Chromium on PATH, and the repository’s full `python -m pytest tests -q` check. Focused API coverage includes malformed bodies, invalid/overlapping/out-of-scale thresholds, duplicate policy names, integer bounds, unsupported targets and blocked foreign-origin writes. On 6 December, the integrated readiness/calendar API checks passed 53 cases and all four actual Chromium checks passed after restoring the expired temporary launcher. Removing the target clamp made the distant-week regression fail with PAIN_OR_ILLNESS_REVIEW instead of UNKNOWN. Replacing raw browser config submission with JSON parse/stringify made the precision regression fail with `1.1234567890123457` instead of the supplied 30-decimal value. Both production fixes were restored byte-for-byte. The PR records the integrated head, full-suite result, current CI and independent review. “Never derive a medical clearance or injury probability.” Clinical validity and runner-specific thresholds remain unestablished; ORDINARY grants no distance increase or exercise clearance. Recording an interpretation does not constitute athlete approval.

## Public contract

| Operation | Route |
|---|---|
| Inspect one frozen snapshot | `GET /api/snapshots/{id}/readiness?week=2026-10-26&policy_version=runner-v1` |
| Inspect one frozen completed run | Same route with `activity_id=1` instead of `week` |
| List or register immutable policies | `GET` / `POST /api/readiness/policies` |
| Save an immutable interpretation | `POST /api/readiness/records` |
| Read or replay that interpretation | `GET /api/readiness/records/{id}` and `/{id}/replay` |
| Inspect and edit a policy copy | `/readiness?snapshot_id={id}&week=2026-10-26&policy_version=runner-v1` |
| Read an already saved artifact | `/readiness/records/{id}` |

Callers must choose exactly one Monday week or completed activity ID. The default
policy is `readiness-unconfigured-v1`. The JSON result includes `state`, `reason`,
`scope`, the frozen snapshot/input hash, T/K, policy and timing, separate runner and
wellness evidence, persistence proof, missingness and limitations. `review_required`
summarizes the interpretation only; it is not a plan decision or authorization.

For completed-run scope, ORDINARY additionally requires applicable observed
feedback for that selected run. An earlier ordinary report or included pre-week
report cannot fill its absence. Missingness distinguishes ABSENT from an explicit
missing report and retains the supplied reason. Earlier concerns remain relevant
under the explicit lookback. Independent review found this absence boundary; the
public-route regression compares absent, explicit-missing and later supplied
check-ins without changing the earlier frozen result.

Register a policy using `{"version":"runner-v1","actor":"Runner","reason":"Recorded basis","config":{...}}`.
The default configuration is inspectable in `/api/readiness/policies`. Its choices are:

| Field | Explicit meaning |
|---|---|
| `ordinary_basis` | `UNSPECIFIED`, `SUBJECTIVE_WITH_LIMITATIONS`, or `SUBJECTIVE_AND_WELLNESS`; only the latter two can establish ORDINARY |
| `report_max_age_days` | Optional report freshness at T; without it numeric reports remain UNKNOWN |
| `post_run_lookback_days` | Optional completed-run lookback ending at the displayed target reference; no implicit weekly carry-forward |
| `include_preweek_for_run` | Whether a run’s start-week pre-week report also applies to the run; default false. It does not replace the selected run’s own check-in for ORDINARY |
| `wellness_max_age_days` | Optional maximum local-calendar age both at T and the target reference; absence leaves wellness interpretation UNKNOWN |
| `consecutive_report_count` | Provisional repeated fatigue/soreness count, default two |
| `consecutive_wellness_days` | Optional explicit count for sustained compatible adverse daily values |
| `subjective_rules` | IDs, kind/source/field, immutable scale version, ordinary/concern inclusive ranges and required-rating flags |
| `wellness_rules` | IDs, full compatible G5 stream, adverse direction and positive z threshold, optional absolute ordinary band |

Copy the full `stream` object from the saved snapshot’s G5 wellness entry. No scale
conversion, source merging or threshold is inferred. Numeric values can be quoted
or unquoted JSON decimal literals; browser submission preserves their lexemes and
the server keeps exact decimal text. A new version name is required for edits.

Save a classification with
`{"snapshot_id":"<64-character hash>","policy_version":"runner-v1","scope":{"week":"2026-10-26"}}`.
An identical retry returns the original artifact and creation time. Old GET results
read stored artifacts; replay recomputes only with the recorded code identity and
otherwise returns `REQUIRES_RECORDED_CODE`. Registering a later policy never changes
the original G6 snapshot or any previous policy/classification.
