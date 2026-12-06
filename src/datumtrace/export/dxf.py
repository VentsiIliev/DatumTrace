"""Validated baseline DXF serialization for canonical measured rings."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
from typing import Literal, cast

import ezdxf
from ezdxf.document import Drawing
from ezdxf.entities import LWPolyline
from shapely.geometry import Polygon  # type: ignore[import-untyped]

from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import Digest, JsonObject, Slot, WireDocument

_ROUND_TRIP_TOLERANCE_MM = 0.001


@dataclass(frozen=True, slots=True)
class BaselineDxf:
    """Immutable serialized DXF and evidence from its independent re-read."""

    data: bytes
    sha256: Digest
    origin_mm: tuple[float, float]
    bounds_mm: tuple[float, float, float, float]
    ring_count: int
    entity_counts: tuple[tuple[str, int], ...]
    audit_ok: bool


def _failure(message: str) -> ContractError:
    return ContractError(diagnostic("DXF_AUDIT_FAILED", "export", message))


def _check_document(document: WireDocument) -> JsonObject:
    if document.slot is not Slot.RINGS:
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Expected canonical rings.")
        )
    validate_relationships(document)
    return document.as_dict()


def _serialize_drawing(drawing: Drawing) -> bytes:
    stream = StringIO()
    drawing.write(stream)
    try:
        return stream.getvalue().encode("ascii")
    except UnicodeEncodeError as error:
        raise _failure("DXF output is not ASCII encodable.") from error


def _reopen(data: bytes) -> Drawing:
    try:
        return ezdxf.read(StringIO(data.decode("ascii")))
    except (UnicodeDecodeError, ezdxf.DXFError, ValueError) as error:
        raise _failure("The serialized DXF could not be reopened.") from error


def validate_baseline_dxf(
    document: WireDocument,
    data: bytes,
    origin: tuple[float, float],
) -> None:
    """Audit and verify a re-read against every point in canonical rings."""
    values = _check_document(document)
    rings = cast(list[JsonObject], values["rings"])
    reopened = _reopen(data)
    audit = reopened.audit()
    if audit.has_errors:
        raise _failure("The serialized DXF failed ezdxf audit.")
    if reopened.dxfversion != "AC1024" or reopened.units != 4:
        raise _failure("The re-read DXF has the wrong version or units.")
    if not {"outer", "holes"}.issubset(set(reopened.layers.entries.keys())):
        raise _failure("The re-read DXF is missing a required layer.")

    entities = list(reopened.modelspace())
    if len(entities) != len(rings) or any(
        entity.dxftype() != "LWPOLYLINE" for entity in entities
    ):
        raise _failure("The re-read DXF entity inventory changed.")
    for index, (entity, ring) in enumerate(zip(entities, rings, strict=True)):
        polyline = cast(LWPolyline, entity)
        expected_layer = "OUTER" if index == 0 else "HOLES"
        points = cast(list[list[float]], ring["points_mm"])
        expected = [(point[0] - origin[0], point[1] - origin[1]) for point in points]
        actual = polyline.get_points("xyb")
        if (
            polyline.dxf.layer != expected_layer
            or not polyline.closed
            or len(actual) != len(expected)
            or any(
                abs(found[axis] - source[axis]) > _ROUND_TRIP_TOLERANCE_MM
                for found, source in zip(actual, expected, strict=True)
                for axis in (0, 1)
            )
            or any(vertex[2] != 0.0 for vertex in actual)
        ):
            raise _failure("The re-read DXF differs from the canonical rings.")


def write_baseline_dxf(
    document: WireDocument,
    *,
    origin_mode: Literal["lower_left", "centroid"] = "lower_left",
) -> BaselineDxf:
    """Write canonical rings as closed polylines, then audit and re-read them.

    This M3-1 baseline preserves every measured vertex. It applies the specified
    measured outer lower-left origin once and does not fit, simplify, or publish
    geometry.
    """
    values = _check_document(document)
    rings = cast(list[JsonObject], values["rings"])
    outer = cast(list[list[float]], rings[0]["points_mm"])
    if origin_mode == "lower_left":
        origin = (
            min(point[0] for point in outer),
            min(point[1] for point in outer),
        )
    elif origin_mode == "centroid":
        boundaries = [cast(list[list[float]], ring["points_mm"]) for ring in rings]
        centroid = Polygon(boundaries[0], boundaries[1:]).centroid
        origin = (float(centroid.x), float(centroid.y))
    else:
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Unknown DXF origin mode.")
        )
    all_points = [
        point for ring in rings for point in cast(list[list[float]], ring["points_mm"])
    ]
    bounds = (
        min(point[0] for point in all_points),
        min(point[1] for point in all_points),
        max(point[0] for point in all_points),
        max(point[1] for point in all_points),
    )

    drawing = ezdxf.new("R2010")
    drawing.units = 4
    drawing.layers.new("OUTER")
    drawing.layers.new("HOLES")
    modelspace = drawing.modelspace()
    for index, ring in enumerate(rings):
        points = cast(list[list[float]], ring["points_mm"])
        vertices = [
            (point[0] - origin[0], point[1] - origin[1], 0.0) for point in points
        ]
        modelspace.add_lwpolyline(
            vertices,
            format="xyb",
            close=True,
            dxfattribs={"layer": "OUTER" if index == 0 else "HOLES"},
        )

    data = _serialize_drawing(drawing)
    validate_baseline_dxf(document, data, origin)

    return BaselineDxf(
        data=data,
        sha256=Digest(sha256(data).hexdigest()),
        origin_mm=origin,
        bounds_mm=bounds,
        ring_count=len(rings),
        entity_counts=(("LWPOLYLINE", len(rings)),),
        audit_ok=True,
    )
