"""Deterministic DXF serialization and geometric re-read for fitted candidates."""

from __future__ import annotations

from hashlib import sha256
from math import ceil, cos, radians, sin, tau
from typing import cast

import ezdxf
import numpy as np
from ezdxf.document import Drawing
from ezdxf.entities import Arc as DxfArc
from ezdxf.entities import Circle as DxfCircle
from ezdxf.entities import Line as DxfLine
from ezdxf.entities import LWPolyline
from shapely.geometry import LineString, Polygon  # type: ignore[import-untyped]
from shapely.ops import polygonize, unary_union  # type: ignore[import-untyped]

from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.export.dxf import BaselineDxf, _reopen, _serialize_drawing
from datumtrace.geometry.reconstruction import Arc, Circle, Geometry, Line, Polyline
from datumtrace.project.wire import Digest

_TOLERANCE = 0.001


def _arc_points(center: tuple[float, float], radius: float, start: float, sweep: float):
    count = max(1, ceil(abs(sweep) * radius / 0.02))
    angles = np.linspace(start, start + sweep, count + 1)
    return np.asarray(center) + radius * np.column_stack(
        (np.cos(angles), np.sin(angles))
    )


def _primitive_points(primitive: Line | Arc | Circle | Polyline) -> np.ndarray:
    if isinstance(primitive, Line):
        return np.asarray((primitive.start_mm, primitive.end_mm), dtype=np.float64)
    if isinstance(primitive, Arc):
        return _arc_points(
            primitive.center_mm,
            primitive.radius_mm,
            primitive.start_rad,
            primitive.sweep_rad,
        )
    if isinstance(primitive, Circle):
        angles = np.linspace(
            0.0, tau, max(32, ceil(tau * primitive.radius_mm / 0.02)) + 1
        )
        return np.asarray(primitive.center_mm) + primitive.radius_mm * np.column_stack(
            (np.cos(angles), np.sin(angles))
        )
    vertices = np.asarray(primitive.vertices_mm)
    paths = []
    for index, point in enumerate(vertices):
        end = vertices[(index + 1) % len(vertices)]
        bulge = primitive.bulges[index]
        chord = end - point
        if abs(bulge) <= 1e-14:
            count = max(1, ceil(float(np.linalg.norm(chord)) / 0.02))
            paths.append(np.linspace(point, end, count + 1)[:-1])
            continue
        chord_length = float(np.linalg.norm(chord))
        radius = chord_length * (1 + bulge * bulge) / (4 * abs(bulge))
        normal = np.array((-chord[1], chord[0])) / chord_length
        center = (point + end) / 2 + normal * chord_length * (1 - bulge * bulge) / (
            4 * bulge
        )
        start = float(np.arctan2(point[1] - center[1], point[0] - center[0]))
        paths.append(
            _arc_points(tuple(center), radius, start, float(4 * np.arctan(bulge)))[:-1]
        )
    return np.concatenate(paths)


def _primitive_endpoints(
    primitive: Line | Arc,
) -> tuple[tuple[float, float], tuple[float, float]]:
    if isinstance(primitive, Line):
        return primitive.start_mm, primitive.end_mm
    start = (
        primitive.center_mm[0] + primitive.radius_mm * cos(primitive.start_rad),
        primitive.center_mm[1] + primitive.radius_mm * sin(primitive.start_rad),
    )
    angle = primitive.start_rad + primitive.sweep_rad
    end = (
        primitive.center_mm[0] + primitive.radius_mm * cos(angle),
        primitive.center_mm[1] + primitive.radius_mm * sin(angle),
    )
    return start, end


def _emit_bulge(modelspace, primitives, layer: str) -> int:
    if len(primitives) == 1 and isinstance(primitives[0], Circle):
        circle = primitives[0]
        modelspace.add_circle(
            circle.center_mm, circle.radius_mm, dxfattribs={"layer": layer}
        )
        return 1
    if len(primitives) == 1 and isinstance(primitives[0], Polyline):
        polyline = primitives[0]
        modelspace.add_lwpolyline(
            [
                (*point, bulge)
                for point, bulge in zip(
                    polyline.vertices_mm, polyline.bulges, strict=True
                )
            ],
            format="xyb",
            close=True,
            dxfattribs={"layer": layer},
        )
        return len(polyline.vertices_mm)
    vertices = []
    for primitive in primitives:
        if not isinstance(primitive, (Line, Arc)):
            raise ContractError(diagnostic("FIT_DEVIATION", "geometry"))
        start, _ = _primitive_endpoints(primitive)
        bulge = (
            0.0
            if isinstance(primitive, Line)
            else float(np.tan(primitive.sweep_rad / 4.0))
        )
        vertices.append((*start, bulge))
    if not vertices:
        raise ContractError(diagnostic("FIT_DEVIATION", "geometry"))
    modelspace.add_lwpolyline(
        vertices, format="xyb", close=True, dxfattribs={"layer": layer}
    )
    return len(vertices)


def _emit_entities(modelspace, primitives, layer: str) -> int:
    count = 0
    if len(primitives) == 1 and isinstance(primitives[0], Circle):
        circle = primitives[0]
        modelspace.add_circle(
            circle.center_mm, circle.radius_mm, dxfattribs={"layer": layer}
        )
        return 1
    for primitive in primitives:
        if isinstance(primitive, Line):
            modelspace.add_line(
                primitive.start_mm, primitive.end_mm, dxfattribs={"layer": layer}
            )
        elif isinstance(primitive, Arc):
            end_angle = primitive.start_rad + primitive.sweep_rad
            start_angle, finish_angle = (
                (primitive.start_rad, end_angle)
                if primitive.sweep_rad > 0
                else (end_angle, primitive.start_rad)
            )
            modelspace.add_arc(
                primitive.center_mm,
                primitive.radius_mm,
                start_angle=np.rad2deg(start_angle) % 360.0,
                end_angle=np.rad2deg(finish_angle) % 360.0,
                dxfattribs={"layer": layer},
            )
        elif isinstance(primitive, Polyline):
            vertices = [
                (*point, bulge)
                for point, bulge in zip(
                    primitive.vertices_mm, primitive.bulges, strict=True
                )
            ]
            modelspace.add_lwpolyline(
                vertices, format="xyb", close=True, dxfattribs={"layer": layer}
            )
            count += len(vertices)
            continue
        elif isinstance(primitive, Circle):
            raise ContractError(diagnostic("FIT_DEVIATION", "geometry"))
        count += 1
    return count


def _entity_primitive(entity) -> Line | Arc | Circle:
    if isinstance(entity, DxfLine):
        return Line(
            (entity.dxf.start.x, entity.dxf.start.y),
            (entity.dxf.end.x, entity.dxf.end.y),
        )
    if isinstance(entity, DxfArc):
        start = radians(entity.dxf.start_angle)
        end = radians(entity.dxf.end_angle)
        return Arc(
            (entity.dxf.center.x, entity.dxf.center.y),
            entity.dxf.radius,
            start,
            (end - start) % tau,
        )
    if isinstance(entity, DxfCircle):
        return Circle((entity.dxf.center.x, entity.dxf.center.y), entity.dxf.radius)
    raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))


def dxf_preview_primitives(dxf: BaselineDxf) -> tuple[Line | Arc | Circle, ...]:
    """Read the exact lines, circular arcs and circles from the serialized DXF."""
    drawing = _reopen(dxf.data)
    return tuple(
        _entity_primitive(segment)
        for entity in drawing.modelspace()
        for segment in (
            entity.virtual_entities() if isinstance(entity, LWPolyline) else (entity,)
        )
    )


def _sample_entity(entity) -> np.ndarray:
    if isinstance(entity, LWPolyline):
        vertices = entity.get_points("xyb")
        paths = []
        for index, vertex in enumerate(vertices):
            start = np.asarray(vertex[:2], dtype=np.float64)
            end = np.asarray(
                vertices[(index + 1) % len(vertices)][:2], dtype=np.float64
            )
            bulge = float(vertex[2])
            if abs(bulge) <= 1e-14:
                count = max(1, ceil(float(np.linalg.norm(end - start)) / 0.02))
                paths.append(np.linspace(start, end, count + 1)[:-1])
                continue
            chord = end - start
            chord_length = float(np.linalg.norm(chord))
            radius = chord_length * (1 + bulge * bulge) / (4 * abs(bulge))
            midpoint = (start + end) / 2
            normal = np.array((-chord[1], chord[0])) / chord_length
            center = midpoint + normal * chord_length * (1 - bulge * bulge) / (
                4 * bulge
            )
            start_angle = float(np.arctan2(start[1] - center[1], start[0] - center[0]))
            sweep = 4 * np.arctan(bulge)
            points = _arc_points(tuple(center), radius, start_angle, float(sweep))
            paths.append(points[:-1])
        points = np.concatenate(paths)
        if entity.closed:
            points = np.vstack((points, points[0]))
        return points
    return _primitive_points(_entity_primitive(entity))


def _ring_polygons(entities) -> list[Polygon]:
    paths = []
    for entity in entities:
        points = np.round(_sample_entity(entity), decimals=9)
        if entity.dxftype() == "CIRCLE":
            points[-1] = points[0]
        paths.append(LineString(points))
    merged = unary_union(paths)
    return list(polygonize(merged))


def _validate_reopened(data: bytes, geometry: Geometry) -> tuple[tuple[str, int], ...]:
    drawing = _reopen(data)
    audit = drawing.audit()
    if audit.has_errors or drawing.dxfversion != "AC1024" or drawing.units != 4:
        raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    entities = list(drawing.modelspace())
    allowed_types = {"LINE", "ARC", "CIRCLE", "LWPOLYLINE"}
    if any(entity.dxftype() not in allowed_types for entity in entities):
        raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    if any(entity.dxf.layer not in {"OUTER", "HOLES"} for entity in entities):
        raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    if any(
        entity.dxftype() == "LWPOLYLINE" and not cast(LWPolyline, entity).closed
        for entity in entities
    ):
        raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    outer_entities = [entity for entity in entities if entity.dxf.layer == "OUTER"]
    hole_entities = [entity for entity in entities if entity.dxf.layer == "HOLES"]
    if not outer_entities or len(_ring_polygons(outer_entities)) != 1:
        raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    if len(_ring_polygons(hole_entities)) != geometry.stats.hole_count:
        raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    outer_polygons = _ring_polygons(outer_entities)
    hole_polygons = _ring_polygons(hole_entities)
    outer = outer_polygons[0]
    if any(
        not outer.contains(hole) or outer.boundary.intersects(hole.boundary)
        for hole in hole_polygons
    ) or any(
        hole.intersects(other)
        for index, hole in enumerate(hole_polygons)
        for other in hole_polygons[index + 1 :]
    ):
        raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    polygons = outer_polygons + hole_polygons
    candidate_paths = [
        np.concatenate(
            [_primitive_points(primitive)[:-1] for primitive in ring.primitives]
        )
        for ring in geometry.candidate.rings
    ]
    origin = np.asarray(geometry.candidate.origin_plane_mm)
    for index, (path, ring, reopened) in enumerate(
        zip(candidate_paths, geometry.candidate.rings, polygons, strict=True)
    ):
        candidate = Polygon(path)
        source_points = np.asarray(geometry.measured.rings[index].points_mm) - origin
        source = Polygon(source_points)
        if (
            not reopened.is_valid
            or abs(reopened.area - candidate.area) / max(candidate.area, 1e-12) > 0.005
            or reopened.boundary.hausdorff_distance(candidate.boundary)
            > _TOLERANCE + 0.02
            or abs(reopened.area - source.area) / max(source.area, 1e-12) > 0.005
        ):
            raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
        effective_tolerance = (
            geometry.settings.tolerance_mm / 2
            if geometry.settings.target == "cam" and ring.fallback
            else geometry.settings.tolerance_mm
        )
        if (
            reopened.boundary.hausdorff_distance(source.boundary)
            > effective_tolerance + 0.02
        ):
            raise ContractError(diagnostic("DXF_AUDIT_FAILED", "export"))
    counts: dict[str, int] = {"LINE": 0, "ARC": 0, "CIRCLE": 0, "LWPOLYLINE": 0}
    for entity in entities:
        name = entity.dxftype()
        if name == "LWPOLYLINE":
            counts[name] += len(cast(LWPolyline, entity).get_points("xyb"))
        elif name in counts:
            counts[name] += 1
    return tuple((name, counts[name]) for name in counts)


def write_geometry_dxf(geometry: Geometry) -> BaselineDxf:
    """Write a fitted geometry in the configured DXF mode and reopen it."""
    drawing: Drawing = ezdxf.new("R2010")
    drawing.units = 4
    drawing.layers.new("OUTER")
    drawing.layers.new("HOLES")
    modelspace = drawing.modelspace()
    for index, ring in enumerate(geometry.candidate.rings):
        layer = "OUTER" if index == 0 else "HOLES"
        if geometry.settings.polyline_mode == "bulge":
            _emit_bulge(modelspace, ring.primitives, layer)
        else:
            _emit_entities(modelspace, ring.primitives, layer)
    data = _serialize_drawing(drawing)
    counts = _validate_reopened(data, geometry)
    x0, y0, x1, y1 = geometry.stats.bounds_mm
    return BaselineDxf(
        data=data,
        sha256=Digest(sha256(data).hexdigest()),
        origin_mm=geometry.candidate.origin_plane_mm,
        bounds_mm=(x0, y0, x1, y1),
        ring_count=len(geometry.candidate.rings),
        entity_counts=counts,
        audit_ok=True,
    )


def validate_geometry_dxf(
    data: bytes, geometry: Geometry
) -> tuple[tuple[str, int], ...]:
    """Re-read staged CAD DXF and check entities, ring topology and deviation."""
    return _validate_reopened(data, geometry)
