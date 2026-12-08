"""Work Area validation, pixel-center rasterization and cropped mask support."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree  # type: ignore[import-untyped]

from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.geometry.model import PointPx, WorkArea
from datumtrace.project.wire import Digest, Slot, read_document

Mask = NDArray[np.bool_]


@dataclass(frozen=True, slots=True)
class WorkAreaRaster:
    """Effective crop and masks, all indexed in crop-local pixel coordinates."""

    bbox_px: tuple[int, int, int, int]
    selected_mask: Mask
    valid_mask: Mask
    usable_mask: Mask
    valid_pixel_count: int
    selected_fraction: float


def _point_segment_distance(
    points: NDArray[np.float64], a: PointPx, b: PointPx
) -> NDArray[np.float64]:
    start = np.asarray(a, dtype=np.float64)
    edge = np.asarray(b, dtype=np.float64) - start
    length2 = float(edge @ edge)
    if length2 == 0:
        return np.linalg.norm(points - start, axis=-1)
    t = np.clip(np.sum((points - start) * edge, axis=-1) / length2, 0.0, 1.0)
    return np.linalg.norm(points - (start + t[..., None] * edge), axis=-1)


def _inside(
    points: NDArray[np.float64], vertices: tuple[PointPx, ...]
) -> NDArray[np.bool_]:
    x, y = points[..., 0], points[..., 1]
    inside = np.zeros(x.shape, dtype=np.bool_)
    boundary = np.zeros(x.shape, dtype=np.bool_)
    for (ax, ay), (bx, by) in zip(vertices, vertices[1:] + vertices[:1]):
        cross = (x - ax) * (by - ay) - (y - ay) * (bx - ax)
        boundary |= (
            (cross == 0.0)
            & (x >= min(ax, bx))
            & (x <= max(ax, bx))
            & (y >= min(ay, by))
            & (y <= max(ay, by))
        )
        crosses = (ay > y) != (by > y)
        intersection = (bx - ax) * (y - ay) / ((by - ay) if by != ay else 1.0) + ax
        inside ^= crosses & (x < intersection)
    return inside | boundary


def _edge_distance(
    points: NDArray[np.float64], vertices: tuple[PointPx, ...]
) -> NDArray[np.float64]:
    distance = np.full(points.shape[:-1], np.inf, dtype=np.float64)
    for a, b in zip(vertices, vertices[1:] + vertices[:1]):
        np.minimum(distance, _point_segment_distance(points, a, b), out=distance)
    return distance


def rasterize_work_area(
    area: WorkArea, valid_remap_mask: NDArray[np.bool_]
) -> WorkAreaRaster:
    """Rasterize by undistorted pixel centers and return a minimal half-open crop."""
    width, height = area.image_size
    valid = np.asarray(valid_remap_mask)
    if valid.dtype != np.bool_ or valid.shape != (height, width):
        raise ContractError(
            diagnostic(
                "INVALID_WORK_AREA",
                "vision",
                "Valid-remap mask must be boolean and match the Work Area image size.",
            )
        )
    vertices = area.vertices_px
    x0 = max(0, int(np.ceil(min(x for x, _ in vertices))))
    x1 = min(width, int(np.floor(max(x for x, _ in vertices))) + 1)
    y0 = max(0, int(np.ceil(min(y for _, y in vertices))))
    y1 = min(height, int(np.floor(max(y for _, y in vertices))) + 1)
    if x0 >= x1 or y0 >= y1:
        raise ContractError(diagnostic("ROI_EMPTY", "vision"))
    yy, xx = np.mgrid[y0:y1, x0:x1]
    if area.selection_mode == "rectangle":
        # The crop already includes exactly the centers inside a rectangle.
        selected = np.ones(xx.shape, dtype=np.bool_)
        low_x, low_y = vertices[0]
        high_x, high_y = vertices[2]
        edge_distance = np.minimum.reduce(
            (xx - low_x, high_x - xx, yy - low_y, high_y - yy)
        )
    else:
        centers = np.stack((xx.astype(np.float64), yy.astype(np.float64)), axis=-1)
        selected = _inside(centers, vertices)
        edge_distance = _edge_distance(centers, vertices)
    if not selected.any():
        raise ContractError(diagnostic("ROI_EMPTY", "vision"))
    valid_crop = valid[y0:y1, x0:x1].copy()
    if not np.any(selected & valid_crop):
        raise ContractError(
            diagnostic(
                "ROI_EMPTY",
                "vision",
                "No valid-remap pixel centers remain in the Work Area.",
            )
        )
    image_edge_distance = np.minimum.reduce(
        (xx + 0.5, width - 0.5 - xx, yy + 0.5, height - 0.5 - yy)
    )
    # OpenCV computes Euclidean distance from each valid center to the nearest invalid center.
    if valid.all():
        remap_distance = np.full(valid_crop.shape, np.inf, dtype=np.float64)
    else:
        distance = cv2.distanceTransform(
            valid.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        )
        remap_distance = distance[y0:y1, x0:x1].astype(np.float64)
    margin = area.boundary_margin_px
    safe = (
        (edge_distance > margin)
        & (image_edge_distance > margin)
        & (remap_distance > margin)
    )
    usable = selected & valid_crop & safe
    for mask in (selected, valid_crop, usable):
        mask.setflags(write=False)
    return WorkAreaRaster(
        (x0, y0, x1, y1),
        selected,
        valid_crop,
        usable,
        int(np.count_nonzero(usable)),
        float(np.count_nonzero(selected) / (width * height)),
    )


def boundary_contact(
    area: WorkArea,
    points_px: NDArray[np.float64],
    valid_remap_mask: NDArray[np.bool_],
) -> bool:
    """Return whether any foreground pixel/contour sample enters its safety band."""
    raster = rasterize_work_area(area, valid_remap_mask)
    return _boundary_contact(area, points_px, valid_remap_mask, raster.bbox_px)


def _boundary_contact(
    area: WorkArea,
    points_px: NDArray[np.float64],
    valid_remap_mask: NDArray[np.bool_],
    bbox_px: tuple[int, int, int, int],
) -> bool:
    points = np.asarray(points_px, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2 or not np.isfinite(points).all():
        raise ContractError(
            diagnostic(
                "INVALID_WORK_AREA",
                "vision",
                "Boundary samples must be finite x/y pairs.",
            )
        )
    x0, y0, x1, y1 = bbox_px
    width, height = area.image_size
    margin = area.boundary_margin_px
    if not len(points):
        return False
    if (
        np.any(points < (x0, y0))
        or np.any(points >= (x1, y1))
        or not _inside(points, area.vertices_px).all()
        or np.any(_edge_distance(points, area.vertices_px) <= margin)
        or np.any(points + 0.5 <= margin)
        or np.any((width - 0.5, height - 0.5) - points <= margin)
    ):
        return True
    invalid_y, invalid_x = np.nonzero(~valid_remap_mask)
    return bool(
        invalid_x.size
        and np.any(
            cKDTree(np.column_stack((invalid_x, invalid_y))).query(points)[0] <= margin
        )
    )


def resolve_work_area(
    *,
    image_size: tuple[int, int],
    imaging_signature: Digest,
    pose_id: str,
    explicit: WorkArea | None = None,
    stored_path: Path | None = None,
    full_frame: bool = False,
    roi: tuple[int, int, int, int] | None = None,
    margin_px: int | None = None,
) -> WorkArea:
    """Resolve explicit selection, saved selection, or explicit full-frame intent."""
    choices = sum((explicit is not None, full_frame, roi is not None))
    if choices > 1:
        raise ContractError(
            diagnostic(
                "INVALID_ARGUMENT", "cli", "Choose only one explicit Work Area source."
            )
        )
    if margin_px is not None and (type(margin_px) is not int or margin_px < 0):
        raise ContractError(
            diagnostic(
                "INVALID_WORK_AREA",
                "vision",
                "Work Area margin must be a nonnegative integer.",
            )
        )
    if explicit is not None:
        base = explicit
    elif roi is not None:
        x, y, width, height = roi
        if any(type(value) is not int for value in roi) or width <= 0 or height <= 0:
            raise ContractError(
                diagnostic(
                    "INVALID_WORK_AREA",
                    "vision",
                    "ROI requires integer x/y and positive integer width/height.",
                )
            )
        base = WorkArea.create(
            enabled=True,
            image_size=image_size,
            selection_mode="rectangle",
            vertices_px=(
                (x - 0.5, y - 0.5),
                (x + width - 0.5, y - 0.5),
                (x + width - 0.5, y + height - 0.5),
                (x - 0.5, y + height - 0.5),
            ),
            boundary_margin_px=10 if margin_px is None else margin_px,
            imaging_signature=imaging_signature,
            pose_id=pose_id,
        )
    elif full_frame or stored_path is None:
        base = WorkArea.full_frame(
            image_size,
            boundary_margin_px=10 if margin_px is None else margin_px,
            imaging_signature=imaging_signature,
            pose_id=pose_id,
        )
    else:
        assert stored_path is not None
        base = WorkArea.from_document(read_document(Slot.WORK_AREA, stored_path))
    if margin_px is not None and roi is None:
        base = WorkArea.create(
            enabled=base.enabled,
            image_size=base.image_size,
            selection_mode=base.selection_mode,
            vertices_px=base.vertices_px,
            boundary_margin_px=margin_px,
            imaging_signature=base.imaging_signature,
            pose_id=base.pose_id,
        )
    if (
        base.image_size != image_size
        or base.imaging_signature != imaging_signature
        or base.pose_id != pose_id
    ):
        raise ContractError(
            diagnostic(
                "STALE_WORK_AREA",
                "vision",
                "Work Area does not match the current image size, imaging signature and pose.",
            )
        )
    return base
