"""Synthetic T1, T2 and T43 coverage through the production plane fitter."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from datumtrace import app, cli
from datumtrace.calibration.charuco import CharucoTarget, Correspondences
from datumtrace.calibration.plane import _split
from datumtrace.geometry.homography import project_points

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"
SETUP = app.PlaneSetup("fixture-pose", 0.125)


@pytest.fixture
def plane_fixture():
    profile = app.load_contract(app.Slot.CALIBRATION, FIXTURES / "calibration.json")
    assert isinstance(profile, app.Ok)
    frame = app.read_frame(FIXTURES / "part.png", source_id="fixture-camera")
    assert isinstance(frame, app.Ok)
    board = app.Board(12, 9, 20.0, 20.0, 15.0, "DICT_5X5_100", "test")
    measured = np.array(
        [(20 * i, 20 * (9 - j), 0.0) for j in range(1, 9) for i in range(1, 12)]
    )
    # Produce raw positions from an asymmetric analytic camera-to-plane map,
    # including nonzero perspective terms and the opposite image Y convention.
    pixels = measured[:, :2] @ np.diag([0.22, -0.25]) + [3, 54]
    pixels /= (1 + measured[:, :2] @ np.array([0.0007, 0.0004]))[:, None]
    corners = Correspondences(tuple(range(88)), measured, pixels)
    return profile.value, frame.value, board, corners


def test_plane_recovers_y_up_mapping_and_excludes_outliers(
    plane_fixture, monkeypatch, tmp_path
):
    profile, frame, board, corners = plane_fixture
    training, holdout = _split(corners, board)
    assert holdout == [
        8,
        18,
        21,
        24,
        25,
        28,
        30,
        32,
        33,
        39,
        51,
        56,
        60,
        61,
        68,
        76,
        77,
        84,
    ]
    outliers = (training[0], training[8], training[-1])
    pixels = corners.pixels.copy()
    pixels[list(outliers)] += [3.0, -4.0]

    values = profile.as_dict()
    camera = np.array(values["intrinsics"]["K"])
    distortion = np.array([-0.055, 0.008, 0.001, -0.0007, 0.0])
    rays = np.column_stack((pixels, np.ones(len(pixels)))) @ np.linalg.inv(camera).T
    distorted, _ = cv2.projectPoints(rays, np.zeros(3), np.zeros(3), camera, distortion)
    values["intrinsics"]["dist"] = distortion.tolist()
    values["verification"] = None
    modified = app.encode_contract(app.Slot.CALIBRATION, values)
    assert isinstance(modified, app.Ok)
    monkeypatch.setattr(
        CharucoTarget,
        "detect",
        lambda self, frame: replace(corners, pixels=distorted.reshape(-1, 2)),
    )

    result = app.calibrate_plane(frame, modified.value, SETUP)
    assert result.status == "success", result.diagnostics
    assert result.profile is not None
    values = result.profile.as_dict()
    evidence = values["plane"]
    assert values["created_at"] == profile.as_dict()["created_at"]
    assert values["verification"] is None
    assert evidence["board_plane_offset_mm"] == SETUP.board_plane_offset_mm
    assert evidence["holdout_ids"] == holdout
    assert evidence["training_ids"] == training
    assert set(evidence["training_ids"]) - set(evidence["inlier_ids"]) == set(outliers)
    assert max(evidence["holdout_errors_mm"]) < 0.01
    matrix = np.array(evidence["H"])
    assert matrix.flat[np.argmax(np.abs(matrix))] == 1
    assert all(
        point in corners.object_points[evidence["inlier_ids"], :2].tolist()
        for point in evidence["hull_mm"]
    )

    asymmetric = np.array(
        [
            [20.0, 140.0],
            [20.0, 40.0],
            [100.0, 40.0],
            [100.0, 60.0],
            [40.0, 60.0],
            [40.0, 140.0],
        ]
    )
    image = (asymmetric @ np.diag([0.22, -0.25]) + [3, 54]) / (
        1 + asymmetric @ np.array([0.0007, 0.0004])
    )[:, None]
    np.testing.assert_allclose(project_points(matrix, image), asymmetric, atol=0.01)
    assert app.decode_contract(app.Slot.CALIBRATION, result.profile.data) == app.Ok(
        result.profile
    )
    checkpoint = tmp_path / "calibration-captures" / "resume-plane.json"
    assert app.save_plane_checkpoint(checkpoint, result.profile) is None
    assert app.load_plane_checkpoint(
        checkpoint, current_profile=modified.value
    ) == app.Ok(result.profile)
    incompatible = app.load_plane_checkpoint(checkpoint, current_profile=profile)
    assert isinstance(incompatible, app.Failure)
    assert incompatible.diagnostics[0].code == "SETUP_NOT_CONFIRMED"
    assert result.profile.as_dict()["verification"] is None


@pytest.mark.parametrize(
    ("which", "offset"), [("rms", (0.03, 0.0)), ("max", (0.06, 0.0))]
)
def test_holdout_error_gates_keep_fit_failed_and_clear_verification(
    plane_fixture, monkeypatch, which, offset
):
    profile, frame, board, corners = plane_fixture
    _, holdout = _split(corners, board)
    pixels = corners.pixels.copy()
    pixels[holdout if which == "rms" else holdout[:1]] += offset
    monkeypatch.setattr(
        CharucoTarget, "detect", lambda self, frame: replace(corners, pixels=pixels)
    )
    result = app.calibrate_plane(frame, profile, SETUP)
    assert result.status == "failed"
    assert result.diagnostics[0].code == "CALIBRATION_QUALITY"
    assert result.profile is not None
    values = result.profile.as_dict()
    assert values["verification"] is None
    errors = values["plane"]["holdout_errors_mm"]
    rms = np.linalg.norm(errors) / np.sqrt(len(errors))
    worst_id = values["plane"]["holdout_ids"][int(np.argmax(errors))]
    assert result.diagnostics[0].message == (
        f"Plane hold-out RMS {rms:.4f} mm (limit 0.1000 mm). "
        f"Maximum residual {max(errors):.4f} mm (limit 0.2500 mm) "
        f"at board corner ID {worst_id}."
    )
    if which == "rms":
        assert rms > 0.10
        assert max(errors) <= 0.25
    else:
        assert max(errors) > 0.25
        assert rms <= 0.10
    assert values["plane"]["H"] is None
    assert values["plane"]["hull_mm"] is None

    limits = app.PlaneLimits(holdout_rms_mm=0.25, holdout_max_mm=0.50)
    passing = app.calibrate_plane(frame, profile, SETUP, limits=limits)
    assert passing.status == "success" and passing.profile is not None
    assert app.decode_contract(app.Slot.CALIBRATION, passing.profile.data) == app.Ok(
        passing.profile
    )
    altered = passing.profile.as_dict()
    assert altered["plane"]["limits"]["holdout_max_mm"] == 0.50
    del altered["plane"]["limits"]
    assert isinstance(app.encode_contract(app.Slot.CALIBRATION, altered), app.Failure)


def test_clustered_inliers_fail_even_with_enough_total_inliers(
    plane_fixture, monkeypatch
):
    profile, frame, _, corners = plane_fixture
    # Keep one observed corner in the upper-right quadrant. The split assigns
    # it to hold-out, leaving no qualifying training support there.
    selected = [
        i
        for i, (x, y, _) in enumerate(corners.object_points)
        if x < 120 or y < 90 or i == 10
    ]
    clustered = Correspondences(
        tuple(selected),
        corners.object_points[selected],
        corners.pixels[selected],
    )
    monkeypatch.setattr(CharucoTarget, "detect", lambda self, frame: clustered)
    result = app.calibrate_plane(frame, profile, SETUP)
    assert result.status == "failed"
    assert "Inlier quadrant coverage is 3/4" in result.diagnostics[0].message


def test_projective_pole_checks_are_scale_independent():
    transform = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 0.0, -2.0]])
    one_side = np.array([[3.0, 1.0], [4.0, 1.0]])
    crossing = np.array([[1.0, 1.0], [3.0, 1.0]])
    for scale in (1e-20, -1.0, 1e20):
        np.testing.assert_allclose(
            project_points(scale * transform, one_side), [[3, 1], [2, 0.5]]
        )
        with pytest.raises(ValueError, match="projective pole"):
            project_points(scale * transform, crossing)
        with pytest.raises(ValueError, match="projective pole"):
            project_points(scale * transform, np.array([[2.0 + 1e-13, 1.0]]))


def test_unfit_intrinsics_and_cancelled_frame_do_not_emit_evidence(plane_fixture):
    profile, frame, _, _ = plane_fixture
    values = profile.as_dict()
    values.update(intrinsics=None, plane=None, verification=None)
    partial = app.encode_contract(app.Slot.CALIBRATION, values)
    assert isinstance(partial, app.Ok)
    result = app.calibrate_plane(frame, partial.value, SETUP)
    assert result.profile is None
    assert result.diagnostics[0].code == "STALE_CALIBRATION"
    cancelled = app.calibrate_plane(frame, profile, SETUP, cancel=lambda: True)
    assert cancelled.profile is None
    assert cancelled.diagnostics[0].code == "CANCELLED"


def test_cli_refit_replaces_profile_and_drops_old_verification(
    plane_fixture, monkeypatch, tmp_path
):
    profile, _, _, corners = plane_fixture
    path = tmp_path / "profile.json"
    path.write_bytes(profile.data)
    monkeypatch.setattr(CharucoTarget, "detect", lambda self, frame: corners)
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "calibrate",
            "plane",
            "--image",
            str(FIXTURES / "part.png"),
            "--profile",
            str(path),
            "--pose-id",
            SETUP.pose_id,
            "--board-plane-offset-mm",
            "0.125",
        ],
    )
    cli.main()
    updated = app.load_contract(app.Slot.CALIBRATION, path)
    assert isinstance(updated, app.Ok)
    values = updated.value.as_dict()
    assert values["plane"]["status"] == "passed"
    assert values["verification"] is None
    assert values["created_at"] == profile.as_dict()["created_at"]


def test_plane_refuses_an_inverse_pole_inside_the_training_hull(
    plane_fixture, monkeypatch
):
    profile, frame, _, corners = plane_fixture
    monkeypatch.setattr(CharucoTarget, "detect", lambda self, frame: corners)
    inverse = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 0.0, -120.0]])
    monkeypatch.setattr(
        "datumtrace.calibration.plane._fit",
        lambda pixels, measured, cancel, inlier_threshold: (
            np.linalg.inv(inverse),
            list(range(len(pixels))),
        ),
    )
    result = app.calibrate_plane(frame, profile, SETUP)
    assert result.status == "failed"
    assert "projective pole" in result.diagnostics[0].message
    assert result.profile is not None
    assert result.profile.as_dict()["plane"]["hull_mm"] is None
