# P2 weekly progression, policy approval and target accounting

1. **Authority and scope.** Issue #21 implements Master v1.0 Part B §§5.2–5.3, Part C §4 and Appendix A; APE-VOL-02/03, LOCK-05/06, A04–A06, M05–M07 and W1. Source DOCX SHA-256: `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`. It consumes merged P0/P1, snapshot-based readiness #52, calendar feasibility #53 and automatic input refresh #56. It does not activate a schedule or implement P3/P4/P5/P6.
2. **Policy and exact arithmetic.** Immutable policies expose effective dates, completion fraction, relative/absolute increase caps, optional block target, explicit spacing, held/easier dates, easier reference/fraction and permission to use automatic BUILD. Defaults 0.90, 0.05 and 5,000 m are provisional choices, not validated safety thresholds. Fractions retain their exact decimal strings; Fraction arithmetic avoids context precision loss. Round the increase half up to 100 m, then add the exact approved target: 50,001 + 2,500 = 52,501 m. Easier weeks require both an explicit reference and reduction fraction; the entire easier target rounds half up to 100 m. A block ceiling below the source target cannot silently reduce it.
3. **Evidence and modes.** BUILD requires three complete closed START-accounted weeks among the preceding four calendar weeks, completion of the latest eligible prescribed week at the configured threshold, ordinary frozen readiness, no relevant unresolved distance/timing discrepancy, the explicit phase, policy dates and demonstrated future capacity/spacing. A newer incomplete prescribed week supplies the current target but cannot supply the completion ratio. Missing or conflicting readiness gives HOLD; pain/illness or persistent concern gives RECOVERY_REVIEW. Coverage/source insufficiency remains INSUFFICIENT. PLANNED_EASIER is an intentional separate target decision. TAPER is held for its later explicit policy. Old history does not backfill the four-week gate.
4. **Concrete capacity and spacing.** The #53 checker places exact saved workout revisions and permitted block distances in the selected calendar/preferences, using supported duration bounds and non-overlap. Its fixed total must equal the proposed BUILD metres. The record retains placements, source revisions, search status and assumptions. Spacing uses elapsed UTC from the latest frozen completed END to the first proposed START and between subsequent placements, against an explicitly configured minimum. Missing configuration, missing pace, no/partial placement, failed search or insufficient windows cannot authorize an increase. This is a reproducible sufficient witness, not a physiological guarantee or a complete spacing optimizer: failure of the selected witness returns HOLD/REVIEW rather than claiming no possible alternative exists. Full distribution and activation still require P4.
5. **Actual approval authority.** An initial baseline always uses P1 and explicit approval. An explicit `APPROVE_PROGRESSION_POLICY` grant records the exact current policy version, current approved source revision, original approval root, source approvals, actor, time and scope. Only a current applicable grant for that lineage plus every BUILD gate permits `APPLY_APPROVED_POLICY`. That ledger action identifies the real grant; the application never sends `confirm: true` as a pretend runner or fabricates `APPROVE_TARGET`. A new policy revision disables automatic use of its predecessor. The destination week’s current approved target and latest approval are frozen too: any differing replacement, upward or downward, requires a new explicit target decision. HOLD retains that current target, and the hold alternative offers it rather than the preceding week’s prescription. Manual alternatives, review requests, easier/recovery cuts, warning overrides and choices outside the supported routine path remain pending explicit target approval. Public planner requests cannot create the internal policy-application action. Policy grants never authorize activation.
6. **Accounting, replay and transactions.** Original/current approved metres, completed metres, remaining and overage remain distinct. Synthetic 80,000 approved with a duplicated 85,000 m FIT records 85,000 once, zero remaining and 5,000 overage; the snapshot and earlier target remain unchanged. Schedule-only and #56 relevant-input refresh preserve approvals, target lineage and approved distances; relevant changes invalidate pending candidates. Policy/grant/progression requests are immutable and idempotent, with expected versions and changed-key/stale conflicts. Proposal and P0 event writes share one SQLite transaction. An injected storage failure rolls both back and permits the same-key retry. Frozen new decisions and genuine pre-P2 P0/P1 decisions replay identically. New P2 decisions use `weekly-progression-v2`; genuine v1 artifacts remain readable and replay their original frozen behavior. Two real Uvicorn processes prove identical-key replay, one winning competing edit and persistence after restart.
7. **Public API and negative controls.** `tests/test_progression.py` covers W1 50,000 approved / 49,000 completed → 52,500 only with demonstrated gates; exact 0.90 versus just below, half-up boundaries beyond ordinary float precision, the absolute cap, exact non-rounded starting metres, insufficient weeks, missing/mixed/pain readiness, phases, missing pace/calendar, latest eligible completion, distance disagreement, overage, strict confirmation, absent initial authority, stale policy/source/review versions, rollback, repeat events and refresh integration. An in-memory negative control replaces `min` with `max` for the cap: the public W1 assertion fails (HOLD rather than BUILD), while the actual code passes.
8. **Real browser proof.** `tests/test_progression_browser.py` runs real Chromium against Uvicorn with imported synthetic FITs. Planner → Weekly progression exposes target accounting, gates, alternatives, concrete placements, readiness sources, exact policy editing, explicit grant, rejection and target approval. An API-seeded `0.050000000000000000000000000001` survives an unrelated policy note edit; the earlier policy and review remain identical/replayable. Saved session doses survive a note edit; add/remove controls and keyboard submission work. A second Chromium regression preserves untouched policy names/notes and review/manual reasons including leading LF and CRLF on unrelated numeric edits. Runner inputs retain their exact selected versions unless current inputs are explicitly chosen. Forms are ready on render, and each save waits for the specific committed revision. Desktop 1280 and mobile 375 widths have no horizontal overflow. A Linux CI failure exposed intrinsic flex sizing in the capacity-workout wrapper; constrained content widths fix it without hiding overflow, and a wider monospace font reproduces the original 461-pixel overflow and verifies the correction at 375 pixels. Deliberate 422/409 failures are visible and preserve current state; unexpected console/request failures fail the test.
9. **Independent source checks and limitations.** On the first runnable immutable commit, the coordinator used normal HTTP with an independently prepared 42-FIT corpus: the 49/50 completion ratio, 50,000 HOLD without supported readiness, seven concrete 7,500 m sessions and supported readiness yielding 52,500, explicit policy grant, correct policy application and genuine old replay all passed. A separate last-run boundary exposed the first implementation's missing completed-run gap. On the corrected checkpoint, 69,600 seconds versus an 82,800-second declared minimum gives HOLD/spacing false/no automatic grant; the existing 52,500 target remains unchanged pending review. Independent review also exposed destination-target override and stale-readiness authority defects. Public regressions failed before both fixes. Real HTTP now rejects routine application from an old ordinary snapshot after a newer pain report, with both an unapproved destination and an already applied same-value target; harmless identical recaptures still work. Unpublished committed input events hold routine decisions. The current-input comparison reuses #56’s versioned material projection and freezes source hashes, revisions and readiness, without an arbitrary capture-age threshold. Only aggregates are recorded here. Later-knowledge reconstruction is labelled and is not a prospective historical recommendation. Runtime acceptance of a real policy/dose and scientific validation of coaching effectiveness remain **UNVERIFIED**. Missing evidence is not medical clearance.
10. **Delivery gates.** Local proof passes 40 progression API cases and two actual Chromium workflows on Python 3.14, plus 53 original adjacent regressions and focused integration with merged P3. `git diff --check` also passes. The full lifecycle test remains in CI; its integration behavior is also covered by the new progression refresh cases. Full GitHub CI and a fresh independent review must pass on the ready PR's final head. The coordinator owns review/merge. This report does not predeclare a pending CI check, athlete approval or later P4 feasibility as passed.

## Public contract

`POST /api/progression/policies/{key}` saves a new policy revision:

```json
{
  "request_id": "policy-1",
  "expected_revision": null,
  "actor": "Runner",
  "reason": "Choose my provisional routine policy",
  "name": "My build policy",
  "config": {
    "effective_from_week": "2026-11-30",
    "completion_gate": "0.90",
    "step_relative": "0.05",
    "step_absolute_m": 5000,
    "minimum_session_spacing_s": null,
    "auto_build": false
  }
}
```

The example intentionally leaves spacing unconfigured and automation off. Optional
`effective_through_week`, `block_target_m`, `easier_fraction`, `easier_reference_m`,
`easier_weeks` and `held_weeks` are explicit policy fields. Dates must be Mondays.
Use decimal strings for exact fractions; whole metres are strict JSON integers.
GET the same route for current/previous versions and grants. An exact policy is
available at `GET /api/progression/policy-versions/{version_id}`.

`POST /api/progression/policies/{key}/approval` requires `request_id`,
`expected_revision` (the exact current policy ID), `source_week`,
`source_revision` (its exact current approved P0 revision), `actor`, `reason` and
JSON boolean `confirm: true`. This is a separate explicit runner action.

`POST /api/progression/weeks/{Monday}/proposals` requires `request_id`,
`expected_revision` (current P0 revision or null), `expected_progression`
(current P2 review or null), `snapshot_id`, `policy_version`, `actor` and `reason`.
Supply `expected_source_revision` to reject a changed source prescription. New decisions also freeze the current destination approval and compare the selected evidence with the latest complete G6 publication and current runner inputs. Pending publication or materially superseded evidence cannot authorize automatic application; the saved older review remains inspectable and replayable.
`readiness_policy_version` selects an existing #52 configuration; the default
unconfigured readiness cannot enable BUILD. `phase` defaults to BUILD.
`goal_version`, `preferences_version` and `availability_version` can pin exact
runner inputs; omitted/null values resolve current saved inputs once.

`sessions` is an array of `{session_id, template_id, template_version_id,
distances_m}` accepted by #53. `distances_m` is an optional block-ID to exact
whole-metres mapping; protected work cannot be resized. These sessions prove
capacity only and are never activated by P2. Optional `manual_target_m` and
`manual_target_reason` must be supplied together. `review_reason` forces an
explicit decision; `note` preserves unrelated runner notes.

The response has `record` and `replayed`. The record includes result/gates,
exact policy, source revisions, snapshot ID, candidate ID and resulting P0
revision. `GET /api/progression/weeks/{Monday}` returns the current review,
versions, source approved target and current plan. Append `/versions/{id}` or
`/versions/{id}/replay` for immutable reads and frozen replay. Reads never create
a plan, policy or review. Candidate `APPROVE_TARGET`/`REJECT_TARGET` use existing
P0 events with exact candidate/revision and explicit confirmation.

## Issue acceptance mapping

| Criterion from #21 | Evidence |
|---|---|
| “Support BUILD, HOLD, PLANNED_EASIER, RECOVERY_REVIEW, TAPER and INSUFFICIENT.” | Public mode matrix and configured easier-week fixture |
| “At least three complete weeks among the preceding four calendar weeks.” | Three eligible/one unknown W1 fixture; two eligible remains INSUFFICIENT |
| “Completion of the latest eligible prescribed week at or above the provisional 0.90 ratio.” | Exact threshold tests and newer-open-week regression |
| “Supported readiness, future feasibility and an appropriate phase.” | Frozen #52 classification, #53 exact placements/pace, declared spacing, policy/phase matrix |
| “Unknown or mixed readiness never authorizes an increase.” | Missing/mixed/pain fixtures retain 50,000 and no policy application |
| “Apply the easier-week formula only when its policy is explicitly configured.” | Missing policy holds; configured 20% of 50,000 yields 40,000 pending explicit approval |
| “Distinguish a deliberate dose change from a schedule-only event.” | Easier/recovery cause codes and schedule refresh preserve the approved target |
| “Never rewrite actuals or prescribe negative future mileage.” | 85,000 deduplicated actuals versus 80,000 target; immutable source, zero remaining, 5,000 overage |
| “Routine generation under an approved policy is automatic only when all conditions are demonstrated.” | No-grant pending versus real explicit grant/application, superseded grant, public forgery rejection and gate failures |
| “The UI must expose reasons, evidence, configuration, missingness, alternatives, target version and relevant controls.” | Real Chromium evidence/decision/precision/error/responsive/keyboard flow |
| “Test thresholds, rounding, missing readiness, insufficient history, overage, immutable completed records, repeated events, stale versions and absence of implicit approval.” | API/Chromium cases, transaction rollback, two-process races, restart and replay |
| “P2 may propose or approve distance targets, but plan activation must await P4 feasibility.” | Every pending/explicit/automatic target test retains BLOCKED activation; no P2 activation route |
