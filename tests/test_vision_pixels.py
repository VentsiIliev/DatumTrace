"""Production pixel pipeline checks against the locked synthetic vision oracle."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256

import numpy as np
import pytest

from datumtrace import app
from datumtrace.diagnostics import Failure, Ok
from datumtrace.vision.pixels import masked_gaussian, otsu_level, undistort


def _frame(image: np.ndarray) -> app.Frame:
    raw = np.asarray(image, dtype=np.uint8).tobytes()
    return app.Frame(
        raw,
        (image.shape[1], image.shape[0]),
        "synthetic",
        "fixture",
        app.Digest(sha256(raw).hexdigest()),
        datetime.now(UTC),
    )


def _area(width: int, height: int, *, margin: int = 0) -> app.WorkArea:
    return app.WorkArea.full_frame(
        (width, height),
        boundary_margin_px=margin,
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
    )


def _scene(light: bool = False, distractor: bool = False) -> np.ndarray:
    image = np.full((48, 56), 240, dtype=np.uint8)
    image[12:35, 18:41] = 20
    image[19:24, 28:34] = 240
    if distractor:
        image[1:8, 1:8] = 20
    return 255 - image if light else image


@pytest.mark.parametrize("light", [False, True])
def test_pipeline_preserves_holed_scene_topology_and_roi_isolation(light: bool) -> None:
    valid_area = app.WorkArea.create(
        enabled=True,
        image_size=(56, 48),
        selection_mode="rectangle",
        vertices_px=((11.5, 7.5), (45.5, 7.5), (45.5, 39.5), (11.5, 39.5)),
        boundary_margin_px=0,
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
    )
    matrix = np.eye(3, dtype=np.float64)
    distortion = np.zeros(5, dtype=np.float64)
    original = app.analyze_pixels(
        _frame(_scene(light)),
        matrix,
        distortion,
        valid_area,
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
        threshold=128,
        polarity="light_on_dark" if light else "dark_on_light",
    )
    with_distractor = app.analyze_pixels(
        _frame(_scene(light, distractor=True)),
        matrix,
        distortion,
        valid_area,
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
        threshold=128,
        polarity="light_on_dark" if light else "dark_on_light",
    )
    assert isinstance(original, Ok) and isinstance(with_distractor, Ok)
    np.testing.assert_array_equal(
        original.value.smoothed[original.value.raster.selected_mask],
        with_distractor.value.smoothed[with_distractor.value.raster.selected_mask],
    )
    assert len(original.value.contours_xy) == 2
    assert original.value.foreground.sum() > 0
    assert original.value.components.max() == 1
    assert all(np.array_equal(path[0], path[-1]) for path in original.value.contours_xy)


def test_pipeline_rejects_clipping_before_open_contour_validation() -> None:
    image = np.full((48, 56), 240, dtype=np.uint8)
    image[18:23, 8:18] = 20
    area = app.WorkArea.create(
        enabled=True,
        image_size=(56, 48),
        selection_mode="rectangle",
        vertices_px=((11.5, 7.5), (45.5, 7.5), (45.5, 39.5), (11.5, 39.5)),
        boundary_margin_px=1,
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
    )
    result = app.analyze_pixels(
        _frame(image),
        np.eye(3),
        np.zeros(5),
        area,
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
        threshold=128,
    )
    assert isinstance(result, Failure)
    assert result.diagnostics[0].code == "ROI_BOUNDARY_CONTACT"


def test_pipeline_blocks_unbound_or_stale_work_area() -> None:
    result = app.analyze_pixels(
        _frame(_scene()),
        np.eye(3),
        np.zeros(5),
        _area(56, 48),
        imaging_signature=app.Digest("b" * 64),
        pose_id="fixture-pose",
        threshold=128,
    )
    assert isinstance(result, Failure)
    assert result.diagnostics[0].code == "STALE_WORK_AREA"


def test_exact_otsu_tie_chooses_lowest_occupied_split() -> None:
    values = np.array([20.0, 40.0, 60.0])
    assert otsu_level(values) == 20.5


def test_auto_threshold_pipeline_records_float_bin_center() -> None:
    result = app.analyze_pixels(
        _frame(_scene()),
        np.eye(3),
        np.zeros(5),
        _area(56, 48),
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
    )
    assert isinstance(result, Ok)
    assert 20.5 <= result.value.threshold_level <= 240.5


def test_flat_field_uses_selected_median_and_rejects_zero_samples() -> None:
    image = np.full((48, 56), 200, dtype=np.uint8)
    image[12:35, 18:41] = 50
    flat = np.full((48, 56), 100, dtype=np.uint8)
    common = {
        "imaging_signature": app.Digest("a" * 64),
        "pose_id": "fixture-pose",
        "threshold": 128,
    }
    without_flat = app.analyze_pixels(
        _frame(image), np.eye(3), np.zeros(5), _area(56, 48), **common
    )
    with_flat = app.analyze_pixels(
        _frame(image),
        np.eye(3),
        np.zeros(5),
        _area(56, 48),
        flat_field=_frame(flat),
        **common,
    )
    assert isinstance(without_flat, Ok) and isinstance(with_flat, Ok)
    np.testing.assert_array_equal(without_flat.value.smoothed, with_flat.value.smoothed)

    flat[20, 20] = 0
    bad = app.analyze_pixels(
        _frame(image),
        np.eye(3),
        np.zeros(5),
        _area(56, 48),
        flat_field=_frame(flat),
        **common,
    )
    assert isinstance(bad, Failure)
    assert bad.diagnostics[0].code == "INVALID_FLAT_FIELD"


def test_masked_gaussian_matches_closed_form_and_ignores_invalid_intensity() -> None:
    valid = np.ones((11, 11), dtype=np.bool_)
    valid[5, 6] = False
    image = np.zeros((11, 11), dtype=np.uint8)
    image[5, 5] = 100
    image[5, 6] = 255
    kernel = np.exp(-0.5 * np.arange(-4, 5) ** 2)
    kernel /= kernel.sum()
    expected = 100.0 * kernel[4] ** 2 / (1.0 - kernel[4] * kernel[5])
    smoothed = masked_gaussian(image, valid)
    assert smoothed[5, 5] == pytest.approx(expected, abs=1e-12)
    image[5, 6] = 0
    changed = masked_gaussian(image, valid)
    np.testing.assert_array_equal(smoothed[valid], changed[valid])


def test_otsu_rejects_empty_constant_and_nonfinite_data() -> None:
    for data in (
        np.array([], dtype=np.float64),
        np.full(4, 21.0),
        np.array([1.0, np.nan]),
    ):
        with pytest.raises(ValueError):
            otsu_level(data)


def test_remap_support_accepts_zero_weight_taps_at_image_edge() -> None:
    frame = _frame(np.arange(12, dtype=np.uint8).reshape((3, 4)))
    _, valid = undistort(frame, np.eye(3), np.zeros(5))
    assert valid.all()


def test_t4_disc_keeps_original_subpixel_contour_samples() -> None:
    radius, cx, cy = 15.70, 28.25, 24.50
    yy, xx = np.indices((52, 60))
    count = np.zeros_like(xx)
    offsets = (np.arange(16) + 0.5) / 16 - 0.5
    for dx in offsets:
        for dy in offsets:
            count += (xx + dx - cx) ** 2 + (yy + dy - cy) ** 2 <= radius**2
    image = np.rint(240 - 220 * count / 256).astype(np.uint8)
    result = app.analyze_pixels(
        _frame(image),
        np.eye(3),
        np.zeros(5),
        _area(60, 52),
        imaging_signature=app.Digest("a" * 64),
        pose_id="fixture-pose",
        threshold=130,
    )
    assert isinstance(result, Ok)
    (contour,) = result.value.contours_xy
    measured = np.hypot(contour[:-1, 0] - cx, contour[:-1, 1] - cy).mean()
    assert measured == pytest.approx(15.66575975, abs=1e-6)
    assert abs(measured - radius) < 0.04
