"""Offscreen desktop export checks against real review and publication."""

from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from datumtrace import app, cli
from datumtrace.ui.desktop import MainWindow
from datumtrace.ui.export_dialog import ExportDialog

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"


@pytest.fixture
def desktop():
    application = QApplication.instance() or QApplication([])
    parent = QWidget()
    worker = app.SingleWorker(preview_debounce_seconds=0)
    try:
        yield parent, worker
    finally:
        worker.close()
        parent.close()
        application.processEvents()


def _wait_for(predicate):
    deadline = monotonic() + 8
    while not predicate() and monotonic() < deadline:
        QApplication.processEvents()
        sleep(0.01)
    assert predicate()


def _open(desktop, source, **kwargs):
    parent, worker = desktop
    dialog = ExportDialog(source, worker, parent, **kwargs)
    dialog.show()
    _wait_for(lambda: dialog._preview_job is None)
    return dialog


def _project(tmp_path):
    store = app.ProjectStore.create(tmp_path / "project", created_at=datetime.now(UTC))
    result = store.commit(
        expected_revision=0,
        assets={
            "rings_path": (FIXTURES / "rings.json").read_bytes(),
            "settings_path": (FIXTURES / "settings.json").read_bytes(),
        },
    )
    assert isinstance(result, app.Ok)
    return store, result.value


def test_archived_review_requires_opt_in_and_current_digest(
    desktop, tmp_path, monkeypatch
):
    source = FIXTURES / "synthetic_rings.json"
    dialog = _open(desktop, source)
    out, report = tmp_path / "part.dxf", tmp_path / "report.json"
    dialog._out.setText(str(out))
    assert "UNVERIFIED_EXPORT" in dialog._status.text()
    assert not dialog._accept_review.isEnabled()
    dialog._report.setText(str(report))
    dialog._allow.setChecked(True)
    _wait_for(lambda: dialog._preview_job is None)
    assert not out.exists() and not report.exists()
    dialog._accept_review.click()
    original = dialog._acknowledged
    assert original is not None and dialog._export.isEnabled()

    dialog._origin.setCurrentIndex(1)
    assert not dialog._export.isEnabled() and dialog._acknowledged is None
    _wait_for(lambda: dialog._preview_job is None)
    dialog._accept_review.click()
    reviewed = dialog._acknowledged
    assert reviewed is not None and original != reviewed

    out.write_bytes(b"existing DXF")
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No
    )
    dialog._export.click()
    assert out.read_bytes() == b"existing DXF"
    assert not report.exists()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )
    dialog._export.click()
    _wait_for(lambda: dialog._publish_job is None)
    assert dialog.result() == ExportDialog.DialogCode.Accepted
    assert "audit passed" in dialog.result_message
    loaded = app.load_contract(app.Slot.REPORT, report)
    assert isinstance(loaded, app.Ok)
    assert loaded.value.as_dict()["review_sha256"] == reviewed
    assert loaded.value.as_dict()["output"]["dxf_sha256"] == app.raw_digest(
        out.read_bytes()
    )

    settings = tmp_path / "settings.json"
    settings.write_text('{"schema":1,"origin_mode":"centroid"}')
    cli_report = tmp_path / "cli.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(source),
            "--settings",
            str(settings),
            "--preview-only",
            "--allow-unverified",
            "--report",
            str(cli_report),
        ],
    )
    cli.main()
    cli_result = app.load_contract(app.Slot.REPORT, cli_report)
    assert isinstance(cli_result, app.Ok)
    assert cli_result.value.as_dict()["review_sha256"] == reviewed


@pytest.mark.parametrize("cancel", [False, True])
def test_export_guard_prevents_writes_after_revision_change_or_cancel(
    desktop, tmp_path, monkeypatch, cancel
):
    store, snapshot = _project(tmp_path)
    source = snapshot.asset_path("rings_path")
    dialog = _open(desktop, source, store=store, snapshot=snapshot)
    out = tmp_path / "part.dxf"
    out.write_bytes(b"existing DXF")
    dialog._out.setText(str(out))
    dialog._accept_review.click()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )

    entered, finish = Event(), Event()
    preview = app._preview_baseline

    def pause_audit(*args, **kwargs):
        entered.set()
        assert finish.wait(5)
        return preview(*args, **kwargs)

    monkeypatch.setattr(app, "_preview_baseline", pause_audit)
    dialog._export.click()
    try:
        _wait_for(entered.is_set)
        if cancel:
            assert dialog._close.isEnabled()
            QTest.mouseClick(dialog._close, Qt.MouseButton.LeftButton)
            assert dialog._cancel.is_set()
            assert dialog._publish_job is not None and not dialog._publish_job.done()
        else:
            assert isinstance(store.commit(expected_revision=snapshot.revision), app.Ok)
    finally:
        finish.set()
    _wait_for(lambda: dialog._publish_job is None)
    assert out.read_bytes() == b"existing DXF"
    assert (
        "CANCELLED" if cancel else "Project changed. Review the current result again."
    ) in dialog._status.text()
    dialog.reject()


def test_verified_dxf_survives_report_failure(desktop, tmp_path):
    dialog = _open(desktop, FIXTURES / "rings.json")
    out = tmp_path / "part.dxf"
    report = tmp_path / "missing-parent" / "report.json"
    dialog._out.setText(str(out))
    dialog._report.setText(str(report))
    _wait_for(lambda: dialog._preview_job is None)
    dialog._accept_review.click()
    dialog._export.click()
    _wait_for(lambda: dialog._publish_job is None)
    assert out.is_file() and not report.exists()
    assert "DXF_PUBLISHED_REPORT_FAILED" in dialog.result_message
    assert app.raw_digest(out.read_bytes()) in dialog.result_message
    assert str(out) in dialog.result_message and str(report) in dialog.result_message
    dialog.reject()


def test_project_topology_mismatch_blocks_publication(desktop, tmp_path):
    store, snapshot = _project(tmp_path)
    settings = (
        (FIXTURES / "settings.json")
        .read_bytes()
        .replace(b'"expected_holes":null', b'"expected_holes":2')
    )
    result = store.commit(
        expected_revision=snapshot.revision, assets={"settings_path": settings}
    )
    assert isinstance(result, app.Ok)
    snapshot = result.value
    dialog = _open(
        desktop, snapshot.asset_path("rings_path"), store=store, snapshot=snapshot
    )
    assert "TOPOLOGY_MISMATCH" in dialog._status.text()
    assert not dialog._accept_review.isEnabled()
    assert not dialog._export.isEnabled()
    dialog.reject()


def test_workspace_requires_current_rings_for_project_export(desktop, tmp_path):
    window = MainWindow()
    try:
        assert not window._export_button.isEnabled()
        store, _ = _project(tmp_path)
        window._open_project(store.root)
        assert window._export_button.isEnabled()
    finally:
        window.close()
