"""Synthetic source and V4L2 boundary checks for M0b-1, T25 and T42."""

import json
from dataclasses import FrozenInstanceError, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from subprocess import CompletedProcess

import cv2
import numpy as np
import pytest

from datumtrace import app, cli
from datumtrace.capture import v4l2

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"
CAPTURED_AT = datetime.fromisoformat("2026-12-06T09:31:00Z")
SESSION = "fixture-session"
POSE = "fixture-pose"
SOURCE_ID = "fixture-camera"
V4L2_CONTROLS = """
User Controls
    white_balance_automatic 0x0098090c (bool) : default=1 value=0
                       gain 0x00980913 (int)  : min=0 max=255 step=1 default=0 value=4
  white_balance_temperature 0x0098091a (int)  : min=2800 max=6500 step=10 default=4500 value=4500

Camera Controls
              auto_exposure 0x009a0901 (menu) : min=0 max=3 default=3 value=1 (Manual Mode)
                                  1: Manual Mode
                                  3: Aperture Priority Mode
    exposure_time_absolute 0x009a0902 (int)  : min=3 max=2047 step=1 default=40 value=40
             focus_absolute 0x009a090a (int)  : min=0 max=255 step=1 default=16 flags=inactive
   focus_automatic_continuous 0x009a090c (bool) : default=0 value=0
"""


class FakeV4L2:
    def __init__(self, path, backend):
        assert path == "/dev/video42"
        assert backend == cv2.CAP_V4L2
        self.open = True
        self.released = False
        self.read_count = 0
        self.pixel_format = float(int.from_bytes(b"YUYV", "little"))
        self.pixels = np.full((2, 4, 3), 240, np.uint8)

    def isOpened(self):
        return self.open

    def get(self, prop):
        return {
            cv2.CAP_PROP_FRAME_WIDTH: 4.0,
            cv2.CAP_PROP_FRAME_HEIGHT: 2.0,
            cv2.CAP_PROP_FOURCC: self.pixel_format,
        }[prop]

    def set(self, prop, value):
        # This fixture advertises a fixed 4 × 2 YUYV mode.
        return False

    def read(self):
        self.read_count += 1
        return True, self.pixels

    def release(self):
        self.released = True


@pytest.fixture
def fake_camera(monkeypatch):
    camera = FakeV4L2("/dev/video42", cv2.CAP_V4L2)
    monkeypatch.setattr(v4l2, "_device_path", lambda _: Path("/dev/video42"))
    monkeypatch.setattr(cv2, "VideoCapture", lambda path, backend: camera)

    def controls(command, **kwargs):
        assert command == ["v4l2-ctl", "--device", "/dev/video42", "--list-ctrls-menus"]
        assert kwargs["timeout"] == 5
        return CompletedProcess(command, 0, stdout=V4L2_CONTROLS)

    monkeypatch.setattr(v4l2, "run", controls)
    return camera


@pytest.fixture
def golden():
    profile = app.load_contract(app.Slot.CALIBRATION, FIXTURES / "calibration.json")
    file_frame = app.read_frame(FIXTURES / "part.png", source_id=SOURCE_ID)
    assert isinstance(profile, app.Ok)
    assert isinstance(file_frame, app.Ok)
    return profile.value, file_frame.value


def test_file_source_preserves_color_encoding_through_grayscale_snapshot(tmp_path):
    pixels = np.array(
        [[[0, 0, 255], [0, 255, 0]], [[255, 0, 0], [255, 255, 255]]], dtype=np.uint8
    )
    ok, encoded = cv2.imencode(".png", pixels)
    assert ok
    path = tmp_path / "source.png"
    path.write_bytes(encoded.tobytes())

    result = app.read_source(path, source_id="declared-file-setup")
    assert isinstance(result, app.Ok)
    source = result.value
    assert source.encoded_source == path.read_bytes()
    assert source.frame.image_size == (2, 2)
    assert source.frame.gray8 == cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY).tobytes()
    assert source.frame.image_sha256 == sha256(source.encoded_source).hexdigest()
    assert source.frame.source_kind == "file"
    assert source.frame.source_id == "declared-file-setup"
    assert source.frame.captured_at is None
    with pytest.raises(FrozenInstanceError):
        source.frame.source_id = "other"
    assert np.frombuffer(source.frame.gray8, dtype=np.uint8).flags.writeable is False
    assert path.read_bytes() == encoded.tobytes()


def test_file_input_errors(tmp_path):
    path = tmp_path / "bad.png"
    missing = app.read_frame(path, source_id=SOURCE_ID)
    assert isinstance(missing, app.Failure)
    assert missing.diagnostics[0].code == "INPUT_NOT_FOUND"
    path.write_bytes(b"not an image")
    unreadable = app.read_frame(path, source_id=SOURCE_ID)
    assert isinstance(unreadable, app.Failure)
    assert unreadable.diagnostics[0].code == "INPUT_READ_FAILED"


def test_camera_inventory_does_not_read_an_image(fake_camera):
    def unused_clock():
        pytest.fail("An inventory-only request must never take a capture timestamp.")

    result = app.diagnose_camera(Path("/dev/video42"), clock=unused_clock)
    assert isinstance(result, app.Ok)
    assert result.value.image_size == (4, 2)
    assert result.value.capture is None
    assert result.value.stats is None
    assert fake_camera.read_count == 0
    assert fake_camera.released


def test_camera_preserves_lossless_encoded_source_and_unknown_readback(fake_camera):
    result = app.diagnose_camera(
        Path("/dev/video42"),
        requested_size=(4, 2),
        capture=True,
        clock=lambda: CAPTURED_AT,
    )
    assert isinstance(result, app.Ok), result
    assert fake_camera.released
    info = result.value
    assert info.image_size == (4, 2)
    assert info.pixel_format == "YUYV"
    assert info.camera_controls.focus is None
    assert info.camera_controls.focus_auto is False
    assert info.camera_controls.exposure == 40
    assert info.camera_controls.exposure_auto is False
    gain = next(control for control in info.controls if control.name == "gain")
    assert (gain.minimum, gain.maximum, gain.step, gain.value) == (0, 255, 1, 4)
    (detail,) = result.diagnostics
    assert (detail.code, detail.pointer) == (
        "CONTROL_UNKNOWN",
        "/camera_controls/focus",
    )
    assert app.exit_code(result.diagnostics) == 0

    assert info.capture is not None
    frame = info.capture.frame
    encoded = info.capture.encoded_source
    assert frame.captured_at == CAPTURED_AT
    assert frame.image_sha256 == sha256(encoded).hexdigest()
    assert frame.image_size == (4, 2)
    assert frame.gray8 == bytes([240] * 8)
    decoded = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    np.testing.assert_array_equal(decoded, fake_camera.pixels)
    fake_camera.pixels.fill(7)
    assert frame.gray8 == bytes([240] * 8)
    assert info.stats is not None
    assert info.stats.histogram[240] == 8
    assert sum(info.stats.histogram) == 8
    assert info.stats.empty_panel_uniformity == 0
    assert info.stats.laplacian_variance == 0


def test_black_raw_frame_leaves_uniformity_unavailable(fake_camera):
    fake_camera.pixels.fill(0)
    result = app.diagnose_camera(
        Path("/dev/video42"), capture=True, clock=lambda: CAPTURED_AT
    )
    assert isinstance(result, app.Ok)
    assert result.value.stats is not None
    assert result.value.stats.median == 0
    assert result.value.stats.empty_panel_uniformity is None
    assert any(detail.code == "EXPOSURE_WARNING" for detail in result.diagnostics)


def test_failed_control_inventory_leaves_all_readbacks_unknown(
    fake_camera, monkeypatch
):
    monkeypatch.setattr(
        v4l2,
        "run",
        lambda command, **kwargs: CompletedProcess(command, 1, stdout=""),
    )
    result = app.diagnose_camera(Path("/dev/video42"), clock=lambda: CAPTURED_AT)
    assert isinstance(result, app.Ok)
    assert result.value.controls == ()
    assert result.value.camera_controls == app.CameraControls(*([None] * 7))
    assert len(result.diagnostics) == 7


@pytest.mark.parametrize("failure", ["open", "size", "disconnected", "compressed"])
def test_failed_device_setup_has_no_frame(fake_camera, failure):
    size = (4, 2)
    if failure == "open":
        fake_camera.open = False
    elif failure == "size":
        size = (8, 8)
    elif failure == "disconnected":
        fake_camera.pixels = np.empty((0, 0, 3), dtype=np.uint8)
    else:
        fake_camera.pixel_format = float(int.from_bytes(b"MJPG", "little"))

    result = app.diagnose_camera(
        Path("/dev/video42"),
        requested_size=size,
        capture=True,
        clock=lambda: CAPTURED_AT,
    )
    assert isinstance(result, app.Failure)
    assert result.diagnostics[0].code == "CAMERA_UNAVAILABLE"
    assert app.exit_code(result.diagnostics) == 3
    assert fake_camera.released


def test_file_attestation_matches_published_record(golden):
    profile, frame = golden
    result = app.attest_file_capture(
        frame,
        profile,
        session_id=SESSION,
        captured_at=CAPTURED_AT,
        confirmed=True,
        now=CAPTURED_AT,
    )
    expected = app.load_contract(app.Slot.CAPTURE, FIXTURES / "capture.json")
    assert isinstance(expected, app.Ok)
    assert result == app.Ok(app.capture_record(expected.value))


@pytest.mark.parametrize(
    ("change", "code", "pointer"),
    [
        ("unconfirmed", "SETUP_NOT_CONFIRMED", None),
        ("size", "STALE_CALIBRATION", "/image_size"),
        ("setup", "STALE_CALIBRATION", "/source_id"),
        ("session", "STALE_CALIBRATION", "/session_id"),
        ("future", "STALE_CALIBRATION", "/captured_at"),
    ],
)
def test_file_attestation_requires_matching_verified_setup(
    golden, change, code, pointer
):
    profile, frame = golden
    kwargs = {
        "session_id": SESSION,
        "captured_at": CAPTURED_AT,
        "confirmed": True,
        "now": CAPTURED_AT,
    }
    if change == "size":
        frame = replace(frame, image_size=(32, 128))
    elif change == "setup":
        frame = replace(frame, source_id="different-rig")
    elif change == "unconfirmed":
        kwargs["confirmed"] = False
    elif change == "session":
        kwargs["session_id"] = "other-session"
    else:
        kwargs["now"] = datetime.fromisoformat("2026-12-06T09:30:59Z")

    result = app.attest_file_capture(frame, profile, **kwargs)
    assert isinstance(result, app.Failure)
    (detail,) = result.diagnostics
    assert (detail.code, detail.pointer) == (code, pointer)


@pytest.mark.parametrize(
    ("change", "confirmed", "code"),
    [
        ("matching", False, None),
        ("no_focus", False, "SETUP_NOT_CONFIRMED"),
        ("no_focus", True, None),
        ("focus_changed", True, "STALE_CALIBRATION"),
        ("auto_exposure", True, "SETUP_NOT_CONFIRMED"),
        ("stale_pose", True, "STALE_CALIBRATION"),
        ("unknown_timestamp", True, "SETUP_NOT_CONFIRMED"),
    ],
)
def test_camera_issuance_compares_live_setup_and_readbacks(
    golden, change, confirmed, code
):
    profile, file_frame = golden
    camera_values = profile.as_dict()["camera"]
    live = app.Camera(
        SOURCE_ID,
        file_frame.image_size,
        app.CameraControls(**camera_values["controls"]),
        "same_k_bilinear_v1",
    )
    image = replace(file_frame, source_kind="camera", captured_at=CAPTURED_AT)
    if change == "no_focus":
        live = replace(live, controls=replace(live.controls, focus=None))
    elif change == "focus_changed":
        live = replace(live, controls=replace(live.controls, focus=17))
    elif change == "auto_exposure":
        live = replace(live, controls=replace(live.controls, exposure_auto=True))
    elif change == "unknown_timestamp":
        image = replace(image, captured_at=None)

    result = app.issue_camera_capture(
        image,
        profile,
        live_camera=live,
        session_id=SESSION,
        pose_id="other-pose" if change == "stale_pose" else POSE,
        fixed_controls_confirmed=confirmed,
        now=CAPTURED_AT,
    )
    if code is None:
        assert isinstance(result, app.Ok)
        assert result.value.confirmation == "camera_acquired"
        assert result.value.image_sha256 == image.image_sha256
    else:
        assert isinstance(result, app.Failure)
        assert result.diagnostics[0].code == code


def test_installed_entry_point_diagnostics_reports_unavailable_device(
    monkeypatch, capsys, tmp_path
):
    output = tmp_path / "diagnostics"
    args = [
        "datumtrace",
        "diagnostics",
        "--device",
        str(tmp_path / "missing"),
        "--out",
        str(output),
    ]
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 3
    assert json.loads(capsys.readouterr().err)["code"] == "CAMERA_UNAVAILABLE"
    assert not output.exists()


def test_cli_saves_raw_capture_and_report_without_overwrite(
    fake_camera, monkeypatch, capsys, tmp_path
):
    output = tmp_path / "diagnostics"
    args = [
        "datumtrace",
        "diagnostics",
        "--device",
        "/dev/video42",
        "--out",
        str(output),
        "--capture",
    ]
    monkeypatch.setattr("sys.argv", args)
    cli.main()
    warnings = capsys.readouterr().err
    assert json.loads(warnings)["code"] == "CONTROL_UNKNOWN"

    saved_bytes = (output / "capture.png").read_bytes()
    report_bytes = (output / "diagnostics.json").read_bytes()
    report = json.loads(report_bytes)
    assert report["mode"] == "uncalibrated_raw_full_frame"
    assert report["capture"]["image_sha256"] == sha256(saved_bytes).hexdigest()
    assert report["camera_controls"]["focus"] is None
    assert report["statistics"]["empty_panel_uniformity"] == 0.0
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 5
    assert (output / "capture.png").read_bytes() == saved_bytes
    assert (output / "diagnostics.json").read_bytes() == report_bytes


def test_cli_accepts_a_camera_factory_with_an_existing_stream_interface(
    fake_camera,
    monkeypatch,
    tmp_path,
):
    class ProvidedStream:
        def isOpened(self):
            return True

        def get_properties(self):
            return {
                "width": 4,
                "height": 2,
                "fourcc": fake_camera.pixel_format,
                "backend_name": "V4L2",
            }

        def capture(self):
            return fake_camera.read()[1]

        def close(self):
            fake_camera.release()

    def factory(device, size, capture):
        assert (device, size, capture) == (Path("/dev/video42"), (4, 2), True)
        return ProvidedStream()

    output = tmp_path / "custom-camera"
    args = [
        "datumtrace",
        "diagnostics",
        "--device",
        "/dev/video42",
        "--out",
        str(output),
        "--width",
        "4",
        "--height",
        "2",
        "--capture",
    ]
    monkeypatch.setattr("sys.argv", args)
    cli.main(open_camera=factory)
    assert fake_camera.released
    assert (output / "capture.png").is_file()


def test_live_camera_saves_repeated_raw_captures_in_one_session(fake_camera, tmp_path):
    store = app.ProjectStore.create(tmp_path, created_at=CAPTURED_AT)
    store.commit(expected_revision=0, assets={"rings_path": b"old"})
    opened = app.open_live_camera(
        Path("/dev/v4l/by-path/fixture"), requested_size=(4, 2)
    )
    assert isinstance(opened, app.Ok)
    camera = opened.value
    try:
        assert camera.preview() == app.CameraPreview((4, 2), bytes([240] * 8))
        first = app.save_live_capture(camera, store, revision=1)
        assert isinstance(first, app.Ok)
        first_snapshot, first_source = first.value
        first_image = first_snapshot.asset_path("source_path")
        assert first_image.name == "source.png"
        assert first_snapshot.asset_path("rings_path") is None
        assert first_snapshot.asset_path("capture_path") is None

        fake_camera.pixels[:] = 70
        second = app.save_live_capture(camera, store, revision=2)
        assert isinstance(second, app.Ok)
        second_snapshot, second_source = second.value
        assert first_image.read_bytes() == first_source.encoded_source
        assert (
            second_snapshot.asset_path("source_path").read_bytes()
            == second_source.encoded_source
        )
        first_metadata = json.loads(first_snapshot.camera_metadata_path().read_bytes())
        second_metadata = json.loads(
            second_snapshot.camera_metadata_path().read_bytes()
        )
        assert (
            first_metadata["session_id"]
            == second_metadata["session_id"]
            == camera.session_id
        )
        assert (
            first_metadata["image_sha256"]
            == sha256(first_image.read_bytes()).hexdigest()
        )
        assert first_metadata["captured_at"].endswith("Z")
        assert first_metadata["captured_at"] <= second_metadata["captured_at"]
        assert app.load_project_source(store.snapshot()) == app.Ok(second_source)
        obsolete = app.save_live_capture(camera, store, revision=2)
        assert isinstance(obsolete, app.Failure)
        assert obsolete.diagnostics[0].code == "OBSOLETE_REVISION"
        assert store.snapshot().revision == 3
        second_snapshot.camera_metadata_path().write_text("{}", encoding="utf-8")
        tampered = app.load_project_source(store.snapshot())
        assert isinstance(tampered, app.Failure)
        assert tampered.diagnostics[0].code == "ARTIFACT_MISMATCH"
    finally:
        camera.close()
    assert fake_camera.released
    reopened = app.open_live_camera(Path("/dev/v4l/by-path/fixture"))
    assert isinstance(reopened, app.Ok)
    try:
        assert reopened.value.session_id != camera.session_id
    finally:
        reopened.value.close()


def test_list_cameras_uses_per_node_capabilities_and_prefers_stable_alias(
    tmp_path, monkeypatch
):
    dev = tmp_path / "dev"
    by_path = dev / "v4l" / "by-path"
    by_id = dev / "v4l" / "by-id"
    by_path.mkdir(parents=True)
    by_id.mkdir(parents=True)
    for number in range(3):
        (dev / f"video{number}").write_bytes(bytes([number]))
    alias = by_path / "usb-port-video-index0"
    alias.symlink_to(dev / "video0")
    (by_id / "camera-video-index0").symlink_to(dev / "video0")
    (by_path / "usb-port-video-index1").symlink_to(dev / "video1")
    (by_path / "unplugged-camera").symlink_to(dev / "video9")
    monkeypatch.setattr(v4l2, "_device_path", lambda path: path)

    def query_capabilities(descriptor, request, data):
        from os import read

        assert request == 0x80685600
        assert len(data) == 104
        number = read(descriptor, 1)[0]
        if number == 2:
            return v4l2._CAPABILITY.pack(b"legacy", b"Other Camera", b"", 0, 1, 0)
        return v4l2._CAPABILITY.pack(
            b"uvcvideo", b"USB Camera", b"", 0, 0x80800001, (1, 0x00800000)[number]
        )

    monkeypatch.setattr(v4l2, "ioctl", query_capabilities)
    assert v4l2.list_camera_devices(dev) == (
        app.CameraDevice(alias, "USB Camera"),
        app.CameraDevice(dev / "video2", "Other Camera"),
    )


def test_live_camera_rejects_unadvertised_menu_value_before_driver_write(fake_camera):
    result = app.open_live_camera(Path("/dev/video42"))
    assert isinstance(result, app.Ok)
    camera = result.value
    try:
        control = next(
            item for item in camera.setup().controls if item.name == "auto_exposure"
        )
        assert control.choices == ((1, "Manual Mode"), (3, "Aperture Priority Mode"))
        session_before = camera.session_id
        changed = app.contract_result(lambda: camera.set_controls({"auto_exposure": 2}))
        assert isinstance(changed, app.Failure)
        assert "auto_exposure" in changed.diagnostics[0].message
        assert camera.session_id == session_before
    finally:
        camera.close()
