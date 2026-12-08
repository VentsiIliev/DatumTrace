"""Independent reference measurement using accepted calibration stages."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from math import isfinite

import cv2
import numpy as np
from shapely.geometry import LineString, Polygon  # type: ignore[import-untyped]

from datumtrace.calibration.intrinsics import (
    CalibrationResult,
    CancelCheck,
    _check_cancel,
    _frame_checks,
)
from datumtrace.calibration_limits import (
    REFERENCE_LIMIT_MM,
    WORKFLOW_REFERENCE_LIMIT_MM,
)
from datumtrace.capture.model import Camera, CameraControls, Frame
from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.geometry.homography import Points, project_points
from datumtrace.geometry.model import WorkArea
from datumtrace.project.evidence import calibration_digest, imaging_signature
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    decode_document,
    encode_document,
)
from datumtrace.vision.detection import analyze_frame
from datumtrace.vision.pixels import full_frame_contours, undistort
from datumtrace.vision.roi import resolve_work_area

_ROUNDED_SIDE_MIN_SPAN = 0.40
_ROUNDED_SIDE_RESIDUAL_MM = 0.15


@dataclass(frozen=True, slots=True)
class Reference:
    reference_id: str
    feature_id: str
    kind: str
    length_mm: float
    short_side_mm: float
    measurement_id: str


def _rectangle_sides(measured: Points) -> tuple[float, float]:
    polygon = Polygon(measured)
    if not polygon.is_valid or polygon.area <= 0:
        raise ValueError("The measured reference contour has invalid topology.")
    # Split the closed contour at opposite extremes so Douglas-Peucker
    # does not preserve an arbitrary starting sample along a straight edge.
    start = int(np.argmax(np.sum((measured - measured.mean(axis=0)) ** 2, axis=1)))
    ring = np.roll(measured, -start, axis=0)
    opposite = int(np.argmax(np.sum((ring - ring[0]) ** 2, axis=1)))
    tolerance = 0.0025 * polygon.length
    first = LineString(ring[: opposite + 1]).simplify(
        tolerance, preserve_topology=False
    )
    second = LineString(np.vstack((ring[opposite:], ring[0]))).simplify(
        tolerance, preserve_topology=False
    )
    vertices = np.vstack(
        (
            np.asarray(first.coords, dtype=np.float64)[:-1],
            np.asarray(second.coords, dtype=np.float64)[:-1],
        )
    )
    proposal = Polygon(vertices) if len(vertices) >= 3 else None
    if (
        proposal is None
        or not proposal.is_valid
        or not proposal.equals(proposal.convex_hull)
    ):
        raise ValueError("The reference does not have a convex rectangle proposal.")
    if len(vertices) < 4:
        raise ValueError("The reference does not have four identifiable edges.")
    rounded = len(vertices) > 4
    if rounded:
        # A rounded outline can still have four straight flanks. Use its
        # enclosing rectangle only to propose the sides and exclude the corners.
        box = polygon.minimum_rotated_rectangle
        if not isinstance(box, Polygon):
            raise ValueError("The reference does not have four identifiable edges.")
        vertices = np.asarray(box.exterior.coords, dtype=np.float64)[:-1]

    edges = np.roll(vertices, -1, axis=0) - vertices
    difference = measured[:, None, :] - vertices[None, :, :]
    parameter = np.clip(
        np.sum(difference * edges, axis=2) / np.sum(edges**2, axis=1), 0, 1
    )
    distance = np.sum((difference - parameter[..., None] * edges) ** 2, axis=2)
    nearest = np.argmin(distance, axis=1)
    trim = 0.25 if rounded else 0.05
    normals = []
    offsets = []
    for edge_index in range(4):
        t = parameter[:, edge_index]
        selected = (nearest == edge_index) & (t >= trim) & (t <= 1 - trim)
        samples = np.unique(measured[selected], axis=0)
        if len(samples) < 3:
            raise ValueError(
                "A reference edge has fewer than three distinct supporting samples."
            )
        center = samples.mean(axis=0)
        _, _, vectors = np.linalg.svd(samples - center, full_matrices=False)
        normal = vectors[-1]
        if rounded and (
            np.ptp(t[selected]) < _ROUNDED_SIDE_MIN_SPAN
            or np.max(np.abs((samples - center) @ normal)) > _ROUNDED_SIDE_RESIDUAL_MM
        ):
            raise ValueError(
                "The reference needs four sufficiently long, straight side sections."
            )
        normals.append(normal)
        offsets.append(float(normal @ center))

    line_normals = np.asarray(normals)
    line_offsets = np.asarray(offsets)
    corners = np.empty((4, 2), dtype=np.float64)
    for index in range(4):
        adjacent = [index - 1, index]
        pair = line_normals[adjacent]
        if abs(float(np.linalg.det(pair))) <= 1e-12:
            raise ValueError(
                "Adjacent fitted reference edges do not intersect reliably."
            )
        corners[index] = np.linalg.solve(pair, line_offsets[adjacent])

    fitted = Polygon(corners)
    if (
        not np.isfinite(corners).all()
        or not fitted.is_valid
        or not fitted.equals(fitted.convex_hull)
    ):
        raise ValueError("The fitted reference corners are nonconvex or invalid.")
    sides = np.roll(corners, -1, axis=0) - corners
    lengths = np.linalg.norm(sides, axis=1)
    if not np.isfinite(lengths).all() or np.any(lengths <= 0):
        raise ValueError("The fitted reference has an invalid side length.")
    directions = sides / lengths[:, None]
    cosines = np.sum(directions * np.roll(directions, -1, axis=0), axis=1)
    if np.any(np.abs(cosines) > np.sin(np.deg2rad(3))):
        raise ValueError(
            "A fitted reference angle differs from 90 degrees by more than 3 degrees."
        )
    if np.any(np.abs(lengths[:2] - lengths[2:]) > 0.30):
        raise ValueError("Opposite fitted reference sides disagree.")
    short, long = sorted((float(lengths[::2].mean()), float(lengths[1::2].mean())))
    if long - short <= 0.30:
        raise ValueError("The reference long and short sides are ambiguous.")
    return short, long


def _measure_reference(
    frame: Frame,
    intrinsics: JsonObject,
    plane: JsonObject,
    work_area: WorkArea | None,
    signature: Digest,
) -> tuple[float, float]:
    matrix = np.asarray(intrinsics["K"], dtype=np.float64)
    distortion = np.asarray(intrinsics["dist"], dtype=np.float64)
    if work_area is None:
        image, valid = undistort(frame, matrix, distortion)
        paths = full_frame_contours(image, valid, margin=10)
    else:
        paths = analyze_frame(
            frame,
            matrix,
            distortion,
            work_area,
            imaging_signature=signature,
            pose_id=plane["pose_id"],
        ).contours_xy
    if len(paths) != 1 or not np.array_equal(paths[0][0], paths[0][-1]):
        raise ValueError(
            "Expected one closed reference contour without holes or distractors."
        )
    measured = project_points(np.asarray(plane["H"], dtype=np.float64), paths[0][:-1])
    if len(measured) < 4 or not Polygon(plane["hull_mm"]).covers(Polygon(measured)):
        raise ValueError("The reference contour extends outside the calibrated hull.")
    return _rectangle_sides(measured)


def verify_reference(
    frame: Frame,
    profile: WireDocument,
    reference: Reference,
    *,
    session_id: str,
    verified_at: datetime,
    cancel: CancelCheck | None,
    work_area: WorkArea | None = None,
    workflow_testing: bool = False,
) -> CalibrationResult:
    _check_cancel(cancel)
    reference_doc = encode_document(Slot.REFERENCE, {"schema": 1, **asdict(reference)})
    validate_relationships(reference_doc)
    if (
        not isinstance(session_id, str)
        or not session_id.strip()
        or not isinstance(verified_at, datetime)
        or verified_at.utcoffset() is None
    ):
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA",
                "project",
                "Expected a session ID and an aware verification timestamp.",
            )
        )
    if profile.slot is not Slot.CALIBRATION:
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Expected a calibration profile.")
        )
    profile = decode_document(Slot.CALIBRATION, profile.data)
    validate_relationships(profile)
    values = profile.as_dict()
    intrinsics, plane = values["intrinsics"], values["plane"]
    if (
        intrinsics is None
        or intrinsics["status"] != "passed"
        or plane is None
        or plane["status"] != "passed"
    ):
        raise ContractError(
            diagnostic(
                "STALE_CALIBRATION",
                "calibration",
                "Reference verification requires passing intrinsics and plane fits.",
            )
        )
    camera_values = values["camera"]
    camera = Camera(
        camera_values["source_id"],
        tuple(camera_values["image_size"]),
        CameraControls(**camera_values["controls"]),
        camera_values["undistortion"],
    )
    _frame_checks((frame,), camera)
    _check_cancel(cancel)
    signature = imaging_signature(profile)
    if work_area is not None:
        work_area = resolve_work_area(
            image_size=frame.image_size,
            imaging_signature=signature,
            pose_id=plane["pose_id"],
            explicit=work_area,
        )

    measured = None
    reason = None
    tolerance = WORKFLOW_REFERENCE_LIMIT_MM if workflow_testing else REFERENCE_LIMIT_MM
    try:
        short, long = _measure_reference(frame, intrinsics, plane, work_area, signature)
        if (
            not isfinite(short)
            or abs(Decimal(str(short)) - Decimal(str(reference.short_side_mm)))
            > tolerance
        ):
            raise ValueError(
                f"Measured short side {short:.3f} mm is outside the ±{tolerance:.2f} mm tolerance "
                f"for the declared {reference.short_side_mm:.3f} mm. "
                f"Measured long side {long:.3f} mm."
            )
        measured = long
        if abs(Decimal(str(long)) - Decimal(str(reference.length_mm))) > tolerance:
            reason = (
                f"Measured long side {long:.3f} mm is outside the ±{tolerance:.2f} mm tolerance "
                f"for the declared {reference.length_mm:.3f} mm."
            )
    except ContractError as error:
        reason = error.detail.message
    except (ValueError, cv2.error, np.linalg.LinAlgError) as error:
        reason = str(error)

    _check_cancel(cancel)
    evidence: JsonObject = {
        "session_id": session_id,
        "pose_id": plane["pose_id"],
        "calibration_sha256": calibration_digest(profile),
        "reference_sha256": reference_doc.digest,
        "reference_image_sha256": frame.image_sha256,
        "reference_id": reference.reference_id,
        "feature_id": reference.feature_id,
        "reference_mm": reference.length_mm,
        "measured_mm": measured,
        "verified_at": verified_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "status": "failed" if reason is not None else "passed",
    }
    if work_area is not None:
        evidence["work_area_sha256"] = work_area.to_document().digest
    if workflow_testing:
        evidence["reference_tolerance_mm"] = float(tolerance)
    values["verification"] = evidence
    details = (
        ()
        if reason is None
        else (diagnostic("REFERENCE_FAILED", "calibration", reason),)
    )
    return CalibrationResult(
        "failed" if details else "success",
        encode_document(Slot.CALIBRATION, values),
        details,
    )
