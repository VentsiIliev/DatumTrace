"""Immutable capture snapshots."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from datumtrace.project.wire import Digest

Size = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Frame:
    gray8: bytes
    image_size: Size
    source_kind: Literal["camera", "file", "synthetic"]
    source_id: str
    image_sha256: Digest
    captured_at: datetime | None


@dataclass(frozen=True, slots=True)
class SourceCapture:
    frame: Frame
    encoded_source: bytes


@dataclass(frozen=True, slots=True)
class CameraControls:
    focus: float | None
    focus_auto: bool | None
    exposure: float | None
    exposure_auto: bool | None
    gain: float | None
    white_balance: float | None
    white_balance_auto: bool | None


@dataclass(frozen=True, slots=True)
class Camera:
    source_id: str
    image_size: Size
    controls: CameraControls
    undistortion: Literal["same_k_bilinear_v1"]
