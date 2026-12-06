"""Independent finite-distance and DXF interchange examples."""

import math

import ezdxf
import numpy as np
import pytest
from ezdxf.math import bulge_to_arc


def test_line_residual_checks_the_finite_segment():
    a, b, point = np.array([0.0, 0.0]), np.array([4.0, 0.0]), np.array([5.0, 0.0])
    direction = b - a
    t = np.dot(point - a, direction) / np.dot(direction, direction)
    closest = a + np.clip(t, 0, 1) * direction
    assert t == 1.25
    assert np.linalg.norm(point - closest) == 1.0


@pytest.mark.parametrize("signed_sweep_deg", [40.0, 240.0, -240.0])
def test_start_vertex_bulge_retains_large_and_signed_sweeps(signed_sweep_deg):
    start = math.radians(340.0)
    sweep = math.radians(signed_sweep_deg)
    radius = 4.0
    begin = (radius * math.cos(start), radius * math.sin(start))
    end = (radius * math.cos(start + sweep), radius * math.sin(start + sweep))
    bulge = math.tan(sweep / 4.0)
    center, a, b, recovered = bulge_to_arc(begin, end, bulge)
    assert recovered == pytest.approx(radius)
    assert math.hypot(center.x, center.y) < 1e-10
    assert (b - a) % math.tau == pytest.approx(abs(sweep))
    assert math.copysign(1.0, bulge) == math.copysign(1.0, sweep)


def test_dxf_reopen_preserves_the_closing_bulge(tmp_path):
    path = tmp_path / "closing-arc.dxf"
    doc = ezdxf.new("R2010")
    doc.units = 4
    doc.layers.new("OUTER")
    doc.modelspace().add_lwpolyline(
        [(0, 0, 0), (7, 0, 0), (7, 4, -0.25)],
        format="xyb",
        close=True,
        dxfattribs={"layer": "OUTER"},
    )
    doc.saveas(path)
    reopened = ezdxf.readfile(path)
    assert not reopened.audit().has_errors
    assert reopened.units == 4
    line = reopened.modelspace().query("LWPOLYLINE").first
    assert line.closed
    assert len(line) == 3
    assert line.get_points("xyb")[-1] == pytest.approx((7.0, 4.0, -0.25))
