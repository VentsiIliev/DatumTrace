"""Decode source bytes to owned grayscale and retain the original encoding."""

from datetime import datetime
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from numpy.typing import NDArray

from datumtrace.capture.model import Frame, SourceCapture
from datumtrace.diagnostics import ContractError, DiagnosticCode, diagnostic
from datumtrace.project.wire import raw_digest


def grayscale8(
    image: NDArray[np.integer | np.floating],
) -> NDArray[np.integer | np.floating]:
    if image.size == 0 or image.dtype != np.uint8:
        raise ValueError("Expected a nonempty 8-bit image.")
    if image.ndim == 2:
        return image
    if image.ndim == 3:
        if image.shape[2] == 3:
            return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if image.shape[2] == 4:
            return cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    raise ValueError("Expected a grayscale, BGR, or BGRA image.")


def _snapshot(
    image: NDArray[np.integer | np.floating],
    encoded: bytes,
    *,
    source_kind: Literal["camera", "file"],
    source_id: str,
    captured_at: datetime | None,
) -> SourceCapture:
    gray = grayscale8(image)
    height, width = gray.shape
    return SourceCapture(
        Frame(
            gray.tobytes(order="C"),
            (width, height),
            source_kind,
            source_id,
            raw_digest(encoded),
            captured_at,
        ),
        encoded,
    )


def read_file(path: Path, *, source_id: str) -> SourceCapture:
    if not isinstance(source_id, str) or not source_id.strip():
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA",
                "project",
                "An explicit imaging setup ID is required.",
                pointer="/source_id",
                artifact=str(path),
            )
        )
    try:
        encoded = path.read_bytes()
    except OSError as error:
        code: DiagnosticCode = (
            "INPUT_NOT_FOUND"
            if isinstance(error, FileNotFoundError)
            else "INPUT_READ_FAILED"
        )
        raise ContractError(diagnostic(code, "capture", artifact=str(path))) from error
    try:
        # IMREAD_UNCHANGED preserves the unrotated encoded pixel coordinate system.
        pixels = cv2.imdecode(
            np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_UNCHANGED
        )
        if pixels is None:
            raise ValueError("The file could not be decoded as an image.")
        return _snapshot(
            pixels, encoded, source_kind="file", source_id=source_id, captured_at=None
        )
    except (cv2.error, ValueError) as error:
        raise ContractError(
            diagnostic(
                "INPUT_READ_FAILED",
                "capture",
                "Expected a decodable 8-bit image.",
                artifact=str(path),
            )
        ) from error


def snapshot_camera(
    pixels: NDArray[np.integer | np.floating],
    *,
    source_id: str,
    captured_at: datetime,
) -> SourceCapture:
    """Store the first lossless PNG encoding of the acquired camera image."""
    try:
        if pixels.size == 0 or pixels.dtype != np.uint8:
            raise ValueError("Expected a nonempty 8-bit camera image.")
        ok, png = cv2.imencode(".png", pixels)
        if not ok:
            raise ValueError("Lossless camera snapshot encoding failed.")
        return _snapshot(
            pixels,
            png.tobytes(),
            source_kind="camera",
            source_id=source_id,
            captured_at=captured_at,
        )
    except (cv2.error, ValueError) as error:
        raise ContractError(
            diagnostic(
                "CAMERA_UNAVAILABLE",
                "capture",
                str(error),
                artifact=source_id,
            )
        ) from error
