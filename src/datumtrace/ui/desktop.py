"""PySide6 workspace and staged calibration wizard.

This module is deliberately imported only by ``datumtrace gui`` so command-line
users do not need Qt, a display server, or camera hardware.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from time import perf_counter
from typing import TypeVar, cast
from urllib.parse import quote
from uuid import uuid4

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer  # type: ignore[import-not-found]
from PySide6.QtGui import QImage, QPixmap  # type: ignore[import-not-found]
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)  # type: ignore[import-not-found]

from datumtrace import app
from datumtrace.project.generation import ProjectStore
from datumtrace.project.wire import Slot, encode_document, read_document
from datumtrace.ui.cad_preview import CadPreview
from datumtrace.ui.calibration_inputs import (
    BoardFields,
    ReferenceFields,
    select_definition,
)
from datumtrace.ui.calibration_settings import edit_limits, load_limits
from datumtrace.ui.camera_dialog import CameraDialog
from datumtrace.ui.export_dialog import ExportDialog
from datumtrace.ui.image_preview import ImagePreview
from datumtrace.ui.work_area_editor import WorkAreaEditor

T = TypeVar("T")


def _button_row(*buttons: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    for button in buttons:
        row.addWidget(button)
    return row


def _path_field(
    parent: QWidget, title: str, *, directory: bool = False
) -> tuple[QLineEdit, QPushButton]:
    field = QLineEdit(parent)
    field.setPlaceholderText(title)
    browse = QPushButton("Browse…", parent)

    def choose() -> None:
        value = (
            QFileDialog.getExistingDirectory(parent, title)
            if directory
            else QFileDialog.getOpenFileName(parent, title)[0]
        )
        if value:
            field.setText(value)

    browse.clicked.connect(choose)
    return field, browse


class CalibrationWizard(QDialog):
    """Guided calibration using the application facade."""

    _WORK_AREA_STAGE = 4
    _REFERENCE_STAGE = 5

    stage_names = (
        "Camera and setup",
        "Board views",
        "Intrinsics review",
        "Plane mapping",
        "Work Area",
        "Reference verification",
    )

    def __init__(
        self,
        store: ProjectStore,
        worker: app.SingleWorker,
        revision: int,
        parent: QWidget | None = None,
        *,
        camera_device: Path | None = None,
        camera_size: tuple[int, int] | None = None,
        live_camera: app.LiveCamera | None = None,
        preferences: QSettings | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("DatumTrace calibration")
        self.resize(1120 if live_camera is not None else 900, 700)
        self._worker = worker
        self._store = store
        self._board_preferences = preferences
        self._fit_limits = load_limits(preferences)
        self._board_key = f"calibration_boards/{quote(str(store.root), safe='')}"
        self._revision = revision
        self._stage = 0
        self._camera_device = camera_device
        self._camera_size = camera_size
        self._camera: app.Camera | None = None
        self._live_camera = live_camera
        self._session_at_start = (
            live_camera.session_id if live_camera is not None else None
        )
        self._capture_dir = store.root / "calibration-captures" / uuid4().hex
        self._intrinsics_checkpoint = (
            self._capture_dir.parent / "resume-intrinsics.json"
        )
        self._plane_checkpoint = self._capture_dir.parent / "resume-plane.json"
        self._capture_setup: app.Camera | None = None
        self._training_captures: list[Path] = []
        self._holdout_captures: list[Path] = []
        self._live_reference_path: Path | None = None
        self._live_reference_hash: app.Digest | None = None
        self.verified_live_session: str | None = None
        self._verified_reference: app.WireDocument | None = None
        self._work_area: app.WorkArea | None = None
        self._profile: app.WireDocument | None = None
        self._last_fit_log: Path | None = None
        self._verified_profile: app.WireDocument | None = None
        self._future: Future[app.JobOutcome[object]] | None = None
        self._active_cancel: Event | None = None
        self._on_success: Callable[[object], None] = lambda _value: None
        self._pages = QStackedWidget(self)
        self._stage_label = QLabel(self)
        self._status = QLabel(self)
        self._status.setWordWrap(True)
        self._status.setMinimumHeight(48)
        self._back = QPushButton("Back", self)
        self._next = QPushButton("Next", self)
        self._cancel = QPushButton("Cancel", self)
        self._save = QPushButton("Save verified profile…", self)
        self._advanced_limits = QPushButton("Advanced limits…", self)
        self._advanced_limits.clicked.connect(self._edit_limits)
        self._save.setEnabled(False)
        self._back.clicked.connect(self._previous)
        self._next.clicked.connect(self._advance)
        self._cancel.clicked.connect(self.reject)
        self._save.clicked.connect(self._save_profile)
        self._next.setText("Verify reference")

        self._build_setup_page()
        self._build_board_page()
        self._restore_board_definition()
        self._build_intrinsics_page()
        self._build_plane_page()
        self._build_work_area_page()
        self._build_reference_page()
        layout = QVBoxLayout(self)
        layout.addWidget(self._stage_label)
        views = QHBoxLayout()
        views.addWidget(self._pages, 3)
        self._live_preview = ImagePreview("Waiting for the live camera…", self)
        self._live_preview.setMinimumSize(310, 220)
        views.addWidget(self._live_preview, 2)
        layout.addLayout(views, 1)
        layout.addWidget(self._status)
        layout.addLayout(
            _button_row(
                self._back, self._next, self._cancel, self._save, self._advanced_limits
            )
        )
        self._poll = QTimer(self)
        self._poll.setInterval(50)
        self._poll.timeout.connect(self._poll_job)
        self._show_stage()
        if camera_device is not None:
            self._read_camera_setup()
        else:
            self._status.setText(
                "Start a camera in Setup → Camera settings, or import a diagnostics report for offline calibration."
            )

    def _page(self, heading: str, description: str) -> tuple[QWidget, QFormLayout]:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        title = QLabel(f"<h2>{heading}</h2><p>{description}</p>", page)
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setWordWrap(True)
        layout.addWidget(title)
        form = QFormLayout()
        layout.addLayout(form)
        layout.addStretch(1)
        self._pages.addWidget(page)
        return page, form

    def _add_path(
        self, form: QFormLayout, label: str, *, directory: bool = False
    ) -> QLineEdit:
        field, browse = _path_field(self, label, directory=directory)
        form.addRow(label, field)
        form.addRow("", browse)
        return field

    def _build_setup_page(self) -> None:
        _, form = self._page(
            "1 · Camera and setup",
            "Use the same camera and resolution for all calibration photos. Confirm essential controls are fixed if a readback is unavailable.",
        )
        self._read_setup_button = QPushButton("Read camera again", self)
        self._read_setup_button.clicked.connect(self._read_camera_setup)
        self._import_setup_button = QPushButton("Import diagnostics report…", self)
        self._import_setup_button.clicked.connect(self._import_camera_setup)
        form.addRow(
            "Camera", _button_row(self._read_setup_button, self._import_setup_button)
        )
        self._fixed_controls = QCheckBox(
            "I confirmed essential unreadable controls are fixed", self
        )
        form.addRow("Fixed controls", self._fixed_controls)
        self._setup_summary = QLabel("Readbacks have not been loaded.", self)
        self._setup_summary.setWordWrap(True)
        form.addRow("Effective readbacks", self._setup_summary)

    def _build_board_page(self) -> None:
        _, form = self._page(
            "2 · Board views",
            "Enter the printed board details and your measurements. Capture at least 25 training views and five separate hold-out views. Move and tilt the board across the frame while keeping the camera fixed.",
        )
        self._board_fields = BoardFields(self)
        self._board_fields.import_button.clicked.connect(
            lambda: self._import_definition(
                self._board_fields, app.Slot.BOARD, "Import board definition"
            )
        )
        form.addRow(self._board_fields)
        self._capture_training = QPushButton(self)
        self._capture_holdout = QPushButton(self)
        self._capture_training.clicked.connect(
            lambda: self._capture_calibration_view("training")
        )
        self._capture_holdout.clicked.connect(
            lambda: self._capture_calibration_view("holdout")
        )
        self._undo_training = QPushButton("Remove last", self)
        self._undo_holdout = QPushButton("Remove last", self)
        self._undo_training.clicked.connect(
            lambda: self._remove_board_view(self._training_captures)
        )
        self._undo_holdout.clicked.connect(
            lambda: self._remove_board_view(self._holdout_captures)
        )
        form.addRow(
            "Training views", _button_row(self._capture_training, self._undo_training)
        )
        form.addRow(
            "Hold-out views", _button_row(self._capture_holdout, self._undo_holdout)
        )
        offline = QWidget(self)
        offline_form = QFormLayout(offline)
        self._training_path = self._add_path(
            offline_form, "Training images folder", directory=True
        )
        self._holdout_path = self._add_path(
            offline_form, "Hold-out images folder", directory=True
        )
        self._use_saved_views = QPushButton("Use existing image folders", self)
        self._use_saved_views.setCheckable(True)
        self._use_saved_views.toggled.connect(offline.setVisible)
        self._use_saved_views.setChecked(self._live_camera is None)
        self._use_saved_views.toggled.connect(self._show_stage)
        offline.setVisible(self._use_saved_views.isChecked())
        form.addRow(self._use_saved_views)
        form.addRow(offline)
        self._reuse_intrinsics_button = QPushButton("Reuse saved intrinsics", self)
        self._reuse_intrinsics_button.clicked.connect(self._reuse_intrinsics)
        form.addRow(self._reuse_intrinsics_button)
        self._board_log_button = self._add_fit_log_button(form)

    def _build_intrinsics_page(self) -> None:
        _, form = self._page(
            "3 · Intrinsics review",
            "Review the fit and independent hold-out evidence. A failed gate returns to board-view collection and does not produce a saveable profile.",
        )
        self._intrinsics_summary = QLabel("Intrinsics have not been fitted.", self)
        self._intrinsics_summary.setWordWrap(True)
        form.addRow("Fit and gates", self._intrinsics_summary)
        self._review_log_button = self._add_fit_log_button(form)

    def _add_fit_log_button(self, form: QFormLayout) -> QPushButton:
        button = QPushButton("View fit log…", self)
        button.clicked.connect(self._view_fit_log)
        form.addRow(button)
        return button

    def _view_fit_log(self) -> None:
        path = self._last_fit_log
        if path is None:
            return
        try:
            contents = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            QMessageBox.warning(
                self, "Intrinsics fit log", f"Could not read the fit log. {error}"
            )
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Intrinsics fit log")
        dialog.resize(800, 560)
        layout = QVBoxLayout(dialog)
        location = QLabel(str(path), dialog)
        location.setTextFormat(Qt.TextFormat.PlainText)
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        location.setWordWrap(True)
        layout.addWidget(location)
        details = QPlainTextEdit(contents, dialog)
        details.setReadOnly(True)
        layout.addWidget(details)
        close = QPushButton("Close", dialog)
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def _build_plane_page(self) -> None:
        _, form = self._page(
            "4 · Plane mapping",
            "Choose an original board image and record the measured board-plane offset and pose identity. A changed or unknown physical setup must be recorded before this stage can qualify.",
        )
        self._plane_image = self._add_path(form, "Plane board image")
        self._capture_plane = QPushButton("Capture plane board", self)
        self._capture_plane.clicked.connect(
            lambda: self._capture_calibration_view("plane")
        )
        form.addRow(self._capture_plane)
        self._reuse_plane_button = QPushButton("Reuse saved plane mapping", self)
        self._reuse_plane_button.clicked.connect(self._reuse_plane)
        form.addRow(self._reuse_plane_button)
        self._pose_id = QLineEdit(self)
        self._pose_id.setPlaceholderText("Stable setup pose identity")
        self._offset = QLineEdit("0", self)
        self._offset.setPlaceholderText("Measured signed offset in mm")
        form.addRow("Pose ID", self._pose_id)
        form.addRow("Board-plane offset (mm)", self._offset)
        self._plane_summary = QLabel("Plane mapping has not been fitted.", self)
        self._plane_summary.setWordWrap(True)
        form.addRow("Fit and hold-out evidence", self._plane_summary)

    def _build_work_area_page(self) -> None:
        _, form = self._page(
            "5 · Work Area",
            "Remove the board and capture the clear backlight, or choose an image from this setup. Select the usable area inside the dark frame.",
        )
        self._work_area_image = self._add_path(form, "Backlight image")
        self._capture_work_area = QPushButton("Capture backlight", self)
        self._capture_work_area.clicked.connect(
            lambda: self._capture_calibration_view("work-area")
        )
        form.addRow(self._capture_work_area)
        self._edit_work_area_button = QPushButton("Set Work Area…", self)
        self._edit_work_area_button.clicked.connect(self._edit_calibration_work_area)
        form.addRow(self._edit_work_area_button)
        self._work_area_summary = QLabel("Work Area has not been selected.", self)
        self._work_area_summary.setWordWrap(True)
        form.addRow("Selection", self._work_area_summary)

    def _build_reference_page(self) -> None:
        _, form = self._page(
            "6 · Reference verification",
            "Place the independently measured rectangle inside the Work Area and capture it. Rounded corners are allowed when all four sides have straight sections.",
        )
        self._reference_image = self._add_path(form, "Reference image")
        self._capture_reference = QPushButton("Capture reference", self)
        self._capture_reference.clicked.connect(
            lambda: self._capture_calibration_view("reference")
        )
        form.addRow(self._capture_reference)
        self._reference_fields = ReferenceFields(self)
        self._reference_fields.import_button.clicked.connect(
            lambda: self._import_definition(
                self._reference_fields,
                app.Slot.REFERENCE,
                "Import reference definition",
            )
        )
        form.addRow(self._reference_fields)
        self._session_id = QLineEdit(self)
        self._session_id.setPlaceholderText("Current verified capture session ID")
        form.addRow("Session ID", self._session_id)
        self._reference_testing = QCheckBox(
            f"Use ±{app.WORKFLOW_REFERENCE_LIMIT_MM:.2f} mm for workflow testing",
            self,
        )
        self._reference_testing.setChecked(True)
        self._reference_testing.setToolTip(
            f"Clear this to verify using the ±{app.REFERENCE_LIMIT_MM:.2f} mm qualification limit."
        )
        form.addRow(self._reference_testing)
        self._reference_summary = QLabel("Reference has not been measured.", self)
        self._reference_summary.setWordWrap(True)
        form.addRow("Result", self._reference_summary)

    def _show_stage(self) -> None:
        self._pages.setCurrentIndex(self._stage)
        self._stage_label.setText(
            f"<b>Stage {self._stage + 1} of {len(self.stage_names)} · {self.stage_names[self._stage]}</b>"
        )
        self._back.setEnabled(self._stage > 0 and self._future is None)
        self._next.setVisible(
            self._stage < self._REFERENCE_STAGE or self._verified_profile is None
        )
        self._next.setText(
            "Continue"
            if self._stage in {0, 2, self._WORK_AREA_STAGE}
            else "Fit intrinsics"
            if self._stage == 1
            else "Fit plane mapping"
            if self._stage == 3
            else "Verify reference"
        )
        self._save.setVisible(self._stage == self._REFERENCE_STAGE)
        self._save.setEnabled(
            self._verified_profile is not None and self._future is None
        )
        self._next.setEnabled(self._future is None and self._verified_profile is None)
        self._read_setup_button.setEnabled(
            self._camera_device is not None and self._future is None
        )
        self._import_setup_button.setEnabled(self._future is None)
        live = self._live_camera is not None
        idle = self._future is None
        self._advanced_limits.setVisible(self._stage < self._WORK_AREA_STAGE)
        self._advanced_limits.setEnabled(idle)
        self._reuse_intrinsics_button.setEnabled(
            idle and self._intrinsics_checkpoint.is_file()
        )
        self._board_log_button.setEnabled(idle and self._last_fit_log is not None)
        self._review_log_button.setEnabled(idle and self._last_fit_log is not None)
        collect = live and idle and not self._use_saved_views.isChecked()
        self._live_preview.setVisible(
            live and self._stage in {1, 3, self._WORK_AREA_STAGE, self._REFERENCE_STAGE}
        )
        self._capture_training.setText(
            f"Capture training ({len(self._training_captures)}/25)"
        )
        self._capture_holdout.setText(
            f"Capture hold-out ({len(self._holdout_captures)}/5)"
        )
        self._capture_training.setEnabled(collect)
        self._capture_holdout.setEnabled(collect and len(self._holdout_captures) < 5)
        self._undo_training.setEnabled(collect and bool(self._training_captures))
        self._undo_holdout.setEnabled(collect and bool(self._holdout_captures))
        self._capture_plane.setEnabled(live and idle)
        self._reuse_plane_button.setEnabled(idle and self._plane_checkpoint.is_file())
        self._capture_work_area.setEnabled(live and idle)
        self._edit_work_area_button.setEnabled(idle)
        self._capture_reference.setEnabled(
            live and idle and self._verified_profile is None
        )
        self._board_fields.setEnabled(idle)
        self._reference_fields.setEnabled(idle and self._verified_profile is None)
        self._reference_testing.setEnabled(idle and self._verified_profile is None)

    def show_live_preview(self, image: QPixmap) -> None:
        if self._live_preview.isVisible():
            self._live_preview.show_image(image)

    def _import_definition(
        self, fields: BoardFields | ReferenceFields, slot: app.Slot, title: str
    ) -> None:
        result = select_definition(self, slot, title)
        if isinstance(result, app.Ok):
            fields.populate(result.value)
            if slot is app.Slot.BOARD:
                self._remember_board_definition(result.value)
            self._status.setText(
                "Definition loaded. Check the measurements before continuing."
            )
        elif isinstance(result, app.Failure):
            self._show_failure(result)

    def _show_failure(self, failure: app.Failure) -> None:
        self._status.setText(" · ".join(item.message for item in failure.diagnostics))

    def _restore_board_definition(self) -> None:
        if self._board_preferences is not None:
            saved = str(self._board_preferences.value(self._board_key, ""))
            if saved:
                result = app.decode_contract(app.Slot.BOARD, saved.encode("utf-8"))
                if isinstance(result, app.Ok):
                    self._board_fields.populate(result.value)
                    return
        path = self._store.snapshot().asset_path("profile_path")
        if path is not None:
            profile = app.load_contract(app.Slot.CALIBRATION, path)
            if isinstance(profile, app.Ok):
                saved_board = app.encode_contract(
                    app.Slot.BOARD, {"schema": 1, **profile.value.as_dict()["board"]}
                )
                if isinstance(saved_board, app.Ok):
                    self._board_fields.populate(saved_board.value)

    def _remember_board_definition(self, document: app.WireDocument) -> None:
        if self._board_preferences is not None:
            self._board_preferences.setValue(
                self._board_key, document.data.decode("utf-8")
            )

    def _remove_board_view(self, files: list[Path]) -> None:
        if files:
            files.pop()
            self._status.setText(
                "View removed from this fit. Its original image is preserved."
            )
            self._show_stage()

    def _capture_calibration_view(self, role: str) -> None:
        live, setup = self._live_camera, self._camera
        if live is None or setup is None or self._future is not None:
            return
        if live.session_id != self._session_at_start or (
            self._capture_setup is not None and self._capture_setup != setup
        ):
            self._status.setText(
                "Camera session changed. Restart the wizard to collect new calibration views."
            )
            return
        destination = self._capture_dir / role / f"{uuid4().hex}.png"

        def finish(result: app.Result[app.SourceCapture]) -> None:
            if isinstance(result, app.Failure):
                self._show_failure(result)
                return
            self._capture_setup = setup
            if role == "training":
                self._training_captures.append(destination)
                self._status.setText(
                    "Training view saved. Move or tilt the board before the next capture."
                )
            elif role == "holdout":
                self._holdout_captures.append(destination)
                self._status.setText(
                    "Hold-out view saved separately from the training set."
                )
            elif role == "plane":
                self._plane_image.setText(str(destination))
                self._status.setText(
                    "Plane board image saved. Enter the measured offset and fit the plane."
                )
            elif role == "work-area":
                self._work_area_image.setText(str(destination))
                self._status.setText(
                    "Backlight image saved. Select the Work Area to continue."
                )
            else:
                self._live_reference_path = destination
                self._live_reference_hash = result.value.frame.image_sha256
                self._reference_image.setText(str(destination))
                self._session_id.setText(live.session_id)
                self._status.setText(
                    "Reference image saved. Verify it against the independent measurements."
                )

        self._submit(
            lambda _snapshot, _cancelled: app.capture_calibration_image(
                live, setup, destination
            ),
            finish,
        )

    def _previous(self) -> None:
        if self._stage:
            if self._stage == self._REFERENCE_STAGE:
                self._verified_profile = None
                self._verified_reference = None
                self.verified_live_session = None
            self._stage -= 1
            self._show_stage()

    def _advance(self) -> None:
        if self._stage == 0:
            if not self._load_setup():
                return
        elif self._stage == 1:
            self._run_intrinsics()
            return
        elif self._stage == 3:
            self._run_plane()
            return
        elif self._stage == self._WORK_AREA_STAGE:
            if self._work_area is None:
                self._edit_calibration_work_area(advance_after_apply=True)
                return
            self._status.setText(
                "Place the measured reference inside the Work Area and capture it."
            )
        elif self._stage == self._REFERENCE_STAGE:
            self._run_reference()
            return
        elif self._stage == 2 and self._profile is None:
            self._status.setText("Run the board-view calibration first.")
            return
        self._stage += 1
        self._show_stage()

    def _load_setup(self) -> bool:
        if self._camera is None:
            self._status.setText(
                "Read the camera settings or import a diagnostics report before continuing."
            )
            return False
        control_readbacks = asdict(self._camera.controls)
        readbacks = ", ".join(
            f"{name.replace('_', ' ')}: {value if value is not None else 'Unavailable'}"
            for name, value in control_readbacks.items()
        )
        self._setup_summary.setText(readbacks)
        automatic = [
            name.removesuffix("_auto").replace("_", " ")
            for name, value in control_readbacks.items()
            if name.endswith("_auto") and value is True
        ]
        if automatic:
            self._status.setText(
                f"Automatic controls are enabled ({', '.join(automatic)}). "
                "Set them to manual, then read the camera again before collecting board views."
            )
            return False
        if (
            any(value is None for value in control_readbacks.values())
            and not self._fixed_controls.isChecked()
        ):
            self._status.setText(
                "Confirm fixed operation for essential controls with unavailable readbacks."
            )
            return False
        self._status.setText(
            f"Setup loaded: {self._camera.source_id} · {self._camera.image_size[0]} × {self._camera.image_size[1]} px"
        )
        return True

    def _read_camera_setup(self) -> None:
        device, size = self._camera_device, self._camera_size
        if device is None or self._future is not None:
            return
        self._camera = None
        self._fixed_controls.setChecked(False)
        self._setup_summary.setText("Reading camera settings…")

        def finish(result: app.Result[app.CameraDiagnostics]) -> None:
            if isinstance(result, app.Failure):
                self._setup_summary.setText("Readbacks unavailable.")
                self._status.setText(
                    " ".join(item.message for item in result.diagnostics)
                    + " Stop any live preview and check the selected camera before retrying."
                )
                return
            data = result.value
            self._camera = app.Camera(
                data.device, data.image_size, data.camera_controls, "same_k_bilinear_v1"
            )
            self._load_setup()

        live = self._live_camera
        if live is not None:
            self._submit(
                lambda _snapshot, _cancelled: app.contract_result(live.setup), finish
            )
        else:
            self._submit(
                lambda _snapshot, _cancelled: app.diagnose_camera(
                    device, requested_size=size, clock=lambda: datetime.now(UTC)
                ),
                finish,
            )

    def _import_camera_setup(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import camera diagnostics", "", "JSON (*.json)"
        )
        if not path:
            return
        self._camera = None
        self._fixed_controls.setChecked(False)
        result = app.load_camera_diagnostics(Path(path))
        if isinstance(result, app.Failure):
            self._setup_summary.setText("Readbacks unavailable.")
            self._status.setText(" ".join(item.message for item in result.diagnostics))
            return
        self._camera = result.value
        self._load_setup()

    def _image_paths(self, directory: QLineEdit) -> tuple[Path, ...]:
        extensions = {
            ".bmp",
            ".jpeg",
            ".jpg",
            ".pbm",
            ".pgm",
            ".png",
            ".ppm",
            ".tif",
            ".tiff",
            ".webp",
        }
        return tuple(
            sorted(
                path
                for path in Path(directory.text()).iterdir()
                if path.suffix.lower() in extensions
            )
        )

    def _submit(
        self, operation: Callable[[object, Event], T], on_success: Callable[[T], None]
    ) -> None:
        if self._future is not None:
            return
        self._status.setText("Working… calibration jobs run off the UI thread.")
        cancel_event = Event()
        self._active_cancel = cancel_event
        self._future = cast(
            Future[app.JobOutcome[object]],
            self._worker.submit_explicit(
                None,
                operation,
                revision=self._revision,
                cancel_event=cancel_event,
            ),
        )
        self._on_success = cast(Callable[[object], None], on_success)
        self._show_stage()
        self._poll.start()

    def _poll_job(self) -> None:
        future = self._future
        if future is None or not future.done():
            return
        self._poll.stop()
        self._future = None
        self._active_cancel = None
        try:
            outcome = future.result()
            if outcome.status != "completed" or outcome.value is None:
                self._status.setText(
                    "Calibration job was cancelled or its project revision became obsolete."
                )
            else:
                self._on_success(outcome.value)
        except Exception as error:  # noqa: BLE001 - display unexpected worker failures.
            self._status.setText(f"Calibration failed: {error}")
        self._show_stage()

    def reject(self) -> None:
        if self._active_cancel is not None:
            self._active_cancel.set()
        board = self._board_fields.document()
        if isinstance(board, app.Ok):
            self._remember_board_definition(board.value)
        super().reject()

    def _reuse_intrinsics(self) -> None:
        camera = self._camera
        if camera is None or not self._load_setup():
            return

        def complete(result: app.Result[app.WireDocument]) -> None:
            if isinstance(result, app.Failure):
                self._show_failure(result)
                return
            board = app.encode_contract(app.Slot.BOARD, result.value.as_dict()["board"])
            if isinstance(board, app.Failure):
                self._show_failure(board)
                return
            self._board_fields.populate(board.value)
            self._remember_board_definition(board.value)
            self._last_fit_log = None
            self._review_intrinsics(result.value, "Saved intrinsics loaded.")

        self._submit(
            lambda _snapshot, _cancelled: app.load_intrinsics_checkpoint(
                self._intrinsics_checkpoint, camera=camera
            ),
            complete,
        )

    def _review_intrinsics(self, profile: app.WireDocument, status: str) -> None:
        self._profile = profile
        fit = profile.as_dict()["intrinsics"]
        self._intrinsics_summary.setText(
            "Passed · 25 accepted training views · 5 independent hold-out views · "
            "9/9 training coverage cells · "
            f"training RMS {fit['training_rms_px']:.3f} px · "
            f"hold-out RMS {fit['holdout_rms_px']:.3f} px · "
            f"excluded views {len(fit['excluded_sha256'])} · profile {profile.digest}"
        )
        self._status.setText(status)
        self._stage = 2
        self._show_stage()

    def _edit_limits(self) -> None:
        self._fit_limits = edit_limits(self, self._fit_limits, self._board_preferences)

    def _run_intrinsics(self) -> None:
        camera = self._camera
        if camera is None:
            self._status.setText(
                "Return to Camera and setup and read the camera settings."
            )
            return
        fixed_controls_confirmed = self._fixed_controls.isChecked()
        board_doc = self._board_fields.document()
        if isinstance(board_doc, app.Failure):
            self._show_failure(board_doc)
            return
        self._remember_board_definition(board_doc.value)
        board_values = board_doc.value.as_dict()
        board_values.pop("schema")
        board = app.Board(**board_values)
        try:
            if self._use_saved_views.isChecked():
                if (
                    not self._training_path.text().strip()
                    or not self._holdout_path.text().strip()
                ):
                    raise ValueError("Choose the training and hold-out image folders.")
                training_paths = self._image_paths(self._training_path)
                holdout_paths = self._image_paths(self._holdout_path)
            else:
                if self._capture_setup is not None and self._capture_setup != camera:
                    raise ValueError(
                        "Camera settings changed since these board views. Restart the wizard."
                    )
                training_paths = tuple(self._training_captures)
                holdout_paths = tuple(self._holdout_captures)
            if len(training_paths) < 25 or len(holdout_paths) != 5:
                raise ValueError(
                    f"Need at least 25 training views and exactly 5 hold-out views. Selected {len(training_paths)} training and {len(holdout_paths)} hold-out."
                )
        except (OSError, ValueError) as error:
            self._status.setText(f"Board views are incomplete: {error}")
            return

        log_path = self._capture_dir / "fit-logs" / f"intrinsics-{uuid4().hex}.json"
        limits = self._fit_limits[0]

        def operation(_snapshot: object, cancelled: Event) -> app.IntrinsicsAttempt:
            return app.run_intrinsics_attempt(
                training_paths,
                holdout_paths,
                board,
                camera=camera,
                fixed_controls_confirmed=fixed_controls_confirmed,
                log_path=log_path,
                checkpoint_path=self._intrinsics_checkpoint,
                cancel=cancelled.is_set,
                limits=limits,
            )

        def complete(attempt: app.IntrinsicsAttempt) -> None:
            fit = attempt.result
            self._last_fit_log = attempt.log_path
            log_status = (
                f" Could not save the fit log. {attempt.log_error.message}"
                if attempt.log_error is not None
                else ""
            )
            if fit.status != "success" or fit.profile is None:
                reasons = " ".join(d.message for d in fit.diagnostics)
                self._intrinsics_summary.setText(
                    f"Failed: {reasons or 'intrinsics gates not met'}"
                )
                self._status.setText(
                    f"Intrinsics fit failed. {reasons or 'Check the board definition and replace unsuitable images.'}"
                    f"{log_status}"
                )
                return
            checkpoint_status = (
                f" Could not save intrinsics for reuse. {attempt.checkpoint_error.message}"
                if attempt.checkpoint_error is not None
                else ""
            )
            self._review_intrinsics(
                fit.profile,
                f"Intrinsics are ready for plane mapping.{log_status}{checkpoint_status}",
            )

        self._submit(operation, complete)

    def _read_frame(self, path: Path, *, source_id: str | None = None) -> app.Frame:
        if source_id is None and self._profile is not None:
            source_id = self._profile.as_dict()["camera"]["source_id"]
        elif source_id is None and self._camera is not None:
            source_id = self._camera.source_id
        if source_id is None:
            raise ValueError("Load camera setup before selecting captures.")
        result = app.read_frame(path, source_id=source_id)
        if isinstance(result, app.Failure):
            raise ValueError("Could not read image: " + str(path))  # noqa: TRY004
        return result.value

    def _reuse_plane(self) -> None:
        profile = self._profile
        if profile is None:
            self._status.setText("Complete the intrinsics review first.")
            return
        if (
            QMessageBox.question(
                self,
                "Reuse plane mapping",
                "Have the camera mount and work surface stayed fixed since this plane mapping?",
                defaultButton=QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def complete(result: app.Result[app.WireDocument]) -> None:
            if isinstance(result, app.Failure):
                self._show_failure(result)
                return
            plane = result.value.as_dict()["plane"]
            self._pose_id.setText(plane["pose_id"])
            self._offset.setText(str(plane["board_plane_offset_mm"]))
            self._review_plane(
                result.value,
                "Saved plane mapping loaded. Set or confirm the Work Area.",
            )

        self._submit(
            lambda _snapshot, _cancelled: app.load_plane_checkpoint(
                self._plane_checkpoint, current_profile=profile
            ),
            complete,
        )

    def _review_plane(self, profile: app.WireDocument, status: str) -> None:
        self._profile = profile
        plane = profile.as_dict()["plane"]
        residuals = plane["holdout_errors_mm"]
        rms = (sum(value * value for value in residuals) / len(residuals)) ** 0.5
        self._plane_summary.setText(
            f"Passed · {len(plane['training_ids'])} training corners · "
            f"{len(plane['inlier_ids'])} inliers · {len(plane['holdout_ids'])} withheld corners · "
            f"hold-out RMS {rms:.4f} mm · max {max(residuals):.4f} mm · "
            f"{len(plane['hull_mm'])}-vertex validated hull"
        )
        try:
            area = self._work_area or self._saved_work_area()
        except ValueError:
            area = None
        self._work_area = (
            area if area is not None and self._area_matches(area, profile) else None
        )
        self._show_work_area_selection()
        self._status.setText(status)
        self._stage = self._WORK_AREA_STAGE
        self._show_stage()

    def _run_plane(self) -> None:
        if self._profile is None:
            self._status.setText("Complete the intrinsics review first.")
            return
        try:
            image = self._read_frame(Path(self._plane_image.text()))
            setup = app.PlaneSetup(
                self._pose_id.text().strip(), float(self._offset.text())
            )
            if not setup.pose_id:
                raise ValueError("Pose ID cannot be empty.")
        except (OSError, ValueError) as error:
            self._status.setText(f"Plane mapping inputs are incomplete: {error}")
            return
        profile = self._profile
        limits = self._fit_limits[1]

        def operation(
            _snapshot: object, cancelled: Event
        ) -> tuple[app.CalibrationResult, app.Diagnostic | None]:
            fit = app.calibrate_plane(
                image, profile, setup, cancel=cancelled.is_set, limits=limits
            )
            if (
                fit.status == "success"
                and fit.profile is not None
                and not cancelled.is_set()
            ):
                return fit, app.save_plane_checkpoint(
                    self._plane_checkpoint, fit.profile
                )
            return fit, None

        def complete(
            result: tuple[app.CalibrationResult, app.Diagnostic | None],
        ) -> None:
            fit, checkpoint_error = result
            plane = fit.profile.as_dict()["plane"] if fit.profile is not None else None
            counts = (
                f"{len(plane['training_ids'])} training corners · "
                f"{len(plane['inlier_ids'])} inliers · "
                f"{len(plane['holdout_ids'])} withheld corners"
                if plane is not None
                else "No fit evidence available"
            )
            if fit.status != "success" or fit.profile is None or plane is None:
                details = " ".join(d.message for d in fit.diagnostics)
                self._plane_summary.setText(f"Failed · {counts}")
                self._status.setText(
                    f"Plane mapping failed: {details or 'mapping gates not met'}"
                )
                return
            status = "Plane mapping passed. Set or confirm the Work Area."
            if checkpoint_error is not None:
                status += f" Could not save it for reuse. {checkpoint_error.message}"
            self._review_plane(fit.profile, status)

        self._submit(operation, complete)

    def _saved_work_area(self) -> app.WorkArea | None:
        path = self._store.snapshot().asset_path("work_area_path")
        if path is None:
            return None
        loaded = app.load_contract(app.Slot.WORK_AREA, path)
        if isinstance(loaded, app.Failure):
            raise app.ContractError(loaded.diagnostics[0])
        return app.WorkArea.from_document(loaded.value)

    def _area_matches(self, area: app.WorkArea, profile: app.WireDocument) -> bool:
        values = profile.as_dict()
        mapping = values["plane"]
        return (
            mapping is not None
            and area.image_size == tuple(values["camera"]["image_size"])
            and area.imaging_signature == app.imaging_signature(profile)
            and area.pose_id == mapping["pose_id"]
        )

    def _show_work_area_selection(self) -> None:
        area = self._work_area
        self._work_area_summary.setText(
            "Work Area has not been confirmed."
            if area is None
            else f"{'Work Area' if area.enabled else 'Full image'} confirmed · {area.boundary_margin_px} px safety margin."
        )

    def _edit_calibration_work_area(self, *, advance_after_apply: bool = False) -> None:
        profile = self._profile
        if profile is None or profile.as_dict()["plane"] is None:
            self._status.setText("Complete plane mapping before setting the Work Area.")
            return
        try:
            path = self._work_area_image.text().strip()
            if not path:
                raise ValueError("Capture the backlight or choose its image first.")
            frame = self._read_frame(Path(path))
            binding = (
                app.imaging_signature(profile),
                profile.as_dict()["plane"]["pose_id"],
            )
        except (OSError, ValueError) as error:
            self._status.setText(str(error))
            return
        try:
            area = self._work_area or self._saved_work_area()
        except ValueError:
            area = None
        if area is not None and (
            area.image_size != frame.image_size
            or (
                area.imaging_signature is not None
                and (area.imaging_signature, area.pose_id) != binding
            )
        ):
            area = None

        def complete(result: app.Result[app.UndistortedPreview]) -> None:
            if isinstance(result, app.Failure):
                self._show_failure(result)
                return
            width, height = frame.image_size
            pixels = result.value.gray8.tobytes()
            image = QImage(
                pixels, width, height, width, QImage.Format.Format_Grayscale8
            ).copy()
            editor = WorkAreaEditor(
                image,
                area,
                binding=binding,
                image_is_undistorted=True,
                bind_on_apply=True,
                parent=self,
            )
            if editor.exec() != QDialog.DialogCode.Accepted or editor.work_area is None:
                self._status.setText("Work Area unchanged.")
                return
            self._work_area = editor.work_area
            self._show_work_area_selection()
            if advance_after_apply:
                self._advance()
            else:
                self._status.setText(
                    "Work Area confirmed. Continue to reference verification."
                )

        self._submit(
            lambda _snapshot, _cancelled: app.undistorted_preview(frame, profile),
            complete,
        )

    def _run_reference(self) -> None:
        if self._profile is None:
            self._status.setText("Complete plane mapping first.")
            return
        reference = self._reference_fields.document()
        if isinstance(reference, app.Failure):
            self._show_failure(reference)
            return
        try:
            values = reference.value.as_dict()
            values.pop("schema")
            declared = app.Reference(**values)
            path = Path(self._reference_image.text())
            frame = self._read_frame(path)
            mapping = self._profile.as_dict()["plane"]
            if mapping is None or mapping["status"] != "passed":
                raise ValueError("Complete plane mapping first.")
            session_id = self._session_id.text().strip()
            if not session_id:
                raise ValueError("Session ID cannot be empty.")
            live = self._live_camera
            captured_live = (
                live is not None
                and live.session_id == self._session_at_start == session_id
                and path == self._live_reference_path
                and frame.image_sha256 == self._live_reference_hash
            )
            if live is not None and session_id == live.session_id and not captured_live:
                raise ValueError(
                    "Use Capture reference to verify the current live session."
                )
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            self._status.setText(f"Reference inputs are incomplete: {error}")
            return
        profile = self._profile
        area = self._work_area
        if area is None or not self._area_matches(area, profile):
            self._stage = self._WORK_AREA_STAGE
            self._status.setText(
                "Confirm the Work Area before verifying the reference."
            )
            self._show_stage()
            return

        workflow_testing = self._reference_testing.isChecked()

        def operation(_snapshot: object, cancelled: Event) -> object:
            return app.verify_reference(
                frame,
                profile,
                declared,
                session_id=session_id,
                verified_at=datetime.now(UTC),
                cancel=cancelled.is_set,
                work_area=area,
                workflow_testing=workflow_testing,
            )

        def complete(result: object) -> None:
            fit = result
            if (
                not isinstance(fit, app.CalibrationResult)
                or fit.status != "success"
                or fit.profile is None
            ):
                details = "; ".join(d.message for d in getattr(fit, "diagnostics", ()))
                self._reference_summary.setText(
                    f"Failed: {details or 'reference check failed'}"
                )
                self._verified_profile = None
                self._status.setText(
                    "Reference verification failed. The profile cannot be saved."
                )
                return
            self._profile = fit.profile
            self._verified_profile = fit.profile
            self._verified_reference = reference.value
            self._work_area = area
            self.verified_live_session = session_id if captured_live else None
            evidence = fit.profile.as_dict()["verification"]
            declared = evidence["reference_mm"]
            measured = evidence["measured_mm"]
            error = measured - declared
            tolerance = evidence.get("reference_tolerance_mm", app.REFERENCE_LIMIT_MM)
            self._reference_summary.setText(
                f"Passed · declared {declared:.3f} mm · measured {measured:.3f} mm · "
                f"deviation {error:+.3f} mm · limit ±{tolerance:.2f} mm"
            )
            self._status.setText(
                "Reference passed under the workflow testing limit. Save the profile to test conversion."
                if workflow_testing
                else "All calibration stages passed. Save the verified profile to finish."
            )
            self._show_stage()

        self._submit(operation, complete)

    def _save_profile(self) -> None:
        if (
            self._verified_profile is None
            or self._verified_reference is None
            or self._work_area is None
        ):
            return
        committed = app.save_workspace_calibration(
            self._store,
            self._revision,
            self._verified_profile,
            self._verified_reference,
            self._work_area,
        )
        if isinstance(committed, app.Failure):
            self._status.setText(
                "Profile was not saved: "
                + "; ".join(item.message for item in committed.diagnostics)
            )
            return
        self._worker.advance_revision(committed.value.revision)
        self._status.setText(
            f"Verified profile saved in project revision {committed.value.revision}."
        )
        self.accept()


class MainWindow(QMainWindow):
    """Project workspace with explicit availability for later workflow actions."""

    def __init__(self, project_path: Path | None = None, *, live: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("DatumTrace")
        self.resize(1280, 820)
        self._worker = app.SingleWorker()
        self._preferences = QSettings("DatumTrace", "DatumTrace")
        self._store: ProjectStore | None = None
        self._source_frame: app.Frame | None = None
        self._camera_panel: CameraDialog | None = None
        self._operation: Callable[[], None] | None = None
        self._closing = False
        self._camera_closed = False
        self._workspace_has_rings = False
        self._conversion: app.WorkspaceConversion | None = None
        self._confirmed_session: str | None = None
        self._source_encoded: bytes | None = None
        self._status = QLabel(self)
        self._make_workspace()
        if project_path is not None:
            self._open_project(project_path)
        if live:
            self._camera_panel = CameraDialog(
                self._worker,
                self._store,
                self._preferences,
                self._camera_capture_saved,
                self._edit_work_area,
                self._live_panel,
                embedded=True,
            )
            self._live_layout.addWidget(self._camera_panel, 1)
        self._operator_timer = QTimer(self)
        self._operator_timer.setInterval(50)
        self._operator_timer.timeout.connect(self._poll_operator)
        self._operator_timer.start()

    def _make_workspace(self) -> None:
        shell = QWidget(self)
        layout = QVBoxLayout(shell)
        top = QHBoxLayout()
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction("Review archived rings…", self._review_archived_rings)
        self._setup_menu = self.menuBar().addMenu("Setup")
        self._setup_menu.addAction("Camera settings…", self._camera_settings)
        self._setup_menu.addAction("Calibrate…", self._calibrate)
        self._setup_menu.addAction(
            "Advanced calibration limits…", self._edit_calibration_limits
        )
        self._setup_menu.addAction("Work Area…", self._edit_work_area)
        self._setup_menu.addAction("CAD fit tolerance…", self._edit_fit_tolerance)
        self._setup_menu.addAction("Verify camera session…", self._verify_session)
        self._reuse_reference_action = self._setup_menu.addAction(
            "Reuse saved reference for workflow testing"
        )
        self._reuse_reference_action.setCheckable(True)
        self._reuse_reference_action.triggered.connect(self._set_reference_reuse)
        self._setup_menu.addAction("Import setup image…", self._import_image)
        self._toolbar_buttons: list[QPushButton] = []
        for label, callback in (
            ("Capture", self._capture),
            ("Convert", self._convert),
            ("Export…", self._export),
        ):
            button = QPushButton(label, shell)
            button.clicked.connect(callback)
            button.setEnabled(False)
            top.addWidget(button)
            self._toolbar_buttons.append(button)
        self._capture_button, self._convert_button, self._export_button = (
            self._toolbar_buttons
        )
        top.addStretch()
        self._theme_button = QPushButton("Dark theme", shell)
        self._theme_button.setCheckable(True)
        self._theme_button.setChecked(
            cast(bool, self._preferences.value("dark_theme", False, type=bool))
        )
        self._theme_button.toggled.connect(self._apply_theme)
        top.addWidget(self._theme_button)
        layout.addLayout(top)

        self._splitter = QSplitter(Qt.Orientation.Horizontal, shell)
        image_panel = QWidget(self._splitter)
        image_layout = QVBoxLayout(image_panel)
        image_heading = QHBoxLayout()
        self._image_title = QLabel("<b>Live camera</b>", image_panel)
        image_heading.addWidget(self._image_title)
        image_heading.addStretch()
        self._switch_view = QPushButton("View captured image", image_panel)
        self._switch_view.clicked.connect(self._switch_image_view)
        self._switch_view.hide()
        image_heading.addWidget(self._switch_view)
        image_layout.addLayout(image_heading)
        self._image_stack = QStackedWidget(image_panel)
        self._live_panel = QWidget(self._image_stack)
        self._live_layout = QVBoxLayout(self._live_panel)
        self._live_layout.setContentsMargins(0, 0, 0, 0)
        self._image_stack.addWidget(self._live_panel)
        self._source_view = ImagePreview(
            "Capture a frame to convert it.", self._image_stack
        )
        self._image_stack.addWidget(self._source_view)
        image_layout.addWidget(self._image_stack, 1)
        self._cad_panel = QWidget(self._splitter)
        cad_layout = QVBoxLayout(self._cad_panel)
        cad_heading = QHBoxLayout()
        cad_heading.addWidget(QLabel("<b>DXF preview</b> · mm", self._cad_panel))
        cad_heading.addStretch()
        self._cad_view = CadPreview(self._cad_panel)
        self._cad_vertices = QCheckBox("Vertices", self._cad_panel)
        self._cad_vertices.setChecked(True)
        self._cad_vertices.toggled.connect(self._cad_view.set_vertices_visible)
        cad_heading.addWidget(self._cad_vertices)
        fit = QPushButton("Fit", self._cad_panel)
        fit.clicked.connect(self._cad_view.fit_geometry)
        cad_heading.addWidget(fit)
        cad_layout.addLayout(cad_heading)
        cad_layout.addWidget(self._cad_view, 1)
        self._splitter.setChildrenCollapsible(False)
        image_panel.setMinimumWidth(260)
        self._cad_panel.setMinimumWidth(260)
        self._cad_panel.hide()
        self._splitter_sizes = [620, 620]
        saved_sizes = self._preferences.value("operator_preview_sizes")
        if isinstance(saved_sizes, list) and len(saved_sizes) == 2:
            self._splitter_sizes = [int(size) for size in saved_sizes]
        layout.addWidget(self._splitter, 1)
        self._status.setText("Choose a camera in Setup to begin.")
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self.setCentralWidget(shell)
        self._apply_theme(self._theme_button.isChecked())

    def _apply_theme(self, dark: bool) -> None:
        self._preferences.setValue("dark_theme", dark)
        self._cad_view.set_dark(dark)
        if dark:
            self.setStyleSheet(
                "QMainWindow, QDialog, QWidget { background: #121c23; color: #f0f7f8; }"
                "QPushButton, QLineEdit { background: #1a2931; color: #f0f7f8; border: 1px solid #46616b; padding: 6px; }"
                "QLabel#sourceView { background: #263943; color: #f0f7f8; }"
            )
            self._source_view.setStyleSheet("background: #263943; color: #f0f7f8")
            self._status.setStyleSheet("padding: 8px; background: #21343d")
        else:
            self.setStyleSheet(
                "QMainWindow, QDialog, QWidget { background: #edf1f3; color: #172933; }"
                "QPushButton, QLineEdit { background: #ffffff; color: #172933; border: 1px solid #c5d0d5; padding: 6px; }"
            )
            self._source_view.setStyleSheet("background: #e2e9ec; color: #233740")
            self._status.setStyleSheet("padding: 8px; background: #edf1f3")

    def _open_project(self, path: Path) -> None:
        try:
            self._store = ProjectStore.open(path)
            self._reuse_reference_action.setChecked(
                bool(
                    self._preferences.value(
                        self._reference_reuse_key(), False, type=bool
                    )
                )
            )
            self._reset_project_worker()
            self._refresh_project()
            source = app.load_project_source(self._store.snapshot())
            if isinstance(source, app.Failure):
                self._status.setText(
                    "Could not load the project source: "
                    + " ".join(item.message for item in source.diagnostics)
                )
            elif source.value is not None:
                self._show_source(source.value.frame, source.value.encoded_source)
        except (OSError, ValueError, app.ContractError) as error:
            QMessageBox.critical(self, "Could not open project", str(error))
            self._store = None
            self._export_button.setEnabled(False)

    def _reset_project_worker(self) -> None:
        assert self._store is not None
        self._worker.close()
        self._worker = app.SingleWorker()
        revision = self._store.snapshot().revision
        if revision:
            self._worker.advance_revision(revision)
        self._source_frame = None
        self._source_encoded = None
        self._source_view.show_placeholder("Capture a frame to convert it.")
        self._switch_view.hide()
        self._show_image_view(captured=False)

    def _refresh_project(self) -> None:
        self._workspace_has_rings = False
        if self._store is not None:
            snapshot = self._store.snapshot()
            self._workspace_has_rings = snapshot.asset_path("rings_path") is not None
        if not self._workspace_has_rings:
            self._conversion = None
            if not self._cad_panel.isHidden():
                self._splitter_sizes = self._splitter.sizes()
                self._cad_panel.hide()
                self._cad_view.clear_geometry()
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        camera = self._camera_panel
        busy = self._operation is not None or self._closing
        available = (
            not busy and camera is not None and camera.capture_button.isEnabled()
        )
        self._capture_button.setEnabled(available)
        if (
            camera is not None
            and camera.preview_is_compressed
            and self._status.text() == "Choose a camera in Setup to begin."
        ):
            self._status.setText("Fast preview ready. Capture or open Calibration.")
        if available and self._status.text() in {
            "Choose a camera in Setup to begin.",
            "Fast preview ready. Capture or open Calibration.",
        }:
            self._status.setText("Camera ready. Capture a frame.")
        self._convert_button.setEnabled(
            available
            and camera is not None
            and camera.live_camera is not None
            and self._source_frame is not None
        )
        self._export_button.setEnabled(
            not busy
            and self._workspace_has_rings
            and (self._conversion is not None or camera is None)
            and (
                self._conversion is None
                or not self._conversion.review.publication_blocks
            )
            and (camera is None or not camera.capture_pending)
        )
        self._setup_menu.setEnabled(
            not busy and (camera is None or not camera.capture_pending)
        )

    def _export(self) -> None:
        if self._store is None:
            return
        if self._camera_panel is not None:
            self._save_operator_dxf()
            return
        snapshot = self._store.snapshot()
        source = snapshot.asset_path("rings_path")
        if source is None:
            self._refresh_project()
            return
        if snapshot.revision > self._worker.revision:
            self._worker.advance_revision(snapshot.revision)
        self._show_export_dialog(
            ExportDialog(
                source, self._worker, self, store=self._store, snapshot=snapshot
            )
        )

    def _save_operator_dxf(self) -> None:
        store, conversion = self._store, self._conversion
        if store is None or conversion is None or not self._export_button.isEnabled():
            return
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Export reviewed DXF",
            "part.dxf",
            "DXF (*.dxf)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not target:
            return
        path = Path(target)
        if not path.suffix:
            path = path.with_suffix(".dxf")
        overwrite = path.exists()
        if (
            overwrite
            and QMessageBox.question(self, "Replace DXF?", f"Replace {path}?")
            != QMessageBox.StandardButton.Yes
        ):
            return
        self._start_operation(
            lambda: app.publish_workspace_conversion(
                store, conversion, path, overwrite=overwrite
            ),
            lambda saved, _details: self._status.setText(f"Exported {saved}"),
        )

    def _review_archived_rings(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Review archived rings", "", "JSON (*.json)"
        )
        if path:
            snapshot = None if self._store is None else self._store.snapshot()
            self._show_export_dialog(
                ExportDialog(Path(path), self._worker, self, snapshot=snapshot)
            )

    def _show_export_dialog(self, dialog: ExportDialog) -> None:
        dialog.exec()
        self._refresh_project()
        if dialog.result_message:
            self._status.setText(dialog.result_message)
        dialog.deleteLater()

    def _import_image(self) -> None:
        if self._store is None:
            QMessageBox.information(
                self,
                "Workspace unavailable",
                "Restart DatumTrace after restoring access to its local workspace.",
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import source image",
            "",
            "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)",
        )
        if not path:
            return
        result = app.read_source(Path(path), source_id=Path(path).name)
        if isinstance(result, app.Failure):
            QMessageBox.critical(
                self, "Could not import image", "Image could not be decoded."
            )
            return
        snapshot = self._store.snapshot()
        committed = self._store.commit(
            expected_revision=snapshot.revision,
            assets={
                "source_path": result.value.encoded_source,
                "capture_path": None,
                "profile_path": None,
                "settings_path": None,
                "work_area_path": None,
                "rings_path": None,
                "report_path": None,
            },
            review_sha256=None,
        )
        if isinstance(committed, app.Failure):
            QMessageBox.critical(
                self,
                "Could not import image",
                "; ".join(item.message for item in committed.diagnostics),
            )
            return
        self._worker.advance_revision(committed.value.revision)
        self._show_source(result.value.frame, result.value.encoded_source, show=True)
        self._refresh_project()

    def _show_source(
        self, frame: app.Frame, encoded: bytes, *, show: bool = False
    ) -> None:
        self._source_frame = frame
        self._source_encoded = bytes(encoded)
        image = QImage.fromData(encoded)
        self._source_view.show_image(QPixmap.fromImage(image))
        description = (
            f"Captured image · {frame.image_size[0]} × {frame.image_size[1]} px"
        )
        self._source_view.setToolTip(description)
        self._switch_view.show()
        if show:
            self._show_image_view(captured=True)
        self._status.setText(f"{description} · original image saved")

    def _switch_image_view(self) -> None:
        self._show_image_view(
            captured=self._image_stack.currentWidget() is self._live_panel
        )

    def _show_image_view(self, *, captured: bool) -> None:
        self._image_stack.setCurrentWidget(
            self._source_view if captured else self._live_panel
        )
        self._image_title.setText(
            "<b>Captured image</b>" if captured else "<b>Live camera</b>"
        )
        self._switch_view.setText(
            "Back to live view" if captured else "View captured image"
        )

    def _camera_settings(self) -> None:
        if self._camera_panel is not None:
            self._camera_panel.open_settings()

    def _capture(self) -> None:
        if self._camera_panel is not None:
            self._camera_panel.capture_button.click()
            self._refresh_actions()

    def _start_operation(
        self,
        operation: Callable[[], app.Result[T]],
        receive: Callable[[T, tuple[app.Diagnostic, ...]], None],
    ) -> None:
        self._status.setText("Working…")
        pending = self._worker.submit_explicit(
            None, lambda _input, _cancelled: operation(), revision=self._worker.revision
        )

        def complete() -> None:
            if not pending.done():
                return
            self._operation = None
            try:
                outcome = pending.result()
                if outcome.status != "completed" or outcome.value is None:
                    self._status.setText(
                        "The setup changed. Try again with the current capture."
                    )
                elif isinstance(outcome.value, app.Failure):
                    self._status.setText(
                        " · ".join(
                            f"{item.code}: {item.message}"
                            for item in outcome.value.diagnostics
                        )
                    )
                else:
                    receive(outcome.value.value, outcome.value.diagnostics)
            except Exception as error:  # noqa: BLE001 - display unexpected worker failures.
                self._status.setText(f"Operation failed: {error}")
            self._refresh_actions()

        self._operation = complete
        self._refresh_actions()

    def _poll_operator(self) -> None:
        if self._operation is not None:
            self._operation()
        self._refresh_actions()

    def _verify_session(self) -> None:
        store, panel = self._store, self._camera_panel
        camera = None if panel is None else panel.live_camera
        if store is None or camera is None or self._source_frame is None:
            self._status.setText(
                "Place and capture the reference rectangle before verifying the session."
            )
            return
        if (
            QMessageBox.question(
                self,
                "Verify camera session",
                "Is the last capture the calibration reference, with the same fixed setup and any unreadable controls held fixed?",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        session_id = camera.session_id
        snapshot = store.snapshot()

        def finished(
            updated: app.ProjectSnapshot, details: tuple[app.Diagnostic, ...]
        ) -> None:
            self._worker.advance_revision(updated.revision)
            self._refresh_project()
            self._confirmed_session = None if details else session_id
            self._status.setText(
                " · ".join(item.message for item in details)
                if details
                else "Session verified. Remove the reference and capture the part."
            )

        self._start_operation(
            lambda: app.verify_workspace_session(
                store, snapshot, session_id=session_id, fixed_controls_confirmed=True
            ),
            finished,
        )

    def _reference_reuse_key(self) -> str:
        assert self._store is not None
        return f"workspaces/{quote(str(self._store.root), safe='')}/reuse_workflow_reference"

    def _set_reference_reuse(self, enabled: bool) -> None:
        if self._store is None:
            self._reuse_reference_action.setChecked(False)
            return
        if (
            enabled
            and QMessageBox.question(
                self,
                "Reuse saved reference for workflow testing",
                "Reuse the last passing test reference when the camera readbacks match? "
                "Enable this only while the camera mount, work surface, optics and unreadable controls remain fixed.",
                defaultButton=QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            self._reuse_reference_action.setChecked(False)
            return
        self._preferences.setValue(self._reference_reuse_key(), enabled)
        self._status.setText(
            "Workflow testing will reuse a passing reference for a matching setup."
            if enabled
            else "Reference reuse is off. Verify a new camera session before converting."
        )

    def _convert(self) -> None:
        store, panel = self._store, self._camera_panel
        camera = None if panel is None else panel.live_camera
        if store is None or camera is None:
            return
        snapshot = store.snapshot()
        session_id = camera.session_id
        confirmed = self._confirmed_session == session_id
        reuse_reference = self._reuse_reference_action.isChecked()
        started = perf_counter()

        def finished(
            conversion: app.WorkspaceConversion, details: tuple[app.Diagnostic, ...]
        ) -> None:
            self._show_conversion(conversion, details)
            elapsed = (perf_counter() - started) * 1000
            self._status.setText(
                f"{self._status.text()} Convert took {elapsed:.0f} ms."
            )

        self._start_operation(
            lambda: app.convert_workspace_capture(
                store,
                snapshot,
                session_id=session_id,
                fixed_controls_confirmed=confirmed,
                reuse_workflow_reference=reuse_reference,
            ),
            finished,
        )

    def _show_conversion(
        self, conversion: app.WorkspaceConversion, details: tuple[app.Diagnostic, ...]
    ) -> None:
        self._worker.advance_revision(conversion.snapshot.revision)
        self._conversion = conversion
        self._refresh_project()
        was_hidden = self._cad_panel.isHidden()
        self._cad_panel.show()
        if was_hidden:
            self._splitter.setSizes(self._splitter_sizes)
        self._cad_view.show_geometry(conversion.preview_geometry)
        if details:
            self._status.setText(" · ".join(item.message for item in details))
        elif conversion.reference_reused:
            self._status.setText(
                "DXF preview ready. Saved reference reused for workflow testing."
            )
        else:
            self._status.setText("DXF preview ready. Choose Export to review and save.")

    def _edit_fit_tolerance(self) -> None:
        store = self._store
        if store is None:
            return
        snapshot = store.snapshot()
        settings_path = snapshot.asset_path("settings_path")
        current = app.resolve_cli_settings().tolerance_mm
        if settings_path is not None:
            loaded = app.load_contract(app.Slot.SETTINGS, settings_path)
            if isinstance(loaded, app.Failure):
                self._status.setText(loaded.diagnostics[0].message)
                return
            current = float(loaded.value.as_dict()["tolerance_mm"])
        tolerance, accepted = QInputDialog.getDouble(
            self,
            "CAD fit tolerance",
            "Allowed deviation from the measured outline (mm)",
            current,
            min(0.001, current),
            max(100.0, current),
            3,
        )
        if not accepted or tolerance == current:
            return

        def finished(
            result: tuple[app.ProjectSnapshot, app.WorkspaceConversion | None],
            details: tuple[app.Diagnostic, ...],
        ) -> None:
            updated, conversion = result
            if conversion is not None:
                self._show_conversion(conversion, details)
            else:
                self._worker.advance_revision(updated.revision)
                self._refresh_project()
            if not details:
                self._status.setText(
                    f"CAD fit tolerance set to {tolerance:.3f} mm."
                    + (" DXF preview updated." if conversion is not None else "")
                )

        self._start_operation(
            lambda: app.update_workspace_fit_tolerance(store, snapshot, tolerance),
            finished,
        )

    def _camera_capture_saved(
        self, snapshot: app.ProjectSnapshot, source: app.SourceCapture
    ) -> None:
        self._worker.advance_revision(snapshot.revision)
        self._refresh_project()
        self._show_source(source.frame, source.encoded_source, show=True)

    def _edit_work_area(self) -> None:
        if (
            self._store is None
            or self._source_frame is None
            or self._source_encoded is None
        ):
            QMessageBox.information(
                self,
                "Load a source image",
                "Capture or import an image before editing its Work Area.",
            )
            return
        snapshot = self._store.snapshot()
        current: app.WorkArea | None = None
        current_path = snapshot.asset_path("work_area_path")
        if current_path is not None:
            try:
                document = read_document(Slot.WORK_AREA, current_path)
                current = app.WorkArea.from_document(document)
            except (OSError, ValueError, app.ContractError) as error:
                QMessageBox.warning(
                    self,
                    "Saved Work Area is invalid",
                    f"The saved selection cannot be edited: {error}",
                )
                return
            if current.image_size != self._source_frame.image_size:
                QMessageBox.warning(
                    self,
                    "Saved Work Area is stale",
                    "The saved selection belongs to a different image size. Reset or draw a new selection.",
                )
                current = None
        editor_image = QImage.fromData(self._source_encoded)
        binding: tuple[app.Digest, str] | None = None
        image_is_undistorted = False
        profile_path = snapshot.asset_path("profile_path")
        if profile_path is not None:
            try:
                profile = read_document(Slot.CALIBRATION, profile_path)
                profile_values = profile.as_dict()
                if (
                    self._source_frame.source_kind == "camera"
                    and self._source_frame.source_id
                    != profile_values["camera"]["source_id"]
                ):
                    raise ValueError("The capture comes from another camera.")
                preview = app.undistorted_preview(self._source_frame, profile)
                if isinstance(preview, app.Ok):
                    pixels = preview.value.gray8
                    width, height = self._source_frame.image_size
                    preview_bytes = pixels.tobytes()
                    editor_image = QImage(
                        preview_bytes,
                        width,
                        height,
                        width,
                        QImage.Format.Format_Grayscale8,
                    ).copy()
                    image_is_undistorted = True
                    plane = profile_values["plane"]
                    if plane is not None and plane["status"] == "passed":
                        binding = (
                            app.imaging_signature(profile),
                            plane["pose_id"],
                        )
                elif current is not None and current.imaging_signature is not None:
                    current = None
            except (OSError, ValueError, app.ContractError) as error:
                self._status.setText(
                    f"Calibration preview unavailable; raw Work Area draft only: {error}"
                )
                if current is not None and current.imaging_signature is not None:
                    current = None
        elif current is not None and current.imaging_signature is not None:
            QMessageBox.information(
                self,
                "Calibration needed to edit this selection",
                "The saved Work Area uses undistorted coordinates. Use a source from its verified imaging setup to edit it.",
            )
            current = None
        editor = WorkAreaEditor(
            editor_image,
            current,
            binding=binding,
            image_is_undistorted=image_is_undistorted,
            parent=self,
        )
        self._export_button.setEnabled(False)
        try:
            accepted = editor.exec() == QDialog.DialogCode.Accepted
        finally:
            self._refresh_project()
        if not accepted or editor.work_area is None:
            return
        area = editor.work_area
        area_document = area.to_document()
        if current is not None and current.to_document().data == area_document.data:
            self._status.setText(
                "Work Area unchanged · project revision was not advanced."
            )
            return

        next_revision = snapshot.revision + 1
        area_relative = f"generations/{next_revision:08d}/work_area.bin"
        settings_values: dict[str, object] = {
            "schema": 1,
            "threshold": "auto",
            "polarity": "dark_on_light",
            "flatten": False,
            "fit_enabled": True,
            "tolerance_mm": 0.10,
            "corner_angle_deg": 25.0,
            "origin_mode": "lower_left",
            "target": "cad",
            "polyline_mode": "bulge",
            "regularize": 1,
            "splines": "off",
            "expected_holes": None,
            "work_area_path": area_relative,
            "flat_field_path": None,
        }
        existing_settings = snapshot.asset_path("settings_path")
        if existing_settings is not None:
            settings_values = read_document(Slot.SETTINGS, existing_settings).as_dict()
            settings_values["work_area_path"] = area_relative
        settings_document = encode_document(Slot.SETTINGS, settings_values)
        committed = self._store.commit(
            expected_revision=snapshot.revision,
            assets={
                "settings_path": settings_document.data,
                "work_area_path": area_document.data,
                "rings_path": None,
                "report_path": None,
            },
            review_sha256=None,
        )
        if isinstance(committed, app.Failure):
            self._status.setText(
                "Work Area was not saved: "
                + "; ".join(item.message for item in committed.diagnostics)
            )
            return
        self._worker.advance_revision(committed.value.revision)
        self._refresh_project()
        self._status.setText(
            "Work Area saved for the verified setup."
            if area.imaging_signature is not None
            else "Work Area draft saved. Confirm its compatibility after calibration to enable conversion."
        )

    def _edit_calibration_limits(self) -> None:
        edit_limits(self, load_limits(self._preferences), self._preferences)

    def _calibrate(self) -> None:
        panel = self._camera_panel
        if panel is not None and panel.preview_is_compressed:
            self._status.setText("Preparing the camera for calibration…")

            def open_when_ready(ready: bool) -> None:
                if self._closing:
                    return
                if ready:
                    self._status.setText("Camera ready. Capture a frame.")
                    QTimer.singleShot(0, self._open_calibration)
                else:
                    self._status.setText(panel.status.text())

            panel.prepare_measurement(open_when_ready)
            self._refresh_actions()
        else:
            self._open_calibration()

    def _open_calibration(self) -> None:
        if self._closing:
            return
        if self._store is None:
            QMessageBox.information(
                self,
                "Workspace unavailable",
                "Restart DatumTrace after restoring access to its local workspace.",
            )
            return
        frame = self._source_frame
        live = None if self._camera_panel is None else self._camera_panel.live_camera
        size: tuple[int, int] | None
        if live is not None:
            path, size = str(live.device), live.image_size
        elif frame is not None and frame.source_kind == "camera":
            path, size = frame.source_id, frame.image_size
        else:
            path = str(self._preferences.value("camera_device", ""))
            width = cast(int, self._preferences.value("camera_width", 0, type=int))
            height = cast(int, self._preferences.value("camera_height", 0, type=int))
            size = (width, height) if width and height else None
        wizard = CalibrationWizard(
            self._store,
            self._worker,
            self._store.snapshot().revision,
            self,
            camera_device=Path(path) if path else None,
            camera_size=size,
            live_camera=live,
            preferences=self._preferences,
        )
        panel = self._camera_panel
        if panel is not None and live is not None:
            panel.preview_ready.connect(wizard.show_live_preview)
        try:
            if wizard.exec() == QDialog.DialogCode.Accepted:
                self._confirmed_session = wizard.verified_live_session
                self._refresh_project()
                self._status.setText(
                    "Calibration saved. Capture a part."
                    if self._confirmed_session is not None
                    else "Calibration saved. Verify the camera session before converting."
                )
        finally:
            if panel is not None and live is not None:
                panel.preview_ready.disconnect(wizard.show_live_preview)
            wizard.deleteLater()

    def closeEvent(self, event: object) -> None:
        if self._camera_panel is not None and not self._camera_closed:
            event.ignore()  # type: ignore[attr-defined]
            if not self._closing:
                self._closing = True
                self._refresh_actions()
                self._camera_panel.shutdown(self._finish_close)
            return
        self._operator_timer.stop()
        sizes = (
            self._splitter_sizes
            if self._cad_panel.isHidden()
            else self._splitter.sizes()
        )
        self._preferences.setValue("operator_preview_sizes", sizes)
        self._worker.close(wait=True)
        super().closeEvent(event)  # type: ignore[arg-type]

    def _finish_close(self) -> None:
        self._camera_closed = True
        self.close()


def run_desktop(project: Path | None = None) -> int:
    """Launch the optional desktop application."""
    application = QApplication.instance() or QApplication([])
    if project is None:
        project = (
            Path(
                QStandardPaths.writableLocation(
                    QStandardPaths.StandardLocation.GenericDataLocation
                )
            )
            / "datumtrace"
            / "workspace"
        )
        if not (project / "manifest.json").exists():
            try:
                app.ProjectStore.create(project, created_at=datetime.now(UTC))
            except FileExistsError:
                pass  # Another instance created the default workspace.
            except (OSError, ValueError, app.ContractError) as error:
                QMessageBox.critical(
                    None, "Could not initialize DatumTrace", str(error)
                )
                return 1
    window = MainWindow(project, live=True)
    window.show()
    logger = logging.getLogger("datumtrace.conversion")
    previous_level = logger.level
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        return application.exec()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)


if __name__ == "__main__":
    sys.exit(run_desktop())
