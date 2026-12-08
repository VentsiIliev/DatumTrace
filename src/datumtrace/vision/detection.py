"""Deterministic masked pixel analysis for the metric detector."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import version
from typing import Literal

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import label  # type: ignore[import-untyped]
from skimage.measure import find_contours  # type: ignore[import-untyped]

from datumtrace.capture.model import Frame
from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic
from datumtrace.geometry.homography import Points
from datumtrace.geometry.model import WorkArea
from datumtrace.geometry.rings import MetricRing, canonical_metric_rings
from datumtrace.project.evidence import (
    CaptureRecord,
    Verification,
    calibration_digest,
    check_capture_setup,
)
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    canonical_digest,
    encode_document,
)
from datumtrace.vision.pixels import Mask, masked_gaussian, otsu_level, undistort
from datumtrace.vision.roi import (
    WorkAreaRaster,
    _boundary_contact,
    rasterize_work_area,
)

Gray = NDArray[np.uint8]
FloatImage = NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class PixelAnalysis:
    undistorted: Gray
    valid_remap_mask: Mask
    raster: WorkAreaRaster
    smoothed: FloatImage
    threshold_level: float
    signed_score: FloatImage
    foreground: Mask
    components: NDArray[np.int32]
    contours_xy: tuple[Points, ...]


@dataclass(frozen=True, slots=True)
class UndistortedPreview:
    """Owned full-frame undistorted pixels and their remap support mask."""

    gray8: Gray
    valid_remap_mask: Mask


@dataclass(frozen=True, slots=True)
class DetectionSettings:
    threshold: int | Literal["auto"]
    polarity: Literal["dark_on_light", "light_on_dark"]
    flatten: bool = False


@dataclass(frozen=True, slots=True)
class FlatField:
    frame: Frame
    imaging_signature: Digest
    pose_id: str
    session_id: str


@dataclass(frozen=True, slots=True)
class Provenance:
    kind: Literal["verified_capture", "unverified", "synthetic"]
    image_sha256: Digest | None
    calibration_sha256: Digest | None
    capture: CaptureRecord | None
    verification: Verification | None
    work_area: WorkArea | None
    work_area_sha256: Digest | None
    flat_field_sha256: Digest | None
    algorithm_id: str
    settings: DetectionSettings
    threshold_level: float | None
    diagnostics: tuple[Diagnostic, ...]


@dataclass(frozen=True, slots=True)
class Rings:
    inputs: Provenance
    rings: tuple[MetricRing, ...]

    def to_document(self) -> WireDocument:
        inputs = self.inputs
        capture = None
        if inputs.capture is not None:
            record = inputs.capture
            capture = {
                "schema": 1,
                "source_kind": record.source_kind,
                "confirmation": record.confirmation,
                "source_id": record.source_id,
                "image_sha256": record.image_sha256,
                "image_size": list(record.image_size),
                "session_id": record.session_id,
                "pose_id": record.pose_id,
                "captured_at": record.captured_at.isoformat().replace("+00:00", "Z"),
                "imaging_signature": record.imaging_signature,
                "calibration_sha256": record.calibration_sha256,
                "verification_sha256": record.verification_sha256,
            }
        verification = None
        if inputs.verification is not None:
            verification_record = inputs.verification
            verification = {
                "session_id": verification_record.session_id,
                "pose_id": verification_record.pose_id,
                "calibration_sha256": verification_record.calibration_sha256,
                "reference_sha256": verification_record.reference_sha256,
                "reference_image_sha256": verification_record.reference_image_sha256,
                "reference_id": verification_record.reference_id,
                "feature_id": verification_record.feature_id,
                "reference_mm": verification_record.reference_mm,
                "measured_mm": verification_record.measured_mm,
                "verified_at": verification_record.verified_at.isoformat().replace(
                    "+00:00", "Z"
                ),
                "status": verification_record.status,
            }
            if verification_record.work_area_sha256 is not None:
                verification["work_area_sha256"] = verification_record.work_area_sha256
            if verification_record.reference_tolerance_mm is not None:
                verification["reference_tolerance_mm"] = (
                    verification_record.reference_tolerance_mm
                )
            if verification_record.reused_reference_session_id is not None:
                verification["reused_reference_session_id"] = (
                    verification_record.reused_reference_session_id
                )
        work_area = None if inputs.work_area is None else inputs.work_area.as_dict()
        values: JsonObject = {
            "schema": 1,
            "frame": "plane_mm",
            "inputs": {
                "kind": inputs.kind,
                "image_sha256": inputs.image_sha256,
                "calibration_sha256": inputs.calibration_sha256,
                "capture": capture,
                "verification": verification,
                "work_area": work_area,
                "work_area_sha256": inputs.work_area_sha256,
                "flat_field_sha256": inputs.flat_field_sha256,
                "algorithm_id": inputs.algorithm_id,
                "settings": {
                    "threshold": inputs.settings.threshold,
                    "polarity": inputs.settings.polarity,
                    "flatten": inputs.settings.flatten,
                },
                "threshold_level": inputs.threshold_level,
                "diagnostics": [],
            },
            "rings": [
                {
                    "id": ring.id,
                    "role": ring.role,
                    "parent": ring.parent,
                    "closed": True,
                    "points_mm": [list(point) for point in ring.points_mm],
                }
                for ring in self.rings
            ],
        }
        document = encode_document(Slot.RINGS, values)
        validate_relationships(document)
        return document


@dataclass(frozen=True, slots=True)
class DetectionStats:
    valid_pixel_count: int
    bbox_px: tuple[int, int, int, int]
    selected_fraction: float


@dataclass(frozen=True, slots=True)
class DetectionResult:
    status: Literal["success", "failed"]
    rings: Rings | None
    overlay_png: bytes | None
    stats: DetectionStats | None
    diagnostics: tuple[Diagnostic, ...]


def analyze_frame(
    frame: Frame,
    camera_matrix: Points,
    distortion: Points,
    work_area: WorkArea,
    *,
    imaging_signature: Digest,
    pose_id: str,
    threshold: float | Literal["auto"] = "auto",
    polarity: Literal["dark_on_light", "light_on_dark"] = "dark_on_light",
    flat_field: Frame | None = None,
) -> PixelAnalysis:
    """Undistort, mask, normalize, threshold and extract original subpixel paths.

    Capture/profile compatibility and Work Area binding are resolved by the app
    before this pixel-only operation is called.
    """
    if work_area.image_size != frame.image_size:
        raise ContractError(
            diagnostic(
                "STALE_WORK_AREA",
                "vision",
                "Work Area image size does not match the frame.",
            )
        )
    if work_area.imaging_signature != imaging_signature or work_area.pose_id != pose_id:
        raise ContractError(
            diagnostic(
                "STALE_WORK_AREA",
                "vision",
                "Work Area is unbound or incompatible with the current imaging setup.",
            )
        )
    if polarity not in ("dark_on_light", "light_on_dark"):
        raise ContractError(
            diagnostic("INVALID_ARGUMENT", "vision", "Unknown foreground polarity.")
        )
    if threshold != "auto" and (
        not np.isfinite(threshold) or threshold < 0 or threshold > 255
    ):
        raise ContractError(
            diagnostic(
                "INVALID_ARGUMENT",
                "vision",
                "Manual threshold must be finite and between 0 and 255.",
            )
        )

    image, support = undistort(frame, camera_matrix, distortion)
    raster = rasterize_work_area(work_area, support)
    x0, y0, x1, y1 = raster.bbox_px
    valid = raster.selected_mask & raster.valid_mask
    crop = image[y0:y1, x0:x1]
    if flat_field is not None:
        if flat_field.image_size != frame.image_size:
            raise ContractError(
                diagnostic(
                    "STALE_FLAT_FIELD",
                    "vision",
                    "Flat field image dimensions do not match the frame.",
                )
            )
        flat, flat_support = undistort(flat_field, camera_matrix, distortion)
        flat_crop = flat[y0:y1, x0:x1]
        if np.any(valid & ~flat_support[y0:y1, x0:x1]):
            raise ContractError(
                diagnostic(
                    "STALE_FLAT_FIELD",
                    "vision",
                    "Flat field lacks valid support in the selected region.",
                )
            )
        values = flat_crop[valid].astype(np.float64)
        if values.size == 0 or not np.isfinite(values).all() or np.any(values <= 0):
            raise ContractError(diagnostic("INVALID_FLAT_FIELD", "vision"))
        median = float(np.median(values))
        crop = np.clip(
            crop.astype(np.float64) * median / flat_crop.astype(np.float64), 0.0, 255.0
        )
    smoothed = np.asarray(masked_gaussian(crop, valid), dtype=np.float64)
    try:
        level = otsu_level(smoothed[valid]) if threshold == "auto" else float(threshold)
    except (ValueError, FloatingPointError) as error:
        raise ContractError(diagnostic("ROI_EMPTY", "vision", str(error))) from error
    signed = level - smoothed if polarity == "dark_on_light" else smoothed - level
    foreground = (signed > 0) & valid
    # Test all foreground centers against the boundary band before extracting
    # or validating any path, so an open clipped silhouette gets the right code.
    if np.any(foreground & ~raster.usable_mask):
        raise ContractError(diagnostic("ROI_BOUNDARY_CONTACT", "vision"))
    labels, count = label(foreground, structure=np.ones((3, 3), dtype=np.uint8))
    if count == 0:
        raise ContractError(diagnostic("NO_PART", "vision"))
    if count > 1:
        raise ContractError(diagnostic("MULTIPLE_OUTERS", "vision"))
    paths = find_contours(
        signed,
        level=0.0,
        fully_connected="high",
        mask=valid,
    )
    contours: list[Points] = []
    for path in paths:
        xy = np.asarray(path[:, ::-1], dtype=np.float64)
        xy[:, 0] += x0
        xy[:, 1] += y0
        if _boundary_contact(work_area, xy, support, raster.bbox_px):
            raise ContractError(diagnostic("ROI_BOUNDARY_CONTACT", "vision"))
        if not np.array_equal(xy[0], xy[-1]):
            raise ContractError(diagnostic("OPEN_RING", "vision"))
        contours.append(xy)
    if not contours:
        raise ContractError(diagnostic("NO_PART", "vision"))
    components = np.asarray(labels, dtype=np.int32)
    for array in (
        image,
        support,
        smoothed,
        signed,
        foreground,
        components,
        *contours,
    ):
        array.setflags(write=False)
    return PixelAnalysis(
        image,
        support,
        raster,
        smoothed,
        level,
        signed,
        foreground,
        components,
        tuple(contours),
    )


def undistorted_preview(frame: Frame, profile: WireDocument) -> UndistortedPreview:
    """Prepare the frozen editor view through the detector's exact remap path."""
    if profile.slot is not Slot.CALIBRATION:
        raise ContractError(diagnostic("INVALID_SCHEMA", "calibration"))
    values = profile.as_dict()
    camera = values["camera"]
    intrinsics = values["intrinsics"]
    if (
        intrinsics is None
        or intrinsics["status"] != "passed"
        or camera["image_size"] != list(frame.image_size)
    ):
        raise ContractError(
            diagnostic(
                "STALE_CALIBRATION",
                "calibration",
                "A passing calibration at the source image size is required for an undistorted Work Area view.",
            )
        )
    gray, valid = undistort(
        frame,
        np.asarray(intrinsics["K"], dtype=np.float64),
        np.asarray(intrinsics["dist"], dtype=np.float64),
    )
    gray = gray.copy()
    valid = valid.copy()
    gray.setflags(write=False)
    valid.setflags(write=False)
    return UndistortedPreview(gray, valid)


def detect_frame(
    frame: Frame,
    profile: WireDocument,
    settings: DetectionSettings,
    *,
    capture: CaptureRecord,
    work_area: WorkArea | None = None,
    flat_field: FlatField | None = None,
) -> DetectionResult:
    """Run verified Stage 2 detection and assemble canonical rings evidence."""
    try:
        if profile.slot is not Slot.CALIBRATION:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA", "project", "Expected a calibration profile."
                )
            )
        if (
            capture.image_sha256 != frame.image_sha256
            or capture.image_size != frame.image_size
        ):
            raise ContractError(
                diagnostic(
                    "ARTIFACT_MISMATCH",
                    "project",
                    "Capture record does not identify this source frame.",
                )
            )
        if capture.source_id != frame.source_id:
            raise ContractError(
                diagnostic(
                    "ARTIFACT_MISMATCH",
                    "project",
                    "Capture source does not match the frame.",
                )
            )
        check_capture_setup(
            capture,
            profile,
            session_id=capture.session_id,
            operation_time=capture.captured_at,
        )
        values = profile.as_dict()
        intrinsics = values["intrinsics"]
        plane = values["plane"]
        if (
            intrinsics is None
            or plane is None
            or plane["H"] is None
            or plane["hull_mm"] is None
        ):
            raise ContractError(diagnostic("STALE_CALIBRATION", "calibration"))
        if settings.flatten != (flat_field is not None):
            raise ContractError(
                diagnostic(
                    "INVALID_FLAT_FIELD",
                    "vision",
                    "Flat-field settings and record must be enabled together.",
                )
            )
        if flat_field is not None and (
            flat_field.imaging_signature != capture.imaging_signature
            or flat_field.pose_id != capture.pose_id
            or flat_field.session_id != capture.session_id
        ):
            raise ContractError(diagnostic("STALE_FLAT_FIELD", "vision"))
        area = work_area or WorkArea.full_frame(
            capture.image_size,
            imaging_signature=capture.imaging_signature,
            pose_id=capture.pose_id,
        )
        analysis = analyze_frame(
            frame,
            np.asarray(intrinsics["K"], dtype=np.float64),
            np.asarray(intrinsics["dist"], dtype=np.float64),
            area,
            imaging_signature=capture.imaging_signature,
            pose_id=capture.pose_id,
            threshold=settings.threshold,
            polarity=settings.polarity,
            flat_field=None if flat_field is None else flat_field.frame,
        )
        metric_rings = canonical_metric_rings(
            analysis.contours_xy,
            np.asarray(plane["H"], dtype=np.float64),
            np.asarray(plane["hull_mm"], dtype=np.float64),
        )
        verification_values = values["verification"]
        if verification_values is None:
            raise ContractError(diagnostic("STALE_CALIBRATION", "calibration"))
        provenance = Provenance(
            kind="verified_capture",
            image_sha256=capture.image_sha256,
            calibration_sha256=calibration_digest(profile),
            capture=capture,
            verification=Verification._from_values(verification_values),
            work_area=area,
            work_area_sha256=canonical_digest(area.as_dict()),
            flat_field_sha256=None
            if flat_field is None
            else flat_field.frame.image_sha256,
            algorithm_id=(
                f"datumtrace-vision-v1-cv{cv2.__version__}-np{np.__version__}"
                f"-scipy{version('scipy')}-skimage{version('scikit-image')}"
            ),
            settings=settings,
            threshold_level=analysis.threshold_level,
            diagnostics=(),
        )
        rings = Rings(provenance, metric_rings)
        rings.to_document()  # Validate the exact normative schema and relationships.
        overlay = cv2.cvtColor(analysis.undistorted, cv2.COLOR_GRAY2BGR)
        for contour in analysis.contours_xy:
            cv2.polylines(
                overlay,
                [np.rint(contour).astype(np.int32).reshape((-1, 1, 2))],
                isClosed=True,
                color=(0, 255, 0),
                thickness=1,
                lineType=cv2.LINE_AA,
            )
        encoded, buffer = cv2.imencode(".png", overlay)
        bbox = analysis.raster.bbox_px
        stats = DetectionStats(
            int(
                np.count_nonzero(
                    analysis.raster.selected_mask & analysis.raster.valid_mask
                )
            ),
            bbox,
            analysis.raster.selected_fraction,
        )
        return DetectionResult(
            "success", rings, bytes(buffer) if encoded else None, stats, ()
        )
    except ContractError as error:
        return DetectionResult("failed", None, None, None, (error.detail,))
