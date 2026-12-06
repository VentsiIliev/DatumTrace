"""Run #29 measurements on a developer machine with the optional GUI installed."""

from __future__ import annotations

import argparse
import json
import math
import platform
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from typing import TypeVar
from unittest.mock import patch

import cv2
import numpy as np
from PySide6.QtCore import QEventLoop, Qt, QTimer, qVersion
from PySide6.QtGui import QPaintEvent, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from datumtrace import app
from datumtrace.ui.export_dialog import ExportDialog

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"
SIZE = (1920, 1080)
SETTINGS = app.DetectionSettings(128, "dark_on_light")
T = TypeVar("T")


def checked(result: app.Result[T]) -> T:
    if isinstance(result, app.Failure):
        raise app.ContractError(result.diagnostics[0])
    return result.value


def synthetic_case(
    directory: Path, cropped: bool
) -> tuple[app.Frame, app.WireDocument, app.CaptureRecord, app.WorkArea | None]:
    width, height = SIZE
    gray = np.full((height, width), 240, dtype=np.uint8)
    gray[413:645, 778:1142] = 18
    gray[413:478, 1030:1142] = 240
    cv2.circle(gray, (880, 524), 28, 240, -1)
    source = directory / "synthetic-2mp.png"
    if not cv2.imwrite(str(source), gray):
        raise RuntimeError("Could not write synthetic input.")
    source_id = "synthetic-performance-camera"
    frame = checked(app.read_frame(source, source_id=source_id))

    # Reuse the schema fixture's synthetic stage evidence, adapting its geometry.
    values = json.loads((FIXTURES / "calibration.json").read_bytes())
    values["camera"].update(source_id=source_id, image_size=list(SIZE))
    values["intrinsics"].update(
        K=[[1600.0, 0.0, 959.5], [0.0, 1600.0, 539.5], [0.0, 0.0, 1.0]],
        dist=[-0.05, 0.0, 0.0, 0.0, 0.0],
    )
    values["plane"].update(
        H=[[0.1, 0.0, 0.0], [0.0, -0.1, 108.0], [0.0, 0.0, 1.0]],
        hull_mm=[[2.0, 2.0], [190.0, 2.0], [190.0, 106.0], [2.0, 106.0]],
    )
    verification = values.pop("verification")
    values["verification"] = None
    profile = checked(app.encode_contract(app.Slot.CALIBRATION, values))
    verification["calibration_sha256"] = app.calibration_digest(profile)
    values["verification"] = verification
    profile = checked(app.encode_contract(app.Slot.CALIBRATION, values))
    when = datetime.fromisoformat(verification["verified_at"]) + timedelta(minutes=1)
    capture = checked(
        app.attest_file_capture(
            frame,
            profile,
            session_id=verification["session_id"],
            captured_at=when,
            confirmed=True,
            now=when,
        )
    )
    area = None
    if cropped:
        area = app.WorkArea.create(
            enabled=True,
            image_size=SIZE,
            selection_mode="rectangle",
            vertices_px=(
                (639.5, 299.5),
                (1279.5, 299.5),
                (1279.5, 779.5),
                (639.5, 779.5),
            ),
            boundary_margin_px=10,
            imaging_signature=capture.imaging_signature,
            pose_id=capture.pose_id,
        )
    return frame, profile, capture, area


class PaintedPreview(QLabel):
    """Timestamp an actual Qt paint after the new overlay reaches the widget."""

    painted: Callable[[], None] | None = None

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.painted is not None:
            painted, self.painted = self.painted, None
            painted()


def measure_preview(
    inputs: tuple[app.Frame, app.WireDocument, app.CaptureRecord, app.WorkArea | None],
    runs: int,
) -> dict[str, object]:
    frame, profile, capture, area = inputs
    preview = PaintedPreview()
    preview.setWindowTitle("DatumTrace synthetic performance preview")
    preview.setFixedSize(960, 540)
    preview.show()
    worker = app.SingleWorker()
    samples = []
    geometry = None
    stats = None

    def detect(
        _snapshot: object, _cancelled: Event
    ) -> tuple[app.DetectionResult, float]:
        started = perf_counter()
        result = app.detect(frame, profile, SETTINGS, capture=capture, work_area=area)
        return result, (perf_counter() - started) * 1000

    def measure_one() -> tuple[app.DetectionResult, dict[str, float]]:
        loop = QEventLoop()
        poll = QTimer()
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        errors: list[Exception] = []
        painted_at: list[float] = []
        started = perf_counter()
        future = worker.submit_preview(None, detect, revision=worker.revision)

        def paint_result() -> None:
            if not future.done():
                return
            poll.stop()
            try:
                outcome = future.result()
                if outcome.value is None or not worker.is_current(outcome.token):
                    raise RuntimeError(f"Preview was {outcome.status}.")
                result, _ = outcome.value
                image = QPixmap()
                if result.overlay_png is None or not image.loadFromData(
                    result.overlay_png, "PNG"
                ):
                    raise RuntimeError(
                        f"Preview overlay unavailable: {result.diagnostics}"
                    )
                if (image.width(), image.height()) != SIZE:
                    raise RuntimeError("Preview overlay must retain full image size.")

                def finished_paint() -> None:
                    painted_at.append(perf_counter())
                    loop.quit()

                preview.painted = finished_paint
                preview.setPixmap(
                    image.scaled(
                        preview.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            except Exception as error:  # noqa: BLE001 - return Qt callback failures to the caller.
                errors.append(error)
                loop.quit()

        poll.timeout.connect(paint_result)
        poll.start(30)
        timeout.start(30_000)
        loop.exec()
        poll.stop()
        timeout.stop()
        if errors:
            raise errors[0]
        if not painted_at:
            raise RuntimeError("Timed out waiting for an updated preview paint.")
        outcome = future.result()
        assert outcome.value is not None
        result, processing_ms = outcome.value
        return result, {
            "paint_ms": (painted_at[0] - started) * 1000,
            "detect_ms": processing_ms,
        }

    try:
        for _ in range(runs + 1):
            result, sample = measure_one()
            if (
                result.status != "success"
                or result.rings is None
                or result.stats is None
            ):
                raise RuntimeError(f"Detection did not succeed: {result.diagnostics}")
            rings = result.rings.rings
            if tuple(ring.role for ring in rings) != ("outer", "hole"):
                raise RuntimeError("Expected one outer ring and one hole.")
            geometry_sha256 = str(
                app.raw_digest(json.dumps([r.points_mm for r in rings]).encode())
            )
            if geometry is not None and (
                geometry != geometry_sha256 or stats != result.stats
            ):
                raise RuntimeError(
                    "Repeated preview produced different geometry or stats."
                )
            geometry, stats = geometry_sha256, result.stats
            samples.append(sample)
    finally:
        worker.close()
        preview.close()

    assert stats is not None
    x0, y0, x1, y1 = stats.bbox_px
    warm = {name: [sample[name] for sample in samples[1:]] for name in samples[0]}
    return {
        "image_size": SIZE,
        "image_sha256": str(frame.image_sha256),
        "geometry_sha256": geometry,
        "stats": asdict(stats),
        "crop_pixels": (x1 - x0) * (y1 - y0),
        "cold": samples[0],
        "warm": {
            name: {
                "median": median(values),
                "p95_nearest_rank": sorted(values)[math.ceil(0.95 * runs) - 1],
            }
            for name, values in warm.items()
        },
        "warm_samples": samples[1:],
    }


def wait_until(predicate: Callable[[], bool]) -> None:
    loop = QEventLoop()
    poll, timeout = QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll.start(5)
    timeout.start(5000)
    if not predicate():
        loop.exec()
    if not predicate():
        raise RuntimeError("Timed out waiting for GUI state.")


def measure_cancel(directory: Path) -> dict[str, object]:
    parent = QWidget()
    worker = app.SingleWorker()
    dialog = ExportDialog(FIXTURES / "rings.json", worker, parent)
    target = directory / "should-not-publish.dxf"
    entered, finish = Event(), Event()
    heartbeat = QTimer()
    heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
    ticks: list[float] = []
    heartbeat.timeout.connect(lambda: ticks.append(perf_counter()))
    original = app.publish_baseline

    def slow_publish(*args, **kwargs):
        entered.set()
        if not finish.wait(5):
            raise RuntimeError("Timed out waiting for Cancel.")
        return original(*args, **kwargs)

    try:
        dialog.show()
        wait_until(lambda: dialog._preview_job is None)
        dialog._out.setText(str(target))
        dialog._accept_review.click()
        if not dialog._export.isEnabled():
            raise RuntimeError(dialog._status.text())

        with patch.object(app, "publish_baseline", slow_publish):
            QTest.mouseClick(dialog._export, Qt.MouseButton.LeftButton)
            wait_until(entered.is_set)
            ticks.append(perf_counter())
            heartbeat.start(20)
            delay = QTimer()
            delay.setSingleShot(True)
            delay.setTimerType(Qt.TimerType.PreciseTimer)
            delay.start(1000)
            wait_until(lambda: not delay.isActive())
            heartbeat.stop()
            ticks.append(perf_counter())
            clicked_at = perf_counter()
            QTest.mouseClick(dialog._close, Qt.MouseButton.LeftButton)
            cancel_ms = (perf_counter() - clicked_at) * 1000
            if not dialog._cancel.is_set() or dialog._publish_job.done():
                raise RuntimeError("Cancel was not received during the slow job.")
            finish.set()
            wait_until(lambda: dialog._publish_job is None)
        if target.exists() or "CANCELLED" not in dialog._status.text():
            raise RuntimeError("The cancelled job did not leave publication untouched.")
        gaps = [(b - a) * 1000 for a, b in pairwise(ticks)]
        if len(ticks) <= 2:
            raise RuntimeError("No heartbeat data during the slow worker.")
        return {
            "interval_ms": 20,
            "slow_job_window_ms": 1000,
            "cancel_handler_ms": cancel_ms,
            "cancelled_while_running": True,
            "published": False,
            "max_gap_ms": max(gaps),
            "gaps_ms": gaps,
        }
    finally:
        finish.set()
        worker.close()
        dialog.reject()
        parent.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("full-frame", "cropped", "cancel"))
    parser.add_argument(
        "--runs", type=int, default=30, help="Warm samples per preview mode."
    )
    args = parser.parse_args()
    if args.runs < 30:
        parser.error("--runs must be at least 30")

    application = QApplication([])
    with TemporaryDirectory(prefix="datumtrace-performance-") as directory:
        root = Path(directory)
        result = (
            measure_cancel(root)
            if args.mode == "cancel"
            else measure_preview(
                synthetic_case(root, args.mode == "cropped"), args.runs
            )
        )
    print(
        json.dumps(
            {
                "recorded_at": datetime.now(UTC).isoformat(),
                "mode": args.mode,
                "machine": platform.node(),
                "platform": platform.platform(),
                "python": platform.python_version(),
                "qt": qVersion(),
                "qt_platform": application.platformName(),
                "libraries": {
                    package: version(package)
                    for package in (
                        "opencv-contrib-python-headless",
                        "numpy",
                        "scipy",
                        "scikit-image",
                        "shapely",
                    )
                },
                "opencv_threads": cv2.getNumThreads(),
                **result,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
