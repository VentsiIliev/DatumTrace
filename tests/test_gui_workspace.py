from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import pytest

pytest.importorskip("PySide6")

import cv2
import numpy as np
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog

from datumtrace.app_jobs import SingleWorker
from datumtrace.diagnostics import Ok
from datumtrace.project.generation import ProjectStore
from datumtrace.ui.desktop import CalibrationWizard, MainWindow


@pytest.fixture
def qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_workspace_and_calibration_wizard_start_blocked_until_verified(
    qt_app: QApplication, tmp_path: Path
) -> None:
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path)
    )
    store = ProjectStore.create(
        tmp_path / "project", created_at=datetime(2026, 12, 6, tzinfo=UTC)
    )
    worker = SingleWorker(preview_debounce_seconds=0)
    window = MainWindow()
    wizard = CalibrationWizard(store, worker, revision=0, parent=window)
    try:
        assert window.windowTitle() == "DatumTrace"
        assert [button.text() for button in window._toolbar_buttons][2:] == [
            "Import",
            "Capture",
            "Work Area",
            "Calibrate",
            "Detect",
            "Optimize",
            "Export…",
        ]
        assert CalibrationWizard.stage_names == (
            "Camera and setup",
            "Board views",
            "Intrinsics review",
            "Plane mapping",
            "Reference verification",
        )
        assert wizard._pages.count() == 5
        assert not wizard._save.isEnabled()
        cancel_event = Event()
        wizard._active_cancel = cancel_event
        wizard.reject()
        assert cancel_event.is_set()
    finally:
        wizard.close()
        worker.close()
        window._worker.close()
        window.close()


def test_calibration_setup_explains_missing_diagnostics_and_loads_a_report(
    qt_app: QApplication, tmp_path: Path
) -> None:
    store = ProjectStore.create(tmp_path / "project", created_at=datetime.now(UTC))
    worker = SingleWorker()
    wizard = CalibrationWizard(store, worker, revision=0)
    report = tmp_path / "diagnostics.json"
    try:
        wizard._diagnostics_path.setText("   ")
        wizard._advance()
        assert wizard._stage == 0
        assert wizard._status.text().startswith("Choose diagnostics.json.")

        wizard._diagnostics_path.setText(str(tmp_path))
        wizard._advance()
        assert wizard._stage == 0
        assert "Choose the diagnostics.json file" in wizard._status.text()

        report.write_text("[]", encoding="utf-8")
        wizard._diagnostics_path.setText(str(report))
        wizard._advance()
        assert wizard._stage == 0
        assert (
            "Expected a DatumTrace camera diagnostics report" in wizard._status.text()
        )

        report.write_text(
            json.dumps(
                {
                    "mode": "uncalibrated_raw_full_frame",
                    "device": "/dev/video0",
                    "image_size": [640, 480],
                    "camera_controls": {
                        "focus": None,
                        "focus_auto": False,
                        "exposure": 40,
                        "exposure_auto": False,
                        "gain": 4,
                        "white_balance": 4500,
                        "white_balance_auto": False,
                    },
                }
            ),
            encoding="utf-8",
        )
        wizard._advance()
        assert wizard._stage == 0
        assert "Confirm fixed operation" in wizard._status.text()
        wizard._fixed_controls.setChecked(True)
        automatic_report = json.loads(report.read_text(encoding="utf-8"))
        automatic_report["camera_controls"]["focus_auto"] = True
        original_report = report.read_bytes()
        report.write_text(json.dumps(automatic_report), encoding="utf-8")
        wizard._advance()
        assert wizard._stage == 0
        assert "Automatic controls are enabled (focus)" in wizard._status.text()
        report.write_bytes(original_report)
        wizard._advance()
        assert wizard._stage == 1
        assert wizard._camera.image_size == (640, 480)
    finally:
        wizard.close()
        worker.close()


def test_import_commits_source_and_clears_derived_project_assets(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path)
    )
    root = tmp_path / "project"
    store = ProjectStore.create(root, created_at=datetime.now(UTC))
    seeded = store.commit(
        expected_revision=0,
        assets={
            "source_path": b"old source",
            "capture_path": b"capture",
            "profile_path": b"profile",
            "settings_path": b"settings",
            "work_area_path": b"work area",
            "rings_path": b"rings",
            "report_path": b"report",
        },
    )
    assert isinstance(seeded, Ok)
    imported_path = tmp_path / "new-source.png"
    encoded_ok, encoded = cv2.imencode(".png", np.full((16, 20), 210, np.uint8))
    assert encoded_ok
    imported_path.write_bytes(encoded.tobytes())
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kwargs: (str(imported_path), "PNG"),
    )

    window = MainWindow(root)
    try:
        window._import_image()
        assert window._store is not None
        snapshot = window._store.snapshot()
        assert snapshot.revision == 2
        source = snapshot.asset_path("source_path")
        assert source is not None and source.read_bytes() == encoded.tobytes()
        for field in (
            "capture_path",
            "profile_path",
            "settings_path",
            "work_area_path",
            "rings_path",
            "report_path",
        ):
            assert snapshot.asset_path(field) is None
    finally:
        window.close()


def test_camera_dialog_previews_saves_freezes_and_releases(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import get_ident
    from time import monotonic

    from PySide6.QtTest import QTest

    from datumtrace import app
    from datumtrace.capture import v4l2
    from datumtrace.ui.camera_dialog import CameraDialog

    class Stream:
        def __init__(self) -> None:
            self.thread_id = get_ident()
            self.read_count = 0
            self.closed = False

        def isOpened(self) -> bool:
            return True

        def get_properties(self) -> dict[str, object]:
            return {
                "width": 20,
                "height": 16,
                "fourcc": int.from_bytes(b"YUYV", "little"),
                "backend_name": "V4L2",
            }

        def capture(self):
            assert get_ident() == self.thread_id != main_thread
            self.read_count += 1
            return np.full((16, 20, 3), self.read_count % 256, np.uint8)

        def close(self) -> None:
            assert get_ident() == self.thread_id
            self.closed = True

    def until(condition):
        deadline = monotonic() + 3
        while not condition() and monotonic() < deadline:
            QTest.qWait(15)
        assert condition()

    main_thread = get_ident()
    streams: list[Stream] = []

    def open_stream(*_args) -> Stream:
        stream = Stream()
        streams.append(stream)
        return stream

    monkeypatch.setattr(v4l2, "_device_path", lambda device: device)
    monkeypatch.setattr(v4l2, "_OpenCVStream", open_stream)
    cameras = [
        app.CameraDevice(Path("/dev/video0"), "Built-in camera"),
        app.CameraDevice(Path("/dev/v4l/by-path/fixture"), "Rig camera"),
    ]
    monkeypatch.setattr(app, "list_camera_devices", lambda: tuple(cameras))
    preferences = QSettings(str(tmp_path / "camera.ini"), QSettings.Format.IniFormat)
    root = tmp_path / "project"
    store = ProjectStore.create(root, created_at=datetime.now(UTC))
    window = MainWindow(root)
    frozen_counts: list[int] = []

    def edit() -> None:
        assert window._source_frame is not None
        reads = streams[-1].read_count
        QTest.qWait(110)
        assert streams[-1].read_count == reads
        frozen_counts.append(reads)

    dialog = CameraDialog(
        window._worker, store, preferences, window._camera_capture_saved, edit
    )
    preview_only = CameraDialog(
        window._worker, None, preferences, lambda *_: None, lambda: None
    )
    try:
        preview_only.show()
        until(preview_only.connect_button.isEnabled)
        assert preview_only.device.currentText() == "Built-in camera (video0)"
        preview_only.connect_button.click()
        until(
            lambda: (
                streams
                and streams[0].read_count > 1
                and preview_only.preview.pixmap() is not None
            )
        )
        assert not preview_only.capture_button.isEnabled()
        preview_only.close()
        until(lambda: not preview_only.isVisible() and streams[0].closed)

        dialog.show()
        until(dialog.connect_button.isEnabled)
        dialog.device.setCurrentIndex(1)
        assert dialog.device.currentText() == "Rig camera (fixture)"
        cameras.clear()
        dialog.refresh_button.click()
        until(dialog.connect_button.isEnabled)
        assert dialog.device_path.isVisible()
        assert dialog.device_path.text() == "/dev/v4l/by-path/fixture"
        assert "No cameras found" in dialog.status.text()
        cameras.append(app.CameraDevice(Path("/dev/v4l/by-path/fixture"), "Rig camera"))
        dialog.refresh_button.click()
        until(dialog.connect_button.isEnabled)
        assert not dialog.device_path.isVisible()
        assert dialog.device.currentText() == "Rig camera (fixture)"
        dialog.connect_button.click()
        until(dialog.capture_button.isEnabled)
        assert not dialog.device.isEnabled()
        assert not dialog.refresh_button.isEnabled()
        assert dialog.preview.pixmap() is not None
        assert len(streams) == 2
        dialog.capture_button.click()
        until(lambda: window._worker.revision == 1)
        assert window._source_frame is not None
        assert window._source_frame.source_kind == "camera"
        assert preferences.value("camera_device") == "/dev/v4l/by-path/fixture"
        dialog.area_button.click()
        until(lambda: bool(frozen_counts))
        until(lambda: streams[-1].read_count > frozen_counts[0])
        dialog.capture_button.click()
        until(lambda: window._worker.revision == 2)
        assert len(streams) == 2
        assert isinstance(app.load_project_source(store.snapshot()), app.Ok)
        dialog.close_button.click()
        until(lambda: not dialog.isVisible() and streams[-1].closed)
    finally:
        for camera_dialog in (preview_only, dialog):
            if camera_dialog.isVisible():
                camera_dialog.reject()
                until(lambda active=camera_dialog: not active.isVisible())
        window.close()
