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


def _image(
    angle=0.37, *, center=(160, 140), length=30.0, short=20.0, hole=False, radius=0.0
):
    y, x = np.indices((HEIGHT, WIDTH), dtype=np.float64)
    x -= center[0]
    y -= center[1]
    count = np.zeros_like(x)
    radius_px = radius / 0.2
    offsets = (np.arange(8) + 0.5) / 8 - 0.5
    for dy in offsets:
        for dx in offsets:
            u = (x + dx) * np.cos(angle) + (y + dy) * np.sin(angle)
            v = (y + dy) * np.cos(angle) - (x + dx) * np.sin(angle)
            corner_x = np.maximum(np.abs(u) - length / 0.4 + radius_px, 0)
            corner_y = np.maximum(np.abs(v) - short / 0.4 + radius_px, 0)
            count += np.hypot(corner_x, corner_y) <= radius_px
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


def _verify(
    frame, profile, reference=REFERENCE, *, work_area=None, workflow_testing=False
):
    return app.verify_reference(
        frame,
        profile,
        reference,
        session_id=SESSION,
        verified_at=VERIFIED_AT,
        work_area=work_area,
        workflow_testing=workflow_testing,
    )


def test_workflow_reference_tolerance_is_retained_through_conversion(profile):
    frame = _frame(_image(radius=4.0))
    declared = replace(REFERENCE, length_mm=31.5, short_side_mm=21.5)
    assert _verify(frame, profile, declared).status == "failed"
    result = _verify(frame, profile, declared, workflow_testing=True)
    assert result.status == "success" and result.profile is not None, result.diagnostics
    evidence = result.profile.as_dict()["verification"]
    assert evidence["reference_tolerance_mm"] == 2.0
    assert app.decode_contract(app.Slot.CALIBRATION, result.profile.data) == app.Ok(
        result.profile
    )
    for outside in (
        replace(declared, length_mm=32.4),
        replace(declared, short_side_mm=22.4),
    ):
        assert (
            _verify(frame, profile, outside, workflow_testing=True).status == "failed"
        )

    captured_at = VERIFIED_AT + timedelta(seconds=1)
    capture = app.attest_file_capture(
        frame,
        result.profile,
        session_id=SESSION,
        captured_at=captured_at,
        confirmed=True,
        now=captured_at,
    )
    assert isinstance(capture, app.Ok)
    detected = app.detect(
        frame,
        result.profile,
        app.DetectionSettings("auto", "dark_on_light"),
        capture=capture.value,
    )
    assert detected.rings is not None, detected.diagnostics
    assert detected.rings.to_document().as_dict()["inputs"]["verification"] == evidence
    altered = result.profile.as_dict()
    altered["verification"]["reference_tolerance_mm"] = 3.0
    assert isinstance(app.encode_contract(app.Slot.CALIBRATION, altered), app.Failure)


def test_reuse_workflow_reference_requires_matching_setup_and_keeps_real_evidence(
    profile, tmp_path, caplog
):
    caplog.set_level("INFO", logger="datumtrace.conversion")
    verification_frame = _frame(_image())
    workflow = _verify(verification_frame, profile, workflow_testing=True)
    strict = _verify(verification_frame, profile)
    failed = _verify(
        verification_frame,
        profile,
        replace(REFERENCE, short_side_mm=25.0),
        workflow_testing=True,
    )
    assert workflow.profile is not None and workflow.status == "success"
    assert strict.profile is not None and strict.status == "success"
    assert failed.profile is not None and failed.status == "failed"
    store = app.ProjectStore.create(tmp_path, created_at=VERIFIED_AT)
    original = workflow.profile.as_dict()
    session_id = "reopened-camera"
    control_readbacks = original["camera"]["controls"]
    acquired_at = VERIFIED_AT + timedelta(seconds=1)
    success, pixels = cv2.imencode(".png", _image(length=24, short=16, hole=True))
    assert success
    data = pixels.tobytes()

    def stage(saved_profile, controls):
        outcome = store.commit(
            expected_revision=store.snapshot().revision,
            assets={
                "profile_path": saved_profile.data,
                "source_path": data,
                "rings_path": None,
            },
            camera_metadata=json.dumps(
                {
                    "captured_at": acquired_at.isoformat().replace("+00:00", "Z"),
                    "source_id": original["camera"]["source_id"],
                    "session_id": session_id,
                    "image_sha256": sha256(data).hexdigest(),
                    "image_size": [WIDTH, HEIGHT],
                    "controls": controls,
                }
            ).encode(),
        )
        assert isinstance(outcome, app.Ok)
        return outcome.value

    def convert(snapshot, reuse=True):
        return app.convert_workspace_capture(
            store,
            snapshot,
            session_id=session_id,
            fixed_controls_confirmed=False,
            reuse_workflow_reference=reuse,
        )

    for rejected, controls in (
        (strict.profile, control_readbacks),
        (failed.profile, control_readbacks),
        (workflow.profile, {**control_readbacks, "gain": 99.0}),
    ):
        outcome = convert(stage(rejected, controls))
        assert isinstance(outcome, app.Failure)
        assert outcome.diagnostics[0].code == "STALE_CALIBRATION", outcome.diagnostics
    source = stage(workflow.profile, control_readbacks)
    assert isinstance(convert(source, reuse=False), app.Failure)
    converted = convert(source)
    assert isinstance(converted, app.Ok), converted
    log = caplog.messages[-1]
    assert log.startswith(f"Convert completed revision={source.revision} ")
    assert {field.split("=")[0] for field in log.split()[3:]} == {
        "total_ms",
        "prepare_ms",
        "detect_ms",
        "cad_review_ms",
        "preview_geometry_ms",
        "save_ms",
    }
    assert any(
        "Convert failed stage=prepare code=STALE_CALIBRATION" in message
        for message in caplog.messages
    )
    assert converted.value.reference_reused
    updated = converted.value.snapshot
    assert updated.asset_path("profile_path") == source.asset_path("profile_path")
    rings_path = updated.asset_path("rings_path")
    assert rings_path is not None
    rings = app.load_contract(app.Slot.RINGS, rings_path)
    assert isinstance(rings, app.Ok)
    verification = rings.value.as_dict()["inputs"]["verification"]
    assert verification == {
        **original["verification"],
        "session_id": session_id,
        "reused_reference_session_id": SESSION,
    }
    output = app.publish_workspace_conversion(
        store, converted.value, tmp_path / "workflow.dxf", overwrite=False
    )
    assert isinstance(output, app.Ok)


@pytest.mark.parametrize("angle", [0.0, 0.37, 1.6])
def test_rounded_reference_fits_original_straight_sides(profile, angle):
    frame = _frame(_image(angle, radius=4.0))
    result = _verify(frame, profile)
    assert result.status == "success", result.diagnostics
    assert result.profile is not None
    assert result.profile.as_dict()["verification"]["measured_mm"] == pytest.approx(
        REFERENCE.length_mm, abs=0.15
    )
    wrong = _verify(frame, profile, replace(REFERENCE, short_side_mm=21.0))
    assert wrong.status == "failed"
    assert "Measured short side" in wrong.diagnostics[0].message


def test_oval_cannot_pass_as_a_rounded_reference(profile):
    image = np.full((HEIGHT, WIDTH), 240, np.uint8)
    cv2.ellipse(image, (160, 140), (75, 50), 20, 0, 360, 20, -1)
    result = _verify(_frame(image), profile)
    assert result.status == "failed"
    assert "straight side sections" in result.diagnostics[0].message


def test_reference_work_area_excludes_panel_frame_and_preserves_clipping(
    profile, tmp_path
):
    pixels = _image(angle=0)
    pixels[:, :15] = 15
    pixels[-15:, :] = 15
    frame = _frame(pixels)
    full_frame = _verify(frame, profile)
    assert full_frame.status == "failed"
    assert "safety band" in full_frame.diagnostics[0].message

    def selection(left):
        return app.WorkArea.create(
            enabled=True,
            image_size=frame.image_size,
            selection_mode="rectangle",
            vertices_px=((left, 22.0), (294, 22.0), (294, 253), (left, 253)),
            boundary_margin_px=10,
            imaging_signature=app.imaging_signature(profile),
            pose_id=profile.as_dict()["plane"]["pose_id"],
        )

    area = selection(24.0)
    passing = _verify(frame, profile, work_area=area)
    assert passing.status == "success" and passing.profile is not None, (
        passing.diagnostics
    )
    evidence = passing.profile.as_dict()["verification"]
    assert evidence["work_area_sha256"] == area.to_document().digest
    clipped = _verify(frame, profile, work_area=selection(95.0))
    assert clipped.status == "failed"
    stale = _verify(frame, profile, work_area=replace(area, pose_id="old-pose"))
    assert stale.diagnostics[0].code == "STALE_WORK_AREA"

    store = app.ProjectStore.create(tmp_path, created_at=VERIFIED_AT)
    reference = app.encode_contract(
        app.Slot.REFERENCE,
        {
            "schema": 1,
            "reference_id": REFERENCE.reference_id,
            "feature_id": REFERENCE.feature_id,
            "kind": REFERENCE.kind,
            "length_mm": REFERENCE.length_mm,
            "short_side_mm": REFERENCE.short_side_mm,
            "measurement_id": REFERENCE.measurement_id,
        },
    )
    assert isinstance(reference, app.Ok)
    saved = app.save_workspace_calibration(
        store, 0, passing.profile, reference.value, area
    )
    assert isinstance(saved, app.Ok)
    area_path = saved.value.asset_path("work_area_path")
    settings_path = saved.value.asset_path("settings_path")
    assert area_path is not None and settings_path is not None
    assert area_path.read_bytes() == area.to_document().data
    assert (
        app.load_project_settings(settings_path, store.root).work_area_path == area_path
    )

    now = VERIFIED_AT + timedelta(seconds=1)
    capture = app.attest_file_capture(
        frame,
        passing.profile,
        session_id=SESSION,
        captured_at=now,
        confirmed=True,
        now=now,
    )
    assert isinstance(capture, app.Ok)
    detected = app.detect(
        frame,
        passing.profile,
        app.DetectionSettings("auto", "dark_on_light"),
        capture=capture.value,
        work_area=area,
    )
    assert detected.rings is not None, detected.diagnostics
    assert detected.rings.to_document().as_dict()["inputs"]["verification"] == evidence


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


def test_desktop_operator_auto_preview_verifies_converts_and_exports(
    profile, tmp_path, monkeypatch
):
    """Drive the production operator path with synthetic camera frames."""
    pytest.importorskip("PySide6")
    from dataclasses import asdict
    from subprocess import CompletedProcess
    from time import monotonic, sleep

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from datumtrace.capture import v4l2
    from datumtrace.ui import desktop

    device = Path("/dev/video42")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("camera_device", str(device))
    settings.setValue("camera_width", WIDTH)
    settings.setValue("camera_height", HEIGHT)
    monkeypatch.setattr(desktop, "QSettings", lambda *_: settings)
    controls = v4l2.parse_controls("""
focus_absolute 0x009a090a (int) : min=0 max=255 step=1 default=10 value=10
focus_automatic_continuous 0x009a090c (bool) : default=0 value=0
auto_exposure 0x009a0901 (menu) : min=0 max=3 default=1 value=1
    1: Manual Mode
    3: Aperture Priority Mode
exposure_time_absolute 0x009a0902 (int) : min=3 max=1000 step=1 default=40 value=40
gain 0x00980913 (int) : min=0 max=255 step=1 default=4 value=4
white_balance_temperature 0x0098091a (int) : min=2800 max=6500 step=1 default=4500 value=4500
white_balance_automatic 0x0098090c (bool) : default=0 value=0
""")
    monkeypatch.setattr(v4l2, "_controls", lambda _: controls)
    writes = []

    def write_controls(argv, **kwargs):
        nonlocal controls
        assert argv[:-1] == ["v4l2-ctl", "--device", str(device), "--set-ctrl"]
        name, value = argv[-1].split("=")
        writes.append((name, value))
        if value == "6":
            return CompletedProcess(argv, 1, stdout="", stderr="Invalid argument")
        controls = tuple(
            replace(item, value=int(value)) if item.name == name else item
            for item in controls
        )
        return CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(v4l2, "run", write_controls)
    monkeypatch.setattr(v4l2, "_device_path", lambda _: device)
    monkeypatch.setattr(
        app, "list_camera_devices", lambda: (app.CameraDevice(device, "Test camera"),)
    )

    reference_image = _image()

    class Stream:
        closed = False
        pixels = reference_image

        def isOpened(self):
            return True

        def get_properties(self):
            return {
                "width": WIDTH,
                "height": HEIGHT,
                "fourcc": int.from_bytes(b"YUYV", "little"),
                "backend_name": "V4L2",
            }

        def capture(self):
            return self.pixels

        def close(self):
            self.closed = True

    stream = Stream()
    monkeypatch.setattr(v4l2, "_OpenCVStream", lambda *_: stream)
    values = profile.as_dict()
    values["camera"]["source_id"] = str(device)
    values["camera"]["controls"] = asdict(
        app.CameraControls(10, False, 40, False, 4, 4500, False)
    )
    prepared = app.encode_contract(app.Slot.CALIBRATION, values)
    assert isinstance(prepared, app.Ok)
    initial = _verify(
        replace(_frame(reference_image), source_id=str(device)), prepared.value
    )
    assert initial.profile is not None and initial.status == "success"
    declared = app.encode_contract(
        app.Slot.REFERENCE, {"schema": 1, **asdict(REFERENCE)}
    )
    assert isinstance(declared, app.Ok)
    root = tmp_path / "workspace"
    store = app.ProjectStore.create(root, created_at=VERIFIED_AT)
    assert isinstance(
        store.commit(
            expected_revision=0,
            assets={"profile_path": initial.profile.data},
            reference_document=declared.value.data,
        ),
        app.Ok,
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes
    )
    output = tmp_path / "result.dxf"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(output), "DXF")
    )
    qt = QApplication.instance() or QApplication([])
    window = desktop.MainWindow(root, live=True)
    window.show()

    def until(condition):
        deadline = monotonic() + 15
        while not condition() and monotonic() < deadline:
            qt.processEvents()
            sleep(0.01)
        assert condition(), window._status.text()

    def assert_camera_aspect(view):
        pixmap = view.pixmap()
        assert not pixmap.isNull()
        assert abs(pixmap.width() * HEIGHT - pixmap.height() * WIDTH) <= WIDTH
        assert pixmap.width() <= view.contentsRect().width()
        assert pixmap.height() <= view.contentsRect().height()

    try:
        until(window._capture_button.isEnabled)
        assert window._camera_panel is not None
        live_camera = window._camera_panel.live_camera
        assert window._splitter.count() == 2
        assert window._cad_panel.isHidden()
        assert window._image_stack.currentWidget() is window._live_panel
        assert window._status.text() == "Camera ready. Capture a frame."
        assert_camera_aspect(window._camera_panel.preview)
        window._camera_settings()
        until(lambda: "focus_absolute" in window._camera_panel._control_fields)
        field, value = window._camera_panel._control_fields["focus_absolute"]
        assert field.value() == value == 10
        menu, value = window._camera_panel._control_fields["auto_exposure"]
        assert menu.currentText() == "Manual Mode" and value == 1
        assert [menu.itemData(index) for index in range(menu.count())] == [1, 3]
        window._camera_panel._save_preset.click()
        until(window._camera_panel._apply_preset.isEnabled)
        snapshot_before_capture = window._camera_panel.live_camera.session_id
        window._camera_panel._apply_preset.click()
        until(lambda: "already matches" in window._camera_panel._preset_status.text())
        assert window._camera_panel.live_camera.session_id == snapshot_before_capture
        window._camera_panel._settings_window.reject()
        until(window._capture_button.isEnabled)
        window._capture_button.click()
        until(
            lambda: (
                store.snapshot().revision == 2 and window._convert_button.isEnabled()
            )
        )
        assert window._image_stack.currentWidget() is window._source_view
        assert window._cad_panel.isHidden()
        assert_camera_aspect(window._source_view)
        window.resize(780, 530)
        qt.processEvents()
        assert_camera_aspect(window._source_view)
        assert window._switch_view.text() == "Back to live view"
        window._switch_view.click()
        assert window._image_stack.currentWidget() is window._live_panel
        assert window._camera_panel.live_camera is live_camera
        assert_camera_aspect(window._camera_panel.preview)
        window._switch_view.click()
        assert window._image_stack.currentWidget() is window._source_view
        window._convert_button.click()
        until(
            lambda: (
                "Verify this camera session using the saved calibration"
                in window._status.text()
            )
        )
        assert not window._export_button.isEnabled()
        window._verify_session()
        until(lambda: "Session verified" in window._status.text())
        assert store.snapshot().revision == 3
        stream.pixels = _image(length=24, short=16, hole=True)
        window._capture_button.click()
        until(
            lambda: (
                store.snapshot().revision == 4 and window._convert_button.isEnabled()
            )
        )
        window._convert_button.click()
        until(window._export_button.isEnabled)
        assert "Convert took " in window._status.text()
        assert window._cad_panel.isVisible()
        view = window._cad_view
        assert view._outline is not None
        assert (
            view.viewport()
            .rect()
            .contains(
                view.mapFromScene(view._outline.path().boundingRect()).boundingRect()
            )
        )
        assert view._vertices and all(marker.isVisible() for marker in view._vertices)
        window._cad_vertices.setChecked(False)
        assert all(not marker.isVisible() for marker in view._vertices)
        window._export_button.click()
        until(lambda: output.exists() and "Exported" in window._status.text())
        import ezdxf

        dxf = ezdxf.readfile(output)
        assert dxf.units == 4
        assert {entity.dxf.layer for entity in dxf.modelspace()} == {"OUTER", "HOLES"}
        session_id = window._camera_panel.live_camera.session_id
        window._camera_settings()
        until(window._camera_panel._apply_controls.isEnabled)
        gain, _ = window._camera_panel._control_fields["gain"]
        gain.setValue(6)
        window._camera_panel._apply_controls.click()
        until(
            lambda: (
                "Could not set gain: Invalid argument"
                in window._camera_panel._readback_label.text()
            )
        )
        assert window._camera_panel._apply_controls.isEnabled()
        gain, original = window._camera_panel._control_fields["gain"]
        assert gain.value() == original == 4
        gain.setValue(5)
        window._camera_panel._apply_controls.click()
        until(
            lambda: (
                writes == [("gain", "6"), ("gain", "5")]
                and window._camera_panel._control_fields["gain"][1] == 5
            )
        )
        assert window._camera_panel.live_camera.session_id != session_id
        configured_id = window._camera_panel.live_camera.session_id
        window._camera_panel._preset_role.setCurrentIndex(1)
        assert not window._camera_panel._apply_preset.isEnabled()
        window._camera_panel._save_preset.click()
        until(window._camera_panel._apply_preset.isEnabled)
        window._camera_panel._preset_role.setCurrentIndex(0)
        window._camera_panel._apply_preset.click()
        until(
            lambda: (
                "Applied Calibration preset"
                in window._camera_panel._preset_status.text()
            )
        )
        assert window._camera_panel._control_fields["gain"][1] == 4
        assert window._camera_panel.live_camera.session_id != configured_id
        window._camera_panel._preset_role.setCurrentIndex(1)
        window._camera_panel._apply_preset.click()
        until(
            lambda: (
                "Applied Part capture preset"
                in window._camera_panel._preset_status.text()
            )
        )
        assert window._camera_panel._control_fields["gain"][1] == 5
        window._camera_panel._settings_window.reject()
        until(window._capture_button.isEnabled)
        window._capture_button.click()
        until(
            lambda: (
                store.snapshot().revision == 6
                and not window._export_button.isEnabled()
                and window._convert_button.isEnabled()
            )
        )
        window._convert_button.click()
        until(
            lambda: (
                "Verify this camera session using the saved calibration"
                in window._status.text()
            )
        )
        assert window._cad_panel.isHidden()
        assert output.exists()
    finally:
        window.close()
        until(lambda: not window.isVisible())
        assert stream.closed
        qt.processEvents()
