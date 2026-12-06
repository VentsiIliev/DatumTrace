"""T41 and T42 exercise independent reference evidence and capture issuance."""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np
import pytest

from datumtrace import app, cli
from datumtrace.vision.pixels import undistort

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"
WIDTH, HEIGHT = 320, 280
VERIFIED_AT = datetime.fromisoformat("2026-12-06T09:32:00Z")
REFERENCE = app.Reference(
    "plate-01", "long-side", "rectangle_long_side", 30.0, 20.0, "test-caliper"
)
SESSION = "reference-test"


@pytest.fixture
def profile():
    values = json.loads((FIXTURES / "calibration.json").read_bytes())
    values["camera"]["image_size"] = [WIDTH, HEIGHT]
    values["plane"]["H"] = [[0.2, 0.0, 0.0], [0.0, -0.2, 56.0], [0.0, 0.0, 1.0]]
    values["plane"]["hull_mm"] = [[5, 5], [59, 5], [59, 51], [5, 51]]
    values["verification"] = None
    result = app.encode_contract(app.Slot.CALIBRATION, values)
    assert isinstance(result, app.Ok)
    return result.value


def _image(angle=0.37, *, center=(160, 140), length=30.0, short=20.0, hole=False):
    y, x = np.indices((HEIGHT, WIDTH), dtype=np.float64)
    x -= center[0]
    y -= center[1]
    count = np.zeros_like(x)
    offsets = (np.arange(8) + 0.5) / 8 - 0.5
    for dy in offsets:
        for dx in offsets:
            u = (x + dx) * np.cos(angle) + (y + dy) * np.sin(angle)
            v = (y + dy) * np.cos(angle) - (x + dx) * np.sin(angle)
            count += (np.abs(u) <= length / 0.4) & (np.abs(v) <= short / 0.4)
    image = np.rint(240 - 220 * count / 64).astype(np.uint8)
    if hole:
        cv2.circle(image, center, 18, 240, -1)
    return image


def _frame(image):
    ok, raw = cv2.imencode(".png", image)
    assert ok
    return app.Frame(
        image.tobytes(),
        (WIDTH, HEIGHT),
        "file",
        "fixture-camera",
        app.Digest(sha256(raw.tobytes()).hexdigest()),
        None,
    )


def _verify(frame, profile, reference=REFERENCE):
    return app.verify_reference(
        frame, profile, reference, session_id=SESSION, verified_at=VERIFIED_AT
    )


@pytest.mark.parametrize("angle", [0.0, 0.37, 1.6])
def test_first_verification_measures_rotated_reference_and_enables_file_issuance(
    profile, angle
):
    frame = _frame(_image(angle))
    result = _verify(frame, profile)
    assert result.status == "success", result.diagnostics
    assert result.profile is not None
    evidence = result.profile.as_dict()["verification"]
    assert evidence["measured_mm"] == pytest.approx(REFERENCE.length_mm, abs=0.20)
    assert evidence["status"] == "passed"
    assert evidence["session_id"] == SESSION
    assert evidence["reference_image_sha256"] == frame.image_sha256
    assert evidence["calibration_sha256"] == app.calibration_digest(profile)
    assert app.decode_contract(app.Slot.CALIBRATION, result.profile.data) == app.Ok(
        result.profile
    )

    capture_time = VERIFIED_AT + timedelta(seconds=1)
    request = {
        "session_id": SESSION,
        "captured_at": capture_time,
        "confirmed": True,
        "now": capture_time,
    }
    blocked = app.attest_file_capture(frame, profile, **request)
    assert isinstance(blocked, app.Failure)
    assert blocked.diagnostics[0].code == "STALE_CALIBRATION"
    capture = app.attest_file_capture(frame, result.profile, **request)
    assert isinstance(capture, app.Ok)
    assert capture.value.pose_id == profile.as_dict()["plane"]["pose_id"]
    assert capture.value.image_sha256 == frame.image_sha256


@pytest.mark.parametrize(
    "failure",
    ["wrong_long", "wrong_short", "ambiguous", "clipped", "outside_hull", "hole"],
)
def test_failed_reference_replaces_passing_evidence_and_blocks_capture(
    profile, failure
):
    frame = _frame(_image())
    previous = _verify(frame, profile)
    assert previous.profile is not None and previous.status == "success"
    reference = REFERENCE
    if failure == "wrong_long":
        reference = replace(REFERENCE, length_mm=31.0)
    elif failure == "wrong_short":
        reference = replace(REFERENCE, short_side_mm=21.0)
    elif failure == "ambiguous":
        frame = _frame(_image(length=20.0, short=20.0))
    elif failure == "clipped":
        frame = _frame(_image(center=(50, 130)))
    elif failure == "outside_hull":
        frame = _frame(_image(angle=0, center=(95, 140)))
    else:
        frame = _frame(_image(hole=True))
    result = _verify(frame, previous.profile, reference)
    assert result.status == "failed"
    assert result.diagnostics[0].code == "REFERENCE_FAILED"
    assert result.profile is not None
    evidence = result.profile.as_dict()["verification"]
    assert evidence["status"] == "failed"
    assert (evidence["measured_mm"] is not None) is (failure == "wrong_long")
    assert app.decode_contract(app.Slot.CALIBRATION, result.profile.data) == app.Ok(
        result.profile
    )
    capture = app.attest_file_capture(
        frame,
        result.profile,
        session_id=SESSION,
        captured_at=VERIFIED_AT,
        confirmed=True,
        now=VERIFIED_AT,
    )
    assert isinstance(capture, app.Failure)
    assert capture.diagnostics[0].code == "STALE_CALIBRATION"


def test_invalid_setup_has_no_new_evidence(profile):
    frame = replace(_frame(_image()), source_id="another-camera")
    result = _verify(frame, profile)
    assert result.profile is None
    assert result.diagnostics[0].code == "STALE_CALIBRATION"


def test_exact_last_pixel_is_valid_for_bilinear_identity(profile):
    image = _image()
    matrix = np.asarray(profile.as_dict()["intrinsics"]["K"])
    remapped, valid = undistort(_frame(image), matrix, np.zeros(5))
    np.testing.assert_array_equal(remapped, image)
    assert valid.all()


def test_cli_persists_failed_reference_evidence_atomically(
    profile, tmp_path, monkeypatch, capsys
):
    profile_path = tmp_path / "profile.json"
    image_path = tmp_path / "image.png"
    profile_path.write_bytes(profile.data)
    assert cv2.imwrite(str(image_path), _image(hole=True))
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "verify",
            "--image",
            str(image_path),
            "--profile",
            str(profile_path),
            "--reference",
            str(FIXTURES / "reference.json"),
            "--session-id",
            SESSION,
        ],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 4
    assert json.loads(capsys.readouterr().err)["code"] == "REFERENCE_FAILED"
    persisted = app.load_contract(app.Slot.CALIBRATION, profile_path)
    assert isinstance(persisted, app.Ok)
    assert persisted.value.as_dict()["verification"]["status"] == "failed"
