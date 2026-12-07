"""Issue verified records only from explicit, matching capture evidence."""

import re
from dataclasses import asdict
from datetime import UTC, datetime
from math import isfinite
from typing import Literal

from datumtrace.capture.model import Camera, Frame
from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.project.evidence import (
    CaptureRecord,
    calibration_digest,
    check_capture_setup,
    imaging_signature,
)
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import JsonObject, Slot, WireDocument, canonical_digest

_DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")


def _require_frame(frame: Frame, kind: Literal["camera", "file"]) -> None:
    if frame.source_kind != kind:
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA",
                "project",
                f"Expected a {kind} frame.",
                pointer="/source_kind",
            )
        )
    if (
        not isinstance(frame.source_id, str)
        or not frame.source_id.strip()
        or not isinstance(frame.image_sha256, str)
        or not _DIGEST_PATTERN.fullmatch(frame.image_sha256)
        or len(frame.image_size) != 2
        or any(type(value) is not int or value <= 0 for value in frame.image_size)
        or not isinstance(frame.gray8, bytes)
        or len(frame.gray8) != frame.image_size[0] * frame.image_size[1]
    ):
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Invalid frame evidence.")
        )


def _require_timestamp(timestamp: datetime, field: str) -> datetime:
    if not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA",
                "project",
                "A timezone-aware timestamp is required.",
                pointer=f"/{field}",
            )
        )
    return timestamp.astimezone(UTC)


def _profile_values(profile: WireDocument) -> JsonObject:
    if profile.slot is not Slot.CALIBRATION:
        raise ContractError(diagnostic("STALE_CALIBRATION", "calibration"))
    values = profile.as_dict()
    verification = values["verification"]
    if verification is None or verification["status"] != "passed":
        raise ContractError(
            diagnostic("STALE_CALIBRATION", "calibration", pointer="/verification")
        )
    validate_relationships(profile)
    return values


def _record(
    frame: Frame,
    profile: WireDocument,
    values: JsonObject,
    *,
    session_id: str,
    pose_id: str,
    captured_at: datetime,
    kind: Literal["camera", "file"],
    now: datetime,
) -> CaptureRecord:
    capture = CaptureRecord(
        source_kind=kind,
        confirmation="camera_acquired" if kind == "camera" else "file_attested",
        source_id=frame.source_id,
        image_sha256=frame.image_sha256,
        image_size=frame.image_size,
        session_id=session_id,
        pose_id=pose_id,
        captured_at=captured_at,
        imaging_signature=imaging_signature(profile),
        calibration_sha256=calibration_digest(profile),
        verification_sha256=canonical_digest(values["verification"]),
    )
    check_capture_setup(capture, profile, session_id=session_id, operation_time=now)
    return capture


def attest_file_capture(
    frame: Frame,
    profile: WireDocument,
    *,
    session_id: str,
    captured_at: datetime,
    confirmed: bool,
    now: datetime,
) -> CaptureRecord:
    _require_frame(frame, "file")
    captured_at = _require_timestamp(captured_at, "captured_at")
    now = _require_timestamp(now, "now")
    if confirmed is not True:
        raise ContractError(diagnostic("SETUP_NOT_CONFIRMED", "capture"))
    values = _profile_values(profile)
    return _record(
        frame,
        profile,
        values,
        session_id=session_id,
        pose_id=values["plane"]["pose_id"],
        captured_at=captured_at,
        kind="file",
        now=now,
    )


def check_camera_configuration(
    frame: Frame,
    profile: WireDocument,
    live_camera: Camera,
    *,
    fixed_controls_confirmed: bool,
) -> None:
    live_controls = asdict(live_camera.controls)
    for key, value in live_controls.items():
        valid = value is None or (
            type(value) is bool
            if key.endswith("_auto")
            else type(value) in (float, int) and isfinite(value)
        )
        if not valid:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    "Invalid live camera readback.",
                    pointer=f"/camera/controls/{key}",
                )
            )
    if any(
        value is True for key, value in live_controls.items() if key.endswith("_auto")
    ):
        raise ContractError(
            diagnostic(
                "SETUP_NOT_CONFIRMED",
                "capture",
                "Camera controls must be fixed.",
                pointer="/camera/controls",
            )
        )
    if (
        any(value is None for value in live_controls.values())
        and fixed_controls_confirmed is not True
    ):
        raise ContractError(
            diagnostic(
                "SETUP_NOT_CONFIRMED",
                "capture",
                "Confirm fixed operation for unreadable controls.",
                pointer="/camera/controls",
            )
        )

    values = profile.as_dict()
    stored = values["camera"]
    fields = {
        "/source_id": live_camera.source_id == frame.source_id,
        "/image_size": live_camera.image_size
        == frame.image_size
        == tuple(stored["image_size"]),
        "/camera/source_id": frame.source_id == stored["source_id"],
        "/camera/undistortion": live_camera.undistortion == stored["undistortion"],
    }
    fields.update(
        (
            f"/camera/controls/{key}",
            observed is None or observed == stored["controls"][key],
        )
        for key, observed in live_controls.items()
    )
    for pointer, matches in fields.items():
        if not matches:
            raise ContractError(
                diagnostic("STALE_CALIBRATION", "calibration", pointer=pointer)
            )


def issue_camera_capture(
    frame: Frame,
    profile: WireDocument,
    *,
    live_camera: Camera,
    session_id: str,
    pose_id: str,
    fixed_controls_confirmed: bool,
    now: datetime,
) -> CaptureRecord:
    _require_frame(frame, "camera")
    now = _require_timestamp(now, "now")
    if frame.captured_at is None:
        raise ContractError(
            diagnostic(
                "SETUP_NOT_CONFIRMED",
                "capture",
                "The actual acquisition time is missing.",
                pointer="/captured_at",
            )
        )
    captured_at = _require_timestamp(frame.captured_at, "captured_at")
    values = _profile_values(profile)
    check_camera_configuration(
        frame, profile, live_camera, fixed_controls_confirmed=fixed_controls_confirmed
    )
    return _record(
        frame,
        profile,
        values,
        session_id=session_id,
        pose_id=pose_id,
        captured_at=captured_at,
        kind="camera",
        now=now,
    )
