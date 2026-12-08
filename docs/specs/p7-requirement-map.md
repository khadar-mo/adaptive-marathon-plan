# P7 integrated requirement map

Authority: Developer Master Implementation Specification v1.0, SHA-256 `8562073c94131ff70e6848a507d8655e399bd00d42d6c6910d6f41da20ad8d87`. The scenario and expected-result columns below preserve the normative A/M matrix wording. These are deterministic software checks; personal physiology, predictive validity and causal benefit remain unvalidated.

The joined P7 tests exercise raw FIT ingress, canonical/source correction, effort/workload/G6 production, baseline/target approval, P3 choices, P4 allocation and acknowledgement, normal #56 reallocation, explicit session outcomes, closeout corrections and joined replay. The earlier modules' named cases supply the wider policy matrix. Full CI runs them together.

## Part B acceptance matrix

| ID | Scenario | Required result | Executable proof |
|---|---|---|---|
| A01 | Recent and historical training available; no approved baseline | Generate provisional starting distance with input provenance; require approval. | [test_baseline.py](../../tests/test_baseline.py)::test_w1_old_june_history_no_default_jump_and_explicit_approval |
| A02 | Incomplete Garmin import; missing weeks | Do not treat missing activities as rest or low capacity; label uncertainty. | [test_baseline.py](../../tests/test_baseline.py)::test_three_of_four_complete_no_backfill_and_manual_insufficient_path |
| A03 | Goal is 2:30; present capability is below goal-pace requirements | Prescribe from supported current effort, preserve stated goal and show trajectory gap. | [test_goal_forecast.py](../../tests/test_goal_forecast.py)::test_exact_gap_sign_only_after_personal_predictor_qualification |
| A04 | Completed and recovery evidence support ongoing training | Consider increasing following week; store proposed increment and reasons. | [test_progression.py](../../tests/test_progression.py)::test_w1_pending_without_policy_grant_then_routine_application_and_replay |
| A05 | Mixed completion/recovery evidence | Hold/review; do not force a calendar-based mileage increase. | [test_progression.py](../../tests/test_progression.py)::test_missing_mixed_threshold_phase_and_capacity_never_auto_increase |
| A06 | Planned easier week entered into block | Explicitly label deliberate new lower target, separate from scheduling. | [test_progression.py](../../tests/test_progression.py)::test_planned_easier_is_deliberate_and_explicit_and_schedule_refresh_preserves_it |
| A07 | Long-run candidates with different history and time-on-feet | Expose absolute km, duration, weekly share and prior max for selected run. | [test_workout_candidates.py](../../tests/test_workout_candidates.py)::test_normal_fit_to_w2_candidates_exact_scores_and_replay |
| A08 | 30-day session max exists and next session >10% longer | Show raw distances/ratio and P05-derived warning; do not label injury probability. | [test_p7_integration.py](../../tests/test_p7_integration.py)::test_scheduler_spikes_are_counted_in_audit |
| A09 | No positive 30-day max | Report NOT_CALCULABLE; do not show safe or zero risk. | [test_workout_candidates.py](../../tests/test_workout_candidates.py)::test_time_conflict_preserves_target_and_zero_denominator_is_not_clearance |
| A10 | Five days become three; active target 80 km | Preserve 80 km target; attempt feasible session allocation and display concentration concerns. | [test_p7_worked.py](../../tests/test_p7_worked.py)::test_w2_five_to_three_then_w3_28000_actual_52000_remaining_35000_capacity |
| A11 | 3-day time windows cannot fit remaining target | Return CONFLICT with 80 km target intact; alternatives and no silent reduction. | [test_scheduling.py](../../tests/test_scheduling.py)::test_frozen_exact_bound_budget_and_determinism |
| A12 | Partial week with recorded 28 km already completed | Replan remaining target from approved weekly distance minus valid completed distance; no double count. | [test_planner.py](../../tests/test_planner.py)::test_real_g6_fractional_fit_target_approval_and_frozen_history |
| A13 | Quality workout plus long-run competing for limited slots | Long-run and primary quality objectives prioritised; second quality may move/change with explanation. | [test_scheduling_review.py](../../tests/test_scheduling_review.py)::test_original_quality_work_precedes_disruption_and_easy_residual |
| A14 | HR unavailable or uncalibrated | No fabricated zone values; show provisional pace/RPE method and uncertainty. | [test_workout_candidates.py](../../tests/test_workout_candidates.py)::test_calibrated_time_distribution_and_unmapped_five_zone_remain_distinct |
| A15 | Bad sleep metric but normal subjective feedback | Describe evidence disagreement; no automatic clinical classification. | [test_readiness.py](../../tests/test_readiness.py)::test_frozen_g5_baseline_and_contradictory_device_report |
| A16 | Persistent fatigue reported, no injury | Try session restructuring first; proposed distance reduction is PENDING_APPROVAL. | [test_recovery.py](../../tests/test_recovery.py)::test_persistent_same_volume_first_separate_reduction_approval_and_replay |
| A17 | S&C lower-body load before important long run | Flag possible interference and propose alternate slot or recorded rationale. | [test_recovery.py](../../tests/test_recovery.py)::test_heavy_strength_alternative_joint_feasibility_exact_weight_and_zero_metres |
| A18 | Two-week taper begins | Deliberate prescribed-volume change classified TAPER, not a schedule-only replan. | [test_taper.py](../../tests/test_taper.py)::test_public_median_exact_targets_separate_consent_rescheduling_and_retry |
| A19 | Fueling research not yet implemented | Show OPTIONAL/RESEARCH_PENDING; do not output invented numerical fueling targets. | [test_preparation_fueling.py](../../tests/test_preparation_fueling.py)::test_planned_statuses_precise_text_no_readiness_effect_and_versioned_anchor |
| A20 | User overrides warning | Require acknowledgement; preserve full warning, user decision and version log. | [test_p7_lifecycle.py](../../tests/test_p7_lifecycle.py)::test_original_prescription_after_normal_actual_refresh |
| A21 | Five-week pre-race checkpoint reached | Present goal reassessment; no goal change without explicit decision. | [test_preparation_events.py](../../tests/test_preparation_events.py)::test_sunday_goal_review_without_planning_weeks_or_training_has_one_durable_receipt |
| A22 | Estimator personally unvalidated | Golden path labelled experimental/insufficient; no fabricated odds of success. | [test_goal_forecast.py](../../tests/test_goal_forecast.py)::test_qualified_outcomes_and_low_errors_do_not_certify_a_predictor |
| A23 | Duplicate event or Garmin/Strava activity | Idempotent change processing; no duplication of completed kilometres. | [test_p7_identity.py](../../tests/test_p7_identity.py)::test_linked_original_remains_correctable_after_public_donor_merge |
| A24 | User edits schedule after publication | Create immutable revision linkage, preserve prior approved plan and completion record. | [test_p7_lifecycle.py](../../tests/test_p7_lifecycle.py)::test_original_prescription_after_normal_actual_refresh |

## Part C deterministic matrix

| ID | Scenario | Required result | Executable proof |
|---|---|---|---|
| M01 | Three of four complete recent weeks | Recent baseline computed from eligible weeks; no missing-week zeros. | [test_baseline.py](../../tests/test_baseline.py)::test_three_of_four_complete_no_backfill_and_manual_insufficient_path |
| M02 | Only one complete week in history | BASELINE_INSUFFICIENT and manual confirmation; no invented baseline. | [test_baseline.py](../../tests/test_baseline.py)::test_one_week_manual_choice_rejection_and_no_implicit_approval |
| M03 | Historical 60 km peak; current recent 48.5 | With α=0, do not automatically jump to 60 km. | [test_baseline.py](../../tests/test_baseline.py)::test_w1_old_june_history_no_default_jump_and_explicit_approval |
| M04 | No previously approved weekly target | Initial plan cannot ACTIVE until user approves. | [test_baseline.py](../../tests/test_baseline.py)::test_w1_old_june_history_no_default_jump_and_explicit_approval |
| M05 | 50 km approved; 49 km completed; supported | Candidate +2.5 km with default provisional 5% progression. | [test_progression.py](../../tests/test_progression.py)::test_w1_pending_without_policy_grant_then_routine_application_and_replay |
| M06 | Same week, conflicting fatigue/readiness | HOLD/REVIEW, not automatic +2.5 km. | [test_progression.py](../../tests/test_progression.py)::test_missing_mixed_threshold_phase_and_capacity_never_auto_increase |
| M07 | Recovery metric absent | UNKNOWN state; never silently mark recovered. | [test_readiness.py](../../tests/test_readiness.py)::test_empty_and_explicit_ordinary_report_replay_survives_late_correction |
| M08 | Duplicate Garmin/Strava same run | One completed distance entry, not two. | [test_p7_identity.py](../../tests/test_p7_identity.py)::test_linked_original_remains_correctable_after_public_donor_merge |
| M09 | Week with DST clock transition | Correct Europe/London week and actual UTC elapsed periods. | [test_planner.py](../../tests/test_planner.py)::test_cross_week_dst_and_full_week_completeness |
| M10 | Selected 28 km long, preceding 30d max 24 | Ratio 1.1667 and research-linked warning; no personal risk probability. | [test_p7_integration.py](../../tests/test_p7_integration.py)::test_scheduler_spikes_are_counted_in_audit |
| M11 | Preceding 30d maximum zero / missing | NOT_CALCULABLE, not safe/0% injury risk. | [test_workout_candidates.py](../../tests/test_workout_candidates.py)::test_time_conflict_preserves_target_and_zero_denominator_is_not_clearance |
| M12 | Long-run planned at 30 km with very low weekly total | Show weekly fraction and duration; no mandatory 30 km rule. | [test_workout_candidates.py](../../tests/test_workout_candidates.py)::test_oversized_long_run_exposes_share_and_duration_without_changing_target |
| M13 | Fast intervals separated by jog rests | No fabricated continuous maximal benchmark; keep workout classification. | [test_workout_labels.py](../../tests/test_workout_labels.py)::test_workout_names_do_not_change_continuity_or_observed_best |
| M14 | Long run with marathon-pace finish | Primary LONG_RUN and MARATHON_SPECIFIC segment tag. | [test_workout_candidates.py](../../tests/test_workout_candidates.py)::test_normal_fit_to_w2_candidates_exact_scores_and_replay |
| M15 | Garmin HR five-zone data only | No automatic one-to-one translation to three-zone research model. | [test_workout_candidates.py](../../tests/test_workout_candidates.py)::test_calibrated_time_distribution_and_unmapped_five_zone_remain_distinct |
| M16 | User reduces availability 5 to 3 days; 80 km | 80,000m target unchanged; feasible candidate sum exact or CONFLICT. | [test_p7_worked.py](../../tests/test_p7_worked.py)::test_w2_five_to_three_then_w3_28000_actual_52000_remaining_35000_capacity |
| M17 | 80 km; one session is too long for slot | Candidate rejected for slot; no unrealistic pace assumption. | [test_scheduling.py](../../tests/test_scheduling.py)::test_frozen_exact_bound_budget_and_determinism |
| M18 | 80 km target, completed 28 km | Remaining target exactly 52 km; original completion immutable. | [test_p7_worked.py](../../tests/test_p7_worked.py)::test_w2_five_to_three_then_w3_28000_actual_52000_remaining_35000_capacity |
| M19 | Completed 85 km vs approved 80 km | Show 5-km overage; do not prescribe negative distance. | [test_scheduling.py](../../tests/test_scheduling.py)::test_overage_and_moved_date_l30_preserve_frozen_actuals |
| M20 | Three available days with no feasible 80km allocation | CONFLICT with 80 km intact, violated constraints and options. | [test_scheduling.py](../../tests/test_scheduling.py)::test_frozen_exact_bound_budget_and_determinism |
| M21 | Easy mileage can be split across same day with consent | Try permitted two-a-day allocation; otherwise do not split. | [test_scheduling.py](../../tests/test_scheduling.py)::test_integer_intervals_disconnected_windows_and_explicit_doubles |
| M22 | Long run and quality compete for same slot | Lexicographic priority documented; alteration explained. | [test_scheduling_review.py](../../tests/test_scheduling_review.py)::test_original_quality_work_precedes_disruption_and_easy_residual |
| M23 | First ordinary fatigue concern | Restructure timing/intensity at unchanged weekly volume. | [test_recovery.py](../../tests/test_recovery.py)::test_quality_response_uses_explicit_easy_dates_and_retains_workout_history |
| M24 | Persisting fatigue suggests reduced volume | Proposed reduction PENDING_APPROVAL; no automatic change. | [test_recovery.py](../../tests/test_recovery.py)::test_persistent_same_volume_first_separate_reduction_approval_and_replay |
| M25 | Runner reports concerning pain / illness | No automatic medical clearance; emit REVIEW/caution. | [test_recovery.py](../../tests/test_recovery.py)::test_new_feedback_background_pending_lifetime_stale_consent_and_retry |
| M26 | 2–3wk taper triggered | Separate TAPER reason, prescribed reduction, not schedule-only event. | [test_taper.py](../../tests/test_taper.py)::test_public_median_exact_targets_separate_consent_rescheduling_and_retry |
| M27 | 48km taper week schedule changes | 48km target preserved or explicit CONFLICT. | [test_taper.py](../../tests/test_taper.py)::test_w4_80_to_60_48_40_and_existing_recovery_policy_survives_calendar_edit |
| M28 | S&C hard lower-body session precedes long run | Show proximity penalty and alternative placement when available. | [test_recovery.py](../../tests/test_recovery.py)::test_heavy_strength_alternative_joint_feasibility_exact_weight_and_zero_metres |
| M29 | S&C 60 minutes completed | No conversion of S&C into running kilometres. | [test_recovery.py](../../tests/test_recovery.py)::test_completed_strength_replaces_plan_and_uses_actual_interval_once |
| M30 | Fueling module not researched | Store practice placeholder; no generated g/h or ml/h doses. | [test_preparation_fueling.py](../../tests/test_preparation_fueling.py)::test_planned_statuses_precise_text_no_readiness_effect_and_versioned_anchor |
| M31 | 5-week race-goal review | Offer review on 2027-02-07; do not change 2:30 without user action. | [test_preparation_events.py](../../tests/test_preparation_events.py)::test_sunday_goal_review_without_planning_weeks_or_training_has_one_durable_receipt |
| M32 | Fitness estimator lacks validated forecast | FORECAST_UNAVAILABLE / EXPERIMENTAL; no probability of 2:30. | [test_goal_forecast.py](../../tests/test_goal_forecast.py)::test_qualified_outcomes_and_low_errors_do_not_certify_a_predictor |
| M33 | Same inputs / same model config / event ordering | Exactly reproducible plan, flags and deterministic tie-break. | [test_p7_integration.py](../../tests/test_p7_integration.py)::test_joined_audit_prediction_chronology_and_evaluation_integrity |
| M34 | Existing ACTIVE plan edited | New immutable revision linked to former plan and actual runs. | [test_p7_lifecycle.py](../../tests/test_p7_lifecycle.py)::test_original_prescription_after_normal_actual_refresh |
| M35 | Warned run overridden | Specific acknowledgement and warnings preserved in decision log. | [test_p7_lifecycle.py](../../tests/test_p7_lifecycle.py)::test_original_prescription_after_normal_actual_refresh |
| M36 | Hard constraints unsatisfied by all candidates | Never report ACTIVE/FEASIBLE; explicit CONFLICT. | [test_scheduling.py](../../tests/test_scheduling.py)::test_frozen_exact_bound_budget_and_determinism |

## Worked fixtures

| ID | Required numerical behavior | Executable proof |
|---|---|---|
| W1 | 44/48/49/50 km median 48.5 km; historical 60 km stays context at alpha 0; 50 km approved and 49 km completed supports provisional 52.5 km, while mixed feedback holds. | `test_baseline.py::test_w1_old_june_history_no_default_jump_and_explicit_approval`; `test_progression.py::test_w1_pending_without_policy_grant_then_routine_application_and_replay`; `test_missing_mixed_threshold_phase_and_capacity_never_auto_increase` |
| W2 | Five days become three; 27,000 + 25,000 + 28,000 = 80,000 m exactly; L30 24,000 m warnings remain visible and require their specific consent. | `test_p7_worked.py::test_w2_five_to_three_then_w3_28000_actual_52000_remaining_35000_capacity`; `test_scheduling.py::test_w2_exact_public_allocation_and_replay`; `test_p7_integration.py::test_scheduler_spikes_are_counted_in_audit`; `test_p7_lifecycle.py::test_original_prescription_after_normal_actual_refresh` |
| W3 | 80,000 - 28,000 = 52,000 m; remaining capacity <=35,000 m gives CONFLICT with original 80,000 m target. Unknown capacity is not a proof of impossibility. | `test_p7_worked.py::test_w2_five_to_three_then_w3_28000_actual_52000_remaining_35000_capacity`; `test_scheduling.py::test_frozen_exact_bound_budget_and_determinism`; `test_scheduling.py::test_conservative_failure_is_not_fastest_bound_proof` |
| W4 | Explicit taper 80,000 ->60,000/48,000/40,000 m; later three-to-two-day change preserves 48,000 m or CONFLICT. | `test_taper.py::test_w4_80_to_60_48_40_and_existing_recovery_policy_survives_calendar_edit` |

## Interpretation and remaining limits

A23/M08 have actual Garmin summary/original plus offline FIT duplicate ingress and explicit donor-resolution coverage. The Garmin/Strava wording describes the intended provider-neutral canonical identity contract. The supported Garmin/FIT ingress is implemented and tested; persistent Garmin/Strava ingress remains an externally blocked part of A23/M08, not a delivered integration. Persistent live Strava remains externally blocked by provider policy in #33; parent #15 remains open.

A12/M18/W3 also have a fractional source-distance oracle: 14,000.5 and 13,999.5 m round separately to 28,001 m, leaving 51,999 m. P7's shortened/unplanned pair 7,999.50 + 2,500.50 m yields 10,501 whole metres; a source correction to 8,000.50 yields 10,502 in a new closeout, retaining the first closeout. S&C is never converted into running kilometres.

All entries in this map name software behavior. The runner confirmed all ten Garmin comparisons passed on 26 November 2026. Those comparisons are human evidence, while individual physiological/predictive validity and prospective causal evaluation remain separate and unverified.
