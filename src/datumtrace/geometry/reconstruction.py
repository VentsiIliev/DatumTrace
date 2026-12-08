"""Deterministic line, arc, circle and polyline reconstruction in plane mm."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil, cos, pi, sin, sqrt, tau
from typing import TypeAlias

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import least_squares  # type: ignore[import-untyped]
from shapely import distance  # type: ignore[import-untyped]
from shapely import points as shapely_points
from shapely.geometry import LineString, Polygon  # type: ignore[import-untyped]

from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic
from datumtrace.geometry.rings import MetricRing
from datumtrace.project.evidence import CaptureRecord, Verification
from datumtrace.project.settings import ReconstructionSettings
from datumtrace.project.wire import JsonObject, Slot, WireDocument
from datumtrace.vision.detection import DetectionSettings, Provenance, Rings

Point = tuple[float, float]
Array = NDArray[np.float64]
RECONSTRUCTION_ID = "datumtrace-cad-fit-v3"


@dataclass(frozen=True, slots=True)
class Line:
    start_mm: Point
    end_mm: Point


@dataclass(frozen=True, slots=True)
class Arc:
    center_mm: Point
    radius_mm: float
    start_rad: float
    sweep_rad: float


@dataclass(frozen=True, slots=True)
class Circle:
    center_mm: Point
    radius_mm: float


@dataclass(frozen=True, slots=True)
class Polyline:
    vertices_mm: tuple[Point, ...]
    bulges: tuple[float, ...]


Primitive: TypeAlias = Line | Arc | Circle | Polyline


@dataclass(frozen=True, slots=True)
class CandidateRing:
    id: int
    fallback: bool
    primitives: tuple[Primitive, ...]


@dataclass(frozen=True, slots=True)
class Candidate:
    origin_plane_mm: Point
    rings: tuple[CandidateRing, ...]

    def to_document(self) -> WireDocument:
        values: JsonObject = {
            "schema": 1,
            "frame": "cad_mm",
            "origin_plane_mm": list(self.origin_plane_mm),
            "rings": [
                {
                    "id": ring.id,
                    "fallback": ring.fallback,
                    "primitives": [_primitive_values(p) for p in ring.primitives],
                }
                for ring in self.rings
            ],
        }
        from datumtrace.project.wire import encode_document

        return encode_document(Slot.CANDIDATE, values)


@dataclass(frozen=True, slots=True)
class GeometryStats:
    ring_count: int
    hole_count: int
    source_vertices: int
    segments: int
    entity_counts: tuple[tuple[str, int], ...]
    max_deviation_mm: float
    rms_deviation_mm: float
    bounds_mm: tuple[float, float, float, float]
    fallback_ring_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Geometry:
    measured: Rings
    candidate: Candidate
    settings: ReconstructionSettings
    reconstruction_id: str
    stats: GeometryStats


def _primitive_values(primitive: Primitive) -> JsonObject:
    if isinstance(primitive, Line):
        return {
            "kind": "line",
            "start_mm": list(primitive.start_mm),
            "end_mm": list(primitive.end_mm),
        }
    if isinstance(primitive, Arc):
        return {
            "kind": "arc",
            "center_mm": list(primitive.center_mm),
            "radius_mm": primitive.radius_mm,
            "start_rad": primitive.start_rad,
            "sweep_rad": primitive.sweep_rad,
        }
    if isinstance(primitive, Circle):
        return {
            "kind": "circle",
            "center_mm": list(primitive.center_mm),
            "radius_mm": primitive.radius_mm,
        }
    return {
        "kind": "polyline",
        "vertices_mm": [list(point) for point in primitive.vertices_mm],
        "bulges": list(primitive.bulges),
    }


def rings_from_document(document: WireDocument) -> Rings:
    """Rehydrate immutable runtime rings from a semantically valid wire value."""
    if document.slot is not Slot.RINGS:
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Expected canonical rings.")
        )
    values = document.as_dict()
    inputs = values["inputs"]
    capture = (
        None
        if inputs["capture"] is None
        else CaptureRecord._from_values(inputs["capture"])
    )
    verification = (
        None
        if inputs["verification"] is None
        else Verification._from_values(inputs["verification"])
    )
    area = None
    if inputs["work_area"] is not None:
        from datumtrace.geometry.model import WorkArea
        from datumtrace.project.wire import encode_document

        area = WorkArea.from_document(
            encode_document(Slot.WORK_AREA, inputs["work_area"])
        )
    details = tuple(
        Diagnostic(
            code=item["code"],
            severity=item["severity"],
            stage=item["stage"],
            message="",
            review_required=item["review_required"],
            ring_id=item.get("ring_id"),
            region_px=None
            if item.get("region_px") is None
            else tuple(item["region_px"]),
        )
        for item in inputs["diagnostics"]
    )
    provenance = Provenance(
        kind=inputs["kind"],
        image_sha256=inputs["image_sha256"],
        calibration_sha256=inputs["calibration_sha256"],
        capture=capture,
        verification=verification,
        work_area=area,
        work_area_sha256=inputs["work_area_sha256"],
        flat_field_sha256=inputs["flat_field_sha256"],
        algorithm_id=inputs["algorithm_id"],
        settings=DetectionSettings(**inputs["settings"]),
        threshold_level=inputs["threshold_level"],
        diagnostics=details,
    )
    metric_rings = tuple(
        MetricRing(
            id=ring["id"],
            role=ring["role"],
            parent=ring["parent"],
            points_mm=tuple(tuple(point) for point in ring["points_mm"]),
        )
        for ring in values["rings"]
    )
    return Rings(provenance, metric_rings)


def _circle_fit(points: Array) -> tuple[Point, float, Array] | None:
    center = np.mean(points, axis=0)
    centered = points - center
    scale = float(np.sqrt(np.mean(np.sum(centered * centered, axis=1))))
    if not np.isfinite(scale) or scale <= 1e-12:
        return None
    normalized = centered / scale
    x, y = normalized[:, 0], normalized[:, 1]
    design = np.column_stack((2 * x, 2 * y, np.ones(len(points))))
    target = x * x + y * y
    solution, _, rank, _ = np.linalg.lstsq(design, target, rcond=None)
    if rank < 3:
        return None
    initial_center = solution[:2]
    radius_squared = float(solution[2] + np.dot(initial_center, initial_center))
    if not np.isfinite(radius_squared) or radius_squared <= 0:
        return None
    initial_radius = sqrt(radius_squared)

    def residual(parameters: Array) -> Array:
        return np.linalg.norm(normalized - parameters[:2], axis=1) - parameters[2]

    refined = least_squares(
        residual,
        np.array([*initial_center, initial_radius]),
        bounds=(np.array([-np.inf, -np.inf, 1e-8]), np.array([np.inf, np.inf, np.inf])),
        ftol=1e-12,
        xtol=1e-12,
        gtol=1e-12,
        max_nfev=100,
    )
    if not refined.success or not np.isfinite(refined.x).all():
        return None
    fitted_center = center + refined.x[:2] * scale
    radius = float(refined.x[2] * scale)
    errors = np.linalg.norm(points - fitted_center, axis=1) - radius
    return (float(fitted_center[0]), float(fitted_center[1])), radius, errors


def _line_fit(points: Array) -> tuple[Line, Array] | None:
    if len(points) < 2:
        return None
    center = np.mean(points, axis=0)
    _, singular, vh = np.linalg.svd(points - center, full_matrices=False)
    if len(singular) == 0 or singular[0] <= 1e-12:
        return None
    direction = vh[0]
    if float(np.dot(direction, points[-1] - points[0])) < 0:
        direction = -direction
    projections = (points - center) @ direction
    begin = center + float(np.min(projections)) * direction
    end = center + float(np.max(projections)) * direction
    length = float(np.linalg.norm(end - begin))
    if not np.isfinite(length) or length < 0.5:
        return None
    vector = end - begin
    t = np.clip(((points - begin) @ vector) / float(np.dot(vector, vector)), 0, 1)
    residuals = np.linalg.norm(points - (begin + t[:, None] * vector), axis=1)
    return Line(tuple(begin), tuple(end)), residuals


def _arc_fit(points: Array, ring_ccw: bool) -> tuple[Arc, Array] | None:
    if len(points) < 8:
        return None
    fit = _circle_fit(points)
    if fit is None:
        return None
    center, radius, radial_errors = fit
    arc = _arc_from_circle(points, center, radius, ring_ccw)
    return None if arc is None else (arc, np.abs(radial_errors))


def _arc_from_circle(
    points: Array, center: Point, radius: float, ring_ccw: bool
) -> Arc | None:
    if not 0.5 <= radius <= 5000.0:
        return None
    vectors = points - np.asarray(center)
    angles = np.unwrap(np.arctan2(vectors[:, 1], vectors[:, 0]))
    deltas = np.diff(angles)
    epsilon = 1e-10
    signed = 1.0 if ring_ccw else -1.0
    if np.any(np.abs(deltas) >= pi - epsilon) or np.any(signed * deltas < -epsilon):
        return None
    sweep = float(angles[-1] - angles[0])
    if not np.deg2rad(10.0) <= abs(sweep) < tau - 1e-8:
        return None
    start = float(angles[0] % tau)
    return Arc(center, radius, start, sweep)


def _closed_corners(points: Array, threshold_deg: float) -> list[int]:
    outgoing = np.roll(points, -1, axis=0) - points
    incoming = np.roll(outgoing, 1, axis=0)
    lengths = np.linalg.norm(outgoing, axis=1)
    cross = incoming[:, 0] * outgoing[:, 1] - incoming[:, 1] * outgoing[:, 0]
    dot = (incoming * outgoing).sum(axis=1)
    turn = np.abs(np.rad2deg(np.arctan2(cross, dot)))
    return np.flatnonzero(
        (lengths * np.roll(lengths, 1) > 1e-12) & (turn >= threshold_deg)
    ).tolist()


def sample_polyline(vertices: Array, bulges: Array, step: float = 0.02) -> Array:
    """Sample each span up to its end, which belongs to the next span."""
    ends = np.roll(vertices, -1, axis=0)
    chords = ends - vertices
    chord_lengths = np.linalg.norm(chords, axis=1)
    curved = np.abs(bulges) > 1e-14
    b = bulges[curved]
    radii = chord_lengths[curved] * (1 + b**2) / (4 * abs(b))
    sweeps = 4 * np.arctan(b)
    lengths = chord_lengths.copy()
    lengths[curved] = np.abs(sweeps) * radii
    counts = np.maximum(1, np.ceil(lengths / step).astype(np.intp))
    spans = np.repeat(np.arange(len(vertices)), counts)
    offsets = np.arange(spans.size) - np.repeat(np.cumsum(counts) - counts, counts)
    fractions = offsets / counts[spans]
    samples = vertices[spans] + chords[spans] * fractions[:, None]

    arc_chords = chords[curved]
    centers = (vertices[curved] + ends[curved]) / 2 + np.column_stack(
        (-arc_chords[:, 1], arc_chords[:, 0])
    ) * ((1 - b**2) / (4 * b))[:, None]
    vectors = vertices[curved] - centers
    start = np.arctan2(vectors[:, 1], vectors[:, 0])
    arc_samples = curved[spans]
    arc_ids = (np.cumsum(curved) - 1)[spans[arc_samples]]
    angles = start[arc_ids] + sweeps[arc_ids] * fractions[arc_samples]
    samples[arc_samples] = centers[arc_ids] + radii[arc_ids, None] * np.column_stack(
        (np.cos(angles), np.sin(angles))
    )
    return samples


def _sample_primitive(primitive: Primitive, step: float = 0.02) -> Array:
    if isinstance(primitive, Line):
        a, b = np.asarray(primitive.start_mm), np.asarray(primitive.end_mm)
        n = max(1, ceil(float(np.linalg.norm(b - a)) / step))
        return np.linspace(a, b, n + 1)
    if isinstance(primitive, Arc):
        n = max(1, ceil(abs(primitive.sweep_rad) * primitive.radius_mm / step))
        angles = np.linspace(
            primitive.start_rad, primitive.start_rad + primitive.sweep_rad, n + 1
        )
        center = np.asarray(primitive.center_mm)
        return center + primitive.radius_mm * np.column_stack(
            (np.cos(angles), np.sin(angles))
        )
    if isinstance(primitive, Circle):
        n = max(32, ceil(tau * primitive.radius_mm / step))
        angles = np.linspace(0, tau, n + 1)
        center = np.asarray(primitive.center_mm)
        return center + primitive.radius_mm * np.column_stack(
            (np.cos(angles), np.sin(angles))
        )
    return sample_polyline(
        np.asarray(primitive.vertices_mm), np.asarray(primitive.bulges), step
    )


def _ring_path(primitives: tuple[Primitive, ...]) -> Array:
    return np.concatenate([_sample_primitive(item)[:-1] for item in primitives])


def _point_deviation(source: Array, candidate: Array) -> Array:
    return np.asarray(distance(shapely_points(source), LineString(candidate)))


def _dp_chain(points: Array, tolerance: float) -> Array:
    if len(points) <= 2:
        return points
    a, b = points[0], points[-1]
    vector = b - a
    denom = float(np.dot(vector, vector))
    if denom <= 1e-24:
        errors = np.linalg.norm(points[1:-1] - a, axis=1)
    else:
        t = np.clip(((points[1:-1] - a) @ vector) / denom, 0, 1)
        errors = np.linalg.norm(points[1:-1] - (a + t[:, None] * vector), axis=1)
    if len(errors) == 0:
        return points[[0, -1]]
    maximum = float(np.max(errors))
    split = int(np.flatnonzero(errors == maximum)[0]) + 1
    if maximum <= tolerance:
        return points[[0, -1]]
    return np.concatenate(
        (
            _dp_chain(points[: split + 1], tolerance)[:-1],
            _dp_chain(points[split:], tolerance),
        )
    )


def _closed_dp(points: Array, tolerance: float) -> Array:
    anchor = int(np.lexsort((points[:, 1], points[:, 0]))[0])
    ordered = np.roll(points, -anchor, axis=0)
    distances = np.sum((ordered - ordered[0]) ** 2, axis=1)
    farthest = int(np.flatnonzero(distances == np.max(distances))[0])
    if farthest in (0, len(points) - 1):
        farthest = len(points) // 2
    first = _dp_chain(ordered[: farthest + 1], tolerance)
    second = _dp_chain(np.concatenate((ordered[farthest:], ordered[:1])), tolerance)
    output = np.concatenate((first[:-1], second[:-1]))
    return output


def _anchored_arc(span: Array, tolerance: float) -> Arc | None:
    if len(span) < 8:
        return None
    proposal = _circle_fit(span)
    if proposal is None or float(np.max(np.abs(proposal[2]))) > tolerance:
        return None
    proposed_center = np.asarray(proposal[0])
    vectors = span - proposed_center
    angles = np.unwrap(np.arctan2(vectors[:, 1], vectors[:, 0]))
    ccw = bool(angles[-1] > angles[0])
    if _arc_from_circle(span, proposal[0], proposal[1], ccw) is None:
        return None
    # Constrain the center to the endpoint chord's perpendicular bisector so
    # the arc joins the neighboring segments at the original split points.
    half_chord = (span[-1] - span[0]) / 2
    half_length = float(np.linalg.norm(half_chord))
    if half_length <= 1e-12:
        return None
    normal = np.array((-half_chord[1], half_chord[0])) / half_length
    midpoint = span[0] + half_chord
    relative = span - midpoint

    def residual(offset: Array) -> Array:
        return np.linalg.norm(relative - offset[0] * normal, axis=1) - np.hypot(
            half_length, offset[0]
        )

    initial = float((proposed_center - midpoint) @ normal)
    fitted = least_squares(residual, np.array([initial]), max_nfev=25)
    if not fitted.success or float(np.max(np.abs(fitted.fun))) > tolerance:
        return None
    center = tuple(float(value) for value in midpoint + fitted.x[0] * normal)
    radius = float(np.hypot(half_length, fitted.x[0]))
    arc = _arc_from_circle(span, (center[0], center[1]), radius, ccw)
    if arc is None:
        return None
    sampled = _sample_primitive(arc)
    if (
        float(np.max(_point_deviation(span, sampled))) > tolerance
        or float(np.max(_point_deviation(sampled, span))) > tolerance
    ):
        return None
    return arc


def _recover_fallback_spans(
    points: Array, simplified: Array, tolerance: float, corners: list[int]
) -> tuple[Primitive, ...] | None:
    """Combine fallback chords wherever the unchanged source supports a primitive."""
    chord_lengths = np.linalg.norm(np.roll(simplified, -1, axis=0) - simplified, axis=1)
    ordered = np.roll(simplified, -int(np.argmax(chord_lengths)), axis=0)
    vertices = np.vstack((ordered, ordered[0]))
    source_indexes = {tuple(point): index for index, point in enumerate(points)}
    anchors = [source_indexes[tuple(vertex)] for vertex in vertices]
    corner_mask = np.zeros(len(points), dtype=bool)
    corner_mask[corners] = True
    primitives: list[Primitive] = []
    cursor = 0
    while cursor < len(ordered):
        first = anchors[cursor]
        for end in range(min(len(ordered), cursor + 24), cursor + 1, -1):
            last = anchors[end]
            indexes = np.arange(first, first + (last - first) % len(points) + 1) % len(
                points
            )
            if np.any(corner_mask[indexes[1:-1]]):
                continue
            span = points[indexes]
            line = Line(tuple(span[0]), tuple(span[-1]))
            if (
                np.linalg.norm(span[-1] - span[0]) >= 0.5
                and float(np.max(_point_deviation(span, span[[0, -1]]))) <= tolerance
                and float(np.max(_point_deviation(_sample_primitive(line), span)))
                <= tolerance
            ):
                candidate: Primitive | None = line
            else:
                candidate = _anchored_arc(span, tolerance)
            if candidate is not None:
                primitives.append(candidate)
                cursor = end
                break
        else:
            a, b = vertices[cursor : cursor + 2]
            primitives.append(Line(tuple(a), tuple(b)))
            cursor += 1
    return tuple(primitives) if len(primitives) < len(simplified) else None


def _fit_ring(
    ring: MetricRing, settings: ReconstructionSettings, *, recover_arcs: bool = True
) -> tuple[CandidateRing, Array, bool]:
    points = np.asarray(ring.points_mm, dtype=np.float64)
    if not settings.fit_enabled:
        poly = Polyline(tuple(tuple(p) for p in points), (0.0,) * len(points))
        return CandidateRing(ring.id, False, (poly,)), points, False

    circle = _circle_fit(points)
    if circle is not None:
        center, radius, errors = circle
        angles = np.unwrap(
            np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
        )
        direction = 1.0 if ring.role == "outer" else -1.0
        deltas = np.diff(np.r_[angles, angles[0] + direction * tau])
        coverage = float(np.sum(deltas))
        if (
            0.5 <= radius <= 5000
            and np.all(direction * deltas > 0)
            and np.all(np.abs(deltas) < pi - 1e-10)
            and abs(abs(coverage) - tau) < 1e-9
            and float(np.max(np.abs(errors))) <= settings.tolerance_mm
        ):
            primitive = Circle(center, radius)
            samples = _sample_primitive(primitive)
            deviation = _point_deviation(samples[:-1], np.vstack((points, points[0])))
            if float(deviation.max()) <= settings.tolerance_mm + 0.02:
                return CandidateRing(ring.id, False, (primitive,)), samples, False

    corners = _closed_corners(points, settings.corner_angle_deg)
    if len(corners) >= 3:
        primitives: list[Primitive] = []
        for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
            span = (
                points[start : end + 1]
                if end > start
                else np.concatenate((points[start:], points[: end + 1]))
            )
            line = _line_fit(span)
            if line is not None and float(np.max(line[1])) <= settings.tolerance_mm:
                primitives.append(Line(tuple(span[0]), tuple(span[-1])))
                continue
            arc = _arc_fit(span, ring.role == "outer")
            if arc is not None and float(np.max(arc[1])) <= settings.tolerance_mm:
                start_point = np.asarray(arc[0].center_mm) + arc[
                    0
                ].radius_mm * np.array([cos(arc[0].start_rad), sin(arc[0].start_rad)])
                end_angle = arc[0].start_rad + arc[0].sweep_rad
                end_point = np.asarray(arc[0].center_mm) + arc[0].radius_mm * np.array(
                    [cos(end_angle), sin(end_angle)]
                )
                if (
                    np.linalg.norm(start_point - span[0]) <= 0.001
                    and np.linalg.norm(end_point - span[-1]) <= 0.001
                ):
                    primitives.append(arc[0])
                    continue
            primitives = []
            break
        if primitives:
            actual = _ring_path(tuple(primitives))
            source_polygon = Polygon(points)
            candidate_polygon = Polygon(actual)
            if (
                candidate_polygon.is_valid
                and abs(candidate_polygon.area - source_polygon.area)
                / source_polygon.area
                <= 0.005
            ):
                return CandidateRing(ring.id, False, tuple(primitives)), actual, False

    fallback_tolerance = (
        settings.tolerance_mm / 2 if settings.target == "cam" else settings.tolerance_mm
    )
    simplified = _closed_dp(points, fallback_tolerance)
    if len(simplified) >= 3:
        polygon = Polygon(simplified)
        deviations = _point_deviation(points, np.vstack((simplified, simplified[0])))
        if (
            polygon.is_valid
            and polygon.area > 0
            and float(np.max(deviations)) <= fallback_tolerance
            and abs(polygon.area - Polygon(points).area) / Polygon(points).area <= 0.005
        ):
            if recover_arcs:
                mixed = _recover_fallback_spans(
                    points, simplified, fallback_tolerance, corners
                )
                if mixed is not None:
                    sampled = _ring_path(mixed)
                    mixed_polygon = Polygon(sampled)
                    source_area = Polygon(points).area
                    if (
                        mixed_polygon.is_valid
                        and abs(mixed_polygon.area - source_area) / source_area <= 0.005
                    ):
                        return CandidateRing(ring.id, True, mixed), sampled, True
            polyline = Polyline(
                tuple(tuple(p) for p in simplified), (0.0,) * len(simplified)
            )
            return CandidateRing(ring.id, True, (polyline,)), simplified, True

    polyline = Polyline(tuple(tuple(p) for p in points), (0.0,) * len(points))
    return CandidateRing(ring.id, True, (polyline,)), points, True


def _rings_keep_topology(polygons: list[Polygon]) -> bool:
    outer, *holes = polygons
    if any(
        not outer.contains(hole) or outer.boundary.intersects(hole.boundary)
        for hole in holes
    ):
        return False
    if any(
        hole.intersects(other)
        for index, hole in enumerate(holes)
        for other in holes[index + 1 :]
    ):
        return False
    assembled = Polygon(outer.exterior.coords, [hole.exterior.coords for hole in holes])
    return bool(assembled.is_valid and not assembled.is_empty)


def reconstruct(
    rings: Rings,
    settings: ReconstructionSettings,
    *,
    cancel: Callable[[], bool] | None = None,
) -> Geometry:
    """Fit canonical metric rings using deterministic primitive and fallback rules."""
    if not rings.rings:
        raise ContractError(diagnostic("INVALID_RINGS", "geometry"))
    if settings.splines != "off":
        raise ContractError(diagnostic("INVALID_SCHEMA", "project"))
    candidate_rings: list[CandidateRing] = []
    sampled: list[Array] = []
    fallback_ids: list[int] = []
    source_vertex_count = 0
    for ring in rings.rings:
        if cancel is not None and cancel():
            raise ContractError(diagnostic("CANCELLED", "app"))
        source_vertex_count += len(ring.points_mm)
        candidate, points, fallback = _fit_ring(ring, settings)
        candidate_rings.append(candidate)
        sampled.append(points)
        if fallback:
            fallback_ids.append(ring.id)

    source_polygons = [Polygon(ring.points_mm) for ring in rings.rings]
    candidate_polygons = [Polygon(points) for points in sampled]
    if not _rings_keep_topology(candidate_polygons):
        for index, candidate in enumerate(candidate_rings):
            if candidate.fallback and not isinstance(candidate.primitives[0], Polyline):
                candidate_rings[index], sampled[index], _ = _fit_ring(
                    rings.rings[index], settings, recover_arcs=False
                )
                candidate_polygons[index] = Polygon(sampled[index])
        if not _rings_keep_topology(candidate_polygons):
            raise ContractError(diagnostic("FIT_DEVIATION", "geometry"))
    for source, candidate, candidate_ring in zip(
        source_polygons, candidate_polygons, candidate_rings, strict=True
    ):
        effective_tolerance = (
            settings.tolerance_mm / 2
            if settings.target == "cam" and candidate_ring.fallback
            else settings.tolerance_mm
        )
        if not candidate.is_valid or candidate.area <= 0 or source.area <= 0:
            raise ContractError(diagnostic("FIT_DEVIATION", "geometry"))
        if abs(candidate.area - source.area) / source.area > 0.005:
            raise ContractError(diagnostic("FIT_DEVIATION", "geometry"))
        forward = _point_deviation(
            np.asarray(source.exterior.coords[:-1]),
            np.asarray(candidate.exterior.coords),
        )
        reverse = _point_deviation(
            np.asarray(candidate.exterior.coords[:-1]),
            np.asarray(source.exterior.coords),
        )
        if (
            max(float(np.max(forward)), float(np.max(reverse)))
            > effective_tolerance + 0.02
        ):
            raise ContractError(diagnostic("FIT_DEVIATION", "geometry"))

    if settings.origin_mode == "lower_left":
        origin = (
            float(source_polygons[0].bounds[0]),
            float(source_polygons[0].bounds[1]),
        )
    else:
        polygon = Polygon(
            rings.rings[0].points_mm, [r.points_mm for r in rings.rings[1:]]
        )
        origin = (float(polygon.centroid.x), float(polygon.centroid.y))
    shifted: list[CandidateRing] = []
    entity_counts = {"LINE": 0, "ARC": 0, "CIRCLE": 0, "LWPOLYLINE": 0}
    all_candidate_points = []
    max_deviation = 0.0
    squared_errors: list[float] = []
    segment_count = 0
    for source, candidate, samples in zip(
        rings.rings, candidate_rings, sampled, strict=True
    ):
        if cancel is not None and cancel():
            raise ContractError(diagnostic("CANCELLED", "app"))
        primitives: list[Primitive] = []
        for item in candidate.primitives:
            if isinstance(item, Line):
                moved: Primitive = Line(
                    (item.start_mm[0] - origin[0], item.start_mm[1] - origin[1]),
                    (item.end_mm[0] - origin[0], item.end_mm[1] - origin[1]),
                )
                entity_counts["LINE"] += 1
                segment_count += 1
            elif isinstance(item, Arc):
                moved = Arc(
                    (item.center_mm[0] - origin[0], item.center_mm[1] - origin[1]),
                    item.radius_mm,
                    item.start_rad,
                    item.sweep_rad,
                )
                entity_counts["ARC"] += 1
                segment_count += 1
            elif isinstance(item, Circle):
                moved = Circle(
                    (item.center_mm[0] - origin[0], item.center_mm[1] - origin[1]),
                    item.radius_mm,
                )
                entity_counts["CIRCLE"] += 1
                segment_count += 1
            else:
                vertices = tuple(
                    (p[0] - origin[0], p[1] - origin[1]) for p in item.vertices_mm
                )
                moved = Polyline(vertices, item.bulges)
                entity_counts["LWPOLYLINE"] += 1
                segment_count += len(vertices)
            primitives.append(moved)
        shifted.append(
            CandidateRing(candidate.id, candidate.fallback, tuple(primitives))
        )
        all_candidate_points.append(samples - np.asarray(origin))
        errors = _point_deviation(
            np.asarray(source.points_mm), np.vstack((samples, samples[0]))
        )
        reverse_errors = _point_deviation(
            samples[:-1],
            np.vstack((np.asarray(source.points_mm), source.points_mm[0])),
        )
        max_deviation = max(
            max_deviation, float(np.max(errors)), float(np.max(reverse_errors))
        )
        squared_errors.extend((errors * errors).tolist())
        squared_errors.extend((reverse_errors * reverse_errors).tolist())
    all_points = np.concatenate(all_candidate_points)
    bounds = (
        float(np.min(all_points[:, 0])),
        float(np.min(all_points[:, 1])),
        float(np.max(all_points[:, 0])),
        float(np.max(all_points[:, 1])),
    )
    stats = GeometryStats(
        ring_count=len(rings.rings),
        hole_count=len(rings.rings) - 1,
        source_vertices=source_vertex_count,
        segments=segment_count,
        entity_counts=tuple((name, entity_counts[name]) for name in entity_counts),
        max_deviation_mm=max_deviation,
        rms_deviation_mm=sqrt(sum(squared_errors) / max(1, len(squared_errors))),
        bounds_mm=bounds,
        fallback_ring_ids=tuple(fallback_ids),
    )
    return Geometry(
        measured=rings,
        candidate=Candidate(origin, tuple(shifted)),
        settings=settings,
        reconstruction_id=RECONSTRUCTION_ID,
        stats=stats,
    )
