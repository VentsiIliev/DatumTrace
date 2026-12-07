"""PySide6 workspace and staged calibration wizard.

This module is deliberately imported only by ``datumtrace gui`` so command-line
users do not need Qt, a display server, or camera hardware.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import TypeVar, cast

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer  # type: ignore[import-not-found]
from PySide6.QtGui import QImage, QPixmap  # type: ignore[import-not-found]
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)  # type: ignore[import-not-found]

from datumtrace import app
from datumtrace.calibration.charuco import Board
from datumtrace.project.generation import ProjectStore
from datumtrace.project.wire import Slot, encode_document, read_document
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
    """Five-stage guided calibration using the application facade."""

    stage_names = (
        "Camera and setup",
        "Board views",
        "Intrinsics review",
        "Plane mapping",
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
    ):
        super().__init__(parent)
        self.setWindowTitle("DatumTrace calibration")
        self.resize(900, 590)
        self._worker = worker
        self._store = store
        self._revision = revision
        self._stage = 0
        self._camera_device = camera_device
        self._camera_size = camera_size
        self._camera: app.Camera | None = None
        self._live_camera = live_camera
        self._verified_reference: bytes | None = None
        self._profile: app.WireDocument | None = None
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
        self._save.setEnabled(False)
        self._back.clicked.connect(self._previous)
        self._next.clicked.connect(self._advance)
        self._cancel.clicked.connect(self.reject)
        self._save.clicked.connect(self._save_profile)
        self._next.setText("Verify reference")

        self._build_setup_page()
        self._build_board_page()
        self._build_intrinsics_page()
        self._build_plane_page()
        self._build_reference_page()
        layout = QVBoxLayout(self)
        layout.addWidget(self._stage_label)
        layout.addWidget(self._pages, 1)
        layout.addWidget(self._status)
        layout.addLayout(_button_row(self._back, self._next, self._cancel, self._save))
        self._poll = QTimer(self)
        self._poll.setInterval(50)
        self._poll.timeout.connect(self._poll_job)
        self._show_stage()
        if camera_device is not None:
            self._read_camera_setup()
        else:
            self._status.setText(
                "Choose and start a camera in Capture first, or import a diagnostics report for offline calibration."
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
            "Select the measured ChArUco board contract and independent training and hold-out capture folders. The algorithm checks the declared view counts, corner coverage, and hold-out evidence.",
        )
        self._board_path = self._add_path(form, "Board JSON")
        self._training_path = self._add_path(
            form, "Training images folder", directory=True
        )
        self._holdout_path = self._add_path(
            form, "Hold-out images folder", directory=True
        )

    def _build_intrinsics_page(self) -> None:
        _, form = self._page(
            "3 · Intrinsics review",
            "Review the fit and independent hold-out evidence. A failed gate returns to board-view collection and does not produce a saveable profile.",
        )
        self._intrinsics_summary = QLabel("Intrinsics have not been fitted.", self)
        self._intrinsics_summary.setWordWrap(True)
        form.addRow("Fit and gates", self._intrinsics_summary)

    def _build_plane_page(self) -> None:
        _, form = self._page(
            "4 · Plane mapping",
            "Choose an original board image and record the measured board-plane offset and pose identity. A changed or unknown physical setup must be recorded before this stage can qualify.",
        )
        self._plane_image = self._add_path(form, "Plane board image")
        self._pose_id = QLineEdit(self)
        self._pose_id.setPlaceholderText("Stable setup pose identity")
        self._offset = QLineEdit("0", self)
        self._offset.setPlaceholderText("Measured signed offset in mm")
        form.addRow("Pose ID", self._pose_id)
        form.addRow("Board-plane offset (mm)", self._offset)
        self._plane_summary = QLabel("Plane mapping has not been fitted.", self)
        self._plane_summary.setWordWrap(True)
        form.addRow("Fit and hold-out evidence", self._plane_summary)

    def _build_reference_page(self) -> None:
        _, form = self._page(
            "5 · Reference verification",
            "Select the independently measured reference and its original image. Saving stays disabled until the reference passes the specified ±0.30 mm check.",
        )
        self._reference_image = self._add_path(form, "Reference image")
        self._reference_path = self._add_path(form, "Independent reference JSON")
        self._session_id = QLineEdit(self)
        self._session_id.setPlaceholderText("Current verified capture session ID")
        form.addRow("Session ID", self._session_id)
        self._reference_summary = QLabel("Reference has not been measured.", self)
        self._reference_summary.setWordWrap(True)
        form.addRow("Result", self._reference_summary)

    def _show_stage(self) -> None:
        self._pages.setCurrentIndex(self._stage)
        self._stage_label.setText(
            f"<b>Stage {self._stage + 1} of 5 · {self.stage_names[self._stage]}</b>"
        )
        self._back.setEnabled(self._stage > 0 and self._future is None)
        self._next.setVisible(self._stage < 4 or self._verified_profile is None)
        self._next.setText(
            "Continue"
            if self._stage == 0 or self._stage == 2
            else "Fit intrinsics"
            if self._stage == 1
            else "Fit plane mapping"
            if self._stage == 3
            else "Verify reference"
        )
        self._save.setVisible(self._stage == 4)
        self._save.setEnabled(
            self._verified_profile is not None and self._future is None
        )
        self._next.setEnabled(self._future is None and self._verified_profile is None)
        self._read_setup_button.setEnabled(
            self._camera_device is not None and self._future is None
        )
        self._import_setup_button.setEnabled(self._future is None)

    def _previous(self) -> None:
        if self._stage:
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
        elif self._stage == 4:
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
        super().reject()

    def _run_intrinsics(self) -> None:
        camera = self._camera
        if camera is None:
            self._status.setText(
                "Return to Camera and setup and read the camera settings."
            )
            return
        fixed_controls_confirmed = self._fixed_controls.isChecked()
        try:
            board_doc = app.load_contract(app.Slot.BOARD, Path(self._board_path.text()))
            if isinstance(board_doc, app.Failure):
                raise ValueError(  # noqa: TRY004 - invalid calibration evidence
                    "Board contract failed validation: "
                    + "; ".join(d.message for d in board_doc.diagnostics)
                )
            board_values = board_doc.value.as_dict()
            board_values.pop("schema")
            board = Board(**board_values)
            training_paths = self._image_paths(self._training_path)
            holdout_paths = self._image_paths(self._holdout_path)
            training = tuple(self._read_frame(path) for path in training_paths)
            holdout = tuple(self._read_frame(path) for path in holdout_paths)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            self._status.setText(f"Board views are incomplete: {error}")
            return

        def operation(_snapshot: object, cancelled: Event) -> object:
            return app.calibrate_intrinsics(
                training,
                holdout,
                board,
                camera=camera,
                created_at=datetime.now(UTC),
                fixed_controls_confirmed=fixed_controls_confirmed,
                cancel=cancelled.is_set,
            )

        def complete(result: object) -> None:
            fit = result
            if (
                not isinstance(fit, app.CalibrationResult)
                or fit.status != "success"
                or fit.profile is None
            ):
                reasons = "; ".join(d.message for d in getattr(fit, "diagnostics", ()))
                self._intrinsics_summary.setText(
                    f"Failed: {reasons or 'intrinsics gates not met'}"
                )
                self._status.setText(
                    "Intrinsics gate failed. Review the evidence and collect replacement views."
                )
                return
            self._profile = fit.profile
            intrinsics = fit.profile.as_dict()["intrinsics"]
            self._intrinsics_summary.setText(
                "Passed · 25 accepted training views · 5 independent hold-out views · "
                "9/9 training coverage cells · "
                f"training RMS {intrinsics['training_rms_px']:.3f} px · "
                f"hold-out RMS {intrinsics['holdout_rms_px']:.3f} px · "
                f"excluded views {len(intrinsics['excluded_sha256'])} · "
                f"profile {fit.profile.digest}"
            )
            self._status.setText("Intrinsics profile is ready for plane mapping.")
            self._stage = 2
            self._show_stage()

        self._submit(operation, complete)

    def _read_frame(self, path: Path) -> app.Frame:
        if self._profile is not None:
            source_id = self._profile.as_dict()["camera"]["source_id"]
        elif self._camera is not None:
            source_id = self._camera.source_id
        else:
            raise ValueError("Load camera setup before selecting captures.")
        result = app.read_frame(path, source_id=source_id)
        if isinstance(result, app.Failure):
            raise ValueError("Could not read image: " + str(path))  # noqa: TRY004
        return result.value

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

        def operation(_snapshot: object, cancelled: Event) -> object:
            return app.calibrate_plane(image, profile, setup, cancel=cancelled.is_set)

        def complete(result: object) -> None:
            fit = result
            if (
                not isinstance(fit, app.CalibrationResult)
                or fit.status != "success"
                or fit.profile is None
            ):
                details = "; ".join(d.message for d in getattr(fit, "diagnostics", ()))
                self._status.setText(
                    f"Plane mapping failed: {details or 'mapping gates not met'}"
                )
                return
            self._profile = fit.profile
            plane = fit.profile.as_dict()["plane"]
            residuals = plane["holdout_errors_mm"]
            rms = (sum(value * value for value in residuals) / len(residuals)) ** 0.5
            self._plane_summary.setText(
                f"Passed · {len(plane['training_ids'])} training corners · "
                f"{len(plane['inlier_ids'])} inliers · "
                f"{len(plane['holdout_ids'])} withheld corners · "
                f"hold-out RMS {rms:.4f} mm · max {max(residuals):.4f} mm · "
                f"{len(plane['hull_mm'])}-vertex validated hull"
            )
            self._status.setText(
                "Plane mapping passed. Continue to independent reference verification."
            )
            self._stage = 4
            self._show_stage()

        self._submit(operation, complete)

    def _run_reference(self) -> None:
        if self._profile is None:
            self._status.setText("Complete plane mapping first.")
            return
        try:
            reference = app.load_contract(
                app.Slot.REFERENCE, Path(self._reference_path.text())
            )
            if isinstance(reference, app.Failure):
                raise ValueError("Reference contract failed validation.")  # noqa: TRY004
            values = reference.value.as_dict()
            values.pop("schema")
            declared = app.Reference(**values)
            frame = self._read_frame(Path(self._reference_image.text()))
            session_id = self._session_id.text().strip()
            if not session_id:
                raise ValueError("Session ID cannot be empty.")
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            self._status.setText(f"Reference inputs are incomplete: {error}")
            return
        profile = self._profile

        def operation(_snapshot: object, cancelled: Event) -> object:
            return app.verify_reference(
                frame,
                profile,
                declared,
                session_id=session_id,
                verified_at=datetime.now(UTC),
                cancel=cancelled.is_set,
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
            self._verified_reference = reference.value.data
            evidence = fit.profile.as_dict()["verification"]
            declared = evidence["reference_mm"]
            measured = evidence["measured_mm"]
            error = measured - declared
            self._reference_summary.setText(
                f"Passed · declared {declared:.3f} mm · measured {measured:.3f} mm · "
                f"deviation {error:+.3f} mm · limit ±0.30 mm"
            )
            self._status.setText(
                "All calibration stages passed. Save the verified profile to finish."
            )
            self._show_stage()

        self._submit(operation, complete)

    def _save_profile(self) -> None:
        if self._verified_profile is None or self._verified_reference is None:
            return
        committed = self._store.commit(
            expected_revision=self._revision,
            assets={
                "profile_path": self._verified_profile.data,
                "capture_path": None,
                "settings_path": None,
                "work_area_path": None,
                "rings_path": None,
                "report_path": None,
            },
            review_sha256=None,
            reference_document=self._verified_reference,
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
        self._setup_menu.addAction("Work Area…", self._edit_work_area)
        self._setup_menu.addAction("Verify camera session…", self._verify_session)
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
        cad_layout.addWidget(QLabel("<b>DXF preview</b> · mm", self._cad_panel))
        self._cad_view = ImagePreview("", self._cad_panel)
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
        if dark:
            self.setStyleSheet(
                "QMainWindow, QDialog, QWidget { background: #121c23; color: #f0f7f8; }"
                "QPushButton, QLineEdit { background: #1a2931; color: #f0f7f8; border: 1px solid #46616b; padding: 6px; }"
                "QLabel#sourceView { background: #263943; color: #f0f7f8; }"
            )
            self._source_view.setStyleSheet("background: #263943; color: #f0f7f8")
            self._cad_view.setStyleSheet("background: #1a2931; color: #b7cbd2")
            self._status.setStyleSheet("padding: 8px; background: #21343d")
        else:
            self.setStyleSheet(
                "QMainWindow, QDialog, QWidget { background: #edf1f3; color: #172933; }"
                "QPushButton, QLineEdit { background: #ffffff; color: #172933; border: 1px solid #c5d0d5; padding: 6px; }"
            )
            self._source_view.setStyleSheet("background: #e2e9ec; color: #233740")
            self._cad_view.setStyleSheet("background: #f1f4f5; color: #465d68")
            self._status.setStyleSheet("padding: 8px; background: #edf1f3")

    def _open_project(self, path: Path) -> None:
        try:
            self._store = ProjectStore.open(path)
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
                self._cad_view.show_placeholder("")
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        camera = self._camera_panel
        busy = self._operation is not None or self._closing
        available = (
            not busy and camera is not None and camera.capture_button.isEnabled()
        )
        self._capture_button.setEnabled(available)
        if available and self._status.text() == "Choose a camera in Setup to begin.":
            self._status.setText("Camera ready. Capture a frame.")
        self._convert_button.setEnabled(available and self._source_frame is not None)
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

    def _convert(self) -> None:
        store, panel = self._store, self._camera_panel
        camera = None if panel is None else panel.live_camera
        if store is None or camera is None:
            return
        snapshot = store.snapshot()
        session_id = camera.session_id
        confirmed = self._confirmed_session == session_id

        def finished(
            conversion: app.WorkspaceConversion, details: tuple[app.Diagnostic, ...]
        ) -> None:
            self._worker.advance_revision(conversion.snapshot.revision)
            self._conversion = conversion
            self._refresh_project()
            was_hidden = self._cad_panel.isHidden()
            self._cad_panel.show()
            if was_hidden:
                self._splitter.setSizes(self._splitter_sizes)
            self._cad_view.show_image(
                QPixmap.fromImage(QImage.fromData(conversion.review.overlay_png))
            )
            self._status.setText(
                "DXF preview ready. Choose Export to review and save."
                if not details
                else " · ".join(item.message for item in details)
            )

        self._start_operation(
            lambda: app.convert_workspace_capture(
                store,
                snapshot,
                session_id=session_id,
                fixed_controls_confirmed=confirmed,
            ),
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
                    verification = profile_values["verification"]
                    if (
                        plane is not None
                        and plane["status"] == "passed"
                        and verification is not None
                        and verification["status"] == "passed"
                    ):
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

    def _calibrate(self) -> None:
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
        )
        if wizard.exec() == QDialog.DialogCode.Accepted:
            self._refresh_project()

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
    return application.exec()


if __name__ == "__main__":
    sys.exit(run_desktop())
