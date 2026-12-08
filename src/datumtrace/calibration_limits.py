"""Immutable limits for calibration fits and their archived evidence."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

REFERENCE_LIMIT_MM = Decimal("0.30")
WORKFLOW_REFERENCE_LIMIT_MM = Decimal("2.00")


def _positive_limits(*values: float) -> None:
    if any(
        type(value) not in (int, float) or not isfinite(value) or value <= 0
        for value in values
    ):
        raise ValueError("Calibration limits must be positive finite numbers.")


@dataclass(frozen=True, slots=True)
class IntrinsicsLimits:
    training_rms_px: float = 1.00  # Temporary workflow default from D40.
    holdout_rms_px: float = 0.70

    def __post_init__(self) -> None:
        _positive_limits(self.training_rms_px, self.holdout_rms_px)


@dataclass(frozen=True, slots=True)
class PlaneLimits:
    inlier_residual_mm: float = 0.25
    inliers_percent: int = 80
    holdout_rms_mm: float = 0.10
    holdout_max_mm: float = 0.25

    def __post_init__(self) -> None:
        _positive_limits(
            self.inlier_residual_mm, self.holdout_rms_mm, self.holdout_max_mm
        )
        if (
            type(self.inliers_percent) is not int
            or not 1 <= self.inliers_percent <= 100
        ):
            raise ValueError("Plane inliers must be between 1% and 100%.")


DEFAULT_INTRINSICS_LIMITS = IntrinsicsLimits()
DEFAULT_PLANE_LIMITS = PlaneLimits()
