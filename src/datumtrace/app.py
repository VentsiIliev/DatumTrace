"""Headless application facade for P0 document and diagnostics adapters."""

import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from datumtrace.calibration import intrinsics, plane
from datumtrace.calibration import reference as reference_calibration
from datumtrace.calibration.charuco import Board
from datumtrace.calibration.intrinsics import CalibrationResult, CancelCheck
from datumtrace.calibration.plane import PlaneSetup
from datumtrace.calibration.reference import Reference
from datumtrace.capture import issuance
from datumtrace.capture.model import Camera, CameraControls, Frame, Size, SourceCapture
from datumtrace.capture.sources import read_file
from datumtrace.capture.stats import RawPreviewStats, raw_preview_stats
from datumtrace.capture.v4l2 import (
    CameraDiagnostics,
    CameraFactory,
    CameraStream,
    ControlReadback,
    inspect_camera,
)
from datumtrace.diagnostics import (
    ContractError,
    Diagnostic,
    DiagnosticCode,
    Failure,
    Ok,
    Result,
    T,
    diagnostic,
    exit_code,
    order_diagnostics,
)
from datumtrace.export.dxf import BaselineDxf
from datumtrace.export.dxf import write_baseline_dxf as _write_baseline_dxf
from datumtrace.geometry.homography import Points
from datumtrace.geometry.model import WorkArea
from datumtrace.geometry.rings import MetricRing, canonical_metric_rings
from datumtrace.project.evidence import (
    CaptureRecord,
    Verification,
    calibration_digest,
    capture_record,
    check_capture_evidence,
    check_work_area_binding,
    imaging_signature,
)
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.settings import (
    CliOverrides,
    ResolvedSettings,
    load_project_settings,
    resolve_cli_settings,
)
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    decode_document,
    encode_document,
    read_document,
    strict_json,
)
from datumtrace.vision.detection import (
    DetectionResult,
    DetectionSettings,
    DetectionStats,
    FlatField,
    PixelAnalysis,
    Provenance,
    Rings,
    analyze_frame,
    detect_frame,
)
from datumtrace.vision.roi import (
    WorkAreaRaster,
    boundary_contact,
    rasterize_work_area,
    resolve_work_area,
)

__all__ = [
    "BaselineDxf",
    "Board",
    "CalibrationResult",
    "Camera",
    "CameraControls",
    "CameraDiagnostics",
    "CameraFactory",
    "CameraStream",
    "CancelCheck",
    "CaptureRecord",
    "CliOverrides",
    "ControlReadback",
    "DetectionResult",
    "DetectionSettings",
    "DetectionStats",
    "Diagnostic",
    "DiagnosticCode",
    "Digest",
    "Failure",
    "FlatField",
    "Frame",
    "MetricRing",
    "Ok",
    "PixelAnalysis",
    "PlaneSetup",
    "Provenance",
    "RawPreviewStats",
    "Reference",
    "ResolvedSettings",
    "Result",
    "Rings",
    "Slot",
    "SourceCapture",
    "Verification",
    "WireDocument",
    "WorkArea",
    "WorkAreaRaster",
    "analyze_pixels",
    "attest_file_capture",
    "boundary_contact",
    "calibrate_intrinsics",
    "calibrate_plane",
    "calibration_digest",
    "canonicalize_metric_rings",
    "capture_record",
    "check_capture_evidence",
    "check_work_area_binding",
    "contract_result",
    "decode_contract",
    "detect",
    "diagnose_camera",
    "diagnostic",
    "encode_contract",
    "exit_code",
    "imaging_signature",
    "issue_camera_capture",
    "load_contract",
    "load_project_settings",
    "order_diagnostics",
    "rasterize_work_area",
    "raw_preview_stats",
    "read_frame",
    "read_source",
    "resolve_cli_settings",
    "resolve_work_area",
    "strict_json",
    "verify_reference",
    "write_baseline_dxf",
]


def contract_result(operation: Callable[[], T]) -> Result[T]:
    """Adapt a contract failure to the shared facade result."""
    try:
        return Ok(operation())
    except ContractError as error:
        return Failure((error.detail,))
    except Exception:
        logging.getLogger(__name__).debug(
            "Unexpected contract adapter failure", exc_info=True
        )
        return Failure((diagnostic("INTERNAL_ERROR", "app"),))


def analyze_pixels(
    frame: Frame,
    camera_matrix: Points,
    distortion: Points,
    work_area: WorkArea,
    *,
    imaging_signature: Digest,
    pose_id: str,
    threshold: float | Literal["auto"] = "auto",
    polarity: Literal["dark_on_light", "light_on_dark"] = "dark_on_light",
    flat_field: Frame | None = None,
) -> Result[PixelAnalysis]:
    """Run the deterministic, synthetic-safe Stage 2 pixel processing core."""
    return contract_result(
        lambda: analyze_frame(
            frame,
            camera_matrix,
            distortion,
            work_area,
            imaging_signature=imaging_signature,
            pose_id=pose_id,
            threshold=threshold,
            polarity=polarity,
            flat_field=flat_field,
        )
    )


def detect(
    frame: Frame,
    profile: WireDocument,
    settings: DetectionSettings,
    *,
    capture: CaptureRecord,
    work_area: WorkArea | None = None,
    flat_field: FlatField | None = None,
) -> DetectionResult:
    """Detect one source and return validated metric rings with provenance."""
    return detect_frame(
        frame,
        profile,
        settings,
        capture=capture,
        work_area=work_area,
        flat_field=flat_field,
    )


def canonicalize_metric_rings(
    contours_xy: tuple[Points, ...], homography: Points, hull_mm: Points
) -> Result[tuple[MetricRing, ...]]:
    """Validate topology and return canonical plane-millimetre rings."""
    return contract_result(
        lambda: canonical_metric_rings(contours_xy, homography, hull_mm)
    )


def write_baseline_dxf(document: WireDocument) -> Result[BaselineDxf]:
    """Encode canonical rings as baseline DXF and verify the re-read result."""
    return contract_result(lambda: _write_baseline_dxf(document))


def load_contract(slot: Slot, path: Path) -> Result[WireDocument]:
    def load() -> WireDocument:
        document = read_document(slot, path)
        validate_relationships(document, artifact=str(path))
        return document

    return contract_result(load)


def decode_contract(slot: Slot, data: bytes) -> Result[WireDocument]:
    def decode() -> WireDocument:
        document = decode_document(slot, data)
        validate_relationships(document)
        return document

    return contract_result(decode)


def encode_contract(slot: Slot, values: JsonObject) -> Result[WireDocument]:
    def encode() -> WireDocument:
        document = encode_document(slot, values)
        validate_relationships(document)
        return document

    return contract_result(encode)


def read_source(path: Path, *, source_id: str) -> Result[SourceCapture]:
    """Read an immutable frame and its unchanged encoded source."""
    return contract_result(lambda: read_file(path, source_id=source_id))


def read_frame(path: Path, *, source_id: str) -> Result[Frame]:
    """Read a frame without inferring capture time or setup from metadata."""
    return contract_result(lambda: read_file(path, source_id=source_id).frame)


def attest_file_capture(
    frame: Frame,
    profile: WireDocument,
    *,
    session_id: str,
    captured_at: datetime,
    confirmed: bool,
    now: datetime,
) -> Result[CaptureRecord]:
    return contract_result(
        lambda: issuance.attest_file_capture(
            frame,
            profile,
            session_id=session_id,
            captured_at=captured_at,
            confirmed=confirmed,
            now=now,
        )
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
) -> Result[CaptureRecord]:
    return contract_result(
        lambda: issuance.issue_camera_capture(
            frame,
            profile,
            live_camera=live_camera,
            session_id=session_id,
            pose_id=pose_id,
            fixed_controls_confirmed=fixed_controls_confirmed,
            now=now,
        )
    )


def diagnose_camera(
    device: Path,
    *,
    requested_size: Size | None = None,
    capture: bool = False,
    clock: Callable[[], datetime],
    open_camera: CameraFactory | None = None,
) -> Result[CameraDiagnostics]:
    if requested_size is not None and (
        len(requested_size) != 2
        or any(type(value) is not int or value <= 0 for value in requested_size)
    ):
        return Failure(
            (
                diagnostic(
                    "INVALID_ARGUMENT", "cli", "Expected a positive width and height."
                ),
            )
        )
    result = contract_result(
        lambda: inspect_camera(
            device,
            requested_size=requested_size,
            capture=capture,
            clock=clock,
            open_camera=open_camera,
        )
    )
    if isinstance(result, Failure):
        return result
    inspection, details = result.value
    return Ok(inspection, details)


def calibrate_intrinsics(
    training: tuple[Frame, ...],
    holdout: tuple[Frame, ...],
    board: Board,
    *,
    camera: Camera,
    created_at: datetime,
    fixed_controls_confirmed: bool,
    cancel: CancelCheck | None = None,
) -> CalibrationResult:
    """Fit the current camera and evaluate independent hold-out views."""
    outcome = contract_result(
        lambda: intrinsics.calibrate_intrinsics(
            training,
            holdout,
            board,
            camera=camera,
            created_at=created_at,
            fixed_controls_confirmed=fixed_controls_confirmed,
            cancel=cancel,
        )
    )
    if isinstance(outcome, Failure):
        return CalibrationResult("failed", None, outcome.diagnostics)
    return outcome.value


def calibrate_plane(
    frame: Frame,
    profile: WireDocument,
    setup: PlaneSetup,
    *,
    cancel: CancelCheck | None = None,
) -> CalibrationResult:
    """Fit the plane of a declared setup and invalidate reference verification."""
    outcome = contract_result(
        lambda: plane.calibrate_plane(frame, profile, setup, cancel=cancel)
    )
    if isinstance(outcome, Failure):
        return CalibrationResult("failed", None, outcome.diagnostics)
    return outcome.value


def verify_reference(
    frame: Frame,
    profile: WireDocument,
    reference: Reference,
    *,
    session_id: str,
    verified_at: datetime,
    cancel: CancelCheck | None = None,
) -> CalibrationResult:
    """Verify an independent reference at the current calibrated pose."""
    outcome = contract_result(
        lambda: reference_calibration.verify_reference(
            frame,
            profile,
            reference,
            session_id=session_id,
            verified_at=verified_at,
            cancel=cancel,
        )
    )
    if isinstance(outcome, Failure):
        return CalibrationResult("failed", None, outcome.diagnostics)
    return outcome.value
