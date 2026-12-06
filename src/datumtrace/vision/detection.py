"""Deterministic masked pixel analysis for the metric detector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import label  # type: ignore[import-untyped]
from skimage.measure import find_contours  # type: ignore[import-untyped]

from datumtrace.capture.model import Frame
from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.geometry.homography import Points
from datumtrace.geometry.model import WorkArea
from datumtrace.project.wire import Digest
from datumtrace.vision.pixels import Mask, masked_gaussian, otsu_level, undistort
from datumtrace.vision.roi import (
    WorkAreaRaster,
    boundary_contact,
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
        if boundary_contact(work_area, xy, support):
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
