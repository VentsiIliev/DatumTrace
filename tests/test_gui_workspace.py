from __future__ import annotations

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
