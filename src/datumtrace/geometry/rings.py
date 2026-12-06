"""Metric ring validation and canonical ordering for Stage 2 handoffs."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from shapely.geometry import Polygon  # type: ignore[import-untyped]

from datumtrace.diagnostics import ContractError, DiagnosticCode, diagnostic
from datumtrace.geometry.homography import Points, project_points

PointMm = tuple[float, float]


@dataclass(frozen=True, slots=True)
class MetricRing:
    id: int
    role: Literal["outer", "hole"]
    parent: int | None
    points_mm: tuple[PointMm, ...]


def _failure(code: DiagnosticCode, message: str) -> ContractError:
    return ContractError(diagnostic(code, "vision", message))


def _open_points(path: NDArray[np.float64]) -> NDArray[np.float64]:
    points = np.asarray(path, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2 or not np.isfinite(points).all():
        raise _failure("INVALID_TOPOLOGY", "A contour must contain finite x/y samples.")
    if len(points) < 4 or not np.array_equal(points[0], points[-1]):
        raise _failure("OPEN_RING", "A metric contour is open or degenerate.")
    keep = np.ones(len(points), dtype=np.bool_)
    keep[1:] = np.any(points[1:] != points[:-1], axis=1)
    points = points[keep]
    if len(points) > 1 and np.array_equal(points[0], points[-1]):
        points = points[:-1]
    if len(points) < 3 or len({tuple(point) for point in points}) != len(points):
        raise _failure(
            "INVALID_TOPOLOGY",
            "A contour has fewer than three unique samples or a nonadjacent repeated point.",
        )
    return points


def _containment_depth(index: int, parents: list[int | None]) -> int:
    depth = 0
    parent = parents[index]
    while parent is not None:
        depth += 1
        parent = parents[parent]
    return depth


def _canonical(points: NDArray[np.float64], *, ccw: bool) -> tuple[PointMm, ...]:
    area2 = float(
        np.sum(
            points[:, 0] * np.roll(points[:, 1], -1)
            - np.roll(points[:, 0], -1) * points[:, 1]
        )
    )
    if not isfinite(area2) or area2 == 0:
        raise _failure(
            "INVALID_TOPOLOGY", "A projected ring has zero or nonfinite area."
        )
    if (area2 > 0) != ccw:
        points = points[::-1]
    start = min(
        range(len(points)), key=lambda index: (points[index, 0], points[index, 1])
    )
    ordered = np.roll(points, -start, axis=0)
    return tuple((float(x), float(y)) for x, y in ordered)


def canonical_metric_rings(
    contours_xy: tuple[Points, ...],
    homography: Points,
    hull_mm: Points,
) -> tuple[MetricRing, ...]:
    """Project full-frame pixel contours and enforce the single-outer contract."""
    if len(contours_xy) == 0:
        raise _failure("NO_PART", "No subpixel contours were supplied.")
    hull = np.asarray(hull_mm, dtype=np.float64)
    if (
        hull.ndim != 2
        or hull.shape[1] != 2
        or len(hull) < 3
        or not np.isfinite(hull).all()
    ):
        raise _failure("OUTSIDE_REGION", "The calibrated plane hull is invalid.")
    domain = Polygon(hull)
    if not domain.is_valid or domain.area <= 0 or not domain.equals(domain.convex_hull):
        raise _failure("OUTSIDE_REGION", "The calibrated plane hull is invalid.")

    projected: list[NDArray[np.float64]] = []
    polygons: list[Polygon] = []
    for path in contours_xy:
        pixels = _open_points(path)
        try:
            metric = project_points(homography, pixels, connected=True)
        except ValueError as error:
            raise _failure("OUTSIDE_REGION", str(error)) from error
        if not np.isfinite(metric).all():
            raise _failure(
                "OUTSIDE_REGION", "Projection produced nonfinite metric points."
            )
        polygon = Polygon(metric)
        if not polygon.is_valid or polygon.area <= 0:
            raise _failure(
                "INVALID_TOPOLOGY",
                "A projected contour self-intersects or has zero area.",
            )
        if not domain.covers(polygon):
            raise _failure(
                "OUTSIDE_REGION",
                "A measured contour extends outside the validated plane hull.",
            )
        projected.append(metric)
        polygons.append(polygon)

    for index, boundary in enumerate(polygons):
        if any(
            boundary.boundary.intersects(other.boundary) for other in polygons[:index]
        ):
            raise _failure(
                "INVALID_TOPOLOGY", "Measured ring boundaries touch or intersect."
            )
    parents: list[int | None] = []
    for index, polygon in enumerate(polygons):
        containers = [
            other
            for other, candidate in enumerate(polygons)
            if other != index and candidate.contains(polygon)
        ]
        parents.append(
            min(containers, key=lambda other: polygons[other].area)
            if containers
            else None
        )
    roots = [index for index, parent in enumerate(parents) if parent is None]
    if len(roots) != 1:
        raise _failure(
            "MULTIPLE_OUTERS",
            "Exactly one disconnected outer material ring is supported.",
        )
    depths = [_containment_depth(index, parents) for index in range(len(polygons))]
    if any(depth > 1 for depth in depths):
        raise _failure("INVALID_TOPOLOGY", "Nested material islands are unsupported.")

    outer_index = roots[0]
    hole_indices = [index for index, depth in enumerate(depths) if depth == 1]
    outer_points = _canonical(projected[outer_index], ccw=True)
    ordered_holes = sorted(
        _canonical(projected[index], ccw=False) for index in hole_indices
    )
    return (
        MetricRing(0, "outer", None, outer_points),
        *(
            MetricRing(index, "hole", 0, points)
            for index, points in enumerate(ordered_holes, start=1)
        ),
    )
