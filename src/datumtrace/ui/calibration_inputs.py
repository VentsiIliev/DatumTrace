"""Editable calibration definitions using the same contracts as the CLI."""

from pathlib import Path

from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from datumtrace import app


def _millimetres(parent: QWidget) -> QDoubleSpinBox:
    field = QDoubleSpinBox(parent)
    field.setDecimals(6)
    field.setRange(0, 100000)
    field.setSpecialValueText("Enter measurement")
    field.setSuffix(" mm")
    return field


class BoardFields(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        form = QFormLayout(self)
        self.columns = QSpinBox(self)
        self.rows = QSpinBox(self)
        for count in (self.columns, self.rows):
            count.setRange(0, 1000)
            count.setSpecialValueText("Enter count")
        self.pitch_x = _millimetres(self)
        self.pitch_y = _millimetres(self)
        self.marker = _millimetres(self)
        self.dictionary = QComboBox(self)
        self.dictionary.setPlaceholderText("Select the printed board dictionary")
        self.dictionary.addItems(app.board_dictionaries())
        self.dictionary.setCurrentIndex(-1)
        self.measurement = QLineEdit(self)
        self.measurement.setPlaceholderText("ID of your board measurement record")
        form.addRow("Board width (squares)", self.columns)
        form.addRow("Board height (squares)", self.rows)
        form.addRow("Measured square pitch X", self.pitch_x)
        form.addRow("Measured square pitch Y", self.pitch_y)
        form.addRow("ArUco marker side", self.marker)
        form.addRow("ArUco dictionary", self.dictionary)
        form.addRow("Measurement ID", self.measurement)
        self.import_button = QPushButton("Import board definition…", self)
        form.addRow(self.import_button)

    def document(self) -> app.Result[app.WireDocument]:
        if (
            min(self.columns.value(), self.rows.value()) < 2
            or min(self.pitch_x.value(), self.pitch_y.value(), self.marker.value()) <= 0
            or self.dictionary.currentIndex() < 0
            or not self.measurement.text().strip()
        ):
            return app.Failure(
                (
                    app.diagnostic(
                        "INVALID_SCHEMA",
                        "project",
                        "Enter the board square counts, measured X/Y pitches, marker side, printed dictionary and measurement ID.",
                    ),
                )
            )
        return app.encode_contract(
            app.Slot.BOARD,
            {
                "schema": 1,
                "squares_x": self.columns.value(),
                "squares_y": self.rows.value(),
                "square_x_mm": self.pitch_x.value(),
                "square_y_mm": self.pitch_y.value(),
                "marker_mm": self.marker.value(),
                "dictionary": self.dictionary.currentText(),
                "measurement_id": self.measurement.text().strip(),
            },
        )

    def populate(self, document: app.WireDocument) -> None:
        values = document.as_dict()
        self.columns.setValue(values["squares_x"])
        self.rows.setValue(values["squares_y"])
        self.pitch_x.setValue(values["square_x_mm"])
        self.pitch_y.setValue(values["square_y_mm"])
        self.marker.setValue(values["marker_mm"])
        self.dictionary.setCurrentIndex(self.dictionary.findText(values["dictionary"]))
        self.measurement.setText(values["measurement_id"])


class ReferenceFields(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        form = QFormLayout(self)
        self.reference_id = QLineEdit(self)
        self.feature_id = QLineEdit("long-side", self)
        self.length = _millimetres(self)
        self.short_side = _millimetres(self)
        self.measurement = QLineEdit(self)
        self.measurement.setPlaceholderText("ID of the independent measurement")
        form.addRow("Reference ID", self.reference_id)
        form.addRow("Feature ID", self.feature_id)
        form.addRow("Measured long side", self.length)
        form.addRow("Measured short side", self.short_side)
        form.addRow("Measurement ID", self.measurement)
        self.import_button = QPushButton("Import reference definition…", self)
        form.addRow(self.import_button)

    def document(self) -> app.Result[app.WireDocument]:
        if min(self.length.value(), self.short_side.value()) <= 0 or not all(
            field.text().strip()
            for field in (self.reference_id, self.feature_id, self.measurement)
        ):
            return app.Failure(
                (
                    app.diagnostic(
                        "INVALID_SCHEMA",
                        "project",
                        "Enter the reference and feature IDs, measured long and short sides, and measurement ID.",
                    ),
                )
            )
        return app.encode_contract(
            app.Slot.REFERENCE,
            {
                "schema": 1,
                "reference_id": self.reference_id.text().strip(),
                "feature_id": self.feature_id.text().strip(),
                "kind": "rectangle_long_side",
                "length_mm": self.length.value(),
                "short_side_mm": self.short_side.value(),
                "measurement_id": self.measurement.text().strip(),
            },
        )

    def populate(self, document: app.WireDocument) -> None:
        values = document.as_dict()
        self.reference_id.setText(values["reference_id"])
        self.feature_id.setText(values["feature_id"])
        self.length.setValue(values["length_mm"])
        self.short_side.setValue(values["short_side_mm"])
        self.measurement.setText(values["measurement_id"])


def select_definition(
    parent: QWidget, slot: app.Slot, title: str
) -> app.Result[app.WireDocument] | None:
    filename, _ = QFileDialog.getOpenFileName(parent, title, "", "JSON (*.json)")
    return app.load_contract(slot, Path(filename)) if filename else None
