"""Training-only intrinsics and independent ChArUco pose evaluation."""

import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import chain
from math import fsum, isfinite, sqrt
from typing import Literal

import cv2
import numpy as np

from datumtrace.calibration.charuco import Board, CharucoTarget, Correspondences, Points
from datumtrace.calibration_limits import DEFAULT_INTRINSICS_LIMITS, IntrinsicsLimits
from datumtrace.capture.model import Camera, Frame, Size
from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    encode_document,
)

_TRAIN_COUNT = 25
_HOLDOUT_COUNT = 5
_TRAIN_VIEW_LIMIT = 1.0
_CRITERIA = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 100, 1e-10)
CancelCheck = Callable[[], bool]


@dataclass(frozen=True, slots=True)
class CalibrationResult:
    status: Literal["success", "failed"]
    profile: WireDocument | None
    diagnostics: tuple[Diagnostic, ...]


@dataclass(frozen=True, slots=True)
class _View:
    digest: Digest
    points: Correspondences


@dataclass(frozen=True, slots=True)
class _Error:
    squared_sum: float
    count: int

    @property
    def rms(self) -> float:
        return sqrt(self.squared_sum / self.count)


@dataclass(frozen=True, slots=True, eq=False)
class _TrainingFit:
    matrix: Points
    distortion: Points
    errors: tuple[_Error, ...]


class _FitFailure(ValueError):
    """The available views cannot support the required calibration."""


def _check_cancel(cancel: CancelCheck | None) -> None:
    if cancel is not None and cancel():
        raise ContractError(diagnostic("CANCELLED", "app"))


def _frame_checks(frames: tuple[Frame, ...], camera: Camera) -> None:
    seen: set[Digest] = set()
    for frame in frames:
        if (
            not isinstance(frame.gray8, bytes)
            or len(frame.image_size) != 2
            or any(type(axis) is not int or axis <= 0 for axis in frame.image_size)
            or len(frame.gray8) != frame.image_size[0] * frame.image_size[1]
            or not isinstance(frame.image_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", frame.image_sha256) is None
            or frame.source_kind not in ("camera", "file", "synthetic")
        ):
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA", "project", "Invalid calibration frame evidence."
                )
            )
        if frame.image_sha256 in seen:
            raise ContractError(
                diagnostic(
                    "ARTIFACT_MISMATCH",
                    "project",
                    "A source image occurs more than once in the declared splits.",
                    artifact=frame.image_sha256,
                )
            )
        seen.add(frame.image_sha256)
    for frame in frames:
        if frame.source_id != camera.source_id or frame.image_size != camera.image_size:
            raise ContractError(
                diagnostic(
                    "STALE_CALIBRATION",
                    "calibration",
                    "A calibration image differs from the declared camera setup.",
                    artifact=frame.image_sha256,
                )
            )


def _fixed_controls(camera: Camera, confirmed: bool) -> None:
    controls = asdict(camera.controls)
    if any(value is True for key, value in controls.items() if key.endswith("_auto")):
        raise ContractError(
            diagnostic(
                "SETUP_NOT_CONFIRMED", "calibration", "Camera controls must be fixed."
            )
        )
    if any(value is None for value in controls.values()) and confirmed is not True:
        raise ContractError(
            diagnostic(
                "SETUP_NOT_CONFIRMED",
                "calibration",
                "Confirm fixed operation for unreadable controls.",
            )
        )


def _intrinsic_matrix_valid(matrix: Points) -> bool:
    return bool(
        matrix.shape == (3, 3)
        and np.isfinite(matrix).all()
        and matrix[0, 0] > 0
        and matrix[1, 1] > 0
        and matrix[0, 1] == matrix[1, 0] == 0
        and np.array_equal(matrix[2], [0.0, 0.0, 1.0])
    )


def _projection_error(
    points: Correspondences,
    rotation: Points,
    translation: Points,
    matrix: Points,
    distortion: Points,
) -> _Error | None:
    if not np.isfinite(rotation).all() or not np.isfinite(translation).all():
        return None
    orientation = cv2.Rodrigues(rotation)[0]
    depth = points.object_points @ orientation[2] + translation.ravel()[2]
    if not np.isfinite(depth).all() or np.any(depth <= 0):
        return None
    estimated, _ = cv2.projectPoints(
        points.object_points, rotation, translation, matrix, distortion
    )
    delta = estimated.reshape(-1, 2) - points.pixels
    squared_sum = float(np.sum(delta * delta, dtype=np.float64))
    return _Error(squared_sum, len(points.ids)) if isfinite(squared_sum) else None


def _fit(views: list[_View], size: Size) -> _TrainingFit:
    objects = [view.points.object_points.astype(np.float32) for view in views]
    observations = [view.points.pixels.astype(np.float32) for view in views]
    seed = np.asarray(
        cv2.initCameraMatrix2D(objects, observations, size, aspectRatio=0),
        dtype=np.float64,
    )
    if not _intrinsic_matrix_valid(seed):
        raise _FitFailure("The initial camera matrix is invalid.")
    _, fitted, coefficients, rotations, translations = cv2.calibrateCamera(
        objects,
        observations,
        size,
        seed,
        np.zeros(5, dtype=np.float64),
        flags=cv2.CALIB_USE_INTRINSIC_GUESS | cv2.CALIB_FIX_K3,
        criteria=_CRITERIA,
    )
    matrix = np.asarray(fitted, dtype=np.float64)
    distortion = np.asarray(coefficients, dtype=np.float64).ravel()
    if (
        not _intrinsic_matrix_valid(matrix)
        or distortion.shape != (5,)
        or not np.isfinite(distortion).all()
        or distortion[4] != 0
    ):
        raise _FitFailure(
            "The fitted camera matrix or fixed distortion model is invalid."
        )
    errors = []
    for view, rotation, translation in zip(views, rotations, translations, strict=True):
        error = _projection_error(
            view.points,
            np.asarray(rotation, dtype=np.float64),
            np.asarray(translation, dtype=np.float64),
            matrix,
            distortion,
        )
        if error is None:
            raise _FitFailure(
                "A training pose has invalid depth or reprojection residuals."
            )
        errors.append(error)
    return _TrainingFit(matrix, distortion, tuple(errors))


def _coverage(views: list[_View], size: Size) -> set[tuple[int, int]]:
    width, height = size
    cells: set[tuple[int, int]] = set()
    for view in views:
        cells.update(
            (int(3 * x / width), int(3 * y / height))
            for x, y in view.points.pixels
            if 0 <= x < width and 0 <= y < height
        )
    return cells


def _holdout_error(view: _View, fit: _TrainingFit) -> _Error:
    points = view.points
    _, rotations, translations, _ = cv2.solvePnPGeneric(
        points.object_points,
        points.pixels,
        fit.matrix,
        fit.distortion,
        flags=cv2.SOLVEPNP_IPPE,
    )
    best: tuple[float, tuple[float, ...], Points, Points] | None = None
    for rvec, tvec in zip(rotations, translations, strict=True):
        rotation = np.asarray(rvec, dtype=np.float64)
        translation = np.asarray(tvec, dtype=np.float64)
        try:
            error = _projection_error(
                points, rotation, translation, fit.matrix, fit.distortion
            )
        except cv2.error:
            continue
        if error is None:
            continue
        pose = tuple(float(value) for value in chain(rotation.flat, translation.flat))
        score = (error.squared_sum, pose, rotation, translation)
        if best is None or score[:2] < best[:2]:
            best = score
    if best is None:
        raise _FitFailure("A hold-out image has no valid positive-depth pose.")
    refined_rotation, refined_translation = cv2.solvePnPRefineLM(
        points.object_points,
        points.pixels,
        fit.matrix,
        fit.distortion,
        best[2],
        best[3],
        criteria=_CRITERIA,
    )
    error = _projection_error(
        points,
        np.asarray(refined_rotation, dtype=np.float64),
        np.asarray(refined_translation, dtype=np.float64),
        fit.matrix,
        fit.distortion,
    )
    if error is None:
        raise _FitFailure(
            "A refined hold-out pose has invalid depth or reprojection residuals."
        )
    return error


def _rms(errors: Iterable[_Error]) -> float:
    records = tuple(errors)
    return sqrt(
        fsum(error.squared_sum for error in records)
        / sum(error.count for error in records)
    )


def _view(
    target: CharucoTarget, frame: Frame, cancel: CancelCheck | None
) -> _View | None:
    _check_cancel(cancel)
    points = target.detect(frame)
    if points is None:
        return None
    return _View(frame.image_sha256, points)


def _profile_base(board: Board, camera: Camera, created_at: datetime) -> JsonObject:
    if not isinstance(created_at, datetime) or created_at.utcoffset() is None:
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA", "project", "Expected a timezone-aware creation time."
            )
        )
    values = {
        "schema": 1,
        "board": {"schema": 1, **asdict(board)},
        "camera": asdict(camera),
        "created_at": created_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "intrinsics": None,
        "plane": None,
        "verification": None,
    }
    validated = encode_document(Slot.CALIBRATION, values)
    validate_relationships(validated)
    return validated.as_dict()


def calibrate_intrinsics(
    training: tuple[Frame, ...],
    holdout: tuple[Frame, ...],
    board: Board,
    *,
    camera: Camera,
    created_at: datetime,
    fixed_controls_confirmed: bool,
    cancel: CancelCheck | None,
    limits: IntrinsicsLimits = DEFAULT_INTRINSICS_LIMITS,
) -> CalibrationResult:
    _check_cancel(cancel)
    base = _profile_base(board, camera, created_at)
    _frame_checks((*training, *holdout), camera)
    _fixed_controls(camera, fixed_controls_confirmed)
    target = CharucoTarget(board)
    candidates = iter(sorted(training, key=lambda frame: frame.image_sha256))
    holdout = tuple(sorted(holdout, key=lambda frame: frame.image_sha256))
    accepted: list[_View] = []
    excluded: list[Digest] = []
    fit: _TrainingFit | None = None
    holdout_rms: float | None = None
    details: tuple[Diagnostic, ...] = ()
    try:
        # Keep the declared hold-out unexamined until the training set is frozen.
        while True:
            while len(accepted) < _TRAIN_COUNT:
                frame = next(candidates, None)
                if frame is None:
                    raise _FitFailure(
                        "Supply replacement training captures until 25 usable views remain."
                    )
                view = _view(target, frame, cancel)
                if view is None:
                    excluded.append(frame.image_sha256)
                else:
                    accepted.append(view)
                    fit = None

            _check_cancel(cancel)
            fit = _fit(accepted, camera.image_size)
            while any(error.rms > _TRAIN_VIEW_LIMIT for error in fit.errors):
                kept = []
                for view, error in zip(accepted, fit.errors, strict=True):
                    if error.rms > _TRAIN_VIEW_LIMIT:
                        excluded.append(view.digest)
                    else:
                        kept.append(view)
                accepted = kept
                fit = None
                if len(accepted) < 3:
                    break
                _check_cancel(cancel)
                fit = _fit(accepted, camera.image_size)
            if len(accepted) == _TRAIN_COUNT:
                break

        if fit is None:
            raise _FitFailure("No training fit was obtained.")
        covered = _coverage(accepted, camera.image_size)
        if len(covered) != 9:
            rows = ("top", "middle", "bottom")
            columns = ("left", "center", "right")
            missing = [
                f"{row} {column}"
                for y, row in enumerate(rows)
                for x, column in enumerate(columns)
                if (x, y) not in covered
            ]
            raise _FitFailure(
                "Retained training corners must cover all nine image cells. "
                f"Capture more training views with corners in: {', '.join(missing)}."
            )
        if len(holdout) != _HOLDOUT_COUNT:
            raise _FitFailure("Supply exactly five independent hold-out images.")

        errors = []
        for frame in holdout:
            view = _view(target, frame, cancel)
            if view is None:
                raise _FitFailure(
                    f"Hold-out image {frame.image_sha256} has insufficient valid corners."
                )
            errors.append(_holdout_error(view, fit))
        holdout_rms = _rms(errors)
        training_rms = _rms(fit.errors)
        if training_rms > limits.training_rms_px or holdout_rms > limits.holdout_rms_px:
            failures = []
            for label, rms, limit in (
                ("Training", training_rms, limits.training_rms_px),
                ("Independent hold-out", holdout_rms, limits.holdout_rms_px),
            ):
                comparison = "exceeds" if rms > limit else "is within"
                failures.append(
                    f"{label} RMS {rms:.4f} px {comparison} the {limit:.4f} px limit."
                )
            raise _FitFailure(" ".join(failures))
    except _FitFailure as error:
        details = (diagnostic("CALIBRATION_QUALITY", "calibration", str(error)),)
    except cv2.error:
        details = (
            diagnostic(
                "CALIBRATION_QUALITY",
                "calibration",
                "OpenCV could not fit the supplied views.",
            ),
        )
    _check_cancel(cancel)

    evidence: JsonObject = {
        "K": None if fit is None else fit.matrix.tolist(),
        "dist": None if fit is None else fit.distortion.tolist(),
        "training_sha256": [view.digest for view in accepted],
        "holdout_sha256": [frame.image_sha256 for frame in holdout],
        "excluded_sha256": sorted(excluded),
        "training_rms_px": None if fit is None else _rms(fit.errors),
        "holdout_rms_px": holdout_rms,
        "status": "failed" if details else "passed",
    }
    if limits != DEFAULT_INTRINSICS_LIMITS:
        evidence["limits"] = asdict(limits)
    base["intrinsics"] = evidence
    return CalibrationResult(
        "failed" if details else "success",
        encode_document(Slot.CALIBRATION, base),
        details,
    )
