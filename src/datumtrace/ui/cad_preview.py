"""Interactive millimetre view of the geometry read back from the DXF."""

from math import ceil, cos, floor, log10, pi, sin, tan

from PySide6.QtCore import QLineF, QPointF, QRect, QRectF, Qt  # type: ignore[import-not-found]
from PySide6.QtGui import (  # type: ignore[import-not-found]
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QWidget,
)

from datumtrace import app


def _view_point(point_mm: tuple[float, float]) -> QPointF:
    return QPointF(point_mm[0], -point_mm[1])


def _geometry_path(
    primitive: app.Line | app.Arc | app.Circle,
) -> tuple[QPainterPath, tuple[QPointF, ...]]:
    path = QPainterPath()
    if isinstance(primitive, app.Line):
        start, end = _view_point(primitive.start_mm), _view_point(primitive.end_mm)
        path.moveTo(start)
        path.lineTo(end)
        return path, (start, end)

    center = _view_point(primitive.center_mm)
    radius = primitive.radius_mm
    bounds = QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)
    if isinstance(primitive, app.Circle):
        path.addEllipse(bounds)
        return path, (center,)

    def point(angle: float) -> QPointF:
        return center + QPointF(radius * cos(angle), -radius * sin(angle))

    def tangent(angle: float) -> QPointF:
        return QPointF(-radius * sin(angle), -radius * cos(angle))

    # Keep the joins at the actual DXF coordinates. Qt's arcTo can shift the
    # endpoints of partial arcs when it splits its internal ellipse path.
    count = max(1, ceil(abs(primitive.sweep_rad) / (pi / 4)))
    sweep = primitive.sweep_rad / count
    handle = (4 / 3) * tan(sweep / 4)
    start = point(primitive.start_rad)
    path.moveTo(start)
    for index in range(count):
        begin = primitive.start_rad + index * sweep
        end_angle = primitive.start_rad + (index + 1) * sweep
        path.cubicTo(
            point(begin) + tangent(begin) * handle,
            point(end_angle) - tangent(end_angle) * handle,
            point(end_angle),
        )
    return path, (start, path.currentPosition())


class CadPreview(QGraphicsView):
    """Render DXF primitives and their snap points without rasterizing the view."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._outline: QGraphicsPathItem | None = None
        self._vertices: list[QGraphicsEllipseItem] = []
        self._show_vertices = True
        self._zoom = 1.0
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName("DXF preview in millimetres")
        self.setToolTip(
            "Scroll to zoom, drag to pan, or hover over a point for coordinates."
        )
        self.set_dark(False)

    def set_dark(self, dark: bool) -> None:
        colors = (
            ("#111b24", "#263745", "#41596b", "#d9eff6", "#69deec")
            if dark
            else ("#f5f8fa", "#dbe4e9", "#a9bac5", "#203747", "#007e91")
        )
        self._background, self._grid, self._axes, self._line, self._point = map(
            QColor, colors
        )
        self._style_geometry()
        self.viewport().update()

    def clear_geometry(self) -> None:
        self._outline = None
        self._vertices.clear()
        self._scene.clear()
        self._scene.setSceneRect(QRectF())
        self.resetTransform()
        self._zoom = 1.0

    def show_geometry(
        self, primitives: tuple[app.Line | app.Arc | app.Circle, ...]
    ) -> None:
        self.clear_geometry()
        outline = QPainterPath()
        endpoints: dict[tuple[float, float], QPointF] = {}
        for primitive in primitives:
            path, points = _geometry_path(primitive)
            outline.addPath(path)
            for point in points:
                endpoints.setdefault((round(point.x(), 9), round(point.y(), 9)), point)
        if outline.isEmpty():
            return
        self._outline = self._scene.addPath(outline)
        for point in endpoints.values():
            item = self._scene.addEllipse(-2.5, -2.5, 5, 5)
            item.setPos(point)
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            item.setToolTip(f"X {point.x():.3f} mm, Y {-point.y():.3f} mm")
            self._vertices.append(item)
        self._style_geometry()
        self.set_vertices_visible(self._show_vertices)
        self.fit_geometry()

    def _style_geometry(self) -> None:
        if self._outline is None:
            return
        pen = QPen(self._line, 1.5)
        pen.setCosmetic(True)
        self._outline.setPen(pen)
        for item in self._vertices:
            item.setPen(QPen(self._point))
            item.setBrush(QBrush(self._background))

    def set_vertices_visible(self, visible: bool) -> None:
        self._show_vertices = visible
        for marker in self._vertices:
            marker.setVisible(visible)

    def fit_geometry(self) -> None:
        if self._outline is None:
            return
        bounds = self._outline.path().boundingRect()
        margin = max(bounds.width(), bounds.height()) * 0.06
        padded = bounds.adjusted(-margin, -margin, margin, margin)
        self._scene.setSceneRect(padded)
        self.resetTransform()
        self.fitInView(padded, Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = 1.0

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._zoom == 1.0:
            self.fit_geometry()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._outline is not None:
            zoom = min(
                64.0, max(0.5, self._zoom * 1.2 ** (event.angleDelta().y() / 120))
            )
            factor = zoom / self._zoom
            self.scale(factor, factor)
            self._zoom = zoom
        event.accept()

    def drawBackground(self, painter: QPainter, exposed: QRectF | QRect) -> None:
        rect = QRectF(exposed)
        painter.fillRect(rect, self._background)
        if self._outline is None:
            return
        suggested = 55 / self.transform().m11()
        decade = 10.0 ** floor(log10(suggested))
        spacing = next(
            multiplier * decade
            for multiplier in (1, 2, 5, 10)
            if multiplier * decade >= suggested
        )
        vertical = [
            QLineF(index * spacing, rect.top(), index * spacing, rect.bottom())
            for index in range(
                ceil(rect.left() / spacing), floor(rect.right() / spacing) + 1
            )
            if index != 0
        ]
        horizontal = [
            QLineF(rect.left(), index * spacing, rect.right(), index * spacing)
            for index in range(
                ceil(rect.top() / spacing), floor(rect.bottom() / spacing) + 1
            )
            if index != 0
        ]
        pen = QPen(self._grid, 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawLines(vertical + horizontal)
        pen.setColor(self._axes)
        painter.setPen(pen)
        painter.drawLine(QLineF(0, rect.top(), 0, rect.bottom()))
        painter.drawLine(QLineF(rect.left(), 0, rect.right(), 0))
