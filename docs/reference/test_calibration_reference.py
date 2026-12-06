"""Synthetic calibration oracles. No physical board or camera is used."""

from hashlib import sha256
from itertools import product

import cv2
import numpy as np
import pytest


def mvp_corners():
    """Corner array in the order of the 11 × 8 inner ChArUco grid."""
    return np.array(
        [
            (20.0 * col, 20.0 * (9 - row), 0.0)
            for row in range(1, 9)
            for col in range(1, 12)
        ]
    )


def project_distorted(objects, rotation, translation, matrix, distortion):
    points = objects @ cv2.Rodrigues(np.array(rotation))[0].T + translation
    x, y = (points[:, :2] / points[:, 2, None]).T
    k1, k2, p1, p2, k3 = distortion
    rr = x * x + y * y
    radial = 1 + k1 * rr + k2 * rr**2 + k3 * rr**3
    return np.stack(
        [
            matrix[0, 0] * (x * radial + 2 * p1 * x * y + p2 * (rr + 2 * x**2))
            + matrix[0, 2],
            matrix[1, 1] * (y * radial + p1 * (rr + 2 * y**2) + 2 * p2 * x * y)
            + matrix[1, 2],
        ],
        axis=1,
    )


def synthetic_views():
    board = mvp_corners()
    k = np.array([[820.0, 0.0, 319.5], [0.0, 800.0, 239.5], [0.0, 0.0, 1.0]])
    dist = np.array([-0.055, 0.008, 0.001, -0.0007, 0.0])
    train = []
    holdout = []
    for i, (row, col) in enumerate(product(range(5), repeat=2)):
        rotation = (0.13 * (row - 2), 0.10 * (col - 2), 0.05 * ((i % 3) - 1))
        translation = (
            90.0 * (col - 2) - 100,
            65.0 * (row - 2) - 80,
            710.0 + 29 * (i % 4),
        )
        train.append(project_distorted(board, rotation, translation, k, dist))
    for i in range(5):
        rotation = (0.08 * (i - 2), 0.06 * (i + 1), -0.08)
        translation = (-135.0 + i * 18, -105.0 + i * 15, 765.0 + 31 * i)
        holdout.append(project_distorted(board, rotation, translation, k, dist))
    return board, k, dist, train, holdout


def test_nominal_board_corners_match_grid_and_y_up():
    board = cv2.aruco.CharucoBoard(
        (12, 9), 20.0, 15.0, cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
    )
    nominal = board.getChessboardCorners().astype(float)
    nominal[:, 1] = 180.0 - nominal[:, 1]
    assert nominal[0].tolist() == [20.0, 160.0, 0.0]
    assert nominal[-1].tolist() == [220.0, 20.0, 0.0]
    np.testing.assert_array_equal(nominal, mvp_corners())


def test_known_intrinsics_and_independent_pose_residuals():
    board, expected_k, expected_d, train, holdout = synthetic_views()
    fit_board = [board.astype(np.float32)] * len(train)
    fit_image = [view.astype(np.float32) for view in train]
    assert len(train) == 25 and len(holdout) == 5
    initial_k = cv2.initCameraMatrix2D(fit_board, fit_image, (640, 480), aspectRatio=0)
    criteria = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 100, 1e-10)
    rms, k, d, _, _ = cv2.calibrateCamera(
        fit_board,
        fit_image,
        (640, 480),
        initial_k,
        np.zeros(5),
        flags=cv2.CALIB_USE_INTRINSIC_GUESS | cv2.CALIB_FIX_K3,
        criteria=criteria,
    )
    assert rms < 1e-4
    np.testing.assert_allclose(k, expected_k, atol=1e-3, rtol=0)
    np.testing.assert_allclose(d.ravel(), expected_d, atol=2e-6, rtol=0)
    errors = []
    for view in holdout:
        count, rotations, translations, _ = cv2.solvePnPGeneric(
            board, view, k, d, flags=cv2.SOLVEPNP_IPPE
        )
        assert count >= 1
        scored = []
        for r, t in zip(rotations, translations, strict=True):
            depth = (board @ cv2.Rodrigues(r)[0].T + t.ravel())[:, 2]
            if np.all(depth > 0):
                estimate = project_distorted(board, r.ravel(), t.ravel(), k, d.ravel())
                scored.append((float(np.sum((estimate - view) ** 2)), r, t))
        _, r, t = min(scored, key=lambda pose: pose[0])
        r, t = cv2.solvePnPRefineLM(board, view, k, d, r, t, criteria=criteria)
        estimate = project_distorted(board, r.ravel(), t.ravel(), k, d.ravel())
        errors.extend(np.sum((estimate - view) ** 2, axis=1))
    assert np.sqrt(np.mean(errors)) < 1e-4


def test_heldout_quadrant_split_is_order_independent():
    points = mvp_corners()[:, :2]
    quadrants = [(x >= 120, y >= 90) for x, y in points]

    def holdout_ids(observed_ids):
        ranked = sorted(
            observed_ids,
            key=lambda index: (
                sha256(f"datumtrace-plane-v1:{index}".encode()).digest(),
                index,
            ),
        )
        first = [
            next(index for index in ranked if quadrants[index] == q)
            for q in product((False, True), repeat=2)
        ]
        return sorted(first + [index for index in ranked if index not in first][:14])

    expected = [8, 18, 21, 24, 25, 28, 30, 32, 33, 39, 51, 56, 60, 61, 68, 76, 77, 84]
    assert holdout_ids(range(len(points))) == expected
    assert holdout_ids(reversed(range(len(points)))) == expected
    assert {quadrants[index] for index in expected} == set(quadrants)


def test_plane_orientation_and_denominator_scale():
    pixels = np.array([[12.0, 10.0], [52.0, 10.0], [52.0, 42.0], [12.0, 42.0]])
    measured = np.array([[0.0, 32.0], [40.0, 32.0], [40.0, 0.0], [0.0, 0.0]])
    expected = np.array([[1.0, 0.0, -12.0], [0.0, -1.0, 42.0], [0.0, 0.0, 1.0]])
    h, _ = cv2.findHomography(pixels, measured, method=0)
    np.testing.assert_allclose(h, expected, rtol=0, atol=1e-12)
    homogeneous = np.column_stack((pixels, np.ones(4)))
    for scale in (1e-20, -1e20):
        q = homogeneous @ (expected * scale).T
        np.testing.assert_allclose(q[:, :2] / q[:, 2, None], measured, atol=1e-12)
    pole = np.array([1.0, 0.0, -30.0])
    assert np.min(homogeneous @ pole) < 0 < np.max(homogeneous @ pole)


@pytest.mark.parametrize("angle", [0.0, 0.37, 1.6])
def test_reference_side_measurement_is_rotation_invariant(angle):
    base = np.array([[0.0, 0.0], [30.0, 0.0], [30.0, 20.0], [0.0, 20.0]])
    c, s = np.cos(angle), np.sin(angle)
    points = base @ np.array([[c, s], [-s, c]]) + [14.0, 39.0]
    sides = np.linalg.norm(np.roll(points, -1, axis=0) - points, axis=1)
    assert np.mean(sides[::2]) == pytest.approx(30.0)
    assert np.mean(sides[1::2]) == pytest.approx(20.0)


def test_synthetic_plane_outlier_example_leaves_holdout_unfitted():
    pixels = np.array(
        list(product(np.linspace(45.0, 575.0, 6), np.linspace(40.0, 430.0, 6)))
    )
    expected_h = np.array(
        [[0.82, 0.05, -4.0], [0.03, -0.78, 365.0], [0.0005, 0.001, 1.0]]
    )
    homogeneous = np.column_stack((pixels, np.ones(len(pixels))))
    mapped = homogeneous @ expected_h.T
    metric = mapped[:, :2] / mapped[:, 2, None]
    holdout = [0, 7, 14, 21, 28, 35]
    training = [i for i in range(len(pixels)) if i not in holdout]
    noisy = metric[training].copy()
    outliers = (3, 19)
    noisy[list(outliers)] += [4.0, -6.0]
    # OpenCV supplies a separate cross-check; the production DLT/RANSAC algorithm
    # will need tests against the same injected outliers and known metric points.
    cv2.setRNGSeed(0)
    h, flags = cv2.findHomography(pixels[training], noisy, cv2.RANSAC, 0.25)
    assert np.flatnonzero(flags.ravel() == 0).tolist() == list(outliers)
    assert np.count_nonzero(flags) == 28
    predicted = homogeneous[holdout] @ h.T
    residuals = np.linalg.norm(
        predicted[:, :2] / predicted[:, 2, None] - metric[holdout], axis=1
    )
    assert np.max(residuals) < 1e-4
