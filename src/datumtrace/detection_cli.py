"""Standalone file-detection adapter and atomic rings/overlay publication."""

from __future__ import annotations

import os
from argparse import Namespace
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from datumtrace import app
from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.project.evidence import imaging_signature
from datumtrace.project.wire import Slot, canonical_digest


def _settings(args: Namespace) -> app.ResolvedSettings:
    overrides: app.CliOverrides = {}
    if args.threshold is not None:
        overrides["threshold"] = args.threshold
    if args.polarity is not None:
        overrides["polarity"] = args.polarity
    if args.flat_field is not None:
        overrides["flat_field_path"] = args.flat_field
        overrides["flatten"] = True
    if args.work_area is not None:
        overrides["work_area_path"] = args.work_area
    elif args.roi is not None or args.full_frame:
        overrides["work_area_path"] = None
    return app.resolve_cli_settings(args.settings, overrides=overrides)


def _effective_settings(resolved: app.ResolvedSettings) -> dict[str, object]:
    values = {"schema": 1, **asdict(resolved)}
    # Invocation-only paths are excluded from effective input hashes and reports.
    values["work_area_path"] = None
    values["flat_field_path"] = None
    return values


def _report(
    args: Namespace,
    result: app.DetectionResult,
    rings_document: app.WireDocument | None,
    resolved: app.ResolvedSettings,
) -> bytes:
    inputs = (
        None
        if result.rings is None or rings_document is None
        else rings_document.as_dict()["inputs"]
    )
    diagnostic_values = [
        {key: value for key, value in asdict(item).items() if value is not None}
        for item in result.diagnostics
    ]
    source_settings = None
    if args.settings is not None:
        source_result = app.load_contract(app.Slot.SETTINGS_INPUT, args.settings)
        if isinstance(source_result, app.Failure):
            raise ContractError(source_result.diagnostics[0])
        source_settings = source_result.value.as_dict()
    values: dict[str, object] = {
        "schema": 1,
        "operation": "detect",
        "status": result.status,
        "inputs": inputs,
        "input_sha256": None if inputs is None else canonical_digest(inputs),
        "rings_sha256": None if rings_document is None else rings_document.digest,
        "source_settings": source_settings,
        "effective_settings": _effective_settings(resolved),
        "review_subject": None,
        "review_sha256": None,
        "diagnostics": diagnostic_values,
        "timings_ms": {},
        "detection": None if result.stats is None else asdict(result.stats),
        "geometry": None,
        "output": None,
        "measurements": [],
        "thickness_mm": None,
    }
    document = app.encode_contract(Slot.REPORT, values)
    if isinstance(document, app.Failure):
        raise ContractError(document.diagnostics[0])
    return document.value.data


def _write_new(path: Path, data: bytes) -> app.Diagnostic | None:
    committed = False
    try:
        with TemporaryDirectory(prefix=".datumtrace-", dir=path.parent) as stage_dir:
            staged = Path(stage_dir) / "artifact"
            with staged.open("wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(staged, path)
            except FileExistsError:
                return diagnostic("DESTINATION_EXISTS", "project", artifact=str(path))
            committed = True
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        return diagnostic(
            "COMMIT_DURABILITY_UNKNOWN" if committed else "WRITE_FAILED",
            "project",
            artifact=str(path),
        )
    return None


def _aliases(output: Path, inputs: tuple[Path, ...]) -> bool:
    target = output.resolve()
    for path in inputs:
        if target == path.resolve():
            return True
        try:
            if output.samefile(path):
                return True
        except FileNotFoundError:
            continue
    return False


def run_detect(
    args: Namespace,
    *,
    clock=lambda: datetime.now(UTC),
) -> tuple[app.Diagnostic, ...]:
    """Resolve file evidence, run detection and publish only successful rings."""
    try:
        resolved = _settings(args)
    except ContractError as error:
        return (error.detail,)
    profile_result = app.load_contract(app.Slot.CALIBRATION, args.profile)
    if isinstance(profile_result, app.Failure):
        return profile_result.diagnostics
    profile = profile_result.value
    values = profile.as_dict()
    source_result = app.read_source(args.image, source_id=values["camera"]["source_id"])
    if isinstance(source_result, app.Failure):
        return source_result.diagnostics
    frame = source_result.value.frame
    capture_result = app.attest_file_capture(
        frame,
        profile,
        session_id=args.capture_session,
        captured_at=args.captured_at,
        confirmed=args.confirm_setup,
        now=clock(),
    )
    if isinstance(capture_result, app.Failure):
        return capture_result.diagnostics
    capture = capture_result.value
    try:
        signature = imaging_signature(profile)
        area_path = None
        if args.roi is None and not args.full_frame:
            area_path = resolved.work_area_path
        roi = None if args.roi is None else tuple(args.roi)
        area = app.resolve_work_area(
            image_size=frame.image_size,
            imaging_signature=signature,
            pose_id=capture.pose_id,
            stored_path=area_path,
            full_frame=args.full_frame,
            roi=roi,
            margin_px=args.roi_margin,
        )
    except ContractError as error:
        return (error.detail,)

    flat = None
    flat_record_path = resolved.flat_field_path
    if flat_record_path is not None:
        flat_result = app.load_contract(app.Slot.FLAT_FIELD, flat_record_path)
        if isinstance(flat_result, app.Failure):
            return flat_result.diagnostics
        flat_values = flat_result.value.as_dict()
        flat_image_path = (
            flat_record_path.parent / flat_values["image_path"]
        ).resolve()
        flat_source = app.read_source(
            flat_image_path, source_id=values["camera"]["source_id"]
        )
        if isinstance(flat_source, app.Failure):
            return flat_source.diagnostics
        flat_frame = flat_source.value.frame
        if flat_frame.image_sha256 != flat_values[
            "image_sha256"
        ] or flat_frame.image_size != tuple(flat_values["image_size"]):
            return (
                diagnostic(
                    "ARTIFACT_MISMATCH",
                    "project",
                    "Flat-field image does not match its record.",
                ),
            )
        flat = app.FlatField(
            flat_frame,
            flat_values["imaging_signature"],
            flat_values["pose_id"],
            flat_values["session_id"],
        )

    settings = app.DetectionSettings(
        resolved.threshold, resolved.polarity, resolved.flatten
    )
    result = app.detect(
        frame, profile, settings, capture=capture, work_area=area, flat_field=flat
    )
    rings_document = None
    if result.status == "success":
        assert result.rings is not None
        rings_document = result.rings.to_document()
    destinations = tuple(
        path for path in (args.out, args.overlay, args.report) if path is not None
    )
    inputs = (
        args.image,
        args.profile,
        *(() if args.settings is None else (args.settings,)),
        *(() if args.work_area is None else (args.work_area,)),
        *(() if flat_record_path is None else (flat_record_path,)),
    )
    if any(_aliases(destination, inputs) for destination in destinations) or len(
        {p.resolve() for p in destinations}
    ) != len(destinations):
        return (
            diagnostic(
                "INVALID_PATH",
                "project",
                "Output paths must not alias inputs or each other.",
            ),
        )
    if result.status == "failed":
        if args.report is not None:
            try:
                report_error = _write_new(
                    args.report, _report(args, result, None, resolved)
                )
            except ContractError as error:
                return (error.detail,)
            if report_error is not None:
                return (report_error,)
        return result.diagnostics
    assert rings_document is not None
    write_error = _write_new(args.out, rings_document.data)
    if write_error is not None:
        return (write_error,)
    if args.overlay is not None and result.overlay_png is not None:
        write_error = _write_new(args.overlay, result.overlay_png)
        if write_error is not None:
            return (write_error,)
    if args.report is not None:
        try:
            report_data = _report(args, result, rings_document, resolved)
        except ContractError as error:
            return (error.detail,)
        write_error = _write_new(args.report, report_data)
        if write_error is not None:
            return (write_error,)
    return ()
