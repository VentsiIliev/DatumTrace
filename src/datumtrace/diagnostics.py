"""Shared diagnostics, independent of application and presentation adapters."""

import csv
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Generic, Literal, TypeAlias, TypeVar, cast

Severity = Literal["info", "warning", "error"]
Stage = Literal[
    "accuracy",
    "app",
    "calibration",
    "capture",
    "cli",
    "export",
    "geometry",
    "project",
    "vision",
]
DiagnosticCode: TypeAlias = Literal[
    "INVALID_ARGUMENT",
    "INPUT_NOT_FOUND",
    "INPUT_READ_FAILED",
    "INVALID_JSON",
    "UNSUPPORTED_SCHEMA",
    "INVALID_SCHEMA",
    "ARTIFACT_MISMATCH",
    "INVALID_PATH",
    "INVALID_WORK_AREA",
    "INVALID_RINGS",
    "CAMERA_UNAVAILABLE",
    "CONTROL_UNKNOWN",
    "SETUP_NOT_CONFIRMED",
    "STALE_CALIBRATION",
    "STALE_WORK_AREA",
    "STALE_FLAT_FIELD",
    "CALIBRATION_QUALITY",
    "REFERENCE_FAILED",
    "EXPOSURE_WARNING",
    "INVALID_FLAT_FIELD",
    "ROI_EMPTY",
    "ROI_BOUNDARY_CONTACT",
    "OPEN_RING",
    "OUTSIDE_REGION",
    "NO_PART",
    "MULTIPLE_OUTERS",
    "INVALID_TOPOLOGY",
    "FIT_FALLBACK",
    "FIT_DEVIATION",
    "TOPOLOGY_MISMATCH",
    "UNVERIFIED_EXPORT",
    "REVIEW_REQUIRED",
    "REVIEW_MISMATCH",
    "MEASUREMENT_FAILED",
    "ACCURACY_GATE_FAILED",
    "CANCELLED",
    "OBSOLETE_REVISION",
    "DESTINATION_EXISTS",
    "WRITE_FAILED",
    "DXF_AUDIT_FAILED",
    "UNPAIRED_REPORT",
    "DXF_PUBLISHED_REPORT_FAILED",
    "COMMIT_DURABILITY_UNKNOWN",
    "INTERNAL_ERROR",
]
Region = tuple[float, float, float, float]
T = TypeVar("T")
PHASE_ORDER = (
    "input",
    "setup",
    "quality",
    "review",
    "publication",
    "control",
    "internal",
)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: DiagnosticCode
    severity: Severity
    stage: Stage
    message: str
    review_required: bool
    ring_id: int | None = None
    region_px: Region | None = None
    pointer: str | None = None
    artifact: str | None = None


@dataclass(frozen=True, slots=True)
class Ok(Generic[T]):
    value: T
    diagnostics: tuple[Diagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class Failure:
    diagnostics: tuple[Diagnostic, ...]


Result: TypeAlias = Ok[T] | Failure


@dataclass(frozen=True, slots=True)
class Rule:
    order: int
    phase: str
    severity: Severity
    exit_code: int
    review_required: bool
    stages: frozenset[str]
    trigger: str


@cache
def _rules() -> dict[str, Rule]:
    path = files("datumtrace").joinpath("_contract_data", "diagnostics.tsv")
    with path.open(encoding="utf-8") as stream:
        return {
            row["code"]: Rule(
                order,
                row["phase"],
                cast(Severity, row["severity"]),
                int(row["exit_code"]),
                row["review_required"] == "true",
                frozenset(row["stages"].split(",")),
                row["trigger"],
            )
            for order, row in enumerate(csv.DictReader(stream, delimiter="\t"))
        }


def diagnostic(
    code: DiagnosticCode,
    stage: Stage,
    message: str | None = None,
    *,
    pointer: str | None = None,
    artifact: str | None = None,
    ring_id: int | None = None,
    region_px: Region | None = None,
) -> Diagnostic:
    rule = _rules()[code]
    if stage not in rule.stages:
        raise ValueError(f"{code} cannot be emitted by {stage}")
    return Diagnostic(
        code,
        rule.severity,
        stage,
        message or rule.trigger,
        rule.review_required,
        ring_id,
        region_px,
        pointer,
        artifact,
    )


class ContractError(ValueError):
    """A malformed document or a failed contract relationship."""

    def __init__(self, detail: Diagnostic) -> None:
        super().__init__(detail.message)
        self.detail = detail


def _order(
    detail: Diagnostic,
) -> tuple[int, int, str, int, Region | tuple[()], bool, str]:
    rule = _rules()[detail.code]
    return (
        PHASE_ORDER.index(rule.phase),
        rule.order,
        detail.stage,
        -1 if detail.ring_id is None else detail.ring_id,
        detail.region_px or (),
        detail.pointer is not None,
        detail.pointer or "",
    )


def order_diagnostics(details: tuple[Diagnostic, ...]) -> tuple[Diagnostic, ...]:
    return tuple(sorted(details, key=_order))


def exit_code(details: tuple[Diagnostic, ...]) -> int:
    for detail in order_diagnostics(details):
        value = _rules()[detail.code].exit_code
        if value:
            return value
    return 0
