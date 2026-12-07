"""Fit an original pixmap to its current viewport without stretching it."""

from PySide6.QtCore import Qt  # type: ignore[import-not-found]
from PySide6.QtGui import QPixmap, QResizeEvent  # type: ignore[import-not-found]
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget  # type: ignore[import-not-found]


class ImagePreview(QLabel):
    def __init__(self, placeholder: str, parent: QWidget) -> None:
        super().__init__(placeholder, parent)
        self._original: QPixmap | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setContentsMargins(8, 8, 8, 8)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setWordWrap(True)

    def show_image(self, image: QPixmap) -> None:
        self._original = image
        self._fit()

    def show_placeholder(self, message: str) -> None:
        self._original = None
        self.setText(message)

    def _fit(self) -> None:
        size = self.contentsRect().size()
        if self._original is not None and not size.isEmpty():
            self.setPixmap(
                self._original.scaled(
                    size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()
