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
    args = parser.parse_args()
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
