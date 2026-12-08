"""Live V4L2 preview and raw project capture on the workspace worker."""

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar, cast
from urllib.parse import quote

from PySide6.QtCore import QSettings, Qt, QTimer, Signal  # type: ignore[import-not-found]
from PySide6.QtGui import QImage, QPixmap  # type: ignore[import-not-found]
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from datumtrace import app
from datumtrace.ui.image_preview import ImagePreview

T = TypeVar("T")


class CameraDialog(QDialog):
    preview_ready = Signal(QPixmap)

    def __init__(
        self,
        worker: app.SingleWorker,
        store: app.ProjectStore | None,
        preferences: QSettings,
        on_saved: Callable[[app.ProjectSnapshot, app.SourceCapture], None],
        edit_work_area: Callable[[], None],
        parent: QWidget | None = None,
        *,
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Camera preview and capture")
        self.resize(820, 660)
        self._worker = worker
        self._embedded = embedded
        self._shutdown: Callable[[], None] | None = None
        self._settings_window: QDialog | None = None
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
        self._request_settings_read = False
        self._start_measurement = False
        self._measurement_ready: Callable[[bool], None] | None = None
        self._controls_pending: dict[str, int] | None = None
        self._preset_pending: Callable[[], None] | None = None
        self._preset_busy = False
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
        high_resolution = self.width_px.value() > 640 or self.height_px.value() > 480
        self._prefer_fast = QCheckBox(
            "Use fast MJPG preview when starting the camera", self
        )
        self._prefer_fast.setChecked(
            bool(preferences.value("camera_fast_preview", high_resolution, type=bool))
        )
        self._measurement_button = QPushButton("Switch to uncompressed", self)
        self._measurement_button.clicked.connect(self._switch_to_measurement)
        self._measurement_button.hide()
        self.preview = ImagePreview("Start the camera to see the live image.", self)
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
        layout = QVBoxLayout(self)
        if embedded:
            self._form.addRow(self._prefer_fast)
            self.setWindowFlags(Qt.WindowType.Widget)
            settings = QDialog(self)
            settings.setWindowTitle("Camera settings")
            settings.resize(610, 680)
            self._settings_window = settings
            settings_layout = QVBoxLayout(settings)
            settings_layout.addLayout(self._form)
            settings_layout.addWidget(self.connect_button)
            settings_layout.addWidget(self._measurement_button)
            presets = QFormLayout()
            self._preset_role = QComboBox(settings)
            self._preset_role.addItem("Calibration", "calibration")
            self._preset_role.addItem("Part capture", "capture")
            self._preset_role.currentIndexChanged.connect(self._refresh_presets)
            presets.addRow("Camera preset", self._preset_role)
            preset_buttons = QHBoxLayout()
            self._save_preset = QPushButton("Save current controls", settings)
            self._save_preset.clicked.connect(self._queue_save_preset)
            self._apply_preset = QPushButton("Apply preset", settings)
            self._apply_preset.clicked.connect(self._queue_apply_preset)
            preset_buttons.addWidget(self._save_preset)
            preset_buttons.addWidget(self._apply_preset)
            presets.addRow(preset_buttons)
            self._preset_status = QLabel(settings)
            self._preset_status.setWordWrap(True)
            presets.addRow(self._preset_status)
            settings_layout.addLayout(presets)
            self._readback_label = QLabel(
                "Start the camera to read its controls.", settings
            )
            self._readback_label.setWordWrap(True)
            settings_layout.addWidget(self._readback_label)
            self._control_scroll = QScrollArea(settings)
            self._control_scroll.setWidgetResizable(True)
            settings_layout.addWidget(self._control_scroll, 1)
            self._apply_controls = QPushButton("Apply camera controls", settings)
            self._apply_controls.setEnabled(False)
            self._apply_controls.clicked.connect(self._write_controls)
            settings_layout.addWidget(self._apply_controls)
            settings_layout.addWidget(self.close_button)
            self.close_button.clicked.disconnect(self.reject)
            self.close_button.clicked.connect(settings.reject)
            self._control_fields: dict[str, tuple[QSpinBox | QComboBox, int]] = {}
            self._refresh_presets()
            self.area_button.hide()
            self.capture_button.hide()
        else:
            layout.addLayout(self._form)
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.status)
        if not embedded:
            self._prefer_fast.hide()
        if not embedded:
            actions = QHBoxLayout()
            actions.addWidget(self.connect_button)
            actions.addWidget(self.capture_button)
            actions.addWidget(self.area_button)
            actions.addStretch()
            actions.addWidget(self.close_button)
            layout.addLayout(actions)
        self._poll = QTimer(self)
        self._poll.setInterval(33)
        self._poll.timeout.connect(self._step)
        self._poll.start()
        saved_path = str(preferences.value("camera_device", ""))
        self._find_devices(saved_path, auto_start=embedded and bool(saved_path))

    def _selected_path(self) -> str:
        path = self.device.currentData()
        return self.device_path.text().strip() if path is None else str(path)

    def _sync_device_path(self) -> None:
        self._form.setRowVisible(self.device_path, self.device.currentData() is None)
        self.device.setToolTip(self._selected_path())

    def _refresh_devices(self) -> None:
        self._find_devices(self._selected_path())

    def _find_devices(self, selected_path: str, *, auto_start: bool = False) -> None:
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
            if auto_start and not self._exit_requested:
                self._toggle()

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
        self._prefer_fast.setEnabled(editable)
        self.connect_button.setText("Stop camera" if active else "Start camera")
        switching = self._measurement_ready is not None
        self.connect_button.setEnabled(
            not switching and (editable or (active and not stopping))
        )
        self.capture_button.setEnabled(
            self._store is not None
            and self._active_camera is not None
            and self._has_preview
            and self._capture_revision is None
            and not self._preset_busy
            and not switching
            and not stopping
        )
        self.area_button.setEnabled(
            self._saved and self._capture_revision is None and not stopping
        )
        self.close_button.setEnabled(not self._exit_requested)
        self._measurement_button.setVisible(
            self._embedded and self.preview_is_compressed
        )
        self._measurement_button.setEnabled(not stopping and not switching)

    def _submit(
        self,
        operation: Callable[[], T],
        receive: Callable[[T], None],
        *,
        obsolete: Callable[[], None] | None = None,
    ) -> None:
        future = self._worker.submit_explicit(
            None,
            lambda _snapshot, _cancelled: operation(),
            revision=self._worker.revision,
        )

        def complete() -> bool:
            if not future.done():
                return False
            self._complete = None
            try:
                outcome = future.result()
            except Exception as error:  # noqa: BLE001 - display unexpected worker failures.
                self._camera_error(str(error))
                return True
            if outcome.status == "completed":
                receive(cast(T, outcome.value))
            elif obsolete is not None:
                obsolete()
            return True

        self._complete = complete

    def _toggle(self) -> None:
        if self._camera is not None:
            self._disconnecting = True
            self.status.setText("Stopping camera…")
        else:
            self._open_camera(fast=self._embedded and self._prefer_fast.isChecked())
        self._refresh_actions()

    def _open_camera(self, *, fast: bool) -> None:
        device = self._selected_path()
        width, height = self.width_px.value(), self.height_px.value()
        if not device.startswith("/dev/") or bool(width) != bool(height):
            self.status.setText(
                "Select a camera or enter a /dev/ path. Set both dimensions or leave both at Default."
            )
            self._finish_measurement(False)
            return
        self.status.setText("Opening camera…")
        size = (width, height) if width and height else None

        def open_stream() -> app.Result[app.LiveCamera]:
            if fast:
                result = app.open_live_camera(
                    Path(device), requested_size=size, preview_only=True
                )
                if isinstance(result, app.Ok):
                    return result
            return app.open_live_camera(Path(device), requested_size=size)

        self._submit(
            open_stream,
            lambda result: self._connected(result, fast_requested=fast),
            obsolete=lambda: self._camera_error(
                "The setup changed while opening the camera."
            ),
        )

    def _switch_to_measurement(self) -> None:
        self.prepare_measurement(lambda _ready: None)

    def prepare_measurement(self, finished: Callable[[bool], None]) -> None:
        """Switch a fast preview to a fresh uncompressed stream if needed."""
        if self._measurement_ready is not None:
            finished(False)
        elif self.live_camera is not None:
            finished(True)
        elif self.preview_is_compressed:
            self._measurement_ready = finished
            self._start_measurement = True
            self._disconnecting = True
            self.status.setText("Opening the uncompressed camera stream…")
            self._refresh_actions()
        else:
            finished(False)

    def _finish_measurement(self, ready: bool) -> None:
        finished, self._measurement_ready = self._measurement_ready, None
        if finished is not None:
            finished(ready)

    def _connected(
        self, result: app.Result[app.LiveCamera], *, fast_requested: bool
    ) -> None:
        if isinstance(result, app.Failure):
            self._camera_error(self._diagnostics(result))
            return
        self._camera = result.value
        self._refresh_presets()
        self._preferences.setValue("camera_device", str(result.value.device))
        self._preferences.setValue("camera_width", self.width_px.value())
        self._preferences.setValue("camera_height", self.height_px.value())
        if self._embedded:
            self._preferences.setValue(
                "camera_fast_preview", self._prefer_fast.isChecked()
            )
        width, height = result.value.image_size
        save_hint = " · Open a project to save captures" if self._store is None else ""
        mode = "fast preview only" if result.value.preview_only else "uncompressed"
        if fast_requested and not result.value.preview_only:
            mode += " · MJPG unavailable at this size"
        self._poll.setInterval(10 if result.value.preview_only else 33)
        self.status.setText(
            f"Live · {width} × {height} px · {result.value.pixel_format} · {mode}{save_hint}"
        )
        if (
            self._settings_window is not None
            and self._settings_window.isVisible()
            and not self._exit_requested
        ):
            self._read_controls()

    @property
    def live_camera(self) -> app.LiveCamera | None:
        return None if self.preview_is_compressed else self._active_camera

    @property
    def preview_is_compressed(self) -> bool:
        return self._active_camera is not None and self._active_camera.preview_only

    @property
    def _active_camera(self) -> app.LiveCamera | None:
        return None if self._disconnecting or self._exit_requested else self._camera

    @property
    def capture_pending(self) -> bool:
        return (
            self._capture_revision is not None
            or self._preset_busy
            or self._measurement_ready is not None
        )

    def _preset_key(self, camera: app.LiveCamera) -> str:
        role = self._preset_role.currentData()
        width, height = camera.image_size
        device = quote(str(camera.device), safe="")
        return f"camera_presets/{role}/{width}x{height}-{camera.pixel_format}/{device}"

    def _refresh_presets(self) -> None:
        if self._settings_window is None:
            return
        camera = self.live_camera
        saved = camera is not None and self._preferences.contains(
            self._preset_key(camera)
        )
        self._preset_role.setEnabled(not self._preset_busy)
        self._save_preset.setEnabled(camera is not None and not self._preset_busy)
        self._apply_preset.setEnabled(saved and not self._preset_busy)
        self._save_preset.setText(
            "Replace saved preset" if saved else "Save current controls"
        )
        if not self._preset_busy:
            self._preset_status.setText(
                "Switch to uncompressed to use presets."
                if camera is None
                else "Preset saved for this camera and mode."
                if saved
                else "No preset saved for this camera and mode."
            )

    def _begin_preset(self, operation: Callable[[], None]) -> None:
        self._preset_busy = True
        self._preset_pending = operation
        self._preset_status.setText("Reading camera settings…")
        self._apply_controls.setEnabled(False)
        self._refresh_presets()
        self._refresh_actions()

    def _finish_preset(self, message: str) -> None:
        self._preset_busy = False
        self._refresh_presets()
        self._preset_status.setText(message)

    def _queue_save_preset(self) -> None:
        camera = self.live_camera
        if camera is None or self._preset_busy:
            return
        key, role = self._preset_key(camera), self._preset_role.currentText()

        def finish(result: app.Result[app.CameraPreset]) -> None:
            self._apply_controls.setEnabled(bool(self._control_fields))
            if isinstance(result, app.Failure):
                self._finish_preset(self._diagnostics(result))
                return
            self._preferences.setValue(key, result.value.to_settings())
            self._finish_preset(f"Saved {role} preset from the camera readbacks.")

        self._begin_preset(
            lambda: self._submit(
                lambda: app.contract_result(camera.save_preset),
                finish,
                obsolete=self._preset_obsolete,
            )
        )

    def _queue_apply_preset(self) -> None:
        camera = self.live_camera
        if camera is None or self._preset_busy:
            return
        data = str(self._preferences.value(self._preset_key(camera), ""))
        role = self._preset_role.currentText()
        session = camera.session_id

        def finish(result: app.Result[app.CameraDiagnostics]) -> None:
            self._write_controls_finished(result)
            if isinstance(result, app.Failure):
                self._finish_preset(self._diagnostics(result))
                return
            self._finish_preset(
                f"Applied {role} preset. Verify the new session before converting."
                if camera.session_id != session
                else f"The camera already matches the {role} preset."
            )

        self._begin_preset(
            lambda: self._submit(
                lambda: app.contract_result(
                    lambda: camera.apply_preset(app.CameraPreset.from_settings(data))
                ),
                finish,
                obsolete=self._preset_obsolete,
            )
        )

    def _preset_obsolete(self) -> None:
        self._finish_preset("The workspace changed. Read the camera settings again.")

    def open_settings(self) -> None:
        if self._settings_window is not None:
            self._settings_window.open()
            self._request_settings_read = True

    def _read_controls(self) -> None:
        camera = self._active_camera
        if camera is not None:
            self._apply_controls.setEnabled(False)
            self._submit(lambda: app.contract_result(camera.setup), self._show_controls)

    def _show_controls(
        self, result: app.Result[app.CameraDiagnostics], *, write_error: str = ""
    ) -> None:
        if isinstance(result, app.Failure):
            self._readback_label.setText(
                " ".join(filter(None, (write_error, self._diagnostics(result))))
            )
            return
        self._control_fields.clear()
        panel = QWidget()
        controls = QFormLayout(panel)
        self._control_scroll.setWidget(panel)
        width, height = result.value.image_size
        mode = f"Current mode: {width} × {height} px · {result.value.pixel_format}"
        if not result.value.controls:
            mode += " · Camera control readbacks unavailable."
        self._readback_label.setText(f"{mode}\n{write_error}" if write_error else mode)
        for control in result.value.controls:
            name = control.name.replace("_", " ").capitalize()
            if not app.control_editable(control) or control.value is None:
                controls.addRow(
                    name,
                    QLabel(
                        "Unavailable" if control.value is None else str(control.value),
                        panel,
                    ),
                )
                continue
            field: QSpinBox | QComboBox
            choices = (
                ((0, "Off"), (1, "On")) if control.kind == "bool" else control.choices
            )
            if choices:
                field = QComboBox(panel)
                for value, label in choices:
                    field.addItem(label, value)
                index = field.findData(control.value)
                if index < 0:
                    controls.addRow(
                        name, QLabel(f"Unrecognized value ({control.value})", panel)
                    )
                    continue
                field.setCurrentIndex(index)
            else:
                if control.minimum is None or control.maximum is None:
                    continue
                field = QSpinBox(panel)
                field.setRange(control.minimum, control.maximum)
                field.setSingleStep(control.step or 1)
                field.setValue(control.value)
            controls.addRow(name, field)
            self._control_fields[control.name] = (field, control.value)
        self._apply_controls.setEnabled(bool(self._control_fields))

    def _write_controls(self) -> None:
        if self._active_camera is None or self._preset_busy:
            return
        changes: dict[str, int] = {}
        for name, (field, before) in self._control_fields.items():
            value = (
                field.value()
                if isinstance(field, QSpinBox)
                else cast(int, field.currentData())
            )
            if value != before:
                changes[name] = value
        if not changes:
            return
        self._controls_pending = changes
        self._apply_controls.setEnabled(False)

    def _write_controls_finished(
        self, result: app.Result[app.CameraDiagnostics]
    ) -> None:
        if isinstance(result, app.Failure):
            camera = self._active_camera
            message = self._diagnostics(result)
            self.status.setText(
                "A camera setting was rejected. Check the current values before verifying the session."
            )
            if camera is not None:
                self._submit(
                    lambda: app.contract_result(camera.setup),
                    lambda refreshed: self._show_controls(
                        refreshed, write_error=message
                    ),
                )
            else:
                self._show_controls(result)
        else:
            self._show_controls(result)
            self.status.setText(
                "Camera controls read. Verify the session again after any changes."
            )

    def shutdown(self, finished: Callable[[], None]) -> None:
        self._shutdown = finished
        self.reject()

    @staticmethod
    def _diagnostics(failure: app.Failure) -> str:
        return " ".join(f"{item.code}: {item.message}" for item in failure.diagnostics)

    def _camera_error(self, message: str) -> None:
        self._capture_revision = None
        self._start_measurement = False
        self._disconnecting = self._camera is not None
        self.status.setText(
            message + " Check the device path and close other apps using the camera."
        )
        self._finish_measurement(False)

    def _request_capture(self) -> None:
        self.prepare_measurement(self._queue_capture)

    def _queue_capture(self, ready: bool) -> None:
        if not ready:
            return
        self._capture_revision = self._worker.revision
        self.status.setText("Saving a full-resolution camera image…")
        self._refresh_actions()

    def _capture_obsolete(self) -> None:
        self._capture_revision = None
        self.status.setText("The setup changed before the capture could be saved.")

    def _show_preview(self, result: app.Result[app.CameraPreview]) -> None:
        if isinstance(result, app.Failure):
            self._camera_error(self._diagnostics(result))
            return
        if self._disconnecting or self._exit_requested:
            return
        width, height = result.value.image_size
        image = QImage(
            result.value.gray8, width, height, width, QImage.Format.Format_Grayscale8
        ).copy()
        pixmap = QPixmap.fromImage(image)
        self.preview.show_image(pixmap)
        self.preview_ready.emit(pixmap)
        self._has_preview = True
        if self.live_camera is not None:
            self._finish_measurement(True)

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
            if self._complete is not None:
                return
        if self._exit_requested or self._disconnecting:
            self._edit_pending = False
            self._preset_pending = None
            self._preset_busy = False
            self._capture_revision = None
            if self._camera is not None:
                camera, self._camera = self._camera, None
                self._has_preview = False
                self.preview.show_placeholder("Camera stopped.")
                self._submit(camera.close, lambda _value: None)
            elif self._exit_requested:
                self._finish_measurement(False)
                self._poll.stop()
                if self._shutdown is not None:
                    self._shutdown()
                    return
                super().reject()
                return
            else:
                self._disconnecting = False
                if self._settings_window is not None:
                    self._readback_label.setText(
                        "Start the camera to read its controls."
                    )
                    self._apply_controls.setEnabled(False)
                    self._refresh_presets()
                if self._start_measurement:
                    self._start_measurement = False
                    self._open_camera(fast=False)
        elif self._request_settings_read:
            self._request_settings_read = False
            self._read_controls()
        elif self._controls_pending is not None:
            configured, changes = self._active_camera, self._controls_pending
            self._controls_pending = None
            if configured is not None:
                self._submit(
                    lambda: app.contract_result(
                        lambda: configured.set_controls(changes)
                    ),
                    self._write_controls_finished,
                )
        elif self._preset_pending is not None:
            operation, self._preset_pending = self._preset_pending, None
            operation()
        elif self._edit_pending:
            self._edit_pending = False
            self._edit_on_frozen_capture()
        elif self._camera is not None:
            camera, store, revision = self._camera, self._store, self._capture_revision
            if store is not None and revision is not None:
                self._submit(
                    lambda: app.save_live_capture(camera, store, revision=revision),
                    self._capture_finished,
                    obsolete=self._capture_obsolete,
                )
            else:
                self._submit(
                    lambda: app.contract_result(camera.preview), self._show_preview
                )
        self._refresh_actions()

    def reject(self) -> None:
        self._exit_requested = True
        self._refresh_actions()
