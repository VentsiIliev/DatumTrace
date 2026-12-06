"""Command-line entry point for DatumTrace."""

from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, ArgumentTypeError, Namespace
from dataclasses import asdict
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, TextIO

from datumtrace.project.wire import parse_timestamp

if TYPE_CHECKING:
    from datumtrace.app import CameraDiagnostics, CameraFactory, Diagnostic


def _diagnostic_json(detail: Diagnostic) -> dict[str, object]:
    return {key: value for key, value in asdict(detail).items() if value is not None}


def write_diagnostics(details: tuple[Diagnostic, ...], stream: TextIO) -> int:
    """Render one complete diagnostic per line and return the shared exit code."""
    from datumtrace.app import exit_code, order_diagnostics

    for detail in order_diagnostics(details):
        # Escaped Unicode is valid UTF-8 JSON and independent of the terminal locale.
        print(
            json.dumps(
                _diagnostic_json(detail), allow_nan=False, separators=(",", ":")
            ),
            file=stream,
        )
    return exit_code(details)


class _Parser(ArgumentParser):
    def error(self, message: str) -> NoReturn:
        from datumtrace.app import diagnostic

        detail = diagnostic("INVALID_ARGUMENT", "cli", message)
        raise SystemExit(write_diagnostics((detail,), sys.stderr))


def _positive_int(value: str) -> int:
    try:
        count = int(value)
    except ValueError as error:
        raise ArgumentTypeError("expected a positive integer") from error
    if count <= 0:
        raise ArgumentTypeError("expected a positive integer")
    return count


def _nonnegative_int(value: str) -> int:
    try:
        count = int(value)
    except ValueError as error:
        raise ArgumentTypeError("expected a nonnegative integer") from error
    if count < 0:
        raise ArgumentTypeError("expected a nonnegative integer")
    return count


def _threshold(value: str) -> int | str:
    if value == "auto":
        return value
    try:
        level = int(value)
    except ValueError as error:
        raise ArgumentTypeError("expected auto or an integer from 0 to 255") from error
    if not 0 <= level <= 255:
        raise ArgumentTypeError("expected auto or an integer from 0 to 255")
    return level


def _utc_datetime(value: str) -> datetime:
    try:
        return parse_timestamp(value)
    except ValueError as error:
        raise ArgumentTypeError("expected a UTC RFC 3339 timestamp") from error


def _camera_report(
    value: CameraDiagnostics, details: tuple[Diagnostic, ...]
) -> dict[str, object]:
    from datumtrace.app import order_diagnostics

    snapshot = value.capture
    stats = value.stats
    capture = None
    if snapshot is not None:
        acquired = snapshot.frame.captured_at
        assert acquired is not None
        capture = {
            "path": "capture.png",
            "image_sha256": snapshot.frame.image_sha256,
            "captured_at": acquired.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        }
    return {
        "mode": "uncalibrated_raw_full_frame",
        "device": value.device,
        "available_devices": value.devices,
        "requested_size": value.requested_size,
        "image_size": value.image_size,
        "pixel_format": value.pixel_format,
        "controls": [asdict(control) for control in value.controls],
        "camera_controls": asdict(value.camera_controls),
        "capture": capture,
        "statistics": None if stats is None else asdict(stats),
        "diagnostics": [
            _diagnostic_json(detail) for detail in order_diagnostics(details)
        ],
    }


def _write_camera_outputs(
    out: Path,
    value: CameraDiagnostics,
    details: tuple[Diagnostic, ...],
) -> Diagnostic | None:
    from datumtrace.app import diagnostic

    report = (
        json.dumps(_camera_report(value, details), indent=2, allow_nan=False) + "\n"
    )
    try:
        out.mkdir()
    except FileExistsError:
        return diagnostic("DESTINATION_EXISTS", "project", artifact=str(out))
    except OSError:
        return diagnostic("WRITE_FAILED", "project", artifact=str(out))

    created: list[Path] = []
    try:
        if value.capture is not None:
            image_path = out / "capture.png"
            with image_path.open("xb") as stream:
                created.append(image_path)
                stream.write(value.capture.encoded_source)
        report_path = out / "diagnostics.json"
        with report_path.open("x", encoding="utf-8") as stream:
            created.append(report_path)
            stream.write(report)
    except OSError:
        # Only clean up paths created by this invocation.
        for path in created:
            try:
                path.unlink()
            except OSError:
                pass
        try:
            out.rmdir()
        except OSError:
            pass
        return diagnostic("WRITE_FAILED", "project", artifact=str(out))
    return None


def _camera_command(
    args: Namespace, parser: _Parser, open_camera: CameraFactory | None
) -> int:
    from datumtrace.app import Failure, diagnose_camera

    if (args.width is None) != (args.height is None):
        parser.error("--width and --height must be supplied together")
    requested_size = None if args.width is None else (args.width, args.height)
    result = diagnose_camera(
        args.device,
        requested_size=requested_size,
        capture=args.capture,
        clock=lambda: datetime.now(UTC),
        open_camera=open_camera,
    )
    if isinstance(result, Failure):
        return write_diagnostics(result.diagnostics, sys.stderr)
    output_error = _write_camera_outputs(args.out, result.value, result.diagnostics)
    details = (
        result.diagnostics
        if output_error is None
        else (*result.diagnostics, output_error)
    )
    return write_diagnostics(details, sys.stderr)


def main(*, open_camera: CameraFactory | None = None) -> None:
    """Run the selected command."""
    parser = _Parser(
        prog="datumtrace",
        description="Convert calibrated backlit photographs of flat parts to millimetre DXF.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version('datumtrace')}",
        help="show the installed version and exit",
    )
    commands = parser.add_subparsers(dest="command")
    gui = commands.add_parser("gui", help="open the optional desktop workspace")
    gui.add_argument("--project", type=Path, help="open an existing project")
    diagnostics = commands.add_parser(
        "diagnostics",
        help="inspect a V4L2 camera and optionally save an uncalibrated full-frame capture",
    )
    diagnostics.add_argument(
        "--device", required=True, type=Path, help="V4L2 video device path"
    )
    diagnostics.add_argument(
        "--out", required=True, type=Path, help="new output directory"
    )
    diagnostics.add_argument(
        "--capture", action="store_true", help="save a PNG and raw preview statistics"
    )
    diagnostics.add_argument(
        "--width", type=_positive_int, help="requested frame width in pixels"
    )
    diagnostics.add_argument(
        "--height", type=_positive_int, help="requested frame height in pixels"
    )
    calibration = commands.add_parser(
        "calibrate", help="calibrate a declared imaging setup"
    )
    stages = calibration.add_subparsers(dest="stage", required=True)
    intrinsics = stages.add_parser(
        "intrinsics", help="fit intrinsics and evaluate independent views"
    )
    intrinsics.add_argument(
        "--images", required=True, type=Path, help="directory of training captures"
    )
    intrinsics.add_argument(
        "--holdout",
        required=True,
        type=Path,
        help="directory of five independent hold-out captures",
    )
    intrinsics.add_argument(
        "--board", required=True, type=Path, help="measured board JSON"
    )
    intrinsics.add_argument(
        "--camera-diagnostics",
        required=True,
        type=Path,
        help="diagnostics.json for the capture setup",
    )
    intrinsics.add_argument(
        "--confirm-fixed-controls",
        action="store_true",
        help="confirm fixed operation for essential controls with unavailable readbacks",
    )
    intrinsics.add_argument(
        "-o", "--out", required=True, type=Path, help="new calibration profile"
    )
    plane = stages.add_parser("plane", help="fit an image-to-plane mapping")
    plane.add_argument(
        "--image", required=True, type=Path, help="original plane-board image"
    )
    plane.add_argument(
        "--profile", required=True, type=Path, help="calibration profile to update"
    )
    plane.add_argument(
        "--pose-id", required=True, help="identity of the current board and camera pose"
    )
    plane.add_argument(
        "--board-plane-offset-mm",
        required=True,
        type=float,
        help="measured signed offset of the board face from the panel plane",
    )
    verification = commands.add_parser(
        "verify", help="measure an independent rectangular reference"
    )
    verification.add_argument(
        "--image", required=True, type=Path, help="original reference image"
    )
    verification.add_argument(
        "--reference",
        required=True,
        type=Path,
        help="independently measured reference JSON",
    )
    verification.add_argument(
        "--profile", required=True, type=Path, help="calibration profile to update"
    )
    verification.add_argument(
        "--session-id", required=True, help="identity of the current capture session"
    )
    detect = commands.add_parser(
        "detect", help="measure one calibrated image and write canonical metric rings"
    )
    detect.add_argument("image", type=Path, help="original source image")
    detect.add_argument(
        "--profile", required=True, type=Path, help="calibration profile"
    )
    detect.add_argument(
        "-o", "--out", required=True, type=Path, help="new rings.json output"
    )
    detect.add_argument(
        "--capture-session", required=True, help="verified capture session ID"
    )
    detect.add_argument(
        "--captured-at", required=True, type=_utc_datetime, help="capture time in UTC"
    )
    detect.add_argument(
        "--confirm-setup",
        action="store_true",
        help="attest the file belongs to this verified setup",
    )
    selection = detect.add_mutually_exclusive_group()
    selection.add_argument(
        "--work-area", type=Path, help="bound canonical Work Area JSON"
    )
    selection.add_argument(
        "--roi",
        nargs=4,
        type=int,
        metavar=("X", "Y", "W", "H"),
        help="explicit undistorted pixel rectangle",
    )
    selection.add_argument(
        "--full-frame", action="store_true", help="explicitly use the full image"
    )
    detect.add_argument(
        "--roi-margin",
        type=_nonnegative_int,
        help="override the Work Area boundary margin",
    )
    detect.add_argument(
        "--settings", type=Path, help="versioned partial detection settings JSON"
    )
    detect.add_argument(
        "--threshold",
        type=_threshold,
        default=None,
        help="auto or integer gray level 0–255",
    )
    detect.add_argument("--polarity", choices=("dark", "light"))
    detect.add_argument("--flat-field", type=Path, help="compatible flat-field record")
    detect.add_argument(
        "--overlay", type=Path, help="optional full-size diagnostic overlay PNG"
    )
    detect.add_argument("--report", type=Path, help="optional detection report JSON")
    export = commands.add_parser(
        "export", help="review and export an archived rings document to DXF"
    )
    export.add_argument("rings", type=Path, help="canonical rings.json input")
    export.add_argument("--settings", type=Path, help="versioned settings JSON")
    fit = export.add_mutually_exclusive_group()
    fit.add_argument("--fit", dest="fit_enabled", action="store_true")
    fit.add_argument("--no-fit", dest="fit_enabled", action="store_false")
    export.set_defaults(fit_enabled=None)
    export.add_argument(
        "--expected-holes", type=_nonnegative_int, help="expected hole count"
    )
    export.add_argument(
        "--allow-unverified",
        action="store_true",
        help="explicitly permit export from independent synthetic/unverified rings",
    )
    export.add_argument(
        "--preview-only", action="store_true", help="write a review report only"
    )
    export.add_argument(
        "--review-overlay", type=Path, help="optional review overlay PNG"
    )
    export.add_argument("--report", type=Path, help="review or export report JSON")
    export.add_argument("--reviewed", help="acknowledge the exact review SHA-256")
    export.add_argument("-o", "--out", type=Path, help="new DXF output path")
    export.add_argument(
        "--overwrite", action="store_true", help="atomically replace existing outputs"
    )
    accuracy = commands.add_parser(
        "accuracy",
        help="compare archived qualification observations with independent references",
    )
    accuracy.add_argument(
        "--runs", required=True, type=Path, help="directory of per-run reports"
    )
    accuracy.add_argument(
        "--reference", required=True, type=Path, help="independent readings CSV"
    )
    accuracy.add_argument(
        "--protocol", required=True, type=Path, help="finalized protocol JSON"
    )
    accuracy.add_argument(
        "-o", "--out", required=True, type=Path, help="new results JSON"
    )
    args = parser.parse_args()
    if args.command == "accuracy":
        from datumtrace.app import publish_accuracy

        status = write_diagnostics(
            publish_accuracy(args.runs, args.reference, args.protocol, args.out),
            sys.stderr,
        )
        if status:
            raise SystemExit(status)
    if args.command == "gui":
        try:
            from datumtrace.ui.desktop import run_desktop
        except ImportError as error:
            if error.name is None or not error.name.startswith("PySide6"):
                raise
            parser.error(
                "the desktop requires the optional GUI dependencies; "
                "install datumtrace[gui]"
            )
        raise SystemExit(run_desktop(args.project))
    if args.command == "detect":
        from datumtrace.detection_cli import run_detect

        if args.polarity is not None:
            args.polarity = (
                "dark_on_light" if args.polarity == "dark" else "light_on_dark"
            )
        status = write_diagnostics(run_detect(args), sys.stderr)
        if status:
            raise SystemExit(status)
    if args.command == "export":
        from datumtrace.export_cli import run_export

        status = write_diagnostics(run_export(args), sys.stderr)
        if status:
            raise SystemExit(status)
    if args.command in ("calibrate", "verify"):
        from datumtrace.calibration_cli import (
            run_intrinsics,
            run_plane,
            run_verification,
        )

        operation = (
            run_verification
            if args.command == "verify"
            else (run_intrinsics if args.stage == "intrinsics" else run_plane)
        )
        status = write_diagnostics(operation(args), sys.stderr)
        if status:
            raise SystemExit(status)
    if args.command == "diagnostics":
        status = _camera_command(args, parser, open_camera)
        if status:
            raise SystemExit(status)
