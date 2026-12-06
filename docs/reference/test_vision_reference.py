"""Pixel fixtures and deterministic oracles for the future detector."""

import cv2
import numpy as np
import pytest
from scipy.ndimage import binary_erosion, gaussian_filter, label
from skimage.measure import find_contours


def image_scene(*, light=False, distractor=False, clipped=False):
    """Asymmetric part with one hole, 48×56 uint8, already in undistorted grid."""
    image = np.full((48, 56), 240, dtype=np.uint8)
    image[12:35, 18:41] = 20
    image[19:24, 28:34] = 240
    if distractor:
        image[1:8, 1:8] = 20
    if clipped:
        image[18:23, 8:18] = 20
    return 255 - image if light else image


def masked_smoothing(image, valid):
    weights = gaussian_filter(valid.astype(float), 1.0, mode="constant", truncate=4.0)
    numerator = gaussian_filter(
        np.where(valid, image, 0).astype(float), 1.0, mode="constant", truncate=4.0
    )
    return np.divide(
        numerator, weights, out=np.zeros_like(numerator), where=valid & (weights > 0)
    )


def test_fractional_remap_support_crosses_raw_boundary():
    mx, my = np.array([[1.25]], np.float32), np.array([[1.0]], np.float32)
    raw = np.full((3, 4), 100, dtype=np.uint8)
    original = cv2.remap(raw, mx, my, cv2.INTER_LINEAR)
    raw[1, 2] = 200
    changed = cv2.remap(raw, mx, my, cv2.INTER_LINEAR)
    assert original.item() == 100
    assert changed.item() == 125
    terminal = cv2.remap(
        raw,
        np.array([[3.0]], np.float32),
        np.array([[2.0]], np.float32),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=250,
    )
    assert terminal.item() == raw[2, 3]


def test_masked_impulse_has_closed_form_expected_center():
    valid = np.ones((11, 11), dtype=bool)
    valid[5, 6] = False
    source = np.zeros((11, 11), dtype=np.uint8)
    source[5, 5] = 100
    source[5, 6] = 255
    kernel = np.exp(-0.5 * np.arange(-4, 5) ** 2)
    kernel /= kernel.sum()
    expected = 100.0 * kernel[4] ** 2 / (1.0 - kernel[4] * kernel[5])
    smoothed = masked_smoothing(source, valid)
    assert smoothed[5, 5] == pytest.approx(expected, abs=1e-12)


@pytest.mark.parametrize("light", [False, True])
def test_holed_scene_and_distractor_isolation(light):
    mask = np.zeros((48, 56), dtype=bool)
    mask[8:40, 12:46] = True
    baseline = masked_smoothing(image_scene(light=light), mask)
    changed = masked_smoothing(image_scene(light=light, distractor=True), mask)
    np.testing.assert_array_equal(baseline[mask], changed[mask])
    level = 255 - 128 if light else 128
    signed = baseline - level if light else level - baseline
    labels, count = label(mask & (signed > 0), structure=np.ones((3, 3)))
    assert labels[16, 22] == 1
    assert labels[21, 31] == 0
    assert count == 1
    paths = find_contours(signed, level=0, fully_connected="high", mask=mask)
    assert len(paths) == 2
    assert all(np.array_equal(path[0], path[-1]) for path in paths)


def test_open_boundary_and_exact_equality_do_not_manufacture_closure():
    mask = np.zeros((48, 56), dtype=bool)
    mask[8:40, 12:46] = True
    scores = 128.0 - masked_smoothing(image_scene(clipped=True), mask)
    assert scores[20, 12] > 0  # exactly 0.5 px from the Work Area edge at x=11.5
    paths = find_contours(scores, level=0, mask=mask, fully_connected="high")
    assert any(not np.array_equal(path[0], path[-1]) for path in paths)

    plateau = np.full((7, 7), -100.0)
    plateau[2:5, 2:5] = 0.0
    assert not np.any(plateau > 0)
    assert not find_contours(plateau, level=0.0, fully_connected="high")


def test_saddle_keeps_high_diagonal_connected_and_interpolates_exactly():
    signed = np.array([[3.0, -1.0], [-1.0, 3.0]])
    paths = find_contours(signed, level=0.0, fully_connected="high")
    endpoints = {frozenset(map(tuple, path)) for path in paths}
    assert endpoints == {
        frozenset({(0.0, 0.75), (0.25, 1.0)}),
        frozenset({(0.75, 0.0), (1.0, 0.25)}),
    }


def test_three_bin_histogram_has_tied_otsu_scores():
    histogram = {20: 1, 40: 1, 60: 1}
    totals = sum(histogram.values()), sum(bin_ * n for bin_, n in histogram.items())
    n, total = totals
    scores = []
    for split in (20, 40):
        left_count = sum(count for bin_, count in histogram.items() if bin_ <= split)
        left_sum = sum(
            bin_ * count for bin_, count in histogram.items() if bin_ <= split
        )
        scores.append(
            (left_sum * n - total * left_count) ** 2 / (left_count * (n - left_count))
        )
    assert scores[0] == scores[1] == 1800
    assert (20 + 0.5) == 20.5


def test_cropped_pixel_is_mapped_after_adding_full_frame_offset():
    h = np.array([[1.2, 0.1, 3.0], [0.0, -1.5, 42.0], [0.005, 0.0, 1.0]])
    row, col = 2.5, 4.25
    full = [col + 8, row + 11, 1]
    q = h @ full
    np.testing.assert_allclose(q[:2] / q[2], np.array([19.05, 21.75]) / 1.06125)


def test_t4_disc_records_subpixel_radius_bias_without_tuning_the_threshold():
    true_radius = 15.7
    cx, cy = 28.25, 24.5
    yy, xx = np.indices((52, 60))
    count = np.zeros_like(xx)
    offsets = (np.arange(16) + 0.5) / 16 - 0.5
    for dx in offsets:
        for dy in offsets:
            count += (xx + dx - cx) ** 2 + (yy + dy - cy) ** 2 <= true_radius**2
    image = np.rint(240 - 220 * count / 256).astype(np.uint8)
    smooth = masked_smoothing(image, np.ones_like(image, dtype=bool))
    score = 130.0 - smooth
    (contour,) = find_contours(score, level=0.0, fully_connected="high")
    subpixel_radius = np.hypot(contour[:-1, 1] - cx, contour[:-1, 0] - cy).mean()
    foreground = score > 0
    edge = foreground & ~binary_erosion(foreground)
    pixel_radius = np.hypot(xx[edge] - cx, yy[edge] - cy).mean()
    assert subpixel_radius == pytest.approx(15.66575975, abs=1e-6)
    assert pixel_radius == pytest.approx(15.25110927, abs=1e-6)
    assert abs(subpixel_radius - true_radius) < abs(pixel_radius - true_radius)
