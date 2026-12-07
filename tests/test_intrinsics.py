"""Production calibration against independent synthetic image and point oracles."""

import json
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import cv2
import numpy as np
import pytest

from datumtrace import app
from datumtrace.calibration.charuco import CharucoTarget, Correspondences
from datumtrace.calibration.intrinsics import _Error, _rms

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = run_path(str(ROOT / "docs" / "reference" / "test_calibration_reference.py"))
SIZE = (640, 480)
CREATED = datetime.fromisoformat("2026-12-06T09:30:00Z")
BOARD = app.Board(12, 9, 20.0, 20.0, 15.0, "DICT_5X5_100", "known-synthetic-board")
CAMERA = app.Camera(
    "synthetic-rig",
    SIZE,
    app.CameraControls(16.0, False, 40.0, False, 4.0, 4500.0, False),
    "same_k_bilinear_v1",
)


def _frame(index, image_size=SIZE, gray8=None):
    if gray8 is None:
        gray8 = bytes(image_size[0] * image_size[1])
    return app.Frame(
        gray8,
        image_size,
        "synthetic",
        CAMERA.source_id,
        app.Digest(f"{index:064x}"),
        None,
    )


def _calibrate(training, holdout, **kwargs):
    return app.calibrate_intrinsics(
        training,
        holdout,
        BOARD,
        **{
            "camera": CAMERA,
            "created_at": CREATED,
            "fixed_controls_confirmed": False,
            **kwargs,
        },
    )


@pytest.fixture
def projected(monkeypatch):
    objects, expected_k, expected_d, train_uv, holdout_uv = REFERENCE[
        "synthetic_views"
    ]()
    identifiers = tuple(range(len(objects)))
    training = tuple(_frame(index) for index in range(1, 26))
    holdout = tuple(_frame(index) for index in range(101, 106))
    observations = {
        frame.image_sha256: Correspondences(identifiers, objects, pixels)
        for frame, pixels in zip(
            (*training, *holdout), (*train_uv, *holdout_uv), strict=True
        )
    }
    inspected = []

    def detect(self, frame):
        inspected.append(frame.image_sha256)
        return observations[frame.image_sha256]

    monkeypatch.setattr(CharucoTarget, "detect", detect)
    return training, holdout, expected_k, expected_d, observations, inspected


def test_extractor_detects_the_labeled_mvp_board_and_uses_measured_y_up_coordinates():
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
    printed = cv2.aruco.CharucoBoard((12, 9), 20.0, 15.0, dictionary)
    image = printed.generateImage((800, 620), marginSize=40)
    frame = _frame(1, (800, 620), image.tobytes())
    measured = replace(BOARD, square_x_mm=20.1, square_y_mm=20.2)
    result = CharucoTarget(measured).detect(frame)
    assert result is not None
    assert result.ids == tuple(range(88))

    # The labeled first and last inner intersections in the 60 px grid.
    np.testing.assert_allclose(
        result.pixels[[0, -1]], [(99.5, 99.5), (699.5, 519.5)], atol=1
    )
    np.testing.assert_allclose(
        result.object_points[[0, -1]], [(20.1, 161.6, 0), (221.1, 20.2, 0)]
    )
    assert not result.pixels.flags.writeable
    assert not result.object_points.flags.writeable


@pytest.mark.parametrize(
    "change", ["duplicate", "out_of_range", "nonfinite", "too_few"]
)
def test_match_rejects_invalid_correspondences(change):
    ids = np.arange(12, dtype=np.int32)
    pixels = np.zeros((12, 2), dtype=np.float64)
    if change == "duplicate":
        ids[-1] = ids[0]
    elif change == "out_of_range":
        ids[-1] = 88
    elif change == "nonfinite":
        pixels[-1, 0] = np.inf
    else:
        ids = ids[:-1]
        pixels = pixels[:-1]
    assert CharucoTarget(BOARD).match(ids, pixels) is None


def test_intrinsics_recovers_known_camera_and_writes_valid_profile(projected):
    training, holdout, expected_k, expected_d, _, inspected = projected
    outcome = _calibrate(tuple(reversed(training)), tuple(reversed(holdout)))
    assert outcome.status == "success", outcome.diagnostics
    assert not outcome.diagnostics
    assert outcome.profile is not None
    profile = outcome.profile.as_dict()
    assert profile["schema"] == 1
    assert profile["created_at"] == "2026-12-06T09:30:00Z"
    assert profile["plane"] is None
    assert profile["verification"] is None
    assert app.decode_contract(app.Slot.CALIBRATION, outcome.profile.data) == app.Ok(
        outcome.profile
    )
    intrinsics = profile["intrinsics"]
    assert intrinsics["status"] == "passed"
    assert intrinsics["training_sha256"] == [frame.image_sha256 for frame in training]
    assert intrinsics["holdout_sha256"] == [frame.image_sha256 for frame in holdout]
    assert intrinsics["excluded_sha256"] == []
    assert intrinsics["training_rms_px"] < 1e-4
    assert intrinsics["holdout_rms_px"] < 1e-4
    assert inspected == [frame.image_sha256 for frame in (*training, *holdout)]
    np.testing.assert_allclose(intrinsics["K"], expected_k, atol=1e-3, rtol=0)
    np.testing.assert_allclose(intrinsics["dist"], expected_d, atol=2e-6, rtol=0)


def test_training_rejects_high_residual_view_and_refits_with_replacement(projected):
    training, holdout, expected_k, _, observations, inspected = projected
    bad = training[12]
    points = observations[bad.image_sha256]
    noisy_uv = points.pixels + np.random.default_rng(42).normal(
        0, 3.0, points.pixels.shape
    )
    observations[bad.image_sha256] = replace(points, pixels=noisy_uv)
    replacement = _frame(80)
    observations[replacement.image_sha256] = points
    outcome = _calibrate((*training, replacement), holdout)
    assert outcome.status == "success", outcome.diagnostics
    assert outcome.profile is not None
    intrinsics = outcome.profile.as_dict()["intrinsics"]
    assert intrinsics["excluded_sha256"] == [bad.image_sha256]
    assert replacement.image_sha256 in intrinsics["training_sha256"]
    assert len(intrinsics["training_sha256"]) == 25
    assert inspected[-5:] == [frame.image_sha256 for frame in holdout]
    np.testing.assert_allclose(intrinsics["K"], expected_k, atol=1e-3, rtol=0)


def test_holdout_noise_fails_independently_without_changing_training(projected):
    training, holdout, expected_k, _, observations, _ = projected
    noisy = holdout[2]
    points = observations[noisy.image_sha256]
    noisy_uv = points.pixels + np.random.default_rng(52).normal(
        0, 2.0, points.pixels.shape
    )
    observations[noisy.image_sha256] = replace(points, pixels=noisy_uv)
    outcome = _calibrate(training, holdout)
    assert outcome.status == "failed"
    assert outcome.diagnostics[0].code == "CALIBRATION_QUALITY"
    message = outcome.diagnostics[0].message
    assert "Training RMS" in message and "is within the 1.0000 px limit" in message
    assert (
        "Independent hold-out RMS" in message
        and "exceeds the 0.7000 px limit" in message
    )
    assert outcome.profile is not None
    intrinsics = outcome.profile.as_dict()["intrinsics"]
    assert intrinsics["status"] == "failed"
    assert intrinsics["training_rms_px"] < 1e-4
    assert intrinsics["holdout_rms_px"] > 0.70
    np.testing.assert_allclose(intrinsics["K"], expected_k, atol=1e-3, rtol=0)

    custom = app.IntrinsicsLimits(holdout_rms_px=intrinsics["holdout_rms_px"] + 0.01)
    passing = _calibrate(training, holdout, limits=custom)
    assert passing.status == "success" and passing.profile is not None
    assert (
        passing.profile.as_dict()["intrinsics"]["limits"]["holdout_rms_px"]
        == custom.holdout_rms_px
    )
    assert app.decode_contract(app.Slot.CALIBRATION, passing.profile.data) == app.Ok(
        passing.profile
    )


def test_temporary_training_limit_persists_reusable_intrinsics(
    projected, tmp_path, monkeypatch
):
    training, holdout, _, _, observations, _ = projected
    rng = np.random.default_rng(42)
    for frame in training:
        points = observations[frame.image_sha256]
        observations[frame.image_sha256] = replace(
            points, pixels=points.pixels + rng.normal(0, 0.45, points.pixels.shape)
        )
    frames = {
        Path(f"{frame.image_sha256}.png"): frame for frame in (*training, *holdout)
    }
    monkeypatch.setattr(app, "read_frame", lambda path, **_kwargs: app.Ok(frames[path]))
    checkpoint = tmp_path / "resume-intrinsics.json"
    attempt = app.run_intrinsics_attempt(
        tuple(Path(f"{frame.image_sha256}.png") for frame in training),
        tuple(Path(f"{frame.image_sha256}.png") for frame in holdout),
        BOARD,
        camera=CAMERA,
        fixed_controls_confirmed=False,
        log_path=tmp_path / "attempt.json",
        checkpoint_path=checkpoint,
    )
    assert attempt.checkpoint_error is None
    assert attempt.result.status == "success"
    assert attempt.result.profile is not None
    fit = attempt.result.profile.as_dict()["intrinsics"]
    assert 0.50 < fit["training_rms_px"] <= 1.00
    assert fit["holdout_rms_px"] <= 0.70
    assert checkpoint.read_bytes() == attempt.result.profile.data
    loaded = app.load_intrinsics_checkpoint(checkpoint, camera=CAMERA)
    assert isinstance(loaded, app.Ok)
    changed = app.load_intrinsics_checkpoint(
        checkpoint, camera=replace(CAMERA, image_size=(1280, 720))
    )
    assert isinstance(changed, app.Failure)
    assert changed.diagnostics[0].code == "SETUP_NOT_CONFIRMED"


def test_intrinsics_attempt_logs_failed_fit_and_source_hash(tmp_path):
    source = tmp_path / "view.png"
    assert cv2.imwrite(str(source), np.zeros(SIZE[::-1], dtype=np.uint8))
    original = source.read_bytes()
    log_path = tmp_path / "fit-logs" / "attempt.json"
    attempt = app.run_intrinsics_attempt(
        (source,),
        (source,),
        BOARD,
        camera=CAMERA,
        fixed_controls_confirmed=False,
        log_path=log_path,
    )
    assert attempt.log_path == log_path
    assert attempt.log_error is None
    assert attempt.result.status == "failed"
    log = json.loads(log_path.read_text(encoding="utf-8"))
    assert log["status"] == "failed"
    assert log["diagnostics"][0]["message"] == attempt.result.diagnostics[0].message
    assert log["diagnostics"][0]["code"] == "ARTIFACT_MISMATCH"
    assert "occurs more than once" in log["diagnostics"][0]["message"]
    assert [entry["role"] for entry in log["images"]] == ["training", "holdout"]
    assert all(entry["path"] == str(source) for entry in log["images"])
    assert all(
        entry["image_sha256"] == sha256(original).hexdigest() for entry in log["images"]
    )
    assert source.read_bytes() == original


def test_duplicate_is_rejected_before_corner_extraction(projected):
    training, holdout, _, _, _, inspected = projected
    outcome = _calibrate(training, (*holdout[:-1], training[-1]))
    assert outcome.status == "failed"
    assert outcome.profile is None
    assert outcome.diagnostics[0].code == "ARTIFACT_MISMATCH"
    assert inspected == []


def test_incomplete_training_requires_replacement_and_keeps_failed_evidence(projected):
    training, holdout, _, _, observations, inspected = projected
    missing = training[-1].image_sha256
    observations[missing] = None
    outcome = _calibrate(training, holdout)
    assert outcome.status == "failed"
    assert outcome.diagnostics[0].code == "CALIBRATION_QUALITY"
    assert outcome.profile is not None
    profile = outcome.profile.as_dict()
    assert profile["intrinsics"]["status"] == "failed"
    assert profile["intrinsics"]["excluded_sha256"] == [missing]
    assert len(profile["intrinsics"]["training_sha256"]) == 24
    assert profile["intrinsics"]["holdout_rms_px"] is None
    assert inspected == [frame.image_sha256 for frame in training]


def test_incomplete_holdout_does_not_replace_or_refit_view(projected):
    training, holdout, expected_k, _, observations, inspected = projected
    missing = holdout[0].image_sha256
    observations[missing] = None
    outcome = _calibrate(training, holdout)
    assert outcome.status == "failed"
    assert outcome.profile is not None
    intrinsics = outcome.profile.as_dict()["intrinsics"]
    assert intrinsics["excluded_sha256"] == []
    assert intrinsics["holdout_sha256"][0] == missing
    assert intrinsics["holdout_rms_px"] is None
    assert inspected[-1] == missing
    np.testing.assert_allclose(intrinsics["K"], expected_k, atol=1e-3, rtol=0)


def test_clustered_training_fails_coverage_before_holdout(projected):
    training, holdout, _, _, observations, inspected = projected
    for frame in training:
        points = observations[frame.image_sha256]
        observations[frame.image_sha256] = replace(
            points, pixels=points.pixels * 0.1 + (280, 200)
        )
    outcome = _calibrate(training, holdout)
    assert outcome.status == "failed"
    assert outcome.profile is not None
    assert outcome.diagnostics[0].code == "CALIBRATION_QUALITY"
    assert "nine image cells" in outcome.diagnostics[0].message
    assert "top right" in outcome.diagnostics[0].message
    assert inspected == [frame.image_sha256 for frame in training]


def test_aggregate_rms_weights_corners_and_not_views():
    assert _rms([_Error(12.0, 12), _Error(0.0, 48)]) == pytest.approx(np.sqrt(12 / 60))


def test_cancel_and_unconfirmed_camera_return_typed_failures(projected):
    training, holdout, _, _, _, inspected = projected
    cancelled = _calibrate(training, holdout, cancel=lambda: True)
    assert cancelled.diagnostics[0].code == "CANCELLED"
    unknown = replace(CAMERA, controls=replace(CAMERA.controls, exposure=None))
    unconfirmed = _calibrate(training, holdout, camera=unknown)
    assert unconfirmed.diagnostics[0].code == "SETUP_NOT_CONFIRMED"
    assert inspected == []


def _cli_input(tmp_path):
    import json
    from dataclasses import asdict

    training = tmp_path / "training"
    holdout = tmp_path / "holdout"
    training.mkdir()
    holdout.mkdir()
    board_file = tmp_path / "board.json"
    board_file.write_text(json.dumps({"schema": 1, **asdict(BOARD)}), encoding="utf-8")
    camera_file = tmp_path / "diagnostics.json"
    camera_file.write_text(
        json.dumps(
            {
                "mode": "uncalibrated_raw_full_frame",
                "device": CAMERA.source_id,
                "image_size": CAMERA.image_size,
                "camera_controls": asdict(CAMERA.controls),
            }
        ),
        encoding="utf-8",
    )
    target = tmp_path / "profile.json"
    args = [
        "datumtrace",
        "calibrate",
        "intrinsics",
        "--images",
        str(training),
        "--holdout",
        str(holdout),
        "--board",
        str(board_file),
        "--camera-diagnostics",
        str(camera_file),
        "-o",
        str(target),
    ]
    return training, holdout, target, args


def test_cli_saves_canonical_profile_from_file_inputs(monkeypatch, capsys, tmp_path):
    from datumtrace import cli

    training, holdout, target, args = _cli_input(tmp_path)
    objects, expected_k, _, train_uv, holdout_uv = REFERENCE["synthetic_views"]()
    identifiers = tuple(range(len(objects)))
    views = (*train_uv, *holdout_uv)
    for index in range(len(views)):
        directory = training if index < len(train_uv) else holdout
        image = np.full((SIZE[1], SIZE[0]), index, dtype=np.uint8)
        assert cv2.imwrite(str(directory / f"{index:02}.png"), image)

    def decode_fixture(self, frame):
        return Correspondences(identifiers, objects, views[frame.gray8[0]])

    monkeypatch.setattr(CharucoTarget, "detect", decode_fixture)
    monkeypatch.setattr("sys.argv", args)
    cli.main()
    assert capsys.readouterr().err == ""
    raw = target.read_bytes()
    profile = app.load_contract(app.Slot.CALIBRATION, target)
    assert isinstance(profile, app.Ok)
    assert profile.value.data == raw
    np.testing.assert_allclose(
        profile.value.as_dict()["intrinsics"]["K"], expected_k, atol=1e-3, rtol=0
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 5
    assert target.read_bytes() == raw


def test_cli_keeps_failed_fit_evidence(monkeypatch, capsys, tmp_path):
    import json

    from datumtrace import cli

    _, _, target, args = _cli_input(tmp_path)
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 4
    assert json.loads(capsys.readouterr().err)["code"] == "CALIBRATION_QUALITY"
    profile = app.load_contract(app.Slot.CALIBRATION, target)
    assert isinstance(profile, app.Ok)
    values = profile.value.as_dict()
    assert values["intrinsics"]["status"] == "failed"
    assert values["plane"] is None
    assert values["verification"] is None
