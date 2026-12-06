"""Synthetic deterministic CAD fitting checks."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from test_detection import _verified_inputs

from datumtrace import app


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
