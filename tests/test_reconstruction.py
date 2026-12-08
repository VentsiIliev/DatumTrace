"""Synthetic deterministic CAD fitting checks."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import UTC, datetime
from io import StringIO

import ezdxf
import numpy as np
import pytest
from shapely.geometry import Polygon
from test_detection import _verified_inputs

from datumtrace import app
from datumtrace.export.cad import (
    _discrete_boundary_deviation,
    dxf_preview_primitives,
    write_geometry_dxf,
)


def _synthetic_rings(points: tuple[tuple[float, float], ...]) -> app.Rings:
    frame, profile, capture, area = _verified_inputs()
    detected = app.detect(
        frame,
        profile,
        app.DetectionSettings(128, "dark_on_light"),
        capture=capture,
        work_area=area,
    )
    assert detected.rings is not None
    ring = app.MetricRing(0, "outer", None, points)
    return replace(detected.rings, rings=(ring,))


def _settings(*, enabled: bool = True) -> app.ReconstructionSettings:
    return app.ReconstructionSettings(
        enabled, 0.1, 25.0, "lower_left", "cad", "bulge", 1, "off"
    )


def test_indexed_boundary_deviation_matches_dxf_audit_metric() -> None:
    first = Polygon([(0, 0), (12, 0), (12, 9), (0, 9)])
    second = Polygon([(0, 0), (6, -0.15), (12, 0), (12, 9), (0, 9)])
    expected = first.boundary.hausdorff_distance(second.boundary)
    assert expected == pytest.approx(0.15)
    assert _discrete_boundary_deviation(first, second) == pytest.approx(expected)
    assert _discrete_boundary_deviation(second, first) == pytest.approx(expected)
    assert _discrete_boundary_deviation(first, first) == 0


def test_fit_disabled_preserves_source_vertices_as_polyline() -> None:
    source = ((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0))
    result = app.reconstruct(_synthetic_rings(source), _settings(enabled=False))
    assert isinstance(result, app.Ok)
    geometry = result.value
    assert geometry.stats.fallback_ring_ids == ()
    assert geometry.stats.entity_counts == (
        ("LINE", 0),
        ("ARC", 0),
        ("CIRCLE", 0),
        ("LWPOLYLINE", 1),
    )
    polyline = geometry.candidate.rings[0].primitives[0]
    assert isinstance(polyline, app.Polyline)
    assert polyline.vertices_mm == source


def test_sharp_rectangle_fits_four_finite_lines() -> None:
    source = ((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0))
    result = app.reconstruct(_synthetic_rings(source), _settings())
    assert isinstance(result, app.Ok)
    assert result.value.stats.entity_counts[0] == ("LINE", 4)
    assert result.value.stats.fallback_ring_ids == ()
    assert all(
        isinstance(primitive, app.Line)
        for primitive in result.value.candidate.rings[0].primitives
    )


def test_tangent_rounded_rectangle_exports_four_true_arcs() -> None:
    radius = 6.0
    centers = ((54.0, 6.0), (54.0, 34.0), (6.0, 34.0), (6.0, 6.0))
    rounded = np.concatenate(
        [
            np.asarray(center)
            + radius * np.column_stack((np.cos(angles), np.sin(angles)))
            for index, center in enumerate(centers)
            for angles in [np.linspace((index - 1) * np.pi / 2, index * np.pi / 2, 31)]
        ]
    )
    rings = _synthetic_rings(tuple(map(tuple, rounded)))
    result = app.reconstruct(rings, _settings())
    assert isinstance(result, app.Ok)
    geometry = result.value
    arcs = [
        item
        for item in geometry.candidate.rings[0].primitives
        if isinstance(item, app.Arc)
    ]
    assert len(arcs) == 4
    assert geometry.stats.max_deviation_mm <= 0.1
    np.testing.assert_allclose([arc.radius_mm for arc in arcs], radius, atol=0.01)

    bulge_dxf = write_geometry_dxf(geometry)
    [outline] = ezdxf.read(StringIO(bulge_dxf.data.decode("ascii"))).modelspace()
    assert outline.closed
    assert sum(bulge != 0 for _, _, bulge in outline.get_points("xyb")) == 4
    preview = dxf_preview_primitives(bulge_dxf)
    assert sum(isinstance(item, app.Arc) for item in preview) == 4
    assert all(isinstance(item, app.Line | app.Arc) for item in preview)

    entity_dxf = write_geometry_dxf(
        replace(geometry, settings=replace(_settings(), polyline_mode="entities"))
    )
    assert dict(entity_dxf.entity_counts)["ARC"] == 4
    assert entity_dxf.audit_ok


def test_tolerance_change_refits_without_replacing_measured_rings(tmp_path) -> None:
    rings = _synthetic_rings(((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0)))
    area = rings.inputs.work_area
    assert area is not None
    store = app.ProjectStore.create(tmp_path, created_at=datetime.now(UTC))
    values = {"schema": 1, **asdict(app.resolve_cli_settings())}
    values["work_area_path"] = "generations/00000001/work_area.bin"
    settings = app.encode_contract(app.Slot.SETTINGS, values)
    assert isinstance(settings, app.Ok)
    original = store.commit(
        expected_revision=0,
        assets={
            "rings_path": rings.to_document().data,
            "settings_path": settings.value.data,
            "work_area_path": area.to_document().data,
            "source_path": b"original capture",
        },
    )
    assert isinstance(original, app.Ok)
    updated = app.update_workspace_fit_tolerance(store, original.value, 0.20)
    assert isinstance(updated, app.Ok)
    snapshot, conversion = updated.value
    assert snapshot.revision == 2 and conversion is not None
    assert snapshot.asset_path("rings_path") == original.value.asset_path("rings_path")
    assert snapshot.asset_path("source_path") == original.value.asset_path(
        "source_path"
    )
    assert len(conversion.preview_geometry) == 4
    assert conversion.review.subject.as_dict()["settings"]["tolerance_mm"] == 0.20
    exported = app.publish_workspace_conversion(
        store, conversion, tmp_path / "refit.dxf", overwrite=False
    )
    assert isinstance(exported, app.Ok)


def test_fallback_recovers_arc_in_a_concave_notch() -> None:
    angles = np.linspace(0, -np.pi, 61)
    notch = tuple(zip(15 + 5 * np.cos(angles), 20 + 5 * np.sin(angles), strict=True))
    outline = ((0.0, 0.0), (30.0, 0.0), (30.0, 20.0), *notch, (0.0, 20.0))
    result = app.reconstruct(_synthetic_rings(outline), _settings())
    assert isinstance(result, app.Ok)
    geometry = result.value
    arcs = [
        item
        for item in geometry.candidate.rings[0].primitives
        if isinstance(item, app.Arc)
    ]
    assert len(arcs) == 1
    np.testing.assert_allclose(arcs[0].sweep_rad, -np.pi, atol=1e-8)
    assert geometry.stats.max_deviation_mm <= 0.1
    [entity] = ezdxf.read(
        StringIO(write_geometry_dxf(geometry).data.decode("ascii"))
    ).modelspace()
    assert sum(bulge < 0 for _, _, bulge in entity.get_points("xyb")) == 1


def test_full_circle_uses_circle_primitive() -> None:
    angles = np.linspace(0.0, 2.0 * np.pi, 96, endpoint=False)
    points = tuple((20.0 + 5.0 * np.cos(a), 30.0 + 5.0 * np.sin(a)) for a in angles)
    result = app.reconstruct(_synthetic_rings(points), _settings())
    assert isinstance(result, app.Ok)
    assert result.value.stats.entity_counts[2] == ("CIRCLE", 1)
    assert isinstance(result.value.candidate.rings[0].primitives[0], app.Circle)
    assert result.value.stats.fallback_ring_ids == ()


def test_non_circular_oval_uses_diagnostic_polyline_fallback() -> None:
    angles = np.linspace(0.0, 2.0 * np.pi, 96, endpoint=False)
    points = tuple((20.0 + 8.0 * np.cos(a), 30.0 + 5.0 * np.sin(a)) for a in angles)
    result = app.reconstruct(_synthetic_rings(points), _settings())
    assert isinstance(result, app.Ok)
    assert result.value.stats.fallback_ring_ids == (0,)
    assert any(item.code == "FIT_FALLBACK" for item in result.diagnostics)


def test_geometry_dxf_reopens_in_entity_mode() -> None:
    source = ((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0))
    rings = _synthetic_rings(source)
    settings = replace(_settings(), polyline_mode="entities")
    result = app.reconstruct(rings, settings)
    assert isinstance(result, app.Ok)
    dxf = write_geometry_dxf(result.value)
    assert dxf.audit_ok
    assert dxf.ring_count == 1
    assert dxf.entity_counts[0] == ("LINE", 4)


def test_geometry_dxf_reopens_in_bulge_mode() -> None:
    source = ((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0))
    rings = _synthetic_rings(source)
    result = app.reconstruct(rings, _settings())
    assert isinstance(result, app.Ok)
    dxf = write_geometry_dxf(result.value)
    assert dxf.audit_ok
    assert dxf.entity_counts[3] == ("LWPOLYLINE", 4)


def test_full_circle_dxf_is_a_circle_in_both_modes() -> None:
    angles = np.linspace(0.0, 2.0 * np.pi, 96, endpoint=False)
    points = tuple((20.0 + 5.0 * np.cos(a), 30.0 + 5.0 * np.sin(a)) for a in angles)
    rings = _synthetic_rings(points)
    geometry = app.reconstruct(rings, _settings())
    assert isinstance(geometry, app.Ok)
    for mode in ("entities", "bulge"):
        candidate = replace(
            geometry.value, settings=replace(_settings(), polyline_mode=mode)
        )
        dxf = write_geometry_dxf(candidate)
        assert dxf.entity_counts[2] == ("CIRCLE", 1)


def test_major_arc_crossing_zero_round_trips_as_arc_and_bulge() -> None:
    base = app.reconstruct(
        _synthetic_rings(((0.0, 0.0), (2.0, 0.0), (2.0, 2.0))), _settings(enabled=False)
    )
    assert isinstance(base, app.Ok)
    for start, sweep in ((5.5, -4.5), (1.0, 4.5)):
        angles = np.linspace(start, start + sweep, 721)
        source = tuple((float(np.cos(angle)), float(np.sin(angle))) for angle in angles)
        arc = app.Arc((0.0, 0.0), 1.0, start, sweep)
        arc_end = (float(np.cos(start + sweep)), float(np.sin(start + sweep)))
        arc_start = (float(np.cos(start)), float(np.sin(start)))
        line = app.Line(arc_end, arc_start)
        measured = replace(
            base.value.measured,
            rings=(app.MetricRing(0, "outer", None, source),),
        )
        candidate = app.Candidate(
            (0.0, 0.0), (app.CandidateRing(0, False, (arc, line)),)
        )
        stats = replace(
            base.value.stats,
            source_vertices=len(source),
            segments=2,
            bounds_mm=(-1.0, -1.0, 1.0, 1.0),
        )
        for mode in ("entities", "bulge"):
            geometry = replace(
                base.value,
                measured=measured,
                candidate=candidate,
                settings=replace(_settings(), polyline_mode=mode),
                stats=stats,
            )
            dxf = write_geometry_dxf(geometry)
            if mode == "entities":
                assert dxf.entity_counts[0] == ("LINE", 1)
                assert dxf.entity_counts[1] == ("ARC", 1)
            else:
                assert dxf.entity_counts[3] == ("LWPOLYLINE", 2)
