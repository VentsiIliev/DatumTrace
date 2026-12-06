"""Pixel operations shared by calibrated silhouette consumers."""

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import distance_transform_edt, gaussian_filter  # type: ignore[import-untyped]
from shapely import STRtree, linestrings, points  # type: ignore[import-untyped]
from skimage.measure import find_contours  # type: ignore[import-untyped]

from datumtrace.capture.model import Frame
from datumtrace.geometry.homography import Points

Mask = NDArray[np.bool_]
Gray = NDArray[np.uint8]
_INTER_BITS = 5
_INTER_SIZE = 1 << _INTER_BITS


def undistort(frame: Frame, matrix: Points, dist: Points) -> tuple[Gray, Mask]:
    """Remap at unchanged K and retain exactly the active bilinear support."""
    width, height = frame.image_size
    image = np.frombuffer(frame.gray8, dtype=np.uint8).reshape(height, width)
    base, fractions = cv2.initUndistortRectifyMap(
        matrix,
        dist,
        None,
        matrix,
        frame.image_size,
        cv2.CV_16SC2,
    )
    x = base[..., 0].astype(np.int32)
    y = base[..., 1].astype(np.int32)
    fractions_u16 = np.asarray(fractions, dtype=np.uint16)
    needs_x = (fractions_u16 & (_INTER_SIZE - 1)) != 0
    needs_y = (fractions_u16 >> _INTER_BITS) != 0
    valid = (x >= 0) & (y >= 0) & (x + needs_x < width) & (y + needs_y < height)
    remapped = cv2.remap(
        image, base, fractions, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT
    )
    return np.asarray(remapped, dtype=np.uint8), valid


def masked_gaussian(image: Gray | Points, valid: Mask) -> Points:
    if image.ndim != 2 or valid.dtype != np.bool_ or valid.shape != image.shape:
        raise ValueError(
            "Masked smoothing requires matching 2D image and boolean mask."
        )
    if not np.isfinite(image).all():
        raise ValueError("Masked smoothing input must be finite.")
    data = np.where(valid, image, 0).astype(np.float64)
    weights = gaussian_filter(
        valid.astype(np.float64), 1.0, mode="constant", truncate=4.0
    )
    filtered = gaussian_filter(data, 1.0, mode="constant", truncate=4.0)
    return np.divide(filtered, weights, out=np.zeros_like(data), where=valid)


def otsu_level(values: Points) -> float:
    if values.size == 0 or not np.isfinite(values).all():
        raise ValueError("Threshold data must be nonempty and finite.")
    histogram = np.bincount(
        np.clip(np.floor(values + 0.5), 0, 255).astype(np.intp), minlength=256
    )
    total = sum(map(int, histogram))
    intensity = sum(index * int(count) for index, count in enumerate(histogram))
    left_count = left_sum = best_num = 0
    best_den = 1
    best = None
    for bin_index, count in enumerate(map(int, histogram)):
        left_count += count
        left_sum += bin_index * count
        if not count or left_count == total:
            continue
        num = (left_sum * total - intensity * left_count) ** 2
        den = left_count * (total - left_count)
        if num * best_den > best_num * den:
            best, best_num, best_den = bin_index, num, den
    if best is None:
        raise ValueError("The reference image has no usable threshold data.")
    return best + 0.5


def _image_edge_distance(points_xy: Points, width: int, height: int) -> Points:
    return np.min(
        np.minimum(points_xy + 0.5, (width - 0.5, height - 0.5) - points_xy), axis=1
    )


def full_frame_contours(image: Gray, valid: Mask, *, margin: int) -> tuple[Points, ...]:
    """Extract dark contours and reject contact with image or remap boundaries."""
    height, width = image.shape
    if not valid.any():
        raise ValueError("The reference image has no valid undistortion support.")
    safe = np.zeros_like(valid)
    safe[margin : height - margin, margin : width - margin] = True
    safe &= valid
    invalid = not valid.all()
    if invalid:
        safe &= distance_transform_edt(valid) > margin
    if not safe.any():
        raise ValueError("No valid reference pixels remain outside the safety band.")
    smooth = masked_gaussian(image, valid)
    score = otsu_level(smooth[valid]) - smooth
    foreground = (score > 0) & valid
    if np.any(foreground & ~safe):
        raise ValueError("The reference foreground reaches the safety band.")

    paths = tuple(
        np.asarray(path[:, ::-1], dtype=np.float64)
        for path in find_contours(
            score,
            0.0,
            fully_connected="high",
            mask=valid,
        )
    )
    if not paths:
        return paths
    if any(
        np.any(_image_edge_distance(path, width, height) <= margin) for path in paths
    ):
        raise ValueError("A reference contour reaches the image safety band.")
    if invalid:
        y, x = np.nonzero(~valid)
        tree = STRtree(points(np.column_stack((x, y))))
        for path in paths:
            segments = linestrings(np.stack((path[:-1], path[1:]), axis=1))
            if tree.query(segments, predicate="dwithin", distance=margin).size:
                raise ValueError(
                    "A reference contour reaches the invalid-remap safety band."
                )
    return paths
