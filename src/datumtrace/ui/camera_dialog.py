"""Live V4L2 preview and raw project capture on the workspace worker."""

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar, cast

from PySide6.QtCore import QSettings, Qt, QTimer  # type: ignore[import-not-found]
from PySide6.QtGui import QImage, QPixmap  # type: ignore[import-not-found]
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from datumtrace import app

T = TypeVar("T")


class CameraDialog(QDialog):
    def __init__(
        self,
        worker: app.SingleWorker,
        store: app.ProjectStore | None,
        preferences: QSettings,
        on_saved: Callable[[app.ProjectSnapshot, app.SourceCapture], None],
        edit_work_area: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Camera preview and capture")
        self.resize(820, 660)
        self._worker = worker
        self._store = store
        self._preferences = preferences
        self._on_saved = on_saved
        self._edit_work_area = edit_work_area
        self._camera: app.LiveCamera | None = None
        self._complete: Callable[[], bool] | None = None
        self._disconnecting = False
        self._exit_requested = False
        self._has_preview = False
        self._saved = False
        self._edit_pending = False
        self._capture_revision: int | None = None
        self.device = QComboBox(self)
        self.device.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.device.setMinimumContentsLength(22)
        self.device_path = QLineEdit(self)
        self.device_path.setPlaceholderText("/dev/video0")
        self.refresh_button = QPushButton("Refresh", self)
        self.refresh_button.clicked.connect(self._refresh_devices)
        self.width_px = self._size_field("camera_width")
        self.height_px = self._size_field("camera_height")
        self.preview = QLabel("Start the camera to see the live image.", self)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(320, 240)
        self.preview.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored
        )
        self.status = QLabel(
            "Create or open a project to save captures."
            if store is None
            else "Choose a V4L2 video device and start the camera.",
            self,
        )
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.connect_button = QPushButton("Start camera", self)
        self.capture_button = QPushButton("Capture", self)
        if store is None:
            self.capture_button.setToolTip("Create or open a project to save captures.")
        self.area_button = QPushButton("Work Area…", self)
        self.close_button = QPushButton("Close", self)
        self.connect_button.clicked.connect(self._toggle)
        self.capture_button.clicked.connect(self._request_capture)
        self.area_button.clicked.connect(self._open_work_area)
        self.close_button.clicked.connect(self.reject)
        for button in (
            self.connect_button,
            self.refresh_button,
            self.capture_button,
            self.area_button,
            self.close_button,
        ):
            button.setAutoDefault(False)
        self._form = QFormLayout()
        devices = QHBoxLayout()
        devices.addWidget(self.device, 1)
        devices.addWidget(self.refresh_button)
        self._form.addRow("Camera", devices)
        self._form.addRow("V4L2 device path", self.device_path)
        self.device.currentIndexChanged.connect(self._sync_device_path)
        self._form.setRowVisible(self.device_path, False)
        size = QHBoxLayout()
        size.addWidget(self.width_px)
        size.addWidget(QLabel("×", self))
        size.addWidget(self.height_px)
        self._form.addRow("Capture size (px)", size)
        actions = QHBoxLayout()
        actions.addWidget(self.connect_button)
        actions.addWidget(self.capture_button)
        actions.addWidget(self.area_button)
        actions.addStretch()
        actions.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addLayout(self._form)
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.status)
        layout.addLayout(actions)
        self._poll = QTimer(self)
        self._poll.setInterval(33)
        self._poll.timeout.connect(self._step)
        self._poll.start()
        self._find_devices(str(preferences.value("camera_device", "")))

    def _selected_path(self) -> str:
        path = self.device.currentData()
        return self.device_path.text().strip() if path is None else str(path)

    def _sync_device_path(self) -> None:
        self._form.setRowVisible(self.device_path, self.device.currentData() is None)
        self.device.setToolTip(self._selected_path())

    def _refresh_devices(self) -> None:
        self._find_devices(self._selected_path())

    def _find_devices(self, selected_path: str) -> None:
        self.status.setText("Looking for V4L2 cameras…")

        def populate(devices: tuple[app.CameraDevice, ...]) -> None:
            self.device.blockSignals(True)
            try:
                self.device.clear()
                for camera in devices:
                    self.device.addItem(
                        f"{camera.name} ({camera.path.name})", str(camera.path)
                    )
                self.device.addItem("Enter device path manually…")
                index = self.device.findData(selected_path)
                if index < 0 and selected_path:
                    self.device_path.setText(selected_path)
                    index = self.device.count() - 1
                self.device.setCurrentIndex(max(0, index))
            finally:
                self.device.blockSignals(False)
            self._sync_device_path()
            self.status.setText(
                "Choose a camera and click Start camera."
                if devices
                else "No cameras found. Connect a camera and refresh, or enter its V4L2 path."
            )

        self._submit(app.list_camera_devices, populate)
        self._refresh_actions()

    def _size_field(self, key: str) -> QSpinBox:
        field = QSpinBox(self)
        field.setRange(0, 16384)
        field.setSpecialValueText("Default")
        field.setValue(cast(int, self._preferences.value(key, 0, type=int)))
        return field

    def _refresh_actions(self) -> None:
        active = self._camera is not None
        stopping = self._disconnecting or self._exit_requested
        editable = not active and self._complete is None and not stopping
        self.device.setEnabled(editable)
        self.device_path.setEnabled(editable)
        self.refresh_button.setEnabled(editable)
        self.width_px.setEnabled(editable)
        self.height_px.setEnabled(editable)
        self.connect_button.setText("Stop camera" if active else "Start camera")
        self.connect_button.setEnabled(editable or (active and not stopping))
        self.capture_button.setEnabled(
            self._store is not None
            and active
            and self._has_preview
            and self._capture_revision is None
            and not stopping
        )
        self.area_button.setEnabled(
            self._saved and self._capture_revision is None and not stopping
        )
        self.close_button.setEnabled(not self._exit_requested)

    def _submit(self, operation: Callable[[], T], receive: Callable[[T], None]) -> None:
        future = self._worker.submit_explicit(
            None,
            lambda _snapshot, _cancelled: operation(),
            revision=self._worker.revision,
        )

        def complete() -> bool:
            if not future.done():
                return False
            try:
                outcome = future.result()
            except Exception as error:  # noqa: BLE001 - display unexpected worker failures.
                self._camera_error(str(error))
                return True
            if outcome.status == "completed":
                receive(cast(T, outcome.value))
            elif self._capture_revision is not None:
                self._capture_revision = None
                self.status.setText(
                    "Project changed before the capture could be saved."
                )
            return True

        self._complete = complete

    def _toggle(self) -> None:
        if self._camera is not None:
            self._disconnecting = True
            self.status.setText("Stopping camera…")
        else:
            device = self._selected_path()
            width, height = self.width_px.value(), self.height_px.value()
            if not device.startswith("/dev/") or bool(width) != bool(height):
                self.status.setText(
                    "Select a camera or enter a /dev/ path. Set both dimensions or leave both at Default."
                )
                return
            self.status.setText("Opening camera…")
            size = (width, height) if width and height else None
            self._submit(
                lambda: app.open_live_camera(Path(device), requested_size=size),
                self._connected,
            )
        self._refresh_actions()

    def _connected(self, result: app.Result[app.LiveCamera]) -> None:
        if isinstance(result, app.Failure):
            self._camera_error(self._diagnostics(result))
            return
        self._camera = result.value
        self._preferences.setValue("camera_device", str(result.value.device))
        self._preferences.setValue("camera_width", self.width_px.value())
        self._preferences.setValue("camera_height", self.height_px.value())
        width, height = result.value.image_size
        save_hint = " · Open a project to save captures" if self._store is None else ""
        self.status.setText(
            f"Live · {width} × {height} px · {result.value.pixel_format} · raw preview{save_hint}"
        )

    @staticmethod
    def _diagnostics(failure: app.Failure) -> str:
        return " ".join(f"{item.code}: {item.message}" for item in failure.diagnostics)

    def _camera_error(self, message: str) -> None:
        self._capture_revision = None
        self._disconnecting = self._camera is not None
        self.status.setText(
            message + " Check the device path and close other apps using the camera."
        )

    def _request_capture(self) -> None:
        self._capture_revision = self._worker.revision
        self.status.setText("Saving a full-resolution camera image…")
        self._refresh_actions()

    def _show_preview(self, result: app.Result[app.CameraPreview]) -> None:
        if isinstance(result, app.Failure):
            self._camera_error(self._diagnostics(result))
            return
        if self._disconnecting or self._exit_requested:
            return
        width, height = result.value.image_size
        image = QImage(
            result.value.gray8, width, height, width, QImage.Format.Format_Grayscale8
        )
        self.preview.setPixmap(
            QPixmap.fromImage(image).scaled(
                self.preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self._has_preview = True

    def _capture_finished(
        self, result: app.Result[tuple[app.ProjectSnapshot, app.SourceCapture]]
    ) -> None:
        self._capture_revision = None
        if isinstance(result, app.Failure):
            self.status.setText(self._diagnostics(result))
            if any(item.code == "CAMERA_UNAVAILABLE" for item in result.diagnostics):
                self._camera_error(self._diagnostics(result))
            return
        snapshot, source = result.value
        self._on_saved(snapshot, source)
        self._saved = True
        self.status.setText(
            f"Saved raw capture · revision {snapshot.revision} · {source.frame.captured_at}"
        )

    def _open_work_area(self) -> None:
        if self._complete is not None:
            # Finish the in-flight preview before opening the editor.
            self._edit_pending = True
            self.area_button.setEnabled(False)
        else:
            self._edit_on_frozen_capture()

    def _edit_on_frozen_capture(self) -> None:
        self._poll.stop()
        try:
            self._edit_work_area()
        finally:
            self._poll.start()

    def _step(self) -> None:
        if self._complete is not None:
            if not self._complete():
                return
            self._complete = None
        if self._exit_requested or self._disconnecting:
            self._edit_pending = False
            self._capture_revision = None
            if self._camera is not None:
                camera, self._camera = self._camera, None
                self._has_preview = False
                self.preview.setText("Camera stopped.")
                self._submit(camera.close, lambda _value: None)
            elif self._exit_requested:
                self._poll.stop()
                super().reject()
                return
            else:
                self._disconnecting = False
        elif self._edit_pending:
            self._edit_pending = False
            self._edit_on_frozen_capture()
        elif self._camera is not None:
            camera, store, revision = self._camera, self._store, self._capture_revision
            if store is not None and revision is not None:
                self._submit(
                    lambda: app.save_live_capture(camera, store, revision=revision),
                    self._capture_finished,
                )
            else:
                self._submit(
                    lambda: app.contract_result(camera.preview), self._show_preview
                )
        self._refresh_actions()

    def reject(self) -> None:
        self._exit_requested = True
        self._refresh_actions()
