"""Qt interaction for drafting a Work Area over a frozen source image."""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt  # type: ignore[import-not-found]
from PySide6.QtGui import (  # type: ignore[import-not-found]
    QColor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from datumtrace.geometry.model import PointPx, WorkArea
from datumtrace.project.wire import Digest


class WorkAreaCanvas(QWidget):
    """Image-coordinate rectangle and four-point editor with a frozen frame."""

    def __init__(
        self,
        image: QImage,
        area: WorkArea | None,
        *,
        boundary_margin_px: int = 10,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if image.isNull():
            raise ValueError("Work Area editor needs a valid frozen image.")
        self._image = QPixmap.fromImage(image.copy())
        self._size = (image.width(), image.height())
        self._initial_area = area
        self._points: list[PointPx] | None = (
            list(area.vertices_px) if area is not None else None
        )
        self._enabled = area.enabled if area is not None else True
        self._selection_mode = area.selection_mode if area is not None else "rectangle"
        self._margin = boundary_margin_px if area is None else area.boundary_margin_px
        self._drawing = False
        self._start: PointPx | None = None
        self._drag_vertex: int | None = None
        self._selected_vertex: int | None = None
        self._drag_origin: PointPx | None = None
        self._drag_points: list[PointPx] | None = None
        self._pan_origin: QPointF | None = None
        self._pan_offset = QPointF(0, 0)
        self._zoom = 1.0
        self._mode: str = self._selection_mode
        self.setMinimumSize(480, 320)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def image_size(self) -> tuple[int, int]:
        return self._size

    @property
    def points(self) -> tuple[PointPx, ...] | None:
        return None if self._points is None else tuple(self._points)

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode not in ("rectangle", "quadrilateral"):
            raise ValueError("Unsupported Work Area selection mode.")
        self._mode = mode
        self._drawing = False
        self._start = None
        self.update()

    def set_margin(self, margin: int) -> None:
        self._margin = margin
        self.update()

    def zoom_in(self) -> None:
        self._zoom = min(8.0, self._zoom * 1.2)
        self.update()

    def zoom_out(self) -> None:
        self._zoom = max(0.25, self._zoom / 1.2)
        self.update()

    def fit_view(self) -> None:
        self._zoom = 1.0
        self._pan_offset = QPointF(0, 0)
        self.update()

    def begin_new_selection(self) -> None:
        self._points = None
        self._enabled = True
        self._drawing = True
        self._start = None
        self.update()

    def reset_full_frame(self) -> None:
        self._points = [
            (-0.5, -0.5),
            (self._size[0] - 0.5, -0.5),
            (self._size[0] - 0.5, self._size[1] - 0.5),
            (-0.5, self._size[1] - 0.5),
        ]
        self._enabled = False
        self._selection_mode = "rectangle"
        self._mode = "rectangle"
        self._drawing = False
        self._start = None
        self.update()

    def to_work_area(
        self,
        *,
        boundary_margin_px: int,
        binding: tuple[Digest, str] | None = None,
    ) -> WorkArea:
        if self._points is None or len(self._points) != 4:
            raise ValueError("Draw a rectangle or place four ordered corners first.")
        requested_binding = (None, None) if binding is None else binding
        if self._initial_area is not None and (
            self._enabled == self._initial_area.enabled
            and self._selection_mode == self._initial_area.selection_mode
            and tuple(self._points) == self._initial_area.vertices_px
            and boundary_margin_px == self._initial_area.boundary_margin_px
            and requested_binding
            == (
                self._initial_area.imaging_signature,
                self._initial_area.pose_id,
            )
        ):
            return self._initial_area
        signature, pose_id = requested_binding
        return WorkArea.create(
            enabled=self._enabled,
            image_size=self._size,
            selection_mode=self._selection_mode,
            vertices_px=cast(
                tuple[PointPx, PointPx, PointPx, PointPx], tuple(self._points)
            ),
            boundary_margin_px=boundary_margin_px,
            imaging_signature=signature,
            pose_id=pose_id,
        )

    def _image_rect(self) -> QRectF:
        width, height = self._size
        scale = min(self.width() / width, self.height() / height) * self._zoom
        drawn = QSizeF(width * scale, height * scale)
        origin = QPointF(
            (self.width() - drawn.width()) / 2 + self._pan_offset.x(),
            (self.height() - drawn.height()) / 2 + self._pan_offset.y(),
        )
        return QRectF(origin, drawn)

    def _to_image(self, point: QPointF) -> PointPx:
        rect = self._image_rect()
        width, height = self._size
        return (
            min(
                width - 0.5,
                max(-0.5, (point.x() - rect.left()) * width / rect.width() - 0.5),
            ),
            min(
                height - 0.5,
                max(-0.5, (point.y() - rect.top()) * height / rect.height() - 0.5),
            ),
        )

    def _to_widget(self, point: PointPx) -> QPointF:
        rect = self._image_rect()
        width, height = self._size
        return QPointF(
            rect.left() + (point[0] + 0.5) * rect.width() / width,
            rect.top() + (point[1] + 0.5) * rect.height() / height,
        )

    def _nearest_vertex(self, point: QPointF) -> int | None:
        if self._points is None:
            return None
        for index, vertex in enumerate(self._points):
            if (self._to_widget(vertex) - point).manhattanLength() <= 18:
                return index
        return None

    def _inside_selection(self, point: QPointF) -> bool:
        if self._points is None:
            return False
        path = QPainterPath()
        path.addPolygon(QPolygonF([self._to_widget(p) for p in self._points]))
        path.closeSubpath()
        return path.contains(point)

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        image_rect = self._image_rect()
        painter.fillRect(self.rect(), QColor("#263943"))
        painter.drawPixmap(image_rect, self._image, QRectF(self._image.rect()))
        if self._points is None:
            painter.setPen(QColor("white"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Drag to select a rectangle, or click four ordered corners",
            )
            return

        polygon = QPolygonF([self._to_widget(point) for point in self._points])
        selected = QPainterPath()
        selected.addPolygon(polygon)
        selected.closeSubpath()
        full = QPainterPath()
        full.addRect(image_rect)
        painter.fillPath(full.subtracted(selected), QColor(8, 15, 20, 145))
        if self._margin > 0:
            # A dashed inner boundary communicates the safety margin without
            # changing the stored polygon or claiming calibrated dimensions.
            painter.save()
            painter.setClipPath(selected)
            painter.setPen(
                QPen(
                    QColor("#ffbf47"),
                    max(1, self._margin * 2 * image_rect.width() / self._size[0]),
                    Qt.PenStyle.DashLine,
                )
            )
            painter.drawPolygon(polygon)
            painter.restore()
        painter.setPen(QPen(QColor("#50e3c2"), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(polygon)
        painter.setBrush(QColor("#ffffff"))
        for point in self._points:
            painter.drawEllipse(self._to_widget(point), 9, 9)
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if event.button() == Qt.MouseButton.RightButton:
            self._pan_origin = position
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        image_point = self._to_image(position)
        if self._drawing:
            if self._mode == "quadrilateral":
                self._quad_click(image_point)
            else:
                self._start = image_point
                self._points = None
            return
        vertex = self._nearest_vertex(position)
        if vertex is not None and self._points is not None:
            self._drag_vertex = vertex
            self._selected_vertex = vertex
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            return
        if self._inside_selection(position) and self._points is not None:
            self._drag_origin = image_point
            self._drag_points = list(self._points)
            return
        self._drawing = True
        self._mode = "rectangle"
        self._start = image_point

    def _quad_click(self, point: PointPx) -> None:
        if self._points is None or not self._drawing or len(self._points) == 4:
            self._points = []
        self._points.append(point)
        self._enabled = True
        self._selection_mode = "quadrilateral"
        if len(self._points) == 4:
            self._drawing = False
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if self._pan_origin is not None:
            delta = position - self._pan_origin
            self._pan_offset += delta
            self._pan_origin = position
        elif self._drag_vertex is not None and self._points is not None:
            self._resize_vertex(self._drag_vertex, self._to_image(position))
            self._enabled = True
        elif self._drag_origin is not None and self._drag_points is not None:
            current = self._to_image(position)
            dx, dy = (
                current[0] - self._drag_origin[0],
                current[1] - self._drag_origin[1],
            )
            self._points = [(x + dx, y + dy) for x, y in self._drag_points]
        elif self._start is not None and self._drawing and self._mode == "rectangle":
            current = self._to_image(position)
            x0, y0 = self._start
            x1, y1 = current
            self._points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            self._enabled = True
            self._selection_mode = "rectangle"
        self.update()

    def _resize_vertex(self, index: int, point: PointPx) -> None:
        assert self._points is not None
        if self._selection_mode != "rectangle":
            self._points[index] = point
            return
        x, y = point
        self._points[index] = point
        if index == 0:
            self._points[1] = (self._points[1][0], y)
            self._points[3] = (x, self._points[3][1])
        elif index == 1:
            self._points[0] = (self._points[0][0], y)
            self._points[2] = (x, self._points[2][1])
        elif index == 2:
            self._points[1] = (x, self._points[1][1])
            self._points[3] = (self._points[3][0], y)
        else:
            self._points[0] = (self._points[0][0], y)
            self._points[2] = (x, self._points[2][1])

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        button = event.button()
        if button == Qt.MouseButton.RightButton:
            self._pan_origin = None
        elif button == Qt.MouseButton.LeftButton:
            self._drag_vertex = None
            self._drag_origin = None
            self._drag_points = None
            if self._start is not None and self._mode == "rectangle":
                self._drawing = False
            self._start = None
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        self._zoom = min(8.0, max(0.25, self._zoom * (1.15 if delta > 0 else 1 / 1.15)))
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._drawing = False
            self._start = None
            cast(QDialog, self.window()).reject()
            return
        if (
            self._selected_vertex is not None
            and event.key()
            in (
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
            )
            and self._points is not None
        ):
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            dx = (
                step
                if event.key() == Qt.Key.Key_Right
                else -step
                if event.key() == Qt.Key.Key_Left
                else 0
            )
            dy = (
                step
                if event.key() == Qt.Key.Key_Down
                else -step
                if event.key() == Qt.Key.Key_Up
                else 0
            )
            x, y = self._points[self._selected_vertex]
            self._resize_vertex(self._selected_vertex, (x + dx, y + dy))
            self._enabled = True
            self.update()
            return
        super().keyPressEvent(event)


class WorkAreaEditor(QDialog):
    """Draft, validate, and explicitly apply a Work Area selection."""

    def __init__(
        self,
        image: QImage,
        area: WorkArea | None = None,
        *,
        binding: tuple[Digest, str] | None = None,
        image_is_undistorted: bool = False,
        require_setup_confirmation: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            "Work Area · Undistorted preview"
            if image_is_undistorted
            else "Work Area · Raw source draft"
        )
        self.resize(960, 680)
        self._result: WorkArea | None = None
        self._binding = binding
        self._require_setup_confirmation = require_setup_confirmation
        self.canvas = WorkAreaCanvas(image, area, parent=self)
        self.mode = QComboBox(self)
        self.mode.addItem("Rectangle", "rectangle")
        self.mode.addItem("Four ordered corners", "quadrilateral")
        self.mode.currentIndexChanged.connect(
            lambda _index: self.canvas.set_mode(cast(str, self.mode.currentData()))
        )
        if area is not None:
            self.mode.setCurrentIndex(self.mode.findData(area.selection_mode))
        self.margin = QSpinBox(self)
        self.margin.setRange(0, 100000)
        self.margin.setValue(10 if area is None else area.boundary_margin_px)
        self.margin.valueChanged.connect(self.canvas.set_margin)
        self.validity = QLabel(
            (
                "Undistorted pixel coordinates · setup compatibility is unconfirmed."
                if image_is_undistorted
                else "Raw pixel coordinates · setup compatibility is unconfirmed."
            ),
            self,
        )
        self.validity.setWordWrap(True)
        self.confirm_setup = QCheckBox(
            "I confirm this image uses the current camera setup and the selection is correct in this undistorted view.",
            self,
        )
        self.confirm_setup.setVisible(binding is not None)
        if (
            binding is not None
            and area is not None
            and (area.imaging_signature, area.pose_id) == binding
        ):
            self.confirm_setup.setChecked(True)
        self.confirm_setup.toggled.connect(self._validate)
        self.apply_button = QPushButton("Apply", self)
        cancel = QPushButton("Cancel", self)
        reset = QPushButton("Reset full frame", self)
        new_selection = QPushButton("New selection", self)
        zoom_in = QPushButton("Zoom +", self)
        zoom_out = QPushButton("Zoom −", self)
        fit = QPushButton("Fit", self)
        self.apply_button.clicked.connect(self._apply)
        cancel.clicked.connect(self.reject)
        reset.clicked.connect(self._reset_full_frame)
        new_selection.clicked.connect(self.canvas.begin_new_selection)
        zoom_in.clicked.connect(self.canvas.zoom_in)
        zoom_out.clicked.connect(self.canvas.zoom_out)
        fit.clicked.connect(self.canvas.fit_view)
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Mode", self))
        controls.addWidget(self.mode)
        controls.addWidget(QLabel("Safety margin (px)", self))
        controls.addWidget(self.margin)
        controls.addWidget(new_selection)
        controls.addWidget(reset)
        controls.addWidget(zoom_in)
        controls.addWidget(zoom_out)
        controls.addWidget(fit)
        controls.addStretch(1)
        layout.addLayout(controls)
        layout.addWidget(self.canvas, 1)
        if binding is not None:
            layout.addWidget(self.confirm_setup)
        layout.addWidget(
            QLabel("Drag with right mouse button to pan; use wheel to zoom.", self)
        )
        layout.addWidget(self.validity)
        layout.addLayout(_dialog_buttons(cancel, self.apply_button))
        self._validate()
        self.canvas.installEventFilter(self)

    def _reset_full_frame(self) -> None:
        self.canvas.reset_full_frame()
        self.mode.setCurrentIndex(self.mode.findData("rectangle"))

    def eventFilter(self, watched: object, event: object) -> bool:
        if watched is self.canvas:
            self._validate()
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def _validate(self) -> None:
        try:
            self._result = self.canvas.to_work_area(
                boundary_margin_px=self.margin.value(),
                binding=(
                    self._binding
                    if self._binding is not None and self.confirm_setup.isChecked()
                    else None
                ),
            )
            self.validity.setText(
                f"Valid draft · {self._result.image_size[0]} × {self._result.image_size[1]} px · "
                f"margin {self._result.boundary_margin_px} px · "
                + (
                    "bound to the confirmed setup."
                    if self._result.imaging_signature is not None
                    else "unbound until setup is confirmed."
                )
            )
            needs_confirmation = (
                self._require_setup_confirmation
                and self._result.imaging_signature is None
            )
            if needs_confirmation:
                self.validity.setText(
                    "Confirm the camera setup above to apply this Work Area."
                )
            self.apply_button.setEnabled(not needs_confirmation)
        except (ValueError, RuntimeError) as error:
            self._result = None
            self.validity.setText(f"Invalid draft · {error}")
            self.apply_button.setEnabled(False)

    def _apply(self) -> None:
        self._validate()
        if self.apply_button.isEnabled():
            self.accept()

    @property
    def work_area(self) -> WorkArea | None:
        return self._result


def _dialog_buttons(cancel: QPushButton, apply: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addStretch(1)
    row.addWidget(cancel)
    row.addWidget(apply)
    return row
