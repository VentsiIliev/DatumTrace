"""Headless application facade for P0 document and diagnostics adapters."""

import json
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Literal

from datumtrace.app_jobs import JobOutcome, JobToken, SingleWorker
from datumtrace.calibration import intrinsics, plane
from datumtrace.calibration import reference as reference_calibration
from datumtrace.calibration.charuco import Board, board_dictionaries
from datumtrace.calibration.intrinsics import CalibrationResult, CancelCheck
from datumtrace.calibration.plane import PlaneSetup
from datumtrace.calibration.reference import Reference
from datumtrace.calibration_limits import (
    DEFAULT_INTRINSICS_LIMITS,
    DEFAULT_PLANE_LIMITS,
    REFERENCE_LIMIT_MM,
    WORKFLOW_REFERENCE_LIMIT_MM,
    IntrinsicsLimits,
    PlaneLimits,
)
from datumtrace.capture import issuance
from datumtrace.capture.model import Camera, CameraControls, Frame, Size, SourceCapture
from datumtrace.capture.sources import read_file
from datumtrace.capture.stats import RawPreviewStats, raw_preview_stats
from datumtrace.capture.v4l2 import (
    CameraDevice,
    CameraDiagnostics,
    CameraFactory,
    CameraPreset,
    CameraPreview,
    CameraStream,
    ControlReadback,
    LiveCamera,
    control_editable,
    inspect_camera,
    list_camera_devices,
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
from datumtrace.export.cad import dxf_preview_primitives, validate_geometry_dxf
from datumtrace.export.cad import write_geometry_dxf as _write_geometry_dxf
from datumtrace.export.dxf import (
    BaselineDxf,
)
from datumtrace.export.dxf import (
    validate_baseline_dxf as _validate_baseline_dxf,
)
from datumtrace.export.dxf import write_baseline_dxf as _write_baseline_dxf
from datumtrace.export.publication import atomic_publish
from datumtrace.export.report import build_export_report, reconstruction_settings
from datumtrace.export.review import (
    BaselineReview,
)
from datumtrace.export.review import (
    preview_baseline as _preview_baseline,
)
from datumtrace.geometry.homography import Points
from datumtrace.geometry.model import WorkArea
from datumtrace.geometry.reconstruction import (
    Arc,
    Candidate,
    CandidateRing,
    Circle,
    Geometry,
    GeometryStats,
    Line,
    Polyline,
    Primitive,
)
from datumtrace.geometry.reconstruction import (
    reconstruct as _reconstruct,
)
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
from datumtrace.project.generation import ProjectSnapshot, ProjectStore, RevisionGuard
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.settings import (
    CliOverrides,
    ReconstructionSettings,
    ResolvedSettings,
    load_project_settings,
    resolve_cli_settings,
)
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    canonical_bytes,
    canonical_digest,
    decode_document,
    encode_document,
    parse_timestamp,
    raw_digest,
    read_document,
    strict_json,
)
from datumtrace.report.accuracy import evaluate_accuracy
from datumtrace.vision.detection import (
    DetectionResult,
    DetectionSettings,
    DetectionStats,
    FlatField,
    PixelAnalysis,
    Provenance,
    Rings,
    UndistortedPreview,
    analyze_frame,
    detect_frame,
)
from datumtrace.vision.detection import (
    undistorted_preview as _undistorted_preview,
)
from datumtrace.vision.roi import (
    WorkAreaRaster,
    boundary_contact,
    rasterize_work_area,
    resolve_work_area,
)

__all__ = [
    "REFERENCE_LIMIT_MM",
    "WORKFLOW_REFERENCE_LIMIT_MM",
    "Arc",
    "BaselineDxf",
    "BaselineReview",
    "Board",
    "CalibrationResult",
    "Camera",
    "CameraControls",
    "CameraDevice",
    "CameraDiagnostics",
    "CameraFactory",
    "CameraPreset",
    "CameraPreview",
    "CameraStream",
    "CancelCheck",
    "Candidate",
    "CandidateRing",
    "CaptureRecord",
    "Circle",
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
    "Geometry",
    "GeometryStats",
    "IntrinsicsAttempt",
    "IntrinsicsLimits",
    "JobOutcome",
    "JobToken",
    "Line",
    "LiveCamera",
    "MetricRing",
    "Ok",
    "PixelAnalysis",
    "PlaneLimits",
    "PlaneSetup",
    "Polyline",
    "Primitive",
    "ProjectSnapshot",
    "ProjectStore",
    "Provenance",
    "RawPreviewStats",
    "ReconstructionSettings",
    "Reference",
    "ResolvedSettings",
    "Result",
    "RevisionGuard",
    "Rings",
    "SingleWorker",
    "Slot",
    "SourceCapture",
    "UndistortedPreview",
    "Verification",
    "WireDocument",
    "WorkArea",
    "WorkAreaRaster",
    "WorkspaceConversion",
    "analyze_pixels",
    "attest_file_capture",
    "board_dictionaries",
    "boundary_contact",
    "build_export_report",
    "calibrate_intrinsics",
    "calibrate_plane",
    "calibration_digest",
    "canonicalize_metric_rings",
    "capture_calibration_image",
    "capture_record",
    "check_capture_evidence",
    "check_work_area_binding",
    "contract_result",
    "control_editable",
    "convert_workspace_capture",
    "decode_contract",
    "detect",
    "diagnose_camera",
    "diagnostic",
    "encode_contract",
    "exit_code",
    "imaging_signature",
    "issue_camera_capture",
    "list_camera_devices",
    "load_camera_diagnostics",
    "load_contract",
    "load_intrinsics_checkpoint",
    "load_plane_checkpoint",
    "load_project_review",
    "load_project_settings",
    "load_project_source",
    "open_live_camera",
    "order_diagnostics",
    "preview_baseline",
    "protect_export_paths",
    "publish_accuracy",
    "publish_baseline",
    "publish_workspace_conversion",
    "rasterize_work_area",
    "raw_preview_stats",
    "read_frame",
    "read_source",
    "reconstruct",
    "reconstruction_settings",
    "resolve_cli_settings",
    "resolve_work_area",
    "run_intrinsics_attempt",
    "save_live_capture",
    "save_plane_checkpoint",
    "save_workspace_calibration",
    "strict_json",
    "undistorted_preview",
    "update_workspace_fit_tolerance",
    "verify_reference",
    "verify_workspace_session",
    "write_baseline_dxf",
    "write_geometry_dxf",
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


def publish_accuracy(
    runs: Path, reference: Path, protocol: Path, destination: Path
) -> tuple[Diagnostic, ...]:
    """Write the full qualification comparison to a new result path."""
    result = contract_result(lambda: evaluate_accuracy(runs, reference, protocol))
    if isinstance(result, Failure):
        return result.diagnostics
    report, details = result.value
    output_error = atomic_publish(destination, canonical_bytes(report), overwrite=False)
    return details if output_error is None else (*details, output_error)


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


def undistorted_preview(
    frame: Frame, profile: WireDocument
) -> Result[UndistortedPreview]:
    """Prepare immutable full-frame pixels for the Work Area editor."""
    return contract_result(lambda: _undistorted_preview(frame, profile))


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


def reconstruct(
    rings: Rings,
    settings: ReconstructionSettings,
    *,
    cancel: CancelCheck | None = None,
) -> Result[Geometry]:
    """Fit canonical metric rings and validate CAD candidate geometry."""
    outcome = contract_result(lambda: _reconstruct(rings, settings, cancel=cancel))
    if isinstance(outcome, Failure):
        return outcome
    fallback_diagnostics = tuple(
        diagnostic("FIT_FALLBACK", "geometry", ring_id=ring_id)
        for ring_id in outcome.value.stats.fallback_ring_ids
        if settings.fit_enabled
    )
    details = order_diagnostics((*rings.inputs.diagnostics, *fallback_diagnostics))
    return Ok(outcome.value, details)


def write_baseline_dxf(document: WireDocument) -> Result[BaselineDxf]:
    """Encode canonical rings as baseline DXF and verify the re-read result."""
    return contract_result(lambda: _write_baseline_dxf(document))


def write_geometry_dxf(geometry: Geometry) -> Result[BaselineDxf]:
    """Serialize and independently re-read a reconstructed CAD candidate."""
    return contract_result(lambda: _write_geometry_dxf(geometry))


def preview_baseline(
    document: WireDocument,
    settings: ReconstructionSettings,
    *,
    expected_holes: int | None,
    allow_unverified: bool,
    report_requested: bool,
) -> Result[BaselineReview]:
    """Prepare the baseline export candidate and exact review digest."""
    return contract_result(
        lambda: _preview_baseline(
            document,
            settings,
            expected_holes=expected_holes,
            allow_unverified=allow_unverified,
            report_requested=report_requested,
        )
    )


def load_project_review(
    snapshot: ProjectSnapshot,
) -> Result[tuple[WireDocument, ResolvedSettings]]:
    """Load current measured rings and settings from one project generation."""

    def load() -> tuple[WireDocument, ResolvedSettings]:
        rings_path = snapshot.asset_path("rings_path")
        if rings_path is None:
            raise ContractError(
                diagnostic(
                    "INPUT_NOT_FOUND",
                    "project",
                    "Detect the part before reviewing its CAD geometry.",
                )
            )
        rings = read_document(Slot.RINGS, rings_path)
        validate_relationships(rings, artifact=str(rings_path))
        settings_path = snapshot.asset_path("settings_path")
        settings = (
            resolve_cli_settings()
            if settings_path is None
            else load_project_settings(settings_path, snapshot.root)
        )
        area_path = snapshot.asset_path("work_area_path")
        if area_path != settings.work_area_path:
            raise ContractError(diagnostic("STALE_WORK_AREA", "project"))
        if area_path is not None:
            area = WorkArea.from_document(read_document(Slot.WORK_AREA, area_path))
            if (
                area.imaging_signature is None
                or area.pose_id is None
                or canonical_digest(area.as_dict())
                != rings.as_dict()["inputs"]["work_area_sha256"]
            ):
                raise ContractError(diagnostic("STALE_WORK_AREA", "project"))
        return rings, settings

    return contract_result(load)


def protect_export_paths(
    paths: tuple[Path, ...],
    *,
    source: Path,
    project: ProjectSnapshot | None,
) -> None:
    """Reject project storage, input aliases and unsuitable publication paths."""
    protected_paths = [source.resolve()]
    storage: tuple[Path, ...] = ()
    if project is not None:
        storage = tuple(
            (project.root / folder).resolve()
            for folder in ("generations", "calibration-captures")
        )
        protected_paths.extend(
            (project.root / name).resolve()
            for name in ("manifest.json", ".project.lock")
        )
        for field in project.manifest.as_dict():
            if (
                field.endswith("_path")
                and (asset := project.asset_path(field)) is not None
            ):
                protected_paths.append(asset)
    if any(
        path.is_symlink()
        or (path.exists() and not path.is_file())
        or any(path.resolve().is_relative_to(folder) for folder in storage)
        or any(
            path.resolve() == protected
            or (path.exists() and protected.exists() and path.samefile(protected))
            for protected in protected_paths
        )
        for path in paths
    ):
        raise ContractError(
            diagnostic(
                "INVALID_PATH",
                "export",
                "Choose output files distinct from the original inputs and project storage.",
            )
        )
    if len({path.resolve() for path in paths}) != len(paths):
        raise ContractError(
            diagnostic("INVALID_PATH", "export", "Use distinct DXF and report paths.")
        )


def publish_baseline(
    rings: WireDocument,
    review: BaselineReview,
    *,
    settings: ReconstructionSettings,
    expected_holes: int | None,
    out_path: Path,
    report_path: Path | None,
    report_data: bytes | None,
    reviewed_sha256: Digest | None,
    overwrite: bool,
    allow_unverified: bool,
    revision_guard: AbstractContextManager[RevisionGuard] | None = None,
    report_overwrite: bool | None = None,
    cancelled: CancelCheck | None = None,
) -> tuple[Diagnostic, ...]:
    """Publish a reviewed baseline DXF with provenance-aware report ordering."""
    try:
        current = _preview_baseline(
            rings,
            settings,
            expected_holes=expected_holes,
            allow_unverified=allow_unverified,
            report_requested=report_path is not None,
        )
    except ContractError as error:
        return (error.detail,)
    subject = review.subject.as_dict()
    if (
        current.review_sha256 != review.review_sha256
        or current.subject.data != review.subject.data
        or current.candidate.data != review.candidate.data
        or current.dxf.origin_mm != review.dxf.origin_mm
        or current.dxf.bounds_mm != review.dxf.bounds_mm
        or current.dxf.ring_count != review.dxf.ring_count
        or current.dxf.entity_counts != review.dxf.entity_counts
        or not review.dxf.audit_ok
        or rings.slot is not Slot.RINGS
        or review.candidate.slot is not Slot.CANDIDATE
        or subject["rings_sha256"] != rings.digest
        or subject["candidate_sha256"] != review.candidate.digest
        or review.review_sha256 != canonical_digest(subject)
    ):
        return (diagnostic("REVIEW_MISMATCH", "app"),)
    if raw_digest(review.dxf.data) != review.dxf.sha256:
        return (diagnostic("ARTIFACT_MISMATCH", "export"),)
    if review.geometry is None:
        try:
            _validate_baseline_dxf(rings, review.dxf.data, review.dxf.origin_mm)
        except ContractError as error:
            return (error.detail,)
    else:
        if current.geometry is None:
            return (diagnostic("REVIEW_MISMATCH", "app"),)
        try:
            entity_counts = validate_geometry_dxf(review.dxf.data, current.geometry)
        except ContractError as error:
            return (error.detail,)
        if entity_counts != review.dxf.entity_counts:
            return (diagnostic("ARTIFACT_MISMATCH", "export"),)
    blocking = current.publication_blocks
    if blocking:
        return blocking
    if reviewed_sha256 is None:
        return (diagnostic("REVIEW_REQUIRED", "app"),)
    if reviewed_sha256 != review.review_sha256:
        return (diagnostic("REVIEW_MISMATCH", "app"),)

    independent = rings.as_dict()["inputs"]["kind"] != "verified_capture"
    if independent and (
        not allow_unverified or report_path is None or report_data is None
    ):
        return (diagnostic("UNVERIFIED_EXPORT", "app"),)
    if (report_path is None) != (report_data is None):
        return (diagnostic("INVALID_ARGUMENT", "app"),)
    if report_data is not None:
        try:
            report_document = decode_document(Slot.REPORT, report_data)
            validate_relationships(report_document)
        except ContractError as error:
            return (error.detail,)
        report_values = report_document.as_dict()
        output = report_values["output"]
        if (
            report_values["status"] != "success"
            or report_values["rings_sha256"] != rings.digest
            or report_values["review_sha256"] != review.review_sha256
            or output is None
            or output["dxf_sha256"] != review.dxf.sha256
        ):
            return (diagnostic("ARTIFACT_MISMATCH", "export"),)

    def publish_files() -> tuple[Diagnostic, ...]:
        replace_report = overwrite if report_overwrite is None else report_overwrite
        try:
            if report_path is not None and (
                report_path.resolve() == out_path.resolve()
                or (
                    out_path.exists()
                    and report_path.exists()
                    and out_path.samefile(report_path)
                )
            ):
                return (diagnostic("INVALID_PATH", "export"),)
        except (OSError, RuntimeError, ValueError):
            return (diagnostic("INVALID_PATH", "export"),)
        if independent:
            assert report_path is not None and report_data is not None
            report_error = atomic_publish(
                report_path, report_data, overwrite=replace_report
            )
            if report_error is not None:
                return (report_error,)
            dxf_error = atomic_publish(out_path, review.dxf.data, overwrite=overwrite)
            if dxf_error is not None:
                if dxf_error.code == "COMMIT_DURABILITY_UNKNOWN":
                    return (dxf_error,)
                return (
                    diagnostic("UNPAIRED_REPORT", "export", artifact=str(report_path)),
                )
            return ()

        dxf_error = atomic_publish(out_path, review.dxf.data, overwrite=overwrite)
        if dxf_error is not None:
            return (dxf_error,)
        if report_path is not None and report_data is not None:
            report_error = atomic_publish(
                report_path, report_data, overwrite=replace_report
            )
            if report_error is not None:
                return (
                    diagnostic(
                        "DXF_PUBLISHED_REPORT_FAILED",
                        "export",
                        f"DXF committed with SHA-256 {review.dxf.sha256}.",
                        artifact=str(out_path),
                    ),
                    report_error,
                )
        return ()

    if cancelled is not None and cancelled():
        return (diagnostic("CANCELLED", "app"),)
    if revision_guard is None:
        return publish_files()
    try:
        with revision_guard as guard:
            if not guard.current:
                return (diagnostic("OBSOLETE_REVISION", "app"),)
            if cancelled is not None and cancelled():
                return (diagnostic("CANCELLED", "app"),)
            return publish_files()
    except ContractError as error:
        return (error.detail,)
    except OSError as error:
        return (diagnostic("WRITE_FAILED", "export", str(error)),)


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


def load_camera_diagnostics(path: Path) -> Result[Camera]:
    """Load the camera setup declared by a raw DatumTrace diagnostics report."""
    try:
        data = path.read_bytes()
    except OSError as error:
        return Failure(
            (
                diagnostic(
                    "INPUT_NOT_FOUND"
                    if isinstance(error, FileNotFoundError)
                    else "INPUT_READ_FAILED",
                    "cli",
                    artifact=str(path),
                ),
            )
        )
    try:
        snapshot = strict_json(data)
    except (ValueError, OverflowError, RecursionError):
        return Failure((diagnostic("INVALID_JSON", "project", artifact=str(path)),))
    try:
        if snapshot["mode"] != "uncalibrated_raw_full_frame":
            raise ValueError("Expected a raw camera diagnostics report.")
        device = snapshot["device"]
        size = snapshot["image_size"]
        if (
            not isinstance(device, str)
            or not device.strip()
            or not isinstance(size, list)
            or len(size) != 2
            or any(
                type(pixel_count) is not int or pixel_count <= 0 for pixel_count in size
            )
        ):
            raise ValueError("A device and positive image dimensions are required.")
        return Ok(
            Camera(
                device,
                (size[0], size[1]),
                CameraControls(**snapshot["camera_controls"]),
                "same_k_bilinear_v1",
            )
        )
    except (KeyError, TypeError, ValueError):
        return Failure(
            (
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    "Expected a DatumTrace camera diagnostics report.",
                    artifact=str(path),
                ),
            )
        )


def open_live_camera(
    device: Path,
    *,
    requested_size: Size | None = None,
    open_camera: CameraFactory | None = None,
    preview_only: bool = False,
) -> Result[LiveCamera]:
    if requested_size is not None and (
        len(requested_size) != 2
        or any(type(value) is not int or value <= 0 for value in requested_size)
    ):
        return Failure(
            (
                diagnostic(
                    "INVALID_ARGUMENT",
                    "cli",
                    "Expected a positive width and height.",
                ),
            )
        )
    return contract_result(
        lambda: LiveCamera(
            device, requested_size, open_camera, preview_only=preview_only
        )
    )


def capture_calibration_image(
    camera: LiveCamera, expected: Camera, destination: Path
) -> Result[SourceCapture]:
    """Preserve a calibration original without replacing the operator capture."""

    def acquire() -> SourceCapture:
        setup = camera.setup()
        if (
            setup.device != expected.source_id
            or setup.image_size != expected.image_size
            or setup.camera_controls != expected.controls
        ):
            raise ContractError(
                diagnostic(
                    "STALE_CALIBRATION",
                    "calibration",
                    "Camera settings changed. Restore the original settings or restart calibration.",
                )
            )
        source = camera.capture()
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ContractError(
                diagnostic(
                    "WRITE_FAILED", "export", str(error), artifact=str(destination)
                )
            ) from error
        publication = atomic_publish(
            destination, source.encoded_source, overwrite=False
        )
        if publication is not None:
            raise ContractError(publication)
        return source

    return contract_result(acquire)


def save_live_capture(
    camera: LiveCamera, store: ProjectStore, *, revision: int
) -> Result[tuple[ProjectSnapshot, SourceCapture]]:
    def acquire() -> tuple[CameraDiagnostics, SourceCapture]:
        return camera.setup(), camera.capture()

    result = contract_result(acquire)
    if isinstance(result, Failure):
        return result
    setup, source = result.value
    frame = source.frame
    assert frame.captured_at is not None
    metadata = canonical_bytes(
        {
            "captured_at": frame.captured_at.isoformat().replace("+00:00", "Z"),
            "source_id": frame.source_id,
            "session_id": camera.session_id,
            "image_size": list(frame.image_size),
            "image_sha256": frame.image_sha256,
            "pixel_format": camera.pixel_format,
            "controls": asdict(setup.camera_controls),
        }
    )
    committed = store.commit(
        expected_revision=revision,
        assets={
            "source_path": source.encoded_source,
            "capture_path": None,
            "rings_path": None,
            "report_path": None,
        },
        camera_metadata=metadata,
    )
    if isinstance(committed, Failure):
        return committed
    return Ok((committed.value, source))


def load_project_source(snapshot: ProjectSnapshot) -> Result[SourceCapture | None]:
    """Restore the current source, including raw camera provenance when present."""

    def load() -> SourceCapture | None:
        path = snapshot.asset_path("source_path")
        if path is None:
            return None
        source = read_file(path, source_id="project-source")
        metadata_path = snapshot.camera_metadata_path()
        if metadata_path is None:
            return source
        try:
            metadata = strict_json(metadata_path.read_bytes())
            if not isinstance(metadata, dict):
                raise TypeError("Expected a camera metadata object.")
            source_id = metadata["source_id"]
            if (
                not isinstance(source_id, str)
                or not source_id
                or metadata["image_sha256"] != source.frame.image_sha256
                or metadata["image_size"] != list(source.frame.image_size)
            ):
                raise ValueError(
                    "Camera metadata does not identify the original image."
                )
            acquired = parse_timestamp(metadata["captured_at"])
        except (OSError, KeyError, TypeError, ValueError, ContractError) as error:
            raise ContractError(
                diagnostic(
                    "ARTIFACT_MISMATCH",
                    "project",
                    str(error),
                    artifact=str(metadata_path),
                )
            ) from error
        return SourceCapture(
            replace(
                source.frame,
                source_kind="camera",
                source_id=source_id,
                captured_at=acquired,
            ),
            source.encoded_source,
        )

    return contract_result(load)


_SYSTEM_NOT_CALIBRATED = (
    "System is not calibrated. Complete Setup → Calibrate before converting."
)


def _workspace_calibration(snapshot: ProjectSnapshot) -> WireDocument:
    path = snapshot.asset_path("profile_path")
    if path is not None:
        try:
            profile = read_document(Slot.CALIBRATION, path)
            validate_relationships(profile, artifact=str(path))
        except ContractError as error:
            raise ContractError(
                diagnostic(
                    "STALE_CALIBRATION",
                    "calibration",
                    f"{_SYSTEM_NOT_CALIBRATED} {error.detail.message}",
                    artifact=str(path),
                )
            ) from error
        mapping = profile.as_dict()["plane"]
        if mapping is not None and mapping["status"] == "passed":
            return profile
    raise ContractError(
        diagnostic("STALE_CALIBRATION", "calibration", _SYSTEM_NOT_CALIBRATED)
    )


def _workspace_camera_inputs(
    snapshot: ProjectSnapshot, session_id: str
) -> tuple[Frame, Camera]:
    metadata_path = snapshot.camera_metadata_path()
    source = load_project_source(snapshot)
    if isinstance(source, Failure):
        raise ContractError(source.diagnostics[0])
    if source.value is None or metadata_path is None:
        raise ContractError(
            diagnostic(
                "SETUP_NOT_CONFIRMED",
                "capture",
                "Capture a new image from the live camera.",
            )
        )
    frame = source.value.frame
    try:
        metadata = strict_json(metadata_path.read_bytes())
        if metadata["session_id"] != session_id:
            raise ContractError(
                diagnostic(
                    "STALE_CALIBRATION",
                    "calibration",
                    "Capture a new image in the current camera session.",
                )
            )
        controls = CameraControls(**metadata["controls"])
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ContractError(
            diagnostic(
                "ARTIFACT_MISMATCH",
                "project",
                "Camera controls for this capture are unavailable. Capture again.",
            )
        ) from error
    return (
        frame,
        Camera(frame.source_id, frame.image_size, controls, "same_k_bilinear_v1"),
    )


def verify_workspace_session(
    store: ProjectStore,
    snapshot: ProjectSnapshot,
    *,
    session_id: str,
    fixed_controls_confirmed: bool,
) -> Result[ProjectSnapshot]:
    """Verify a new live session using the captured reference and stored definition."""

    def verify() -> tuple[CalibrationResult, WireDocument]:
        profile = _workspace_calibration(snapshot)
        frame, camera = _workspace_camera_inputs(snapshot, session_id)
        reference_path = snapshot.reference_path()
        if reference_path is None:
            raise ContractError(
                diagnostic(
                    "INPUT_NOT_FOUND",
                    "calibration",
                    "Save the reference definition through the calibration wizard first.",
                )
            )
        reference_doc = read_document(Slot.REFERENCE, reference_path)
        previous = profile.as_dict()["verification"]
        if previous is None or previous["reference_sha256"] != reference_doc.digest:
            raise ContractError(
                diagnostic(
                    "ARTIFACT_MISMATCH",
                    "calibration",
                    "The saved reference does not match the calibration.",
                )
            )
        values = reference_doc.as_dict()
        values.pop("schema")
        issuance.check_camera_configuration(
            frame, profile, camera, fixed_controls_confirmed=fixed_controls_confirmed
        )
        area_path = snapshot.asset_path("work_area_path")
        area = (
            None
            if area_path is None
            else WorkArea.from_document(read_document(Slot.WORK_AREA, area_path))
        )
        fit = verify_reference(
            frame,
            profile,
            Reference(**values),
            session_id=session_id,
            verified_at=datetime.now(UTC),
            work_area=area,
            workflow_testing=previous.get("reference_tolerance_mm") is not None,
        )
        return fit, reference_doc

    prepared = contract_result(verify)
    if isinstance(prepared, Failure):
        return prepared
    fit, reference_doc = prepared.value
    if fit.profile is None:
        return Failure(fit.diagnostics)
    committed = store.commit(
        expected_revision=snapshot.revision,
        assets={
            "profile_path": fit.profile.data,
            "capture_path": None,
            "rings_path": None,
            "report_path": None,
        },
        reference_document=reference_doc.data,
    )
    if isinstance(committed, Failure):
        return committed
    return Ok(committed.value, fit.diagnostics)


@dataclass(frozen=True, slots=True)
class WorkspaceConversion:
    snapshot: ProjectSnapshot
    review: BaselineReview
    preview_geometry: tuple[Line | Arc | Circle, ...] = ()
    reference_reused: bool = False


def update_workspace_fit_tolerance(
    store: ProjectStore, snapshot: ProjectSnapshot, tolerance_mm: float
) -> Result[tuple[ProjectSnapshot, WorkspaceConversion | None]]:
    """Set the CAD fit tolerance and refit any current measured rings."""

    def prepare() -> tuple[
        WireDocument, BaselineReview | None, tuple[Line | Arc | Circle, ...]
    ]:
        path = snapshot.asset_path("settings_path")
        values = (
            {"schema": 1, **asdict(resolve_cli_settings())}
            if path is None
            else read_document(Slot.SETTINGS, path).as_dict()
        )
        values["tolerance_mm"] = tolerance_mm
        document = encode_document(Slot.SETTINGS, values)
        if snapshot.asset_path("rings_path") is None:
            return document, None, ()
        current = load_project_review(snapshot)
        if isinstance(current, Failure):
            raise ContractError(current.diagnostics[0])
        rings, settings = current.value
        review = _preview_baseline(
            rings,
            replace(reconstruction_settings(settings), tolerance_mm=tolerance_mm),
            expected_holes=settings.expected_holes,
            allow_unverified=False,
            report_requested=False,
        )
        return document, review, dxf_preview_primitives(review.dxf)

    prepared = contract_result(prepare)
    if isinstance(prepared, Failure):
        return prepared
    settings, review, geometry = prepared.value
    committed = store.commit(
        expected_revision=snapshot.revision,
        assets={"settings_path": settings.data, "report_path": None},
    )
    if isinstance(committed, Failure):
        return committed
    updated = committed.value
    if review is None:
        return Ok((updated, None))
    return Ok(
        (updated, WorkspaceConversion(updated, review, geometry)),
        review.publication_blocks,
    )


def publish_workspace_conversion(
    store: ProjectStore, conversion: WorkspaceConversion, path: Path, *, overwrite: bool
) -> Result[Path]:
    """Publish the displayed candidate after the operator chooses a destination."""
    snapshot = conversion.snapshot
    prepared = load_project_review(snapshot)
    if isinstance(prepared, Failure):
        return prepared
    rings, settings = prepared.value
    source = snapshot.asset_path("rings_path")
    assert source is not None
    protected = contract_result(
        lambda: protect_export_paths((path,), source=source, project=snapshot)
    )
    if isinstance(protected, Failure):
        return protected
    details = publish_baseline(
        rings,
        conversion.review,
        settings=reconstruction_settings(settings),
        expected_holes=settings.expected_holes,
        out_path=path,
        report_path=None,
        report_data=None,
        reviewed_sha256=conversion.review.review_sha256,
        overwrite=overwrite,
        allow_unverified=False,
        revision_guard=store.revision_guard(snapshot.revision),
    )
    return Failure(details) if details else Ok(path)


def convert_workspace_capture(
    store: ProjectStore,
    snapshot: ProjectSnapshot,
    *,
    session_id: str,
    fixed_controls_confirmed: bool,
    reuse_workflow_reference: bool = False,
) -> Result[WorkspaceConversion]:
    """Detect, reconstruct and audit the current camera capture before review."""
    started = phase_started = perf_counter()
    phase = "prepare"
    timings: dict[str, float] = {}

    def finish_phase(next_phase: str) -> float:
        nonlocal phase, phase_started
        now = perf_counter()
        timings[phase] = (now - phase_started) * 1000
        phase, phase_started = next_phase, now
        return (now - started) * 1000

    def log_timing(outcome: str) -> None:
        total = finish_phase("")
        logging.getLogger("datumtrace.conversion").info(
            "Convert %s revision=%d total_ms=%.1f %s",
            outcome,
            snapshot.revision,
            total,
            " ".join(f"{name}_ms={elapsed:.1f}" for name, elapsed in timings.items()),
        )

    def prepare() -> tuple[
        WireDocument, BaselineReview, tuple[Line | Arc | Circle, ...], bool
    ]:
        profile = _workspace_calibration(snapshot)
        values = profile.as_dict()
        verification, plane = values["verification"], values["plane"]
        if verification is None:
            raise ContractError(
                diagnostic("STALE_CALIBRATION", "calibration", _SYSTEM_NOT_CALIBRATED)
            )
        if verification["status"] != "passed":
            raise ContractError(
                diagnostic(
                    "STALE_CALIBRATION",
                    "calibration",
                    "The last reference check failed or became stale. Capture the saved reference and verify it before converting.",
                )
            )
        frame, camera = _workspace_camera_inputs(snapshot, session_id)
        reused = False
        if verification["session_id"] != session_id:
            if (
                not reuse_workflow_reference
                or verification.get("reference_tolerance_mm") is None
            ):
                raise ContractError(
                    diagnostic(
                        "STALE_CALIBRATION",
                        "calibration",
                        "Verify this camera session using the saved calibration. Capture the reference, then choose Setup → Verify camera session.",
                    )
                )
            camera_values = {**asdict(camera), "image_size": list(camera.image_size)}
            if camera_values != values["camera"]:
                raise ContractError(
                    diagnostic(
                        "STALE_CALIBRATION",
                        "calibration",
                        "Camera identity, image size or controls differ from the saved setup. Check Camera settings before verifying again.",
                    )
                )
            original_session = verification.get(
                "reused_reference_session_id", verification["session_id"]
            )
            verification["reused_reference_session_id"] = original_session
            verification["session_id"] = session_id
            profile = encode_document(Slot.CALIBRATION, values)
            reused = True
        capture = issuance.issue_camera_capture(
            frame,
            profile,
            live_camera=camera,
            session_id=session_id,
            pose_id=plane["pose_id"],
            fixed_controls_confirmed=fixed_controls_confirmed or reused,
            now=datetime.now(UTC),
        )
        settings_path = snapshot.asset_path("settings_path")
        settings = (
            resolve_cli_settings()
            if settings_path is None
            else load_project_settings(settings_path, snapshot.root)
        )
        if settings.flat_field_path is not None or settings.flatten:
            raise ContractError(
                diagnostic(
                    "STALE_FLAT_FIELD",
                    "vision",
                    "The operator workflow requires settings without a flat-field file.",
                )
            )
        area_path = snapshot.asset_path("work_area_path")
        if area_path != settings.work_area_path:
            raise ContractError(diagnostic("STALE_WORK_AREA", "project"))
        area = resolve_work_area(
            image_size=frame.image_size,
            imaging_signature=capture.imaging_signature,
            pose_id=capture.pose_id,
            stored_path=area_path,
        )
        finish_phase("detect")
        detected = detect(
            frame,
            profile,
            DetectionSettings(settings.threshold, settings.polarity, False),
            capture=capture,
            work_area=area,
        )
        if detected.rings is None:
            raise ContractError(detected.diagnostics[0])
        rings = detected.rings.to_document()
        finish_phase("cad_review")
        review = _preview_baseline(
            rings,
            reconstruction_settings(settings),
            expected_holes=settings.expected_holes,
            allow_unverified=False,
            report_requested=False,
        )
        finish_phase("preview_geometry")
        return rings, review, dxf_preview_primitives(review.dxf), reused

    prepared = contract_result(prepare)
    if isinstance(prepared, Failure):
        log_timing(f"failed stage={phase} code={prepared.diagnostics[0].code}")
        return prepared
    rings, review, preview_geometry, reused = prepared.value
    finish_phase("save")
    committed = store.commit(
        expected_revision=snapshot.revision,
        assets={
            "rings_path": rings.data,
            "report_path": None,
        },
    )
    if isinstance(committed, Failure):
        log_timing(f"failed stage={phase} code={committed.diagnostics[0].code}")
        return committed
    log_timing("completed")
    return Ok(
        WorkspaceConversion(committed.value, review, preview_geometry, reused),
        review.publication_blocks,
    )


def calibrate_intrinsics(
    training: tuple[Frame, ...],
    holdout: tuple[Frame, ...],
    board: Board,
    *,
    camera: Camera,
    created_at: datetime,
    fixed_controls_confirmed: bool,
    cancel: CancelCheck | None = None,
    limits: IntrinsicsLimits = DEFAULT_INTRINSICS_LIMITS,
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
            limits=limits,
        )
    )
    if isinstance(outcome, Failure):
        return CalibrationResult("failed", None, outcome.diagnostics)
    return outcome.value


@dataclass(frozen=True, slots=True)
class IntrinsicsAttempt:
    result: CalibrationResult
    log_path: Path | None
    log_error: Diagnostic | None
    checkpoint_error: Diagnostic | None = None


def load_intrinsics_checkpoint(path: Path, *, camera: Camera) -> Result[WireDocument]:
    """Resume a passing intrinsics-only profile for the current camera setup."""
    loaded = load_contract(Slot.CALIBRATION, path)
    if isinstance(loaded, Failure):
        return loaded
    profile = loaded.value.as_dict()
    fit = profile["intrinsics"]
    if (
        fit is None
        or fit["status"] != "passed"
        or profile["plane"] is not None
        or profile["verification"] is not None
    ):
        return Failure(
            (
                diagnostic(
                    "CALIBRATION_QUALITY",
                    "calibration",
                    "A saved checkpoint must contain a passing intrinsics-only fit.",
                    artifact=str(path),
                ),
            )
        )
    camera_setup = {**asdict(camera), "image_size": list(camera.image_size)}
    if profile["camera"] != camera_setup:
        return Failure(
            (
                diagnostic(
                    "SETUP_NOT_CONFIRMED",
                    "calibration",
                    "The saved intrinsics require the same camera, resolution and fixed controls.",
                    artifact=str(path),
                ),
            )
        )
    return loaded


def run_intrinsics_attempt(
    training_paths: tuple[Path, ...],
    holdout_paths: tuple[Path, ...],
    board: Board,
    *,
    camera: Camera,
    fixed_controls_confirmed: bool,
    log_path: Path,
    checkpoint_path: Path | None = None,
    cancel: CancelCheck | None = None,
    limits: IntrinsicsLimits = DEFAULT_INTRINSICS_LIMITS,
) -> IntrinsicsAttempt:
    """Fit archived board views and keep a local log for successful and failed attempts."""
    started = datetime.now(UTC)
    images: list[JsonObject] = []

    def frames(paths: tuple[Path, ...], role: str) -> tuple[Frame, ...]:
        frames = []
        for path in paths:
            if cancel is not None and cancel():
                raise ContractError(diagnostic("CANCELLED", "app"))
            entry: JsonObject = {"role": role, "path": str(path), "image_sha256": None}
            images.append(entry)
            result = read_frame(path, source_id=camera.source_id)
            if isinstance(result, Failure):
                raise ContractError(result.diagnostics[0])
            entry["image_sha256"] = result.value.image_sha256
            frames.append(result.value)
        return tuple(frames)

    loaded = contract_result(
        lambda: (frames(training_paths, "training"), frames(holdout_paths, "holdout"))
    )
    if isinstance(loaded, Failure):
        result = CalibrationResult("failed", None, loaded.diagnostics)
    else:
        result = calibrate_intrinsics(
            *loaded.value,
            board,
            camera=camera,
            created_at=started,
            fixed_controls_confirmed=fixed_controls_confirmed,
            cancel=cancel,
            limits=limits,
        )
    log = {
        "stage": "intrinsics",
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "status": result.status,
        "rms_limits_px": {
            "training": limits.training_rms_px,
            "holdout": limits.holdout_rms_px,
        },
        "diagnostics": [asdict(item) for item in result.diagnostics],
        "fit": None
        if result.profile is None
        else result.profile.as_dict()["intrinsics"],
        "board": asdict(board),
        "camera": asdict(camera),
        "fixed_controls_confirmed": fixed_controls_confirmed,
        "images": images,
    }
    detail: Diagnostic | None
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        detail = diagnostic(
            "WRITE_FAILED", "export", str(error), artifact=str(log_path)
        )
    else:
        detail = atomic_publish(
            log_path,
            (json.dumps(log, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            overwrite=False,
        )
    checkpoint_error = None
    if (
        checkpoint_path is not None
        and result.status == "success"
        and result.profile is not None
    ):
        try:
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            checkpoint_error = diagnostic(
                "WRITE_FAILED", "export", str(error), artifact=str(checkpoint_path)
            )
        else:
            checkpoint_error = atomic_publish(
                checkpoint_path, result.profile.data, overwrite=True
            )
    return IntrinsicsAttempt(
        result, log_path if detail is None else None, detail, checkpoint_error
    )


def calibrate_plane(
    frame: Frame,
    profile: WireDocument,
    setup: PlaneSetup,
    *,
    cancel: CancelCheck | None = None,
    limits: PlaneLimits = DEFAULT_PLANE_LIMITS,
) -> CalibrationResult:
    """Fit the plane of a declared setup and invalidate reference verification."""
    outcome = contract_result(
        lambda: plane.calibrate_plane(
            frame, profile, setup, cancel=cancel, limits=limits
        )
    )
    if isinstance(outcome, Failure):
        return CalibrationResult("failed", None, outcome.diagnostics)
    return outcome.value


def _is_plane_checkpoint(values: JsonObject) -> bool:
    mapping = values["plane"]
    return (
        mapping is not None
        and mapping["status"] == "passed"
        and values["verification"] is None
    )


def save_plane_checkpoint(path: Path, profile: WireDocument) -> Diagnostic | None:
    """Keep the last passing plane fit independently of reference verification."""
    if profile.slot is not Slot.CALIBRATION or not _is_plane_checkpoint(
        profile.as_dict()
    ):
        return diagnostic(
            "CALIBRATION_QUALITY",
            "calibration",
            "Only a passing plane fit can be saved for reuse.",
            artifact=str(path),
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return diagnostic("WRITE_FAILED", "export", str(error), artifact=str(path))
    return atomic_publish(path, profile.data, overwrite=True)


def load_plane_checkpoint(
    path: Path, *, current_profile: WireDocument
) -> Result[WireDocument]:
    """Resume a plane fit only when the camera, board and intrinsics still match."""
    loaded = load_contract(Slot.CALIBRATION, path)
    if isinstance(loaded, Failure):
        return loaded
    saved = loaded.value.as_dict()
    current = current_profile.as_dict()
    if not _is_plane_checkpoint(saved):
        return Failure(
            (
                diagnostic(
                    "CALIBRATION_QUALITY",
                    "calibration",
                    "The saved checkpoint must contain a passing plane fit before reference verification.",
                    artifact=str(path),
                ),
            )
        )
    if current_profile.slot is not Slot.CALIBRATION or any(
        saved[key] != current[key] for key in ("camera", "board", "intrinsics")
    ):
        return Failure(
            (
                diagnostic(
                    "SETUP_NOT_CONFIRMED",
                    "calibration",
                    "Saved plane mapping requires the same camera settings, board and intrinsics.",
                    artifact=str(path),
                ),
            )
        )
    return loaded


def verify_reference(
    frame: Frame,
    profile: WireDocument,
    reference: Reference,
    *,
    session_id: str,
    verified_at: datetime,
    cancel: CancelCheck | None = None,
    work_area: WorkArea | None = None,
    workflow_testing: bool = False,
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
            work_area=work_area,
            workflow_testing=workflow_testing,
        )
    )
    if isinstance(outcome, Failure):
        return CalibrationResult("failed", None, outcome.diagnostics)
    return outcome.value


def save_workspace_calibration(
    store: ProjectStore,
    revision: int,
    profile: WireDocument,
    reference: WireDocument,
    work_area: WorkArea,
) -> Result[ProjectSnapshot]:
    """Commit a verified calibration and its matching Work Area together."""
    area = work_area.to_document()
    verification = profile.as_dict()["verification"]
    if (
        verification is None
        or verification["status"] != "passed"
        or verification.get("work_area_sha256") != area.digest
        or verification["reference_sha256"] != reference.digest
    ):
        return Failure((diagnostic("ARTIFACT_MISMATCH", "project"),))
    settings = encode_contract(
        Slot.SETTINGS,
        {
            "schema": 1,
            **asdict(resolve_cli_settings()),
            "work_area_path": f"generations/{revision + 1:08d}/work_area.bin",
        },
    )
    if isinstance(settings, Failure):
        return settings
    return store.commit(
        expected_revision=revision,
        assets={
            "profile_path": profile.data,
            "capture_path": None,
            "settings_path": settings.value.data,
            "work_area_path": area.data,
            "rings_path": None,
            "report_path": None,
        },
        reference_document=reference.data,
    )
