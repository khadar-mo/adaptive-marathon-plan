"""The forecast qualification boundary is distinct from observed-outcome quality."""
from copy import deepcopy

import pytest

import goal_forecast
import runner_settings


@pytest.mark.parametrize('seconds,expected', [('8999.123456789012345678901', '0.876543210987654321099'), ('9001.000000000000000000001', '-1.000000000000000000001'), ('9000', '0')])
def test_exact_gap_sign_only_after_personal_predictor_qualification(seconds, expected):
    goal = runner_settings.original('goal')
    snapshot = {'fitness': {}, 'validation': {'personal_prediction': 'VALIDATED'}}
    prediction = {'personal_validity': 'VALIDATED', 'model_version': 'synthetic-qualified-adapter-fixture',
                  'predictor_qualification': {'status': 'PERSONALLY_EVALUATED', 'validation_record_id': 'synthetic-validation-proof', 'model_version': 'synthetic-qualified-adapter-fixture'},
                  'prediction_interval': {'status': 'CALIBRATED', 'lower_seconds': '8900', 'upper_seconds': '9100'},
                  'qualified_predicted_seconds': seconds}
    result = goal_forecast.calculate(goal, snapshot, prediction)
    assert result['gap_seconds'] == expected
    changed = deepcopy(goal); changed['target_duration_s'] = 9100; changed['version_id'] = 'synthetic-explicit-revised-goal'
    assert result['goal']['version_id'] != changed['version_id']
    assert goal_forecast.calculate(changed, snapshot, prediction)['gap_seconds'] == goal_forecast.gap_seconds(9100, seconds)
    for bad in ({'personal_validity': 'NOT_VALIDATED'}, {'prediction_interval': {'status': 'UNAVAILABLE'}},
                {'prediction_interval': {'status': 'CALIBRATED'}}, {'qualified_predicted_seconds': 'NaN'},
                {'prediction_interval': {'status': 'CALIBRATED', 'lower_seconds': '9100', 'upper_seconds': '8900'}},
                {'predictor_qualification': {'status': 'QUALIFIED'}}, {'predictor_qualification': {**prediction['predictor_qualification'], 'model_version': 'other'}}):
        unavailable = goal_forecast.calculate(goal, snapshot, prediction | bad)
        assert unavailable['status'] == 'FORECAST_UNAVAILABLE' and unavailable['gap_seconds'] is None


def test_qualified_outcomes_and_low_errors_do_not_certify_a_predictor():
    result = goal_forecast.calculate(runner_settings.original('goal'), {'fitness': {}, 'validation': {'personal_prediction': 'NOT_VALIDATED'}},
        {'personal_validity': 'NOT_VALIDATED', 'evaluation': {'status': 'QUALIFIED'}, 'metrics': {'mae': 0, 'rmse': 0},
         'methods': {'RIEGEL': {'predicted_seconds': '8990'}}, 'prediction_interval': {'status': 'UNAVAILABLE'}})
    assert result['status'] == 'FORECAST_UNAVAILABLE' and result['gap_seconds'] is None
    assert result['success_probability'] is None and result['authority'] == 'INFORMATION_ONLY_NO_GOAL_OR_PRESCRIPTION_CHANGE'
