"""Baseline DXF encoding preserves canonical rings through a real re-read."""

from __future__ import annotations

from hashlib import sha256
from io import StringIO
from pathlib import Path

import ezdxf

from datumtrace import app

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"


def _rings_with_hole() -> app.WireDocument:
    source = app.load_contract(app.Slot.RINGS, FIXTURES / "synthetic_rings.json")
    assert isinstance(source, app.Ok)
    values = source.value.as_dict()
    values["rings"].append(
        {
            "id": 1,
            "role": "hole",
            "parent": 0,
            "closed": True,
            "points_mm": [[20.0, 10.0], [20.0, 20.0], [30.0, 20.0], [30.0, 10.0]],
        }
    )
    result = app.encode_contract(app.Slot.RINGS, values)
    assert isinstance(result, app.Ok)
    return result.value


def test_baseline_dxf_reopens_preserving_outer_and_hole_vertices() -> None:
    source = _rings_with_hole()
    result = app.write_baseline_dxf(source)

    assert isinstance(result, app.Ok)
    artifact = result.value
    assert artifact.audit_ok
    assert artifact.sha256 == sha256(artifact.data).hexdigest()
    assert artifact.origin_mm == (16.0, 7.0)
    assert artifact.bounds_mm == (16.0, 7.0, 43.0, 34.0)
    assert artifact.ring_count == 2
    assert artifact.entity_counts == (("LWPOLYLINE", 2),)

    reopened = ezdxf.read(StringIO(artifact.data.decode("ascii")))
    assert reopened.dxfversion == "AC1024"
    assert reopened.units == 4
    entities = list(reopened.modelspace())
    assert [entity.dxf.layer for entity in entities] == ["OUTER", "HOLES"]
    assert all(entity.closed for entity in entities)
    assert [len(entity) for entity in entities] == [4, 4]
    assert entities[0].get_points("xy") == [
        (0.0, 0.0),
        (27.0, 0.0),
        (27.0, 27.0),
        (0.0, 27.0),
    ]
    assert entities[1].get_points("xy") == [
        (4.0, 3.0),
        (4.0, 13.0),
        (14.0, 13.0),
        (14.0, 3.0),
    ]


def test_baseline_dxf_rejects_non_rings_documents() -> None:
    settings_document = app.WireDocument(app.Slot.SETTINGS, b"{}")
    result = app.write_baseline_dxf(settings_document)
    assert isinstance(result, app.Failure)
    assert result.diagnostics[0].code == "INVALID_SCHEMA"
