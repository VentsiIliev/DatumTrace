"""Desktop preferences and editor for calibration fitting limits."""

import json
from dataclasses import asdict

from PySide6.QtCore import QSettings  # type: ignore[import-not-found]
from PySide6.QtWidgets import (  # type: ignore[import-not-found]
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from datumtrace import app

_KEY = "calibration/fit_limits"
_FIELDS = (
    ("training_rms_px", "Intrinsics training RMS limit", " px"),
    ("holdout_rms_px", "Intrinsics hold-out RMS limit", " px"),
    ("inlier_residual_mm", "Plane inlier residual threshold", " mm"),
    ("inliers_percent", "Minimum plane training inliers", " %"),
    ("holdout_rms_mm", "Plane hold-out RMS limit", " mm"),
    ("holdout_max_mm", "Plane hold-out maximum residual", " mm"),
)


def load_limits(
    preferences: QSettings | None,
) -> tuple[app.IntrinsicsLimits, app.PlaneLimits]:
    if preferences is not None:
        try:
            intrinsics, plane = json.loads(str(preferences.value(_KEY, "[]")))
            return app.IntrinsicsLimits(**intrinsics), app.PlaneLimits(**plane)
        except (TypeError, ValueError):
            pass
    return app.IntrinsicsLimits(), app.PlaneLimits()


def edit_limits(
    parent: QWidget,
    current: tuple[app.IntrinsicsLimits, app.PlaneLimits],
    preferences: QSettings | None,
) -> tuple[app.IntrinsicsLimits, app.PlaneLimits]:
    dialog = QDialog(parent)
    dialog.setWindowTitle("Advanced calibration limits")
    layout = QVBoxLayout(dialog)
    info = QLabel(
        "Changes apply to the next fit. Use the documented qualification limits for G1.",
        dialog,
    )
    info.setWordWrap(True)
    layout.addWidget(info)
    form = QFormLayout()
    layout.addLayout(form)
    fields: dict[str, QSpinBox | QDoubleSpinBox] = {}
    values = {**asdict(current[0]), **asdict(current[1])}
    spin: QSpinBox | QDoubleSpinBox
    for key, label, unit in _FIELDS:
        if key == "inliers_percent":
            spin = QSpinBox(dialog)
            spin.setRange(1, 100)
        else:
            spin = QDoubleSpinBox(dialog)
            spin.setDecimals(4)
            spin.setRange(0.0001, 1000.0)
        spin.setSuffix(unit)
        spin.setValue(values[key])
        fields[key] = spin
        form.addRow(label, spin)

    def reset_defaults() -> None:
        defaults = {**asdict(app.IntrinsicsLimits()), **asdict(app.PlaneLimits())}
        for key, field in fields.items():
            field.setValue(defaults[key])

    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok
        | QDialogButtonBox.StandardButton.Cancel
        | QDialogButtonBox.StandardButton.RestoreDefaults,
        dialog,
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
        reset_defaults
    )
    layout.addWidget(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return current
    intrinsics = app.IntrinsicsLimits(
        float(fields["training_rms_px"].value()),
        float(fields["holdout_rms_px"].value()),
    )
    plane = app.PlaneLimits(
        float(fields["inlier_residual_mm"].value()),
        int(fields["inliers_percent"].value()),
        float(fields["holdout_rms_mm"].value()),
        float(fields["holdout_max_mm"].value()),
    )
    if preferences is not None:
        preferences.setValue(_KEY, json.dumps([asdict(intrinsics), asdict(plane)]))
    return intrinsics, plane
