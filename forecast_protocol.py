"""Versioned rules for evaluating one runner's frozen benchmark forecasts."""
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import estimators
import fitness
import fm_snapshots
import forecast_validation as validation
import workload_inputs as wi

VERSION = "prospective-absolute-residual-v1"
CATEGORY = Literal["RACE", "VERIFIED_TEST"]
NUMBER = Annotated[str, Field(pattern=r"^(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,30})?$")]


class Protocol(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    snapshot_id: wi.Hash
    previous_protocol: wi.Hash | None
    method: Literal["LAST_COMPARABLE", "RIEGEL"]
    target_distance_m: NUMBER
    outcome_category: CATEGORY
    source_distance_m: NUMBER | None = None
    source_category: CATEGORY | None = None
    horizon_min_s: NUMBER
    horizon_max_s: NUMBER
    calibration_n: int = Field(ge=1, le=10000)
    verification_n: int = Field(ge=2, le=10000)
    nominal_coverage: NUMBER
    required_coverage: NUMBER
    max_mae_s: NUMBER

    @field_validator("calibration_n", "verification_n", mode="before")
    @classmethod
    def count(cls, value):
        if type(value) is not int:
            raise ValueError("Enter the minimum outcome count as a whole number.")
        return value

    @model_validator(mode="after")
    def consistent(self):
        if Fraction(self.target_distance_m) <= 0 or Fraction(self.horizon_max_s) <= 0:
            raise ValueError("The distance and maximum forecast horizon must be positive.")
        if Fraction(self.horizon_min_s) > Fraction(self.horizon_max_s):
            raise ValueError("The minimum horizon cannot exceed the maximum.")
        nominal = Fraction(self.nominal_coverage)
        if not 0 < nominal < 1 or not 0 < Fraction(self.required_coverage) <= 1:
            raise ValueError("Nominal coverage must be between 0 and 1. Required observed coverage must be in (0, 1].")
        if ceil((self.calibration_n + 1) * nominal) > self.calibration_n:
            raise ValueError("The chosen calibration count cannot resolve the requested coverage. Increase the count or lower nominal coverage.")
        if self.method == "RIEGEL":
            if not self.source_category or not self.source_distance_m or Fraction(self.source_distance_m) <= 0:
                raise ValueError("Riegel needs a positive source distance and its race or rested-trial category.")
        elif self.source_distance_m is not None or self.source_category is not None:
            raise ValueError("Source distance and category apply only to Riegel.")
        return self


def snapshot_recipe(row):
    """Bind the numerical methods, eligible source policy and evidence regime at registration."""
    bundle = fitness.unpack(row["inputs"])
    estimator = bundle["g5"]["capability_evidence"]["estimator"]
    state = fitness.unpack(row["result"])["fitness"]
    exposure = state["exposure"]["rolling"][0]
    wellness = state["recovery"]["wellness"]
    return {
        "evaluation_version": VERSION, "model_version": validation.VERSION,
        "validation_code_sha256": validation.code_hash(), "g4_version": estimator["algorithm_version"],
        "g4_code_sha256": estimator["code_sha256"], "g6_code_sha256": bundle["code_sha256"],
        "g5_code_sha256": bundle["g5"]["code_sha256"], "upstream": bundle["g5"]["upstream"],
        "fitness_config": row["config_version"], "estimator_config": estimator["config_version"],
        "config": estimator["config"],
        "missing_data_regime": {"sleep": wellness["sleep_duration"]["state"], "hrv": wellness["hrv"]["state"],
                                "running_coverage": exposure["coverage"]["status"], "processing": exposure["processing"]["status"]},
        "riegel_source_rule": "Most recent eligible whole workout at the specified distance and category, then observation ID.",
    }


def supported(recipe):
    return (recipe["evaluation_version"] == VERSION and recipe["model_version"] == validation.VERSION
            and recipe["validation_code_sha256"] == validation.code_hash()
            and recipe["g4_code_sha256"] == estimators.CODE_SHA256 and recipe["g6_code_sha256"] == fm_snapshots.code_hash()
            and recipe["g5_code_sha256"] == fitness.code_hash() and recipe["upstream"] == fitness.upstream_versions())


def eligible_category(candidate, qualification, category):
    provenance = candidate["provenance"]
    if provenance["category"] != category or not qualification["comparison_eligible"]:
        return False
    return category == "RACE" or provenance["qualification"]["rest_state"] == "RESTED"


def select_source(bundle, config, days):
    if config["method"] != "RIEGEL":
        return None
    eligible = []
    for observation in bundle["observations"]:
        candidate = observation["candidate"]
        if (candidate["kind"] == "WHOLE_ACTIVITY"
                and Fraction(str(candidate["distance_m"])) == Fraction(config["source_distance_m"])
                and eligible_category(candidate, observation["qualification"], config["source_category"])
                and not estimators.window_reasons(observation, days)):
            eligible.append((wi.stamp(candidate["end_utc"]), observation["id"]))
    return max(eligible)[1] if eligible else None


def marathon_race(config):
    return config["outcome_category"] == "RACE" and Fraction(config["target_distance_m"]) == 42195


def within_horizon(seconds, config):
    return Fraction(config["horizon_min_s"]) <= Fraction(seconds) <= Fraction(config["horizon_max_s"])


def london_day(timestamp):
    return wi.stamp(timestamp).astimezone(ZoneInfo("Europe/London")).date()


def seconds(value):
    """All interval endpoints are sums of finite decimals, so division here terminates."""
    with localcontext() as ctx:
        ctx.prec = len(str(abs(value.numerator))) + value.denominator.bit_length() + 1
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")


def interval(point, width):
    point, width = Fraction(point), Fraction(width)
    return {"lower_seconds": seconds(point - width), "upper_seconds": seconds(point + width)}


def residual_width(cases, nominal):
    residuals = sorted(abs(Fraction(row["point_s"]) - Fraction(row["observed_s"])) for row in cases)
    rank = ceil((len(residuals) + 1) * Fraction(nominal))
    return {"width_s": seconds(residuals[rank - 1]), "rank": rank, "n": len(cases), "nominal_coverage": nominal}


def performance(cases, width=None):
    def metric(field):
        return validation.metrics([(row[field], row["observed_s"]) for row in cases])
    hits = None
    if width is not None:
        hits = sum(abs(Fraction(row["point_s"]) - Fraction(row["observed_s"])) <= Fraction(width) for row in cases)
    return {"method": metric("point_s"), "baseline": metric("baseline_s"), "covered": hits, "n": len(cases),
            "observed_coverage": str(Fraction(hits, len(cases))) if cases and hits is not None else None}
