"""Semantic checks for capture and verification evidence."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from datumtrace.calibration_limits import REFERENCE_LIMIT_MM
from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    canonical_digest,
    parse_timestamp,
    raw_digest,
)

_CALIBRATION_FIELDS = ("schema", "camera", "board", "intrinsics", "plane")
Size = tuple[int, int]


@dataclass(frozen=True, slots=True)
class CaptureRecord:
    source_kind: Literal["camera", "file"]
    confirmation: Literal["camera_acquired", "file_attested"]
    source_id: str
    image_sha256: Digest
    image_size: Size
    session_id: str
    pose_id: str
    captured_at: datetime
    imaging_signature: Digest
    calibration_sha256: Digest
    verification_sha256: Digest

    @classmethod
    def _from_values(cls, values: JsonObject) -> "CaptureRecord":
        fields = {key: value for key, value in values.items() if key != "schema"}
        fields["captured_at"] = parse_timestamp(values["captured_at"])
        fields["image_size"] = tuple(values["image_size"])
        return cls(**fields)


@dataclass(frozen=True, slots=True)
class Verification:
    session_id: str
    pose_id: str
    calibration_sha256: Digest
    reference_sha256: Digest
    reference_image_sha256: Digest
    reference_id: str
    feature_id: str
    reference_mm: float
    measured_mm: float | None
    verified_at: datetime
    status: Literal["passed", "failed", "stale"]
    work_area_sha256: Digest | None = None
    reference_tolerance_mm: float | None = None
    reused_reference_session_id: str | None = None

    @classmethod
    def _from_values(cls, values: JsonObject) -> "Verification":
        return cls(**{**values, "verified_at": parse_timestamp(values["verified_at"])})

    def has_passing_residual(self) -> bool:
        if (
            self.status != "passed"
            or self.measured_mm is None
            or (
                self.reused_reference_session_id is not None
                and (
                    self.reference_tolerance_mm is None
                    or self.reused_reference_session_id == self.session_id
                )
            )
        ):
            return False
        tolerance = (
            REFERENCE_LIMIT_MM
            if self.reference_tolerance_mm is None
            else Decimal(str(self.reference_tolerance_mm))
        )
        return (
            abs(Decimal(str(self.measured_mm)) - Decimal(str(self.reference_mm)))
            <= tolerance
        )


def _values(document: WireDocument, slot: Slot) -> JsonObject:
    if document.slot is not slot:
        raise ValueError(f"Expected {slot.value}, got {document.slot.value}.")
    return document.as_dict()


def capture_record(document: WireDocument) -> CaptureRecord:
    return CaptureRecord._from_values(_values(document, Slot.CAPTURE))


def calibration_digest(profile: WireDocument) -> Digest:
    values = _values(profile, Slot.CALIBRATION)
    return canonical_digest({key: values[key] for key in _CALIBRATION_FIELDS})


def imaging_signature(profile: WireDocument) -> Digest:
    values = _values(profile, Slot.CALIBRATION)
    camera, intrinsics = values["camera"], values["intrinsics"]
    if intrinsics is None or intrinsics["status"] != "passed":
        raise ContractError(
            diagnostic(
                "STALE_CALIBRATION",
                "calibration",
                pointer="/intrinsics",
            )
        )
    fields = {key: camera[key] for key in ("source_id", "image_size", "undistortion")}
    fields.update({key: intrinsics[key] for key in ("K", "dist")})
    return canonical_digest(fields)


def _require_match(condition: bool, pointer: str, artifact: str | None = None) -> None:
    if not condition:
        raise ContractError(
            diagnostic(
                "ARTIFACT_MISMATCH",
                "project",
                pointer=pointer,
                artifact=artifact,
            )
        )


def check_work_area_binding(work_area: WireDocument, capture: CaptureRecord) -> None:
    """Check a saved slot against the current capture before metric work."""
    values = _values(work_area, Slot.WORK_AREA)
    for name in ("pose_id", "imaging_signature", "image_size"):
        expected = (
            list(capture.image_size) if name == "image_size" else getattr(capture, name)
        )
        if values[name] != expected:
            raise ContractError(
                diagnostic("STALE_WORK_AREA", "project", pointer=f"/{name}")
            )


def check_archive_inputs(inputs: JsonObject, *, artifact: str | None = None) -> None:
    """Check archived evidence against itself, without consulting the live setup."""

    def match(condition: bool, field: str) -> None:
        _require_match(condition, "/inputs/" + field, artifact)

    selection = inputs["work_area"]
    if selection is not None:
        match(
            canonical_digest(selection) == inputs["work_area_sha256"],
            "work_area_sha256",
        )
    if inputs["kind"] != "verified_capture":
        return

    capture = CaptureRecord._from_values(inputs["capture"])
    verification_values = inputs["verification"]
    verification = Verification._from_values(verification_values)
    match(inputs["image_sha256"] == capture.image_sha256, "capture/image_sha256")
    match(
        inputs["calibration_sha256"]
        == capture.calibration_sha256
        == verification.calibration_sha256,
        "capture/calibration_sha256",
    )
    match(
        capture.verification_sha256 == canonical_digest(verification_values),
        "capture/verification_sha256",
    )
    match(capture.session_id == verification.session_id, "capture/session_id")
    match(capture.pose_id == verification.pose_id, "capture/pose_id")
    match(capture.captured_at >= verification.verified_at, "capture/captured_at")
    match(verification.has_passing_residual(), "verification/measured_mm")
    match(selection["pose_id"] == capture.pose_id, "work_area/pose_id")
    match(
        selection["imaging_signature"] == capture.imaging_signature,
        "work_area/imaging_signature",
    )
    match(tuple(selection["image_size"]) == capture.image_size, "work_area/image_size")


def check_capture_evidence(
    capture: CaptureRecord,
    profile: WireDocument,
    *,
    image_bytes: bytes,
    image_size: Size,
    source_id: str,
    session_id: str,
    operation_time: datetime,
) -> None:
    """Check an issued record against known source bytes and the current profile."""
    for valid, field in (
        (capture.image_sha256 == raw_digest(image_bytes), "/image_sha256"),
        (capture.image_size == image_size, "/image_size"),
        (capture.source_id == source_id, "/source_id"),
    ):
        _require_match(valid, field)

    check_capture_setup(
        capture, profile, session_id=session_id, operation_time=operation_time
    )


def check_capture_setup(
    capture: CaptureRecord,
    profile: WireDocument,
    *,
    session_id: str,
    operation_time: datetime,
) -> None:
    """Check capture identity and timing against the current profile."""
    values = _values(profile, Slot.CALIBRATION)
    plane, verification_values = values["plane"], values["verification"]
    if plane is None or plane["status"] != "passed" or verification_values is None:
        raise ContractError(diagnostic("STALE_CALIBRATION", "calibration"))

    verification = Verification._from_values(verification_values)
    calibration_sha256 = calibration_digest(profile)
    if operation_time.utcoffset() is None:
        raise ValueError("Operation time must be timezone aware.")
    checks = (
        (capture.session_id == session_id == verification.session_id, "/session_id"),
        (capture.pose_id == plane["pose_id"] == verification.pose_id, "/pose_id"),
        (capture.source_id == values["camera"]["source_id"], "/source_id"),
        (capture.image_size == tuple(values["camera"]["image_size"]), "/image_size"),
        (
            capture.calibration_sha256
            == calibration_sha256
            == verification.calibration_sha256,
            "/calibration_sha256",
        ),
        (
            capture.verification_sha256 == canonical_digest(verification_values),
            "/verification_sha256",
        ),
        (capture.imaging_signature == imaging_signature(profile), "/imaging_signature"),
        (
            verification.verified_at <= capture.captured_at <= operation_time,
            "/captured_at",
        ),
        (verification.has_passing_residual(), "/verification/measured_mm"),
    )
    for valid, pointer in checks:
        if not valid:
            raise ContractError(
                diagnostic("STALE_CALIBRATION", "calibration", pointer=pointer)
            )
