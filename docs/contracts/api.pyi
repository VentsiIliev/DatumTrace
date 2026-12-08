"""Normative Python 3.11 interface sketch for the future datumtrace.app facade."""

from collections.abc import Callable, Mapping
from concurrent.futures import Future
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import (
    Generic,
    Literal,
    NewType,
    Protocol,
    TypeAlias,
    TypeVar,
)

import numpy as np
from numpy.typing import NDArray

_T = TypeVar("_T")

Digest = NewType("Digest", str)
PointPx: TypeAlias = tuple[float, float]
PointMm: TypeAlias = tuple[float, float]
Size: TypeAlias = tuple[int, int]
BoxPx: TypeAlias = tuple[int, int, int, int]
BoxMm: TypeAlias = tuple[float, float, float, float]
Matrix3: TypeAlias = tuple[
    tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]
]
Distortion: TypeAlias = tuple[float, float, float, float, float]
Threshold: TypeAlias = int | Literal["auto"]
Polarity: TypeAlias = Literal["dark_on_light", "light_on_dark"]
Stage: TypeAlias = Literal[
    "accuracy",
    "app",
    "calibration",
    "capture",
    "cli",
    "export",
    "geometry",
    "project",
    "vision",
]
FitStatus: TypeAlias = Literal["passed", "failed"]
DiagnosticCode: TypeAlias = Literal[
    "INVALID_ARGUMENT",
    "INPUT_NOT_FOUND",
    "INPUT_READ_FAILED",
    "INVALID_JSON",
    "UNSUPPORTED_SCHEMA",
    "INVALID_SCHEMA",
    "ARTIFACT_MISMATCH",
    "INVALID_PATH",
    "INVALID_WORK_AREA",
    "INVALID_RINGS",
    "CAMERA_UNAVAILABLE",
    "CONTROL_UNKNOWN",
    "SETUP_NOT_CONFIRMED",
    "STALE_CALIBRATION",
    "STALE_WORK_AREA",
    "STALE_FLAT_FIELD",
    "CALIBRATION_QUALITY",
    "REFERENCE_FAILED",
    "EXPOSURE_WARNING",
    "INVALID_FLAT_FIELD",
    "ROI_EMPTY",
    "ROI_BOUNDARY_CONTACT",
    "OPEN_RING",
    "OUTSIDE_REGION",
    "NO_PART",
    "MULTIPLE_OUTERS",
    "INVALID_TOPOLOGY",
    "FIT_FALLBACK",
    "FIT_DEVIATION",
    "TOPOLOGY_MISMATCH",
    "UNVERIFIED_EXPORT",
    "REVIEW_REQUIRED",
    "REVIEW_MISMATCH",
    "MEASUREMENT_FAILED",
    "ACCURACY_GATE_FAILED",
    "CANCELLED",
    "OBSOLETE_REVISION",
    "DESTINATION_EXISTS",
    "WRITE_FAILED",
    "DXF_AUDIT_FAILED",
    "UNPAIRED_REPORT",
    "DXF_PUBLISHED_REPORT_FAILED",
    "COMMIT_DURABILITY_UNKNOWN",
    "INTERNAL_ERROR",
]

@dataclass(frozen=True, slots=True)
class WireDocument:
    slot: str
    data: bytes
    digest: Digest

    def as_dict(self) -> dict[str, object]: ...

@dataclass(frozen=True, slots=True)
class ProjectSnapshot:
    root: Path
    revision: int
    manifest: WireDocument
    def asset_path(self, field: str) -> Path | None: ...
    def camera_metadata_path(self) -> Path | None: ...
    def reference_path(self) -> Path | None: ...

@dataclass(frozen=True, slots=True)
class RevisionGuard:
    current: bool
    snapshot: ProjectSnapshot

class ProjectStore:
    def __init__(self, root: Path) -> None: ...
    @classmethod
    def create(cls, root: Path, *, created_at: datetime) -> ProjectStore: ...
    def snapshot(self) -> ProjectSnapshot: ...
    def revision_guard(
        self, expected_revision: int
    ) -> AbstractContextManager[RevisionGuard]: ...
    def commit(
        self,
        *,
        expected_revision: int,
        assets: dict[str, bytes | None] | None = None,
        review_sha256: str | None = None,
        camera_metadata: bytes | None = None,
        reference_document: bytes | None = None,
    ) -> Result[ProjectSnapshot]: ...

@dataclass(frozen=True, slots=True)
class JobToken:
    request_id: int
    revision: int
    kind: Literal["preview", "explicit"]

@dataclass(frozen=True, slots=True)
class JobOutcome(Generic[_T]):
    token: JobToken
    status: Literal["completed", "cancelled", "obsolete"]
    value: _T | None = None

class SingleWorker:
    def __init__(self, *, preview_debounce_seconds: float = 0.25) -> None: ...
    @property
    def revision(self) -> int: ...
    def submit_preview(
        self,
        snapshot: _T,
        operation: Callable[[_T, Event], object],
        *,
        revision: int,
    ) -> Future[JobOutcome[object]]: ...
    def submit_explicit(
        self,
        snapshot: _T,
        operation: Callable[[_T, Event], object],
        *,
        revision: int,
    ) -> Future[JobOutcome[object]]: ...
    def advance_revision(self, revision: int) -> None: ...
    def is_current(self, token: JobToken) -> bool: ...
    def close(self, *, wait: bool = True) -> None: ...

@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: DiagnosticCode
    severity: Literal["info", "warning", "error"]
    stage: Stage
    message: str
    review_required: bool
    ring_id: int | None = None
    region_px: tuple[float, float, float, float] | None = None
    pointer: str | None = None
    artifact: str | None = None

@dataclass(frozen=True, slots=True)
class Ok(Generic[_T]):
    value: _T
    diagnostics: tuple[Diagnostic, ...] = ()

@dataclass(frozen=True, slots=True)
class Failure:
    diagnostics: tuple[Diagnostic, ...]

Result: TypeAlias = Ok[_T] | Failure

class CancelCheck(Protocol):
    def __call__(self) -> bool: ...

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
class CameraPreview:
    image_size: Size
    gray8: bytes

@dataclass(frozen=True, slots=True)
class CameraDevice:
    path: Path
    name: str

@dataclass(frozen=True, slots=True)
class CameraPreset:
    device: str
    image_size: Size
    pixel_format: str
    controls: tuple[tuple[str, int], ...]
    def to_settings(self) -> str: ...
    @classmethod
    def from_settings(cls, data: str) -> CameraPreset: ...

class CameraStream(Protocol):
    def isOpened(self) -> bool: ...
    def get_properties(self) -> Mapping[str, object]: ...
    def capture(self) -> NDArray[np.integer | np.floating] | None: ...
    def close(self) -> None: ...

CameraFactory: TypeAlias = Callable[[Path, Size | None, bool], CameraStream]

class LiveCamera:
    device: Path
    image_size: Size
    pixel_format: str | None
    session_id: str
    preview_only: bool
    def preview(self) -> CameraPreview: ...
    def setup(self) -> CameraDiagnostics: ...
    def set_controls(self, changes: Mapping[str, int]) -> CameraDiagnostics: ...
    def save_preset(self) -> CameraPreset: ...
    def apply_preset(self, preset: CameraPreset) -> CameraDiagnostics: ...
    def close(self) -> None: ...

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
class ControlReadback:
    name: str
    id: int
    kind: str
    minimum: int | None
    maximum: int | None
    step: int | None
    default: int | None
    value: int | None
    flags: tuple[str, ...]
    choices: tuple[tuple[int, str], ...] = ()

@dataclass(frozen=True, slots=True)
class CameraDiagnostics:
    device: str
    devices: tuple[str, ...]
    requested_size: Size | None
    image_size: Size
    pixel_format: str | None
    controls: tuple[ControlReadback, ...]
    camera_controls: CameraControls
    capture: SourceCapture | None

def control_editable(control: ControlReadback) -> bool: ...

@dataclass(frozen=True, slots=True)
class Camera:
    source_id: str
    image_size: Size
    controls: CameraControls
    undistortion: Literal["same_k_bilinear_v1"]

@dataclass(frozen=True, slots=True)
class Board:
    squares_x: int
    squares_y: int
    square_x_mm: float
    square_y_mm: float
    marker_mm: float
    dictionary: str
    measurement_id: str

@dataclass(frozen=True, slots=True)
class IntrinsicsLimits:
    training_rms_px: float = 1.0
    holdout_rms_px: float = 0.7

@dataclass(frozen=True, slots=True)
class PlaneLimits:
    inlier_residual_mm: float = 0.25
    inliers_percent: int = 80
    holdout_rms_mm: float = 0.10
    holdout_max_mm: float = 0.25

@dataclass(frozen=True, slots=True)
class Intrinsics:
    K: Matrix3 | None
    dist: Distortion | None
    training_sha256: tuple[Digest, ...]
    holdout_sha256: tuple[Digest, ...]
    excluded_sha256: tuple[Digest, ...]
    training_rms_px: float | None
    holdout_rms_px: float | None
    status: FitStatus
    limits: IntrinsicsLimits | None = None

@dataclass(frozen=True, slots=True)
class PlaneSetup:
    pose_id: str
    board_plane_offset_mm: float

@dataclass(frozen=True, slots=True)
class Plane:
    H: Matrix3 | None
    image_sha256: Digest
    training_ids: tuple[int, ...]
    inlier_ids: tuple[int, ...]
    holdout_ids: tuple[int, ...]
    holdout_errors_mm: tuple[float, ...] | None
    hull_mm: tuple[PointMm, ...] | None
    pose_id: str
    board_plane_offset_mm: float
    status: FitStatus
    limits: PlaneLimits | None = None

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

@dataclass(frozen=True, slots=True)
class CalibrationProfile:
    camera: Camera
    board: Board
    intrinsics: Intrinsics | None
    plane: Plane | None
    verification: Verification | None
    created_at: datetime

@dataclass(frozen=True, slots=True)
class Reference:
    reference_id: str
    feature_id: str
    kind: Literal["rectangle_long_side"]
    length_mm: float
    short_side_mm: float
    measurement_id: str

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

@dataclass(frozen=True, slots=True)
class WorkArea:
    enabled: bool
    coordinate_frame: Literal["undistorted_image_px"]
    image_size: Size
    selection_mode: Literal["rectangle", "quadrilateral"]
    vertices_px: tuple[PointPx, PointPx, PointPx, PointPx]
    boundary_margin_px: int
    imaging_signature: Digest | None
    pose_id: str | None

    @classmethod
    def create(
        cls,
        *,
        enabled: bool,
        coordinate_frame: Literal["undistorted_image_px"] = "undistorted_image_px",
        image_size: Size,
        vertices_px: tuple[PointPx, PointPx, PointPx, PointPx],
        selection_mode: Literal["rectangle", "quadrilateral"] = "quadrilateral",
        boundary_margin_px: int = 10,
        imaging_signature: Digest | None = None,
        pose_id: str | None = None,
    ) -> WorkArea: ...
    @classmethod
    def full_frame(
        cls,
        image_size: Size,
        *,
        boundary_margin_px: int = 10,
        imaging_signature: Digest | None = None,
        pose_id: str | None = None,
    ) -> WorkArea: ...
    def to_document(self) -> WireDocument: ...
    @classmethod
    def from_document(cls, document: WireDocument) -> WorkArea: ...

@dataclass(frozen=True, slots=True)
class WorkAreaRaster:
    bbox_px: BoxPx
    selected_mask: NDArray[np.bool_]
    valid_mask: NDArray[np.bool_]
    usable_mask: NDArray[np.bool_]
    valid_pixel_count: int
    selected_fraction: float

@dataclass(frozen=True, slots=True)
class PixelAnalysis:
    undistorted: NDArray[np.uint8]
    valid_remap_mask: NDArray[np.bool_]
    raster: WorkAreaRaster
    smoothed: NDArray[np.float64]
    threshold_level: float
    signed_score: NDArray[np.float64]
    foreground: NDArray[np.bool_]
    components: NDArray[np.int32]
    contours_xy: tuple[NDArray[np.float64], ...]

@dataclass(frozen=True, slots=True)
class UndistortedPreview:
    gray8: NDArray[np.uint8]
    valid_remap_mask: NDArray[np.bool_]

@dataclass(frozen=True, slots=True)
class FlatField:
    frame: Frame
    imaging_signature: Digest
    pose_id: str
    session_id: str

@dataclass(frozen=True, slots=True)
class DetectionSettings:
    threshold: Threshold
    polarity: Polarity
    flatten: bool

@dataclass(frozen=True, slots=True)
class ReconstructionSettings:
    fit_enabled: bool
    tolerance_mm: float
    corner_angle_deg: float
    origin_mode: Literal["lower_left", "centroid"]
    target: Literal["cad", "cam"]
    polyline_mode: Literal["bulge", "entities"]
    regularize: Literal[0, 1]
    splines: Literal["off"]

@dataclass(frozen=True)
class ResolvedSettings:
    threshold: Threshold
    polarity: Polarity
    flatten: bool
    fit_enabled: bool
    tolerance_mm: float
    corner_angle_deg: float
    origin_mode: Literal["lower_left", "centroid"]
    target: Literal["cad", "cam"]
    polyline_mode: Literal["bulge", "entities"]
    regularize: Literal[0, 1]
    splines: Literal["off"]
    expected_holes: int | None
    work_area_path: Path | None
    flat_field_path: Path | None

@dataclass(frozen=True, slots=True)
class MetricRing:
    id: int
    role: Literal["outer", "hole"]
    parent: int | None
    points_mm: tuple[PointMm, ...]

def canonicalize_metric_rings(
    contours_xy: tuple[NDArray[np.float64], ...],
    homography: Matrix3,
    hull_mm: tuple[PointMm, ...],
) -> Result[tuple[MetricRing, ...]]: ...

@dataclass(frozen=True, slots=True)
class Provenance:
    kind: Literal["verified_capture", "unverified", "synthetic"]
    image_sha256: Digest | None
    calibration_sha256: Digest | None
    capture: CaptureRecord | None
    verification: Verification | None
    work_area: WorkArea | None
    work_area_sha256: Digest | None
    flat_field_sha256: Digest | None
    algorithm_id: str
    settings: DetectionSettings
    threshold_level: float | None
    diagnostics: tuple[Diagnostic, ...]

@dataclass(frozen=True, slots=True)
class Rings:
    inputs: Provenance
    rings: tuple[MetricRing, ...]

    def to_document(self) -> WireDocument: ...

@dataclass(frozen=True, slots=True)
class DetectionStats:
    valid_pixel_count: int
    bbox_px: BoxPx
    selected_fraction: float

@dataclass(frozen=True, slots=True)
class DetectionResult:
    status: Literal["success", "failed"]
    rings: Rings | None
    overlay_png: bytes | None
    stats: DetectionStats | None
    diagnostics: tuple[Diagnostic, ...]

@dataclass(frozen=True, slots=True)
class BaselineDxf:
    data: bytes
    sha256: Digest
    origin_mm: PointMm
    bounds_mm: BoxMm
    ring_count: int
    entity_counts: tuple[tuple[str, int], ...]
    audit_ok: bool

@dataclass(frozen=True, slots=True)
class BaselineReview:
    dxf: BaselineDxf
    candidate: WireDocument
    subject: WireDocument
    review_sha256: Digest
    overlay_png: bytes
    publication_blocks: tuple[Diagnostic, ...]
    geometry: Geometry | None = None

@dataclass(frozen=True, slots=True)
class CalibrationResult:
    status: Literal["success", "failed"]
    profile: CalibrationProfile | None
    diagnostics: tuple[Diagnostic, ...]

@dataclass(frozen=True, slots=True)
class IntrinsicsAttempt:
    result: CalibrationResult
    log_path: Path | None
    log_error: Diagnostic | None
    checkpoint_error: Diagnostic | None = None

@dataclass(frozen=True, slots=True)
class Line:
    start_mm: PointMm
    end_mm: PointMm

@dataclass(frozen=True, slots=True)
class Arc:
    center_mm: PointMm
    radius_mm: float
    start_rad: float
    sweep_rad: float

@dataclass(frozen=True, slots=True)
class Circle:
    center_mm: PointMm
    radius_mm: float

@dataclass(frozen=True, slots=True)
class Polyline:
    vertices_mm: tuple[PointMm, ...]
    bulges: tuple[float, ...]

Primitive: TypeAlias = Line | Arc | Circle | Polyline

@dataclass(frozen=True, slots=True)
class CandidateRing:
    id: int
    fallback: bool
    primitives: tuple[Primitive, ...]

@dataclass(frozen=True, slots=True)
class Candidate:
    origin_plane_mm: PointMm
    rings: tuple[CandidateRing, ...]

@dataclass(frozen=True, slots=True)
class GeometryStats:
    ring_count: int
    hole_count: int
    source_vertices: int
    segments: int
    entity_counts: tuple[
        tuple[Literal["LINE", "ARC", "CIRCLE", "LWPOLYLINE"], int], ...
    ]
    max_deviation_mm: float
    rms_deviation_mm: float
    bounds_mm: BoxMm
    fallback_ring_ids: tuple[int, ...]

@dataclass(frozen=True, slots=True)
class Geometry:
    measured: Rings
    candidate: Candidate
    settings: ReconstructionSettings
    reconstruction_id: str
    stats: GeometryStats

@dataclass(frozen=True, slots=True)
class ReviewSubject:
    rings_sha256: Digest
    candidate_sha256: Digest
    reconstruction_id: str
    settings: ReconstructionSettings
    expected_holes: int | None

@dataclass(frozen=True, slots=True)
class ReviewPreview:
    subject: ReviewSubject
    review_sha256: Digest
    overlay_png: bytes
    publication_blocks: tuple[Diagnostic, ...]

@dataclass(frozen=True, slots=True)
class ReportRequest:
    path: Path
    operation: Literal["run", "export"]
    source_settings_json: bytes | None
    effective_settings_json: bytes
    detection: DetectionStats | None
    elapsed_ms: tuple[
        tuple[
            Literal[
                "load",
                "undistort",
                "work_area",
                "preprocess",
                "contour",
                "metric",
                "reconstruct",
                "review",
            ],
            float,
        ],
        ...,
    ]
    thickness_mm: float | None = None

@dataclass(frozen=True, slots=True)
class ExportRequest:
    dxf_path: Path
    report: ReportRequest | None
    overwrite: bool
    reviewed_sha256: Digest | None
    expected_holes: int | None
    allow_unverified: bool

class CommitGuard(Protocol):
    """Provide one lock-backed publication context for the expected project revision."""
    def __enter__(self) -> bool: ...
    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None: ...

@dataclass(frozen=True, slots=True)
class ExportResult:
    status: Literal[
        "success",
        "failed",
        "dxf_published_report_failed",
        "unpaired_report",
        "commit_durability_unknown",
    ]
    dxf_path: Path | None
    dxf_sha256: Digest | None
    report_path: Path | None
    diagnostics: tuple[Diagnostic, ...]

def read_frame(path: Path, *, source_id: str) -> Result[Frame]: ...
def list_camera_devices(dev_root: Path = Path("/dev")) -> tuple[CameraDevice, ...]: ...
def load_camera_diagnostics(path: Path) -> Result[Camera]: ...
def board_dictionaries() -> tuple[str, ...]: ...
def open_live_camera(
    device: Path,
    *,
    requested_size: Size | None = None,
    open_camera: CameraFactory | None = None,
    preview_only: bool = False,
) -> Result[LiveCamera]: ...
def save_live_capture(
    camera: LiveCamera, store: ProjectStore, *, revision: int
) -> Result[tuple[ProjectSnapshot, SourceCapture]]: ...
def capture_calibration_image(
    camera: LiveCamera, expected: Camera, destination: Path
) -> Result[SourceCapture]: ...
def load_project_source(snapshot: ProjectSnapshot) -> Result[SourceCapture | None]: ...
def verify_workspace_session(
    store: ProjectStore,
    snapshot: ProjectSnapshot,
    *,
    session_id: str,
    fixed_controls_confirmed: bool,
) -> Result[ProjectSnapshot]: ...

@dataclass(frozen=True, slots=True)
class WorkspaceConversion:
    snapshot: ProjectSnapshot
    review: BaselineReview
    preview_geometry: tuple[Line | Arc | Circle, ...] = ()
    reference_reused: bool = False

def update_workspace_fit_tolerance(
    store: ProjectStore, snapshot: ProjectSnapshot, tolerance_mm: float
) -> Result[tuple[ProjectSnapshot, WorkspaceConversion | None]]: ...
def convert_workspace_capture(
    store: ProjectStore,
    snapshot: ProjectSnapshot,
    *,
    session_id: str,
    fixed_controls_confirmed: bool,
    reuse_workflow_reference: bool = False,
) -> Result[WorkspaceConversion]: ...
def publish_workspace_conversion(
    store: ProjectStore,
    conversion: WorkspaceConversion,
    path: Path,
    *,
    overwrite: bool,
) -> Result[Path]: ...
def attest_file_capture(
    frame: Frame,
    profile: CalibrationProfile,
    *,
    session_id: str,
    captured_at: datetime,
    confirmed: bool,
    now: datetime,
) -> Result[CaptureRecord]: ...
def issue_camera_capture(
    frame: Frame,
    profile: CalibrationProfile,
    *,
    live_camera: Camera,
    session_id: str,
    pose_id: str,
    fixed_controls_confirmed: bool,
    now: datetime,
) -> Result[CaptureRecord]: ...
def calibrate_intrinsics(
    training: tuple[Frame, ...],
    holdout: tuple[Frame, ...],
    board: Board,
    *,
    camera: Camera,
    created_at: datetime,
    fixed_controls_confirmed: bool,
    cancel: CancelCheck | None = None,
    limits: IntrinsicsLimits = ...,
) -> CalibrationResult: ...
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
    limits: IntrinsicsLimits = ...,
) -> IntrinsicsAttempt: ...
def load_intrinsics_checkpoint(
    path: Path, *, camera: Camera
) -> Result[WireDocument]: ...
def calibrate_plane(
    frame: Frame,
    profile: CalibrationProfile,
    setup: PlaneSetup,
    *,
    cancel: CancelCheck | None = None,
    limits: PlaneLimits = ...,
) -> CalibrationResult: ...
def save_plane_checkpoint(path: Path, profile: WireDocument) -> Diagnostic | None: ...
def load_plane_checkpoint(
    path: Path, *, current_profile: WireDocument
) -> Result[WireDocument]: ...
def verify_reference(
    frame: Frame,
    profile: CalibrationProfile,
    reference: Reference,
    *,
    session_id: str,
    verified_at: datetime,
    cancel: CancelCheck | None = None,
    work_area: WorkArea | None = None,
    workflow_testing: bool = False,
) -> CalibrationResult: ...
def save_workspace_calibration(
    store: ProjectStore,
    revision: int,
    profile: WireDocument,
    reference: WireDocument,
    work_area: WorkArea,
) -> Result[ProjectSnapshot]: ...
def analyze_pixels(
    frame: Frame,
    camera_matrix: Matrix3,
    distortion: Distortion,
    work_area: WorkArea,
    *,
    imaging_signature: Digest,
    pose_id: str,
    threshold: Threshold = "auto",
    polarity: Polarity = "dark_on_light",
    flat_field: Frame | None = None,
) -> Result[PixelAnalysis]: ...
def undistorted_preview(
    frame: Frame, profile: WireDocument
) -> Result[UndistortedPreview]: ...
def rasterize_work_area(
    area: WorkArea,
    valid_remap_mask: NDArray[np.bool_],
) -> WorkAreaRaster: ...
def boundary_contact(
    area: WorkArea,
    points_px: NDArray[np.float64],
    valid_remap_mask: NDArray[np.bool_],
) -> bool: ...
def resolve_work_area(
    *,
    image_size: Size,
    imaging_signature: str,
    pose_id: str,
    explicit: WorkArea | None = None,
    stored_path: Path | None = None,
    full_frame: bool = False,
    roi: tuple[int, int, int, int] | None = None,
    margin_px: int | None = None,
) -> WorkArea: ...
def detect(
    frame: Frame,
    profile: CalibrationProfile,
    settings: DetectionSettings,
    *,
    capture: CaptureRecord,
    work_area: WorkArea | None = None,
    flat_field: FlatField | None = None,
    cancel: CancelCheck | None = None,
) -> DetectionResult: ...
def write_baseline_dxf(rings: WireDocument) -> Result[BaselineDxf]: ...
def write_geometry_dxf(geometry: Geometry) -> Result[BaselineDxf]: ...
def preview_baseline(
    rings: WireDocument,
    settings: ReconstructionSettings,
    *,
    expected_holes: int | None,
    allow_unverified: bool,
    report_requested: bool,
) -> Result[BaselineReview]: ...
def reconstruction_settings(settings: ResolvedSettings) -> ReconstructionSettings: ...
def build_export_report(
    rings: WireDocument,
    review: BaselineReview,
    settings: ResolvedSettings,
    *,
    source_settings: WireDocument | None = None,
    status: Literal["success", "preview"],
    diagnostics: tuple[Diagnostic, ...] = (),
    dxf_path: Path | None = None,
) -> bytes: ...
def load_project_review(
    snapshot: ProjectSnapshot,
) -> Result[tuple[WireDocument, ResolvedSettings]]: ...
def protect_export_paths(
    paths: tuple[Path, ...],
    *,
    source: Path,
    project: ProjectSnapshot | None,
) -> None: ...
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
) -> tuple[Diagnostic, ...]: ...
def reconstruct(
    rings: Rings,
    settings: ReconstructionSettings,
    *,
    cancel: CancelCheck | None = None,
) -> Result[Geometry]: ...
def preview_review(
    geometry: Geometry,
    *,
    expected_holes: int | None = None,
    allow_unverified: bool = False,
    report_requested: bool = False,
) -> Result[ReviewPreview]: ...
def export_dxf(
    geometry: Geometry,
    request: ExportRequest,
    *,
    guard: CommitGuard | None = None,
    cancel: CancelCheck | None = None,
) -> ExportResult: ...
def publish_accuracy(
    runs: Path, reference: Path, protocol: Path, destination: Path
) -> tuple[Diagnostic, ...]: ...
