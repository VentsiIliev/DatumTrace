"""Filesystem adapter for the intrinsics command."""

import os
from argparse import Namespace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from datumtrace import app

_IMAGE_EXTENSIONS = {
    ".bmp",
    ".jpeg",
    ".jpg",
    ".pbm",
    ".pgm",
    ".png",
    ".ppm",
    ".tif",
    ".tiff",
    ".webp",
}


def _camera_from_diagnostics(path: Path) -> app.Result[app.Camera]:
    try:
        data = path.read_bytes()
    except OSError as error:
        return app.Failure(
            (
                app.diagnostic(
                    "INPUT_NOT_FOUND"
                    if isinstance(error, FileNotFoundError)
                    else "INPUT_READ_FAILED",
                    "cli",
                    artifact=str(path),
                ),
            )
        )
    try:
        snapshot = app.strict_json(data)
    except (ValueError, OverflowError, RecursionError):
        return app.Failure(
            (app.diagnostic("INVALID_JSON", "project", artifact=str(path)),)
        )
    try:
        if snapshot["mode"] != "uncalibrated_raw_full_frame":
            raise ValueError("Expected a raw camera diagnostics report.")
        width, height = snapshot["image_size"]
        return app.Ok(
            app.Camera(
                snapshot["device"],
                (width, height),
                app.CameraControls(**snapshot["camera_controls"]),
                "same_k_bilinear_v1",
            )
        )
    except (KeyError, TypeError, ValueError):
        return app.Failure(
            (
                app.diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    "Expected a DatumTrace camera diagnostics report.",
                    artifact=str(path),
                ),
            )
        )


def _images(directory: Path) -> app.Result[tuple[Path, ...]]:
    try:
        entries = tuple(
            sorted(
                entry
                for entry in directory.iterdir()
                if entry.suffix.lower() in _IMAGE_EXTENSIONS
            )
        )
    except OSError as error:
        return app.Failure(
            (
                app.diagnostic(
                    "INPUT_NOT_FOUND"
                    if isinstance(error, FileNotFoundError)
                    else "INPUT_READ_FAILED",
                    "cli",
                    artifact=str(directory),
                ),
            )
        )
    return app.Ok(entries)


def _frames(
    paths: tuple[Path, ...], source_id: str
) -> app.Result[tuple[app.Frame, ...]]:
    frames = []
    for path in paths:
        result = app.read_frame(path, source_id=source_id)
        if isinstance(result, app.Failure):
            return result
        frames.append(result.value)
    return app.Ok(tuple(frames))


def _aliases(output: Path, inputs: tuple[Path, ...]) -> bool:
    resolved = output.resolve()
    for path in inputs:
        if resolved == path.resolve():
            return True
        try:
            if output.samefile(path):
                return True
        except FileNotFoundError:
            continue
    return False


def _write_profile(
    path: Path, data: bytes, *, replace: bool = False
) -> app.Diagnostic | None:
    committed = False
    try:
        with TemporaryDirectory(dir=path.parent) as stage_dir:
            staged = Path(stage_dir) / "profile.json"
            with staged.open("wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                if replace:
                    os.replace(staged, path)
                else:
                    os.link(staged, path)
            except FileExistsError:
                return app.diagnostic(
                    "DESTINATION_EXISTS", "project", artifact=str(path)
                )
            committed = True
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        return app.diagnostic(
            "COMMIT_DURABILITY_UNKNOWN" if committed else "WRITE_FAILED",
            "project",
            artifact=str(path),
        )
    return None


def run_intrinsics(args: Namespace) -> tuple[app.Diagnostic, ...]:
    board = app.load_contract(app.Slot.BOARD, args.board)
    if isinstance(board, app.Failure):
        return board.diagnostics
    camera = _camera_from_diagnostics(args.camera_diagnostics)
    if isinstance(camera, app.Failure):
        return camera.diagnostics
    training = _images(args.images)
    if isinstance(training, app.Failure):
        return training.diagnostics
    holdout = _images(args.holdout)
    if isinstance(holdout, app.Failure):
        return holdout.diagnostics
    try:
        aliases = _aliases(
            args.out,
            (*training.value, *holdout.value, args.board, args.camera_diagnostics),
        )
    except (OSError, RuntimeError):
        aliases = True
    if aliases:
        return (app.diagnostic("INVALID_PATH", "cli", artifact=str(args.out)),)

    train_frames = _frames(training.value, camera.value.source_id)
    if isinstance(train_frames, app.Failure):
        return train_frames.diagnostics
    holdout_frames = _frames(holdout.value, camera.value.source_id)
    if isinstance(holdout_frames, app.Failure):
        return holdout_frames.diagnostics
    board_values = board.value.as_dict()
    board_values.pop("schema")
    fit = app.calibrate_intrinsics(
        train_frames.value,
        holdout_frames.value,
        app.Board(**board_values),
        camera=camera.value,
        created_at=datetime.now(UTC),
        fixed_controls_confirmed=args.confirm_fixed_controls,
    )
    if fit.profile is None:
        return fit.diagnostics
    publication = _write_profile(args.out, fit.profile.data)
    if publication is not None:
        return (*fit.diagnostics, publication)
    return fit.diagnostics


def _profile_inputs(
    profile_path: Path,
    image_path: Path,
    *other_inputs: Path,
) -> app.Result[tuple[Path, app.WireDocument, app.Frame]]:
    try:
        path = profile_path.resolve()
        aliases = _aliases(path, (image_path, *other_inputs))
    except (OSError, RuntimeError):
        aliases = True
    if aliases:
        return app.Failure(
            (app.diagnostic("INVALID_PATH", "cli", artifact=str(profile_path)),)
        )

    profile = app.load_contract(app.Slot.CALIBRATION, path)
    if isinstance(profile, app.Failure):
        return profile
    frame = app.read_frame(
        image_path, source_id=profile.value.as_dict()["camera"]["source_id"]
    )
    if isinstance(frame, app.Failure):
        return frame
    return app.Ok((path, profile.value, frame.value))


def _update_profile(
    path: Path, fit: app.CalibrationResult
) -> tuple[app.Diagnostic, ...]:
    if fit.profile is None:
        return fit.diagnostics
    publication = _write_profile(path, fit.profile.data, replace=True)
    return fit.diagnostics if publication is None else (*fit.diagnostics, publication)


def run_plane(args: Namespace) -> tuple[app.Diagnostic, ...]:
    inputs = _profile_inputs(args.profile, args.image)
    if isinstance(inputs, app.Failure):
        return inputs.diagnostics
    path, profile, frame = inputs.value
    setup = app.PlaneSetup(args.pose_id, args.board_plane_offset_mm)
    return _update_profile(path, app.calibrate_plane(frame, profile, setup))


def run_verification(args: Namespace) -> tuple[app.Diagnostic, ...]:
    reference = app.load_contract(app.Slot.REFERENCE, args.reference)
    if isinstance(reference, app.Failure):
        return reference.diagnostics
    inputs = _profile_inputs(args.profile, args.image, args.reference)
    if isinstance(inputs, app.Failure):
        return inputs.diagnostics
    path, profile, frame = inputs.value
    fields = reference.value.as_dict()
    fields.pop("schema")
    fit = app.verify_reference(
        frame,
        profile,
        app.Reference(**fields),
        session_id=args.session_id,
        verified_at=datetime.now(UTC),
    )
    return _update_profile(path, fit)
