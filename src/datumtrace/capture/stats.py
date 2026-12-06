"""Full-frame pixel statistics for an uncalibrated raw preview."""

from dataclasses import dataclass

import cv2
import numpy as np

from datumtrace.capture.model import Frame


@dataclass(frozen=True, slots=True)
class RawPreviewStats:
    histogram: tuple[int, ...]
    laplacian_variance: float
    p05: float
    median: float
    p95: float
    empty_panel_uniformity: float | None


def raw_preview_stats(frame: Frame) -> RawPreviewStats:
    width, height = frame.image_size
    pixels = np.frombuffer(frame.gray8, dtype=np.uint8).reshape((height, width))
    low, median, high = map(float, np.percentile(pixels, (5, 50, 95)))
    return RawPreviewStats(
        histogram=tuple(map(int, np.bincount(pixels.ravel(), minlength=256))),
        laplacian_variance=float(cv2.Laplacian(pixels, cv2.CV_64F).var()),
        p05=low,
        median=median,
        p95=high,
        empty_panel_uniformity=None if median == 0 else (high - low) / median,
    )
