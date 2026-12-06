"""Desktop review of a frozen CAD candidate and guarded DXF publication."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event
from typing import Literal

from PySide6.QtCore import Qt, QTimer  # type: ignore[import-not-found]
from PySide6.QtGui import QPixmap  # type: ignore[import-not-found]
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from datumtrace import app


@dataclass(frozen=True, slots=True)
class _Preview:
    rings: app.WireDocument
    settings: app.ResolvedSettings
    review: app.BaselineReview


class ExportDialog(QDialog):
    """Review measured and candidate geometry before any destination is written."""

    def __init__(
        self,
        source: Path,
        worker: app.SingleWorker,
        parent: QWidget,
        *,
        store: app.ProjectStore | None = None,
        snapshot: app.ProjectSnapshot | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Review and export DXF")
        self.resize(750, 760)
        self._source, self._worker = source, worker
        self._store, self._snapshot = store, snapshot
        self._revision = worker.revision
        self._preview: _Preview | None = None
        self._ready = False
        self._browse: list[QPushButton] = []
        self._preview_job: Future[app.JobOutcome[app.Result[_Preview]]] | None = None
        self._publish_job: Future[app.JobOutcome[tuple[app.Diagnostic, ...]]] | None = (
            None
        )
        self._cancel = Event()
        self._acknowledged: app.Digest | None = None
        self._report_requested = False
        self.result_message = ""

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self._out = self._path_field(form, "DXF path", "DXF (*.dxf)")
        self._report = self._path_field(form, "Report path (optional)", "JSON (*.json)")
        self._target = QComboBox(self)
        self._target.addItems(["CAD", "CAM"])
        form.addRow("&Target", self._target)
        self._origin = QComboBox(self)
        self._origin.addItems(["Measured lower-left", "Material centroid"])
        form.addRow("&Origin", self._origin)

        self._image = QLabel(self)
        self._image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image.setMinimumHeight(260)
        self._image.setAccessibleName(
            "Measured rings and candidate geometry in millimetres"
        )
        layout.addWidget(self._image, 1)
        layout.addWidget(
            QLabel(
                "Measured · thin lines with vertices   Candidate · thick blue line   Y ↑  X →",
                self,
            )
        )
        self._summary = QLabel(self)
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)
        self._status = QLabel(self)
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self._allow = QCheckBox("Allow unverified export with a report", self)
        self._allow.hide()
        layout.addWidget(self._allow)
        self._accept_review = QCheckBox(
            "I reviewed this measured geometry and CAD candidate", self
        )
        layout.addWidget(self._accept_review)
        row = QHBoxLayout()
        row.addStretch()
        self._close = QPushButton("Cancel", self)
        self._close.clicked.connect(self.reject)
        self._export = QPushButton("Export DXF", self)
        self._export.clicked.connect(self._publish)
        row.addWidget(self._close)
        row.addWidget(self._export)
        layout.addLayout(row)

        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll)
        self._out.textChanged.connect(self._refresh_controls)
        self._report.textChanged.connect(self._report_changed)
        self._target.currentIndexChanged.connect(self._refresh_preview)
        self._origin.currentIndexChanged.connect(self._refresh_preview)
        self._allow.toggled.connect(self._refresh_preview)
        self._accept_review.toggled.connect(self._acknowledge)
        self._refresh_preview()
        self._timer.start()

    def _path_field(self, form: QFormLayout, label: str, file_filter: str) -> QLineEdit:
        field = QLineEdit(self)
        field.setAccessibleName(label)
        button = QPushButton("Browse…", self)
        self._browse.append(button)
        button.setAccessibleName(f"Browse for {label.lower()}")
        row = QHBoxLayout()
        row.addWidget(field)
        row.addWidget(button)
        form.addRow(label, row)

        def browse() -> None:
            path, _ = QFileDialog.getSaveFileName(
                self,
                label,
                field.text() or str(self._source.parent),
                file_filter,
                options=QFileDialog.Option.DontConfirmOverwrite,
            )
            if path:
                suffix = ".dxf" if file_filter.startswith("DXF") else ".json"
                field.setText(path if Path(path).suffix else path + suffix)

        button.clicked.connect(browse)
        return field

    def _report_changed(self) -> None:
        requested = bool(self._report.text().strip())
        if self._report_requested != requested:
            self._report_requested = requested
            self._refresh_preview()

    def _refresh_preview(self, *_args: object) -> None:
        self._ready = False
        self._accept_review.setChecked(False)
        self._acknowledged = None
        self._image.clear()
        self._summary.clear()
        self._status.setText("Preparing review…")
        source = self._source
        snapshot = self._snapshot if self._store is not None else None
        old = self._preview
        allow, report = self._allow.isChecked(), self._report_requested
        target: Literal["cad", "cam"] = (
            "cad" if self._target.currentIndex() == 0 else "cam"
        )
        origin: Literal["lower_left", "centroid"] = (
            "lower_left" if self._origin.currentIndex() == 0 else "centroid"
        )

        def operation(_snapshot: object, cancelled: Event) -> app.Result[_Preview]:
            if old is not None:
                rings = old.rings
                settings = replace(old.settings, target=target, origin_mode=origin)
            elif snapshot is not None:
                project = app.load_project_review(snapshot)
                if isinstance(project, app.Failure):
                    return project
                rings, settings = project.value
            else:
                loaded = app.load_contract(app.Slot.RINGS, source)
                if isinstance(loaded, app.Failure):
                    return loaded
                rings, settings = loaded.value, app.resolve_cli_settings()
            if cancelled.is_set():
                return app.Failure((app.diagnostic("CANCELLED", "app"),))
            result = app.preview_baseline(
                rings,
                app.reconstruction_settings(settings),
                expected_holes=settings.expected_holes,
                allow_unverified=allow,
                report_requested=report,
            )
            if isinstance(result, app.Failure):
                return result
            return app.Ok(_Preview(rings, settings, result.value))

        self._preview_job = self._worker.submit_preview(
            None, operation, revision=self._revision
        )
        self._refresh_controls()

    def _current(self) -> bool:
        if self._store is None or self._snapshot is None:
            return True
        try:
            return self._store.snapshot().revision == self._snapshot.revision
        except (OSError, app.ContractError):
            return False

    def _refresh_controls(self, *_args: object) -> None:
        busy = self._publish_job is not None
        ready = self._ready and self._preview_job is None and not busy
        self._target.setEnabled(not busy and self._preview is not None)
        self._origin.setEnabled(not busy and self._preview is not None)
        self._allow.setEnabled(not busy)
        self._out.setEnabled(not busy)
        self._report.setEnabled(not busy)
        for button in self._browse:
            button.setEnabled(not busy)
        reviewable = (
            ready
            and self._preview is not None
            and not self._preview.review.publication_blocks
        )
        self._accept_review.setEnabled(reviewable)
        self._export.setEnabled(
            reviewable
            and self._acknowledged is not None
            and bool(self._out.text().strip())
        )

    def _acknowledge(self, checked: bool) -> None:
        if checked and not self._current():
            self._mark_obsolete()
            return
        self._acknowledged = (
            self._preview.review.review_sha256
            if checked and self._ready and self._preview is not None
            else None
        )
        self._refresh_controls()

    def _poll(self) -> None:
        if self._publish_job is not None and self._publish_job.done():
            future, self._publish_job = self._publish_job, None
            try:
                outcome = future.result()
                self._publication_finished(outcome)
            except Exception as error:  # noqa: BLE001 - handle worker failures in the UI.
                self._status.setText(f"Export failed: {error}")
            self._refresh_controls()
        elif self._preview_job is not None and self._preview_job.done():
            job, self._preview_job = self._preview_job, None
            try:
                outcome_preview = job.result()
                if not self._current():
                    self._mark_obsolete()
                elif not self._worker.is_current(outcome_preview.token):
                    self._status.setText(
                        "Review request is obsolete. Prepare a new review."
                    )
                elif isinstance(outcome_preview.value, app.Ok):
                    self._show_preview(outcome_preview.value.value)
                elif isinstance(outcome_preview.value, app.Failure):
                    self._status.setText(
                        self._diagnostics(outcome_preview.value.diagnostics)
                    )
            except Exception as error:  # noqa: BLE001 - handle worker failures in the UI.
                self._status.setText(f"Review failed: {error}")
            self._refresh_controls()

    @staticmethod
    def _diagnostics(items: tuple[app.Diagnostic, ...]) -> str:
        return "\n".join(
            f"{item.code}: {item.message}"
            + (f" ({item.artifact})" if item.artifact else "")
            for item in items
        )

    def _show_preview(self, preview: _Preview) -> None:
        review = preview.review
        pixmap = QPixmap()
        if not pixmap.loadFromData(review.overlay_png):
            self._status.setText("The review image could not be displayed.")
            return
        self._preview = preview
        self._ready = True
        for control, index in (
            (self._target, int(preview.settings.target == "cam")),
            (self._origin, int(preview.settings.origin_mode == "centroid")),
        ):
            control.blockSignals(True)
            control.setCurrentIndex(index)
            control.blockSignals(False)
        self._image.setPixmap(
            pixmap.scaled(
                400,
                400,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        inputs = preview.rings.as_dict()["inputs"]
        unverified = inputs["kind"] != "verified_capture"
        self._allow.setVisible(unverified)
        self._report.setAccessibleName(
            "Required report path" if unverified else "Optional report path"
        )
        holes = review.dxf.ring_count - 1
        bounds = ", ".join(f"{coordinate:.3f}" for coordinate in review.dxf.bounds_mm)
        counts = ", ".join(
            f"{count} {entity}" for entity, count in review.dxf.entity_counts
        )
        expected = preview.settings.expected_holes
        expectation = "" if expected is None else f" (expected {expected})"
        stats = None if review.geometry is None else review.geometry.stats
        fit = (
            "Measured polyline"
            if stats is None
            else (
                f"{stats.segments} segments · sampled deviation "
                f"{stats.max_deviation_mm:.3f} mm max, {stats.rms_deviation_mm:.3f} mm RMS"
            )
        )
        self._summary.setText(
            f"R2010 · mm · 1 outer · {holes} holes{expectation} · {counts}\n"
            f"CAD bounds (min X, min Y, max X, max Y): {bounds} mm\n"
            f"{fit}"
        )
        notes = (
            [self._diagnostics(review.publication_blocks)]
            if review.publication_blocks
            else []
        )
        if unverified:
            notes.append("Unverified rings require explicit opt-in and a report.")
        notes.extend(
            f"{item['code']}: {item['message']}" for item in inputs["diagnostics"]
        )
        if stats is not None and stats.fallback_ring_ids:
            ids = ", ".join(map(str, stats.fallback_ring_ids))
            notes.append(f"FIT_FALLBACK: Inspect polyline fallback on ring(s) {ids}.")
        self._status.setText(
            "\n".join(notes) or "Inspect the overlay before accepting this candidate."
        )

    def _mark_obsolete(self) -> None:
        self._ready = False
        self._preview = None
        self._image.clear()
        self._summary.clear()
        self._accept_review.setChecked(False)
        self._status.setText("Project changed. Review the current result again.")
        self._refresh_controls()

    def _publish(self) -> None:
        preview = self._preview
        if not self._export.isEnabled() or preview is None:
            return
        if not self._current():
            self._mark_obsolete()
            self._refresh_controls()
            return
        reviewed = self._acknowledged
        try:
            out = Path(self._out.text().strip()).expanduser().absolute()
            text = self._report.text().strip()
            report = Path(text).expanduser().absolute() if text else None
            paths = (out,) if report is None else (out, report)
            app.protect_export_paths(paths, source=self._source, project=self._snapshot)
            existing = tuple(path for path in paths if path.exists())
            out = out.parent.resolve() / out.name
            report = None if report is None else report.parent.resolve() / report.name
            existing = tuple(path.parent.resolve() / path.name for path in existing)
            paths = (out,) if report is None else (out, report)
        except (OSError, RuntimeError, ValueError, app.ContractError) as error:
            self._status.setText(f"Invalid export path: {error}")
            return
        if (
            existing
            and QMessageBox.question(
                self,
                "Confirm overwrite",
                "Replace the following existing files?\n"
                + "\n".join(map(str, existing)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        allow, store, snapshot, source = (
            self._allow.isChecked(),
            self._store,
            self._snapshot,
            self._source,
        )
        cancelled = self._cancel
        cancelled.clear()

        def operation(
            _snapshot: object, _worker_cancel: Event
        ) -> tuple[app.Diagnostic, ...]:
            try:
                app.protect_export_paths(paths, source=source, project=snapshot)
                data = (
                    None
                    if report is None
                    else app.build_export_report(
                        preview.rings,
                        preview.review,
                        preview.settings,
                        status="success",
                        dxf_path=out,
                    )
                )
            except app.ContractError as error:
                return (error.detail,)
            return app.publish_baseline(
                preview.rings,
                preview.review,
                settings=app.reconstruction_settings(preview.settings),
                expected_holes=preview.settings.expected_holes,
                out_path=out,
                report_path=report,
                report_data=data,
                reviewed_sha256=reviewed,
                overwrite=out in existing,
                report_overwrite=report in existing,
                allow_unverified=allow,
                cancelled=lambda: cancelled.is_set() or _worker_cancel.is_set(),
                revision_guard=(
                    store.revision_guard(snapshot.revision)
                    if store is not None and snapshot is not None
                    else None
                ),
            )

        self._published_path = out
        self._published_hash = preview.review.dxf.sha256
        self._publish_job = self._worker.submit_explicit(
            None, operation, revision=self._revision
        )
        self._status.setText("Auditing and publishing DXF…")
        self._refresh_controls()

    def _publication_finished(
        self, outcome: app.JobOutcome[tuple[app.Diagnostic, ...]]
    ) -> None:
        items = outcome.value
        if outcome.status == "obsolete" or (
            items and any(item.code == "OBSOLETE_REVISION" for item in items)
        ):
            self._mark_obsolete()
        elif items == ():
            self.result_message = f"DXF audit passed · {self._published_path} · SHA-256 {self._published_hash}"
            self.accept()
        elif items:
            message = self._diagnostics(items)
            if any(item.code == "DXF_PUBLISHED_REPORT_FAILED" for item in items):
                self.result_message = message
            self._status.setText(message)
        else:
            self._status.setText("Export cancelled before publication.")

    def reject(self) -> None:
        if self._publish_job is not None:
            self._cancel.set()
            self._status.setText(
                "Cancelling before publication, or waiting for the commit to finish…"
            )
            return
        self._timer.stop()
        super().reject()

    def accept(self) -> None:
        self._timer.stop()
        super().accept()
