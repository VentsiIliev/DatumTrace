"""Deterministic image-to-plane fitting with independent corner evidence."""

from collections.abc import Iterator
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import combinations
from math import comb, hypot, isfinite, sqrt

import cv2
import numpy as np
from scipy.spatial import ConvexHull, QhullError  # type: ignore[import-untyped]

from datumtrace.calibration.charuco import Board, CharucoTarget, Correspondences
from datumtrace.calibration.intrinsics import (
    CalibrationResult,
    CancelCheck,
    _check_cancel,
    _frame_checks,
)
from datumtrace.calibration_limits import DEFAULT_PLANE_LIMITS, PlaneLimits
from datumtrace.capture.model import Camera, CameraControls, Frame
from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic
from datumtrace.geometry.homography import Points, canonical_matrix, project_points
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import (
    JsonObject,
    Slot,
    WireDocument,
    decode_document,
    encode_document,
)

_MIN_INLIERS = 24
_MAX_SAMPLES = 4096


@dataclass(frozen=True, slots=True)
class PlaneSetup:
    pose_id: str
    board_plane_offset_mm: float


def _quadrants(measured: Points, board: Board) -> set[tuple[bool, bool]]:
    half_x = board.squares_x * board.square_x_mm / 2
    half_y = board.squares_y * board.square_y_mm / 2
    return {(bool(x >= half_x), bool(y >= half_y)) for x, y in measured}


def _split(corners: Correspondences, board: Board) -> tuple[list[int], list[int]]:
    ranked = sorted(
        range(len(corners.ids)),
        key=lambda index: (
            sha256(
                f"datumtrace-plane-v1:{corners.ids[index]}".encode("ascii")
            ).digest(),
            corners.ids[index],
        ),
    )
    half_x = board.squares_x * board.square_x_mm / 2
    half_y = board.squares_y * board.square_y_mm / 2
    first: dict[tuple[bool, bool], int] = {}
    for index in ranked:
        x, y = corners.object_points[index, :2]
        first.setdefault((bool(x >= half_x), bool(y >= half_y)), index)
    if len(first) != 4:
        raise ValueError("Plane observations must cover all four board quadrants.")
    selected = set(first.values())
    remaining = [index for index in ranked if index not in selected]
    selected.update(remaining[: (len(ranked) + 4) // 5 - len(selected)])
    training = [index for index in range(len(ranked)) if index not in selected]
    return training, sorted(selected)


def _normalize(points: Points) -> tuple[Points, Points]:
    center = points.mean(axis=0)
    shifted = points - center
    mean_distance = float(np.linalg.norm(shifted, axis=1).mean())
    if not isfinite(mean_distance) or mean_distance == 0:
        raise ValueError("Degenerate point normalization.")
    scale = sqrt(2) / mean_distance
    transform = np.array(
        [
            [scale, 0.0, -scale * center[0]],
            [0.0, scale, -scale * center[1]],
            [0.0, 0.0, 1.0],
        ]
    )
    return shifted * scale, transform


def _dlt(pixels: Points, measured: Points) -> Points:
    uv, source = _normalize(pixels)
    xy, destination = _normalize(measured)
    homogeneous = np.column_stack((uv, np.ones(len(uv))))
    equations = np.zeros((2 * len(uv), 9))
    equations[::2, :3] = homogeneous
    equations[1::2, 3:6] = homogeneous
    equations[::2, 6:] = -xy[:, :1] * homogeneous
    equations[1::2, 6:] = -xy[:, 1:] * homogeneous
    _, singular, vectors = np.linalg.svd(equations, full_matrices=len(uv) == 4)
    if singular[7] <= max(equations.shape) * np.finfo(np.float64).eps * singular[0]:
        raise ValueError("Rank-deficient homography.")
    result = canonical_matrix(
        np.linalg.solve(destination, vectors[-1].reshape(3, 3) @ source)
    )
    if not np.isfinite(np.linalg.inv(result)).all():
        raise ValueError("The homography inverse is nonfinite.")
    return result


def _samples(count: int) -> Iterator[tuple[int, ...]]:
    if comb(count, 4) <= _MAX_SAMPLES:
        yield from combinations(range(count), 4)
        return
    generator = np.random.Generator(np.random.PCG64(0))
    seen: set[tuple[int, ...]] = set()
    for _ in range(16384):
        sample = tuple(sorted(map(int, generator.choice(count, size=4, replace=False))))
        if sample not in seen:
            seen.add(sample)
            yield sample
            if len(seen) == _MAX_SAMPLES:
                return


def _residuals(matrix: Points, pixels: Points, measured: Points) -> Points:
    return np.linalg.norm(
        project_points(matrix, pixels, connected=False) - measured, axis=1
    )


def _fit(
    pixels: Points,
    measured: Points,
    cancel: CancelCheck | None,
    inlier_threshold: float,
) -> tuple[Points, list[int]]:
    best_key: tuple[int, float, tuple[int, ...]] | None = None
    best: list[int] = []
    for sample in _samples(len(pixels)):
        _check_cancel(cancel)
        indices = list(sample)
        try:
            candidate = _dlt(pixels[indices], measured[indices])
            project_points(candidate, pixels[indices])
            errors = _residuals(candidate, pixels, measured)
        except (ValueError, np.linalg.LinAlgError):
            continue
        indices = np.flatnonzero(errors <= inlier_threshold).tolist()
        key = (-len(indices), float(np.sum(errors[indices] ** 2)), sample)
        if best_key is None or key < best_key:
            best_key, best = key, indices

    for _ in range(3):
        if len(best) < 4:
            break
        matrix = _dlt(pixels[best], measured[best])
        errors = _residuals(matrix, pixels, measured)
        updated = np.flatnonzero(errors <= inlier_threshold).tolist()
        if updated == best:
            return matrix, best
        best = updated
    raise ValueError("Plane fitting could not find a stable training inlier set.")


def _measure_plane(
    frame: Frame,
    board: Board,
    intrinsics: JsonObject,
    evidence: JsonObject,
    cancel: CancelCheck | None,
    limits: PlaneLimits,
) -> None:
    corners = CharucoTarget(board).detect(frame)
    if corners is None or len(corners.ids) < 30:
        raise ValueError("Plane fitting requires at least 30 valid board corner IDs.")
    train, holdout = _split(corners, board)
    measured = corners.object_points[:, :2]
    camera_matrix = np.asarray(intrinsics["K"], dtype=np.float64)
    dist = np.asarray(intrinsics["dist"], dtype=np.float64)
    pixels = np.asarray(
        cv2.undistortPoints(
            corners.pixels.reshape(-1, 1, 2), camera_matrix, dist, P=camera_matrix
        ),
        dtype=np.float64,
    ).reshape(-1, 2)
    if not np.isfinite(pixels).all():
        raise ValueError("Undistorted plane corners are nonfinite.")
    evidence["training_ids"] = [corners.ids[index] for index in train]
    evidence["holdout_ids"] = [corners.ids[index] for index in holdout]
    matrix, indices = _fit(
        pixels[train], measured[train], cancel, limits.inlier_residual_mm
    )
    inliers = [train[index] for index in indices]
    evidence["inlier_ids"] = [corners.ids[index] for index in inliers]
    quadrant_count = len(_quadrants(measured[inliers], board))
    minimum = max(_MIN_INLIERS, (limits.inliers_percent * len(train) + 99) // 100)
    if len(inliers) < minimum or quadrant_count != 4:
        fraction = len(inliers) / len(train)
        raise ValueError(
            f"{len(inliers)} of {len(train)} training corners are inliers ({fraction:.1%}). "
            f"At least {minimum} are required ({limits.inliers_percent}% and at least {_MIN_INLIERS} corners). "
            f"Inlier quadrant coverage is {quadrant_count}/4. All four are required."
        )
    hull = measured[inliers][ConvexHull(measured[inliers]).vertices]
    first = min(range(len(hull)), key=lambda index: tuple(hull[index]))
    hull = np.roll(hull, -first, axis=0)
    inverse = canonical_matrix(np.asarray(np.linalg.inv(matrix), dtype=np.float64))
    image_hull = project_points(inverse, hull)
    project_points(
        matrix, np.concatenate((image_hull, pixels[inliers], pixels[holdout]))
    )
    errors = _residuals(matrix, pixels[holdout], measured[holdout])
    if not np.isfinite(errors).all():
        raise ValueError("Plane hold-out residuals are nonfinite.")
    evidence["holdout_errors_mm"] = errors.tolist()
    rms = hypot(*errors) / sqrt(len(errors))
    worst_index = int(np.argmax(errors))
    maximum = float(errors[worst_index])
    if rms > limits.holdout_rms_mm or maximum > limits.holdout_max_mm:
        corner_id = corners.ids[holdout[worst_index]]
        raise ValueError(
            f"Plane hold-out RMS {rms:.4f} mm (limit {limits.holdout_rms_mm:.4f} mm). "
            f"Maximum residual {maximum:.4f} mm (limit {limits.holdout_max_mm:.4f} mm) "
            f"at board corner ID {corner_id}."
        )
    evidence["H"] = matrix.tolist()
    evidence["hull_mm"] = hull.tolist()
    evidence["status"] = "passed"


def calibrate_plane(
    frame: Frame,
    profile: WireDocument,
    setup: PlaneSetup,
    *,
    cancel: CancelCheck | None,
    limits: PlaneLimits = DEFAULT_PLANE_LIMITS,
) -> CalibrationResult:
    _check_cancel(cancel)
    if profile.slot is not Slot.CALIBRATION:
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Expected a calibration profile.")
        )
    profile = decode_document(Slot.CALIBRATION, profile.data)
    validate_relationships(profile)
    values = profile.as_dict()
    intrinsics = values["intrinsics"]
    if intrinsics is None or intrinsics["status"] != "passed":
        raise ContractError(
            diagnostic("STALE_CALIBRATION", "calibration", pointer="/intrinsics")
        )
    camera_values = values["camera"]
    camera = Camera(
        camera_values["source_id"],
        tuple(camera_values["image_size"]),
        CameraControls(**camera_values["controls"]),
        camera_values["undistortion"],
    )
    _frame_checks((frame,), camera)
    if (
        not isinstance(setup.pose_id, str)
        or not setup.pose_id.strip()
        or type(setup.board_plane_offset_mm) not in (int, float)
        or not isfinite(setup.board_plane_offset_mm)
    ):
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA",
                "project",
                "Expected a pose ID and finite board-plane offset.",
            )
        )
    board = Board(
        **{key: value for key, value in values["board"].items() if key != "schema"}
    )
    evidence: JsonObject = {
        "pose_id": setup.pose_id,
        "board_plane_offset_mm": setup.board_plane_offset_mm,
        "image_sha256": frame.image_sha256,
        "training_ids": [],
        "holdout_ids": [],
        "inlier_ids": [],
        "holdout_errors_mm": None,
        "H": None,
        "hull_mm": None,
        "status": "failed",
    }
    if limits != DEFAULT_PLANE_LIMITS:
        evidence["limits"] = asdict(limits)
    details: tuple[Diagnostic, ...]
    try:
        _measure_plane(frame, board, intrinsics, evidence, cancel, limits)
    except (cv2.error, QhullError, np.linalg.LinAlgError):
        details = (
            diagnostic(
                "CALIBRATION_QUALITY",
                "calibration",
                "Could not compute a valid plane mapping.",
            ),
        )
    except ContractError:
        raise
    except ValueError as error:
        details = (diagnostic("CALIBRATION_QUALITY", "calibration", str(error)),)
    else:
        details = ()
    _check_cancel(cancel)
    values["plane"] = evidence
    values["verification"] = None
    return CalibrationResult(
        "failed" if details else "success",
        encode_document(Slot.CALIBRATION, values),
        details,
    )
