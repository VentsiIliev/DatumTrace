"""Synthetic Work Area geometry and resolution checks."""

from __future__ import annotations

import numpy as np
import pytest

from datumtrace import app
from datumtrace.diagnostics import ContractError

SIG = "a" * 64


def _area(
    *, margin: int = 0, signature: str | None = SIG, pose: str | None = "pose"
) -> app.WorkArea:
    return app.WorkArea.create(
        enabled=True,
        image_size=(20, 16),
        selection_mode="quadrilateral",
        vertices_px=((3.0, 2.0), (15.0, 3.0), (14.0, 12.0), (2.0, 10.0)),
        boundary_margin_px=margin,
        imaging_signature=signature,
        pose_id=pose,
    )


def test_work_area_normalizes_winding_and_round_trips() -> None:
    area = _area()
    reversed_area = app.WorkArea.create(
        enabled=True,
        image_size=(20, 16),
        selection_mode="quadrilateral",
        vertices_px=tuple(reversed(area.vertices_px)),
        boundary_margin_px=0,
        imaging_signature=SIG,
        pose_id="pose",
    )
    assert reversed_area == area
    assert app.WorkArea.from_document(area.to_document()) == area


@pytest.mark.parametrize(
    "vertices",
    [
        ((2, 2), (10, 2), (5, 5), (2, 10)),
        ((2, 2), (10, 2), (2, 10), (10, 10)),
        ((2, 2), (10, 2), (10, 2), (2, 10)),
        ((-1, 2), (10, 2), (10, 10), (2, 10)),
    ],
)
def test_invalid_work_area_geometry_is_rejected(
    vertices: tuple[tuple[int, int], ...],
) -> None:
    with pytest.raises(ContractError):
        app.WorkArea.create(
            enabled=True,
            image_size=(20, 16),
            selection_mode="quadrilateral",
            vertices_px=vertices,
        )


def test_margin_that_erodes_all_pixel_centers_is_rejected() -> None:
    with pytest.raises(ContractError):
        app.WorkArea.create(
            enabled=True,
            image_size=(12, 12),
            selection_mode="rectangle",
            vertices_px=((2, 2), (8, 2), (8, 8), (2, 8)),
            boundary_margin_px=3,
        )


def test_rasterization_has_pixel_center_mask_and_full_frame_offset() -> None:
    area = _area(margin=0)
    valid = np.ones((16, 20), dtype=np.bool_)
    result = app.rasterize_work_area(area, valid)
    assert result.bbox_px == (2, 2, 16, 13)
    assert result.selected_mask.shape == (11, 14)
    assert result.valid_pixel_count == int(result.usable_mask.sum())
    assert result.selected_fraction == pytest.approx(result.selected_mask.sum() / 320)
    assert result.usable_mask[5, 5]
    assert not result.usable_mask[0, 0]
    with pytest.raises(ValueError):
        result.usable_mask[5, 5] = False


def test_invalid_remap_and_safety_margin_reduce_usable_mask() -> None:
    area = _area(margin=1)
    valid = np.ones((16, 20), dtype=np.bool_)
    valid[7, 8] = False
    result = app.rasterize_work_area(area, valid)
    assert not result.usable_mask[5, 6]
    assert result.valid_pixel_count < int(result.selected_mask.sum())


def test_boundary_contact_detects_polygon_and_margin_contact() -> None:
    area = _area(margin=1)
    valid = np.ones((16, 20), dtype=np.bool_)
    assert not app.boundary_contact(area, np.array([[8.0, 7.0]]), valid)
    assert app.boundary_contact(area, np.array([[3.0, 2.0]]), valid)
    assert app.boundary_contact(area, np.array([[1.0, 5.0]]), valid)


def test_boundary_contact_detects_invalid_remap_support() -> None:
    area = _area(margin=1)
    valid = np.ones((16, 20), dtype=np.bool_)
    valid[7, 9] = False
    safe = np.array([[5.0, 7.0], [8.4, 7.0]])
    assert not app.boundary_contact(area, safe[:1], valid)
    assert app.boundary_contact(area, safe, valid)


def test_resolver_requires_compatible_bound_selection(tmp_path) -> None:
    stored = _area().to_document()
    path = tmp_path / "work_area.json"
    path.write_bytes(stored.data)
    assert (
        app.resolve_work_area(
            image_size=(20, 16), imaging_signature=SIG, pose_id="pose", stored_path=path
        )
        == _area()
    )
    assert (
        app.resolve_work_area(
            image_size=(20, 16),
            imaging_signature=SIG,
            pose_id="pose",
            explicit=_area(),
            stored_path=path,
        )
        == _area()
    )
    with pytest.raises(ContractError, match="current image size"):
        app.resolve_work_area(
            image_size=(21, 16), imaging_signature=SIG, pose_id="pose", stored_path=path
        )
    reset = app.resolve_work_area(
        image_size=(20, 16),
        imaging_signature=SIG,
        pose_id="pose",
        stored_path=path,
        full_frame=True,
        margin_px=1,
    )
    assert not reset.enabled


def test_resolver_defaults_to_bound_full_frame_and_supports_explicit_roi() -> None:
    reset = app.resolve_work_area(
        image_size=(20, 16), imaging_signature=SIG, pose_id="pose", margin_px=1
    )
    assert not reset.enabled
    assert reset.imaging_signature == SIG and reset.pose_id == "pose"
    selected = app.resolve_work_area(
        image_size=(20, 16),
        imaging_signature=SIG,
        pose_id="pose",
        roi=(2, 3, 10, 8),
        margin_px=1,
    )
    assert selected.enabled
    assert selected.vertices_px == ((1.5, 2.5), (11.5, 2.5), (11.5, 10.5), (1.5, 10.5))
    assert selected.boundary_margin_px == 1
