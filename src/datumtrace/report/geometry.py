"""Read archived geometry for the qualification measurement functions."""

from collections.abc import Mapping, Sequence
from math import ceil, dist, isfinite, radians, tau
from typing import Literal, TypeAlias

import numpy as np
from ezdxf.entities import Arc as DxfArc
from ezdxf.entities import Circle as DxfCircle
from ezdxf.entities import Line as DxfLine
from ezdxf.entities import LWPolyline
from shapely.geometry import LineString, Polygon  # type: ignore[import-untyped]
from shapely.ops import polygonize_full  # type: ignore[import-untyped]

from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.export.cad import _sample_entity
from datumtrace.export.dxf import _reopen
from datumtrace.geometry.reconstruction import Arc, Circle, Line, Point
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import Slot, WireDocument, raw_digest
from datumtrace.report.features import Boundary

Entity: TypeAlias = DxfArc | DxfCircle | DxfLine | LWPolyline


def measured_boundaries(document: WireDocument) -> tuple[Boundary, ...]:
    """Take the original measured vertices from validated canonical rings."""
    if document.slot is not Slot.RINGS:
        raise _failed("Expected a canonical rings document.")
    validate_relationships(document)
    return tuple(
        Boundary(
            ring["id"], ring["role"], tuple(tuple(point) for point in ring["points_mm"])
        )
        for ring in document.as_dict()["rings"]
    )


def _failed(message: str) -> ContractError:
    return ContractError(diagnostic("MEASUREMENT_FAILED", "accuracy", message))


def _curves(entity: Entity, origin: Point) -> tuple[Arc | Circle | Line, ...]:
    def translated(coordinate) -> Point:
        return coordinate[0] + origin[0], coordinate[1] + origin[1]

    if isinstance(entity, LWPolyline):
        return tuple(
            curve
            for segment in entity.virtual_entities()
            for curve in _curves(segment, origin)
        )
    if isinstance(entity, DxfLine):
        return (Line(translated(entity.dxf.start), translated(entity.dxf.end)),)
    center = translated(entity.dxf.center)
    radius = float(entity.dxf.radius)
    if not isinstance(entity, DxfArc):
        return (Circle(center, radius),)
    start = radians(entity.dxf.start_angle)
    sweep = (radians(entity.dxf.end_angle) - start) % tau
    return (Arc(center, radius, start, sweep),)


def reopened_boundaries(
    data: bytes,
    *,
    dxf_sha256: str,
    origin_plane_mm: Point,
    reviewed_entity_groups: Mapping[int, Sequence[str]],
) -> tuple[Boundary, ...]:
    """Reopen hash-paired DXF and restore the original CAD-to-plane translation.

    The reviewed groups identify closed boundaries by actual DXF entity handles.
    Group IDs serve only as local references for the separate feature mapping.
    """
    if raw_digest(data) != dxf_sha256:
        raise ContractError(
            diagnostic(
                "ARTIFACT_MISMATCH",
                "accuracy",
                "DXF bytes do not match the recorded hash.",
            )
        )
    if not all(map(isfinite, origin_plane_mm)):
        raise _failed("The recorded CAD-to-plane translation must be finite.")
    drawing = _reopen(data)
    audit = drawing.audit()
    if (
        audit.has_errors
        or audit.fixes
        or drawing.dxfversion != "AC1024"
        or drawing.units != 4
    ):
        raise _failed(
            "The reopened DXF must be an unmodified, audited R2010 millimetre drawing."
        )
    entities = {}
    for entity in drawing.modelspace():
        if (
            not isinstance(entity, (DxfArc, DxfCircle, DxfLine, LWPolyline))
            or entity.dxf.layer not in ("OUTER", "HOLES")
            or tuple(entity.dxf.get("extrusion", (0.0, 0.0, 1.0))) != (0.0, 0.0, 1.0)
            or (
                isinstance(entity, LWPolyline)
                and (not entity.closed or entity.dxf.elevation != 0)
            )
            or (
                isinstance(entity, DxfLine)
                and (entity.dxf.start.z != 0 or entity.dxf.end.z != 0)
            )
            or (
                isinstance(entity, (DxfArc, DxfCircle))
                and (
                    entity.dxf.center.z != 0
                    or not isfinite(entity.dxf.radius)
                    or entity.dxf.radius <= 0
                )
            )
        ):
            raise _failed(
                "The reopened DXF contains unsupported or nonplanar geometry."
            )
        entities[entity.dxf.handle] = entity

    handles = [handle for group in reviewed_entity_groups.values() for handle in group]
    if len(handles) != len(set(handles)) or set(handles) != entities.keys():
        raise _failed(
            "Reviewed DXF groups must cover every modelspace entity exactly once."
        )
    outer_polygons: list[Polygon] = []
    hole_polygons: list[Polygon] = []
    boundaries = []
    for group_id, group in reviewed_entity_groups.items():
        selected = [entities[handle] for handle in group]
        layers = {entity.dxf.layer for entity in selected}
        if len(layers) != 1:
            raise _failed("Every reviewed boundary must use exactly one DXF layer.")

        paths = []
        original_points: dict[Point, Point] = {}
        curves: list[Arc | Circle | Line] = []
        for entity in selected:
            samples = _sample_entity(entity)
            if isinstance(entity, DxfLine):
                count = max(4, ceil(dist(*samples) / 0.02))
                samples = np.linspace(samples[0], samples[-1], count + 1)
            if len(samples) < 2 or not np.isfinite(samples).all():
                raise _failed("A reopened boundary contains invalid samples.")
            # Round only the connectivity test to the existing export audit
            # precision. Measurement uses the original samples and curves.
            path = np.round(samples, decimals=9)
            if entity.dxftype() == "CIRCLE":
                path[-1] = path[0]
            paths.append(LineString(path))
            for rounded, original in zip(path, samples, strict=True):
                key = float(rounded[0]), float(rounded[1])
                original_points.setdefault(
                    key, (float(original[0]), float(original[1]))
                )
            curves.extend(_curves(entity, origin_plane_mm))
        polygons, cuts, dangles, invalid = polygonize_full(paths)
        if (
            len(polygons.geoms) != 1
            or not polygons.geoms[0].is_valid
            or any(not geometry.is_empty for geometry in (cuts, dangles, invalid))
        ):
            raise _failed("A reviewed DXF group is open, branched or invalid.")
        polygon = polygons.geoms[0]
        # Use the connected, ordered samples for geometric circle/edge fits.
        # Polygonization only serves topology. Use the original per-entity
        # samples in their logical contour order to preserve subpixel values.
        ordered = tuple(
            (x + origin_plane_mm[0], y + origin_plane_mm[1])
            for point in list(polygon.exterior.coords)[:-1]
            for x, y in (original_points[point],)
        )
        role: Literal["outer", "hole"] = "outer" if "OUTER" in layers else "hole"
        (outer_polygons if role == "outer" else hole_polygons).append(polygon)
        boundaries.append(Boundary(group_id, role, ordered, tuple(curves)))
    if len(outer_polygons) != 1:
        raise _failed("The reopened DXF does not contain exactly one outer boundary.")
    outer = outer_polygons[0]
    if any(
        not outer.contains(hole) or outer.boundary.intersects(hole.boundary)
        for hole in hole_polygons
    ) or any(
        first.intersects(second)
        for index, first in enumerate(hole_polygons)
        for second in hole_polygons[index + 1 :]
    ):
        raise _failed(
            "Reopened holes cross, touch, or extend outside the outer boundary."
        )
    return tuple(boundaries)
