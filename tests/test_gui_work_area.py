from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

import cv2
import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from datumtrace import app
from datumtrace.project.generation import ProjectStore
from datumtrace.project.wire import Slot, read_document
from datumtrace.ui.desktop import MainWindow
from datumtrace.ui.work_area_editor import WorkAreaEditor


@pytest.fixture
def qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _image() -> tuple[QImage, bytes]:
    gray = np.full((100, 120), 220, dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", gray)
    assert ok
    data = encoded.tobytes()
    image = QImage.fromData(data)
    assert not image.isNull()
    return image, data


def test_work_area_editor_draws_and_validates_rectangle(qt_app: QApplication) -> None:
    image, _ = _image()
    editor = WorkAreaEditor(image)
    editor.show()
    qt_app.processEvents()
    try:
        assert not editor.apply_button.isEnabled()
        editor.canvas.begin_new_selection()
        qt_app.processEvents()
        start = editor.canvas._to_widget((10.0, 10.0))
        end = editor.canvas._to_widget((100.0, 80.0))
        QTest.mousePress(editor.canvas, Qt.MouseButton.LeftButton, pos=start.toPoint())
        QTest.mouseMove(editor.canvas, end.toPoint())
        QTest.mouseRelease(editor.canvas, Qt.MouseButton.LeftButton, pos=end.toPoint())
        qt_app.processEvents()
        area = editor.canvas.to_work_area(boundary_margin_px=10)
        assert area.selection_mode == "rectangle"
        assert area.enabled
        assert area.image_size == (120, 100)
        assert editor.apply_button.isEnabled()
    finally:
        editor.close()


@pytest.mark.parametrize("bind_on_apply", [False, True])
def test_work_area_editor_requires_explicit_setup_confirmation_for_binding(
    qt_app: QApplication,
    bind_on_apply: bool,
) -> None:
    image, _ = _image()
    editor = WorkAreaEditor(
        image,
        binding=(app.Digest("a" * 64), "verified-pose"),
        image_is_undistorted=True,
        bind_on_apply=bind_on_apply,
    )
    qt_app.processEvents()
    try:
        editor.canvas.reset_full_frame()
        editor._validate()
        editor.confirm_setup.setChecked(False)
        assert editor.apply_button.isEnabled()
        unbound = editor.canvas.to_work_area(boundary_margin_px=10)
        assert unbound.imaging_signature is None
        if bind_on_apply:
            assert editor.confirm_setup.isHidden()
            editor.apply_button.click()
            assert editor.work_area is not None
            assert editor.work_area.imaging_signature == app.Digest("a" * 64)
            assert editor.work_area.pose_id == "verified-pose"
            return
        editor.confirm_setup.setChecked(True)
        assert editor.apply_button.isEnabled()
        bound = editor.canvas.to_work_area(
            boundary_margin_px=10, binding=editor._binding
        )
        assert bound.imaging_signature == app.Digest("a" * 64)
        assert bound.pose_id == "verified-pose"
    finally:
        editor.close()


def test_compatible_existing_selection_remains_a_no_op(
    qt_app: QApplication,
) -> None:
    image, _ = _image()
    bound = app.WorkArea.full_frame(
        (120, 100),
        imaging_signature=app.Digest("d" * 64),
        pose_id="verified-pose",
    )
    editor = WorkAreaEditor(
        image,
        bound,
        binding=(app.Digest("d" * 64), "verified-pose"),
        image_is_undistorted=True,
    )
    qt_app.processEvents()
    try:
        assert editor.confirm_setup.isChecked()
        unchanged = editor.canvas.to_work_area(
            boundary_margin_px=bound.boundary_margin_px,
            binding=(app.Digest("d" * 64), "verified-pose"),
        )
        assert unchanged is bound
    finally:
        editor.close()


def test_work_area_editor_accepts_four_ordered_convex_corners(
    qt_app: QApplication,
) -> None:
    image, _ = _image()
    editor = WorkAreaEditor(image)
    editor.show()
    qt_app.processEvents()
    try:
        editor.mode.setCurrentIndex(editor.mode.findData("quadrilateral"))
        editor.canvas.begin_new_selection()
        corners = ((10, 10), (100, 15), (95, 80), (20, 90))
        for corner in corners:
            QTest.mouseClick(
                editor.canvas,
                Qt.MouseButton.LeftButton,
                pos=editor.canvas._to_widget(corner).toPoint(),
            )
        qt_app.processEvents()
        area = editor.canvas.to_work_area(boundary_margin_px=5)
        assert area.selection_mode == "quadrilateral"
        assert len(area.vertices_px) == 4
    finally:
        editor.close()


def test_facade_undistorted_preview_is_immutable_and_full_frame(
    tmp_path: Path,
) -> None:
    gray = np.full((64, 64), 220, dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", gray)
    assert ok
    path = tmp_path / "source.png"
    path.write_bytes(encoded.tobytes())
    frame_result = app.read_frame(path, source_id="fixture-source")
    profile_result = app.load_contract(
        app.Slot.CALIBRATION,
        Path("docs/contracts/fixtures/calibration.json"),
    )
    assert isinstance(frame_result, app.Ok)
    assert isinstance(profile_result, app.Ok)

    preview = app.undistorted_preview(frame_result.value, profile_result.value)
    assert isinstance(preview, app.Ok)
    assert preview.value.gray8.shape == (64, 64)
    assert preview.value.valid_remap_mask.shape == (64, 64)
    assert not preview.value.gray8.flags.writeable
    assert not preview.value.valid_remap_mask.flags.writeable


def test_editor_selection_round_trips_through_cli_work_area_resolver(
    qt_app: QApplication, tmp_path: Path
) -> None:
    image, _ = _image()
    editor = WorkAreaEditor(
        image,
        binding=(app.Digest("b" * 64), "pose-01"),
        image_is_undistorted=True,
    )
    qt_app.processEvents()
    try:
        editor.canvas.reset_full_frame()
        editor.confirm_setup.setChecked(True)
        selected = editor.canvas.to_work_area(
            boundary_margin_px=10, binding=editor._binding
        )
        path = tmp_path / "work_area.json"
        path.write_bytes(selected.to_document().data)
        resolved = app.resolve_work_area(
            image_size=(120, 100),
            imaging_signature=app.Digest("b" * 64),
            pose_id="pose-01",
            stored_path=path,
        )
        assert resolved.to_document().data == selected.to_document().data
    finally:
        editor.close()


def test_work_area_apply_commits_shared_settings_path_and_blocks_unbound_use(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path)
    )
    _, data = _image()
    root = tmp_path / "project"
    store = ProjectStore.create(root, created_at=datetime(2026, 12, 6, tzinfo=UTC))
    seeded = store.commit(
        expected_revision=0,
        assets={
            "source_path": data,
            "rings_path": b"old rings",
            "report_path": b"old report",
        },
        review_sha256="c" * 64,
    )
    assert isinstance(seeded, app.Ok)
    window = MainWindow(root)

    def apply_full_frame(editor: WorkAreaEditor) -> int:
        editor.canvas.reset_full_frame()
        editor._apply()
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(WorkAreaEditor, "exec", apply_full_frame)
    try:
        window._edit_work_area()
        snapshot = window._store.snapshot() if window._store is not None else None
        assert snapshot is not None
        assert snapshot.revision == 2
        assert snapshot.manifest.as_dict()["review_sha256"] is None
        assert snapshot.asset_path("rings_path") is None
        assert snapshot.asset_path("report_path") is None
        selection_path = snapshot.asset_path("work_area_path")
        settings_path = snapshot.asset_path("settings_path")
        assert selection_path is not None and settings_path is not None
        selection = read_document(Slot.WORK_AREA, selection_path)
        settings = read_document(Slot.SETTINGS, settings_path).as_dict()
        assert (
            settings["work_area_path"] == snapshot.manifest.as_dict()["work_area_path"]
        )
        assert app.WorkArea.from_document(selection).enabled is False

        with pytest.raises(app.ContractError) as error:
            app.resolve_work_area(
                image_size=(120, 100),
                imaging_signature=app.Digest("0" * 64),
                pose_id="unconfirmed",
                stored_path=selection_path,
            )
        assert error.value.detail.code == "STALE_WORK_AREA"

        window._edit_work_area()
        assert window._store.snapshot().revision == 2
    finally:
        window.close()
