"""Measure named features in the declared rigid part frame."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import atan2, cos, dist, hypot, isfinite, pi, tau
from typing import Literal, TypeAlias

import numpy as np

from datumtrace.calibration.reference import _rectangle_sides
from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.geometry.reconstruction import Arc, Circle, Line, Point, _circle_fit

FeatureKind: TypeAlias = Literal[
    "outer_width",
    "outer_height",
    "hole_diameter",
    "hole_center_distance",
    "slot_length",
    "reference_long_side",
]


@dataclass(frozen=True, slots=True)
class Landmark:
    id: str
    point_mm: Point


@dataclass(frozen=True, slots=True)
class Registration:
    """Part-to-plane row-vector transform, with a proper rotation."""

    rotation: tuple[Point, Point]
    translation_mm: Point
    max_residual_mm: float

    def to_part(self, point_mm: Point) -> Point:
        x = point_mm[0] - self.translation_mm[0]
        y = point_mm[1] - self.translation_mm[1]
        return (
            x * self.rotation[0][0] + y * self.rotation[0][1],
            x * self.rotation[1][0] + y * self.rotation[1][1],
        )


@dataclass(frozen=True, slots=True)
class Boundary:
    """One validated outer or hole in plane mm, with analytic DXF curves when present."""

    id: int
    role: Literal["outer", "hole"]
    points_mm: tuple[Point, ...]
    curves: tuple[Line | Arc | Circle, ...] = ()


@dataclass(frozen=True, slots=True)
class RoundHole:
    id: str
    center_mm: Point
    association_radius_mm: float


@dataclass(frozen=True, slots=True)
class Feature:
    id: str
    kind: FeatureKind
    hole_ids: tuple[str, ...] = ()
    axis: Point | None = None


@dataclass(frozen=True, slots=True)
class FeatureValue:
    feature_id: str
    kind: FeatureKind
    value_mm: float
    fit_rms_mm: float | None = None


def _failed(message: str) -> ContractError:
    return ContractError(diagnostic("MEASUREMENT_FAILED", "accuracy", message))


def _named_points(landmarks: Sequence[Landmark]) -> dict[str, Point]:
    points = {}
    for item in landmarks:
        if not item.id or item.id in points or not all(map(isfinite, item.point_mm)):
            raise _failed(
                "Landmarks must have unique nonempty labels and finite points."
            )
        points[item.id] = item.point_mm
    return points


def register_datums(
    template: Sequence[Landmark],
    observed: Sequence[Landmark],
    tolerance_mm: float,
) -> Registration:
    """Fit the named datums using centered orthogonal Procrustes."""
    source = _named_points(template)
    target = _named_points(observed)
    if len(source) < 3 or source.keys() != target.keys():
        raise _failed("Registration needs the same three or more named datums.")
    if not isfinite(tolerance_mm) or tolerance_mm < 0:
        raise _failed("Landmark tolerance must be finite and nonnegative.")
    part = np.asarray(list(source.values()), dtype=np.float64)
    plane = np.asarray([target[key] for key in source], dtype=np.float64)
    part_center = part.mean(axis=0)
    plane_center = plane.mean(axis=0)
    part_centered = part - part_center
    plane_centered = plane - plane_center
    if any(
        len(np.unique(points, axis=0)) < len(points)
        or np.linalg.matrix_rank(points) != 2
        for points in (part_centered, plane_centered)
    ):
        raise _failed(
            "Repeated or collinear datum points cannot define the part frame."
        )
    u, _, vt = np.linalg.svd(part_centered.T @ plane_centered)
    rotation = u @ vt
    if np.linalg.det(rotation) <= 0:
        raise _failed("The named datums imply a reflection.")
    translation = plane_center - part_center @ rotation
    residual = float(
        np.linalg.norm(part_centered @ rotation - plane_centered, axis=1).max()
    )
    if not isfinite(residual) or residual > tolerance_mm:
        raise _failed(
            f"Maximum landmark residual {residual:.6g} mm exceeds {tolerance_mm:.6g} mm."
        )
    return Registration(
        (
            (float(rotation[0, 0]), float(rotation[0, 1])),
            (float(rotation[1, 0]), float(rotation[1, 1])),
        ),
        (float(translation[0]), float(translation[1])),
        residual,
    )


@dataclass(frozen=True, slots=True)
class _Fit:
    center: Point
    radius_mm: float
    rms_mm: float


def _fit_circle(boundary: Boundary, registration: Registration) -> _Fit | None:
    if len(boundary.curves) == 1 and isinstance(boundary.curves[0], Circle):
        circle = boundary.curves[0]
        return _Fit(registration.to_part(circle.center_mm), circle.radius_mm, 0.0)
    fit = _circle_fit(np.asarray(boundary.points_mm))
    if fit is None:
        return None
    center, radius, residuals = fit
    return _Fit(
        registration.to_part(center), radius, float(np.sqrt(np.mean(residuals**2)))
    )


def _associate_holes(
    round_holes: Sequence[RoundHole],
    fits: Mapping[int, _Fit],
    reviewed: Mapping[str, int],
) -> dict[str, _Fit]:
    choices = {}
    for hole in round_holes:
        radius = hole.association_radius_mm
        if hole.id in choices or not hole.id or not isfinite(radius) or radius <= 0:
            raise _failed(
                "Round hole IDs must be unique and association radii positive."
            )
        if not all(map(isfinite, hole.center_mm)):
            raise _failed("Expected round hole centers must be finite.")
        choices[hole.id] = {
            ring_id
            for ring_id, fit in fits.items()
            if dist(fit.center, hole.center_mm) <= radius
        }
    # The reviewed labels give one proposed matching. Forbid each reviewed edge
    # in turn and check if any complete alternative assignment still exists.
    seen = set()
    for name, possible in choices.items():
        ring_id = reviewed.get(name)
        if ring_id is None or ring_id not in possible or ring_id in seen:
            raise _failed(
                f"Missing, swapped or repeated association for round hole {name!r}."
            )
        seen.add(ring_id)
    for name in choices:
        if _alternative_matching(choices, (name, reviewed[name])):
            raise _failed(
                "More than one round hole assignment meets the declared radii."
            )
    return {name: fits[reviewed[name]] for name in choices}


def _alternative_matching(
    choices: Mapping[str, set[int]],
    forbidden: tuple[str, int],
) -> bool:
    owners: dict[int, str] = {}

    def assign(name: str, visited: set[int]) -> bool:
        for ring_id in choices[name]:
            if (name, ring_id) == forbidden or ring_id in visited:
                continue
            visited.add(ring_id)
            if ring_id not in owners or assign(owners[ring_id], visited):
                owners[ring_id] = name
                return True
        return False

    return all(assign(name, set()) for name in choices)


def _extent(boundary: Boundary, registration: Registration, axis: Point) -> float:
    x, y = axis

    def project(point: Point) -> float:
        part_x, part_y = registration.to_part(point)
        return part_x * x + part_y * y

    values = [project(point) for point in boundary.points_mm]
    # Convert the part-frame measurement axis back to the plane. An arc can
    # attain either axis extreme between its endpoints.
    plane_angle = atan2(y, x) + atan2(
        registration.rotation[0][1], registration.rotation[0][0]
    )
    for curve in boundary.curves:
        if isinstance(curve, Line):
            values.extend((project(curve.start_mm), project(curve.end_mm)))
            continue
        center = project(curve.center_mm)
        radius = curve.radius_mm
        if isinstance(curve, Circle):
            values.extend((center - radius, center + radius))
            continue
        start = curve.start_rad
        end = start + curve.sweep_rad
        lo, hi = sorted((start, end))
        values.extend(
            center + radius * cos(angle - plane_angle) for angle in (start, end)
        )
        for angle, extreme in (
            (plane_angle, center + radius),
            (plane_angle + pi, center - radius),
        ):
            if (angle - lo) % tau <= hi - lo:
                values.append(extreme)
    return max(values) - min(values)


def measure_features(
    boundaries: Sequence[Boundary],
    registration: Registration,
    features: Sequence[Feature],
    *,
    round_holes: Sequence[RoundHole],
    reviewed: Mapping[str, int],
) -> tuple[FeatureValue, ...]:
    """Measure features on one reviewed geometry source without renaming rings."""
    by_id = {boundary.id: boundary for boundary in boundaries}
    outers = [boundary for boundary in boundaries if boundary.role == "outer"]
    feature_ids = {feature.id for feature in features}
    if len(outers) != 1 or len(by_id) != len(boundaries):
        raise _failed("Feature measurements require one outer and unique ring IDs.")
    if len(feature_ids) != len(features) or "" in feature_ids:
        raise _failed("Feature IDs must be nonempty and unique.")
    outer = outers[0]
    slots = {feature.id for feature in features if feature.kind == "slot_length"}
    holes = {hole.id for hole in round_holes}
    if (
        slots & holes
        or reviewed.keys() != slots | holes
        or len(set(reviewed.values())) != len(reviewed)
        or any(
            ring_id not in by_id or by_id[ring_id].role != "hole"
            for ring_id in reviewed.values()
        )
    ):
        raise _failed(
            "The reviewed mapping must identify distinct hole rings for the declared slots and round holes."
        )
    slot_rings = {reviewed[name] for name in slots}
    fits = {
        ring.id: fit
        for ring in boundaries
        if round_holes
        and ring.role == "hole"
        and ring.id not in slot_rings
        and (fit := _fit_circle(ring, registration)) is not None
    }
    associated = _associate_holes(round_holes, fits, reviewed)
    return tuple(
        _measure_feature(feature, outer, registration, by_id, reviewed, associated)
        for feature in features
    )


def _measure_feature(
    feature: Feature,
    outer: Boundary,
    registration: Registration,
    by_id: Mapping[int, Boundary],
    reviewed: Mapping[str, int],
    holes: Mapping[str, _Fit],
) -> FeatureValue:
    kind = feature.kind
    residual = None
    if kind == "outer_width":
        value = _extent(outer, registration, (1.0, 0.0))
    elif kind == "outer_height":
        value = _extent(outer, registration, (0.0, 1.0))
    elif kind == "reference_long_side":
        try:
            _, value = _rectangle_sides(np.asarray(outer.points_mm))
        except ValueError as error:
            raise _failed(str(error)) from error
    elif kind == "slot_length":
        axis = feature.axis
        length = hypot(*axis) if axis else 0
        if not isfinite(length) or length <= 0 or axis is None:
            raise _failed(f"Slot {feature.id!r} requires a finite nonzero axis.")
        value = _extent(
            by_id[reviewed[feature.id]],
            registration,
            (axis[0] / length, axis[1] / length),
        )
    else:
        required = 1 if kind == "hole_diameter" else 2
        if (
            len(set(feature.hole_ids)) != required
            or len(feature.hole_ids) != required
            or any(name not in holes for name in feature.hole_ids)
        ):
            raise _failed(
                f"Feature {feature.id!r} requires {required} distinct named round holes."
            )
        first = holes[feature.hole_ids[0]]
        residual = first.rms_mm
        if required == 1:
            value = 2 * first.radius_mm
        else:
            second = holes[feature.hole_ids[1]]
            value = dist(first.center, second.center)
            residual = max(first.rms_mm, second.rms_mm)
    if not isfinite(value) or value <= 0:
        raise _failed(f"Feature {feature.id!r} has no finite positive measurement.")
    return FeatureValue(feature.id, kind, value, residual)
