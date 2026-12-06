"""Synthetic metric-ring topology and canonical handoff checks."""

from __future__ import annotations

import numpy as np
import pytest

from datumtrace import app
from datumtrace.diagnostics import Failure, Ok

H = np.eye(3, dtype=np.float64)
HULL = np.array([[0.0, 0.0], [20.0, 0.0], [20.0, 20.0], [0.0, 20.0]])


def _closed(points: list[tuple[float, float]]) -> np.ndarray:
    return np.asarray([*points, points[0]], dtype=np.float64)


OUTER = _closed([(2, 2), (18, 2), (18, 18), (2, 18)])
HOLE_A = _closed([(4, 4), (7, 4), (7, 8), (4, 8)])
HOLE_B = _closed([(11, 11), (11.2, 11), (11.2, 11.2), (11, 11.2)])


def test_rings_are_canonicalized_without_resampling_or_simplification() -> None:
    result = app.canonicalize_metric_rings(
        (OUTER[::-1].copy(), HOLE_B, HOLE_A), H, HULL
    )
    assert isinstance(result, Ok)
    rings = result.value
    assert [ring.role for ring in rings] == ["outer", "hole", "hole"]
    assert [ring.id for ring in rings] == [0, 1, 2]
    assert all(ring.parent == 0 for ring in rings[1:])
    outer = np.asarray(rings[0].points_mm)
    area2 = np.sum(
        outer[:, 0] * np.roll(outer[:, 1], -1) - np.roll(outer[:, 0], -1) * outer[:, 1]
    )
    assert area2 > 0
    assert rings[0].points_mm[0] == min(rings[0].points_mm)
    assert len(rings[0].points_mm) == 4
    assert len(rings[2].points_mm) == 4
    assert rings[1].points_mm[0] < rings[2].points_mm[0]


def test_adjacent_duplicate_samples_are_removed_but_nonadjacent_repeats_rejected() -> (
    None
):
    repeated_adjacent = np.array(
        [[2, 2], [10, 2], [10, 2], [10, 10], [2, 10], [2, 2]], dtype=np.float64
    )
    result = app.canonicalize_metric_rings((repeated_adjacent,), H, HULL)
    assert isinstance(result, Ok)
    assert len(result.value[0].points_mm) == 4
    repeated_nonadjacent = np.array(
        [[2, 2], [10, 2], [10, 10], [2, 10], [10, 2], [2, 2]], dtype=np.float64
    )
    failure = app.canonicalize_metric_rings((repeated_nonadjacent,), H, HULL)
    assert isinstance(failure, Failure)
    assert failure.diagnostics[0].code == "INVALID_TOPOLOGY"


@pytest.mark.parametrize(
    ("contours", "code"),
    [
        ((OUTER[:-1],), "OPEN_RING"),
        ((OUTER, _closed([(18, 5), (19, 5), (19, 7), (18, 7)])), "INVALID_TOPOLOGY"),
        (
            (
                OUTER,
                _closed([(5, 5), (8, 5), (8, 8), (5, 8)]),
                _closed([(6, 6), (7, 6), (7, 7), (6, 7)]),
            ),
            "INVALID_TOPOLOGY",
        ),
        ((OUTER, _closed([(22, 5), (24, 5), (24, 7), (22, 7)])), "OUTSIDE_REGION"),
        ((OUTER, _closed([(2, 5), (4, 5), (4, 7), (2, 7)])), "INVALID_TOPOLOGY"),
        ((OUTER, _closed([(5, 5), (8, 8), (5, 8), (8, 5)])), "INVALID_TOPOLOGY"),
    ],
)
def test_invalid_topology_and_hull_cases_block(contours, code: str) -> None:
    result = app.canonicalize_metric_rings(contours, H, HULL)
    assert isinstance(result, Failure)
    assert result.diagnostics[0].code == code


def test_disconnected_outers_are_rejected() -> None:
    separate = _closed([(18.5, 18.5), (19.5, 18.5), (19.5, 19.5), (18.5, 19.5)])
    result = app.canonicalize_metric_rings((OUTER, separate), H, HULL)
    assert isinstance(result, Failure)
    assert result.diagnostics[0].code == "MULTIPLE_OUTERS"


def test_projective_pole_crossing_is_rejected() -> None:
    homography = np.array([[1.0, 0, 0], [0, 1, 0], [0.2, 0, -1.0]])
    result = app.canonicalize_metric_rings((OUTER,), homography, HULL)
    assert isinstance(result, Failure)
    assert result.diagnostics[0].code == "OUTSIDE_REGION"
