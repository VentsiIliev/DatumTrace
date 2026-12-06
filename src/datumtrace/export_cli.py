"""Offline review and publication adapter for baseline DXF export."""

from __future__ import annotations

from argparse import Namespace
from dataclasses import asdict
from pathlib import Path

from datumtrace import app
from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic
from datumtrace.export.review import BaselineReview
from datumtrace.project.settings import ReconstructionSettings, ResolvedSettings
from datumtrace.project.wire import JsonObject, Slot, canonical_digest


def _settings(args: Namespace) -> ResolvedSettings:
    overrides: app.CliOverrides = {}
    if args.fit_enabled is not None:
        overrides["fit_enabled"] = args.fit_enabled
    if args.expected_holes is not None:
        overrides["expected_holes"] = args.expected_holes
    return app.resolve_cli_settings(args.settings, overrides=overrides)


def _effective_settings(settings: ResolvedSettings) -> JsonObject:
    values = {"schema": 1, **asdict(settings)}
    values["work_area_path"] = None
    values["flat_field_path"] = None
    return values


def _reconstruction_settings(settings: ResolvedSettings) -> ReconstructionSettings:
    return ReconstructionSettings(
        settings.fit_enabled,
        settings.tolerance_mm,
        settings.corner_angle_deg,
        settings.origin_mode,
        settings.target,
        settings.polyline_mode,
        settings.regularize,
        settings.splines,
    )


def _report(
    rings: app.WireDocument,
    review: BaselineReview,
    settings: ResolvedSettings,
    args: Namespace,
    *,
    status: str,
    diagnostics: tuple[Diagnostic, ...] = (),
    dxf_path: Path | None = None,
) -> bytes:
    values = rings.as_dict()
    source_settings = None
    if args.settings is not None:
        source = app.load_contract(Slot.SETTINGS_INPUT, args.settings)
        if isinstance(source, app.Failure):
            raise ContractError(source.diagnostics[0])
        source_settings = source.value.as_dict()
    if review.geometry is None:
        points = [point for ring in values["rings"] for point in ring["points_mm"]]
        origin = review.dxf.origin_mm
        translated = [(point[0] - origin[0], point[1] - origin[1]) for point in points]
        geometry_values: JsonObject = {
            "ring_count": len(values["rings"]),
            "hole_count": len(values["rings"]) - 1,
            "source_vertices": len(points),
            "segments": len(points),
            "entity_counts": {
                "LINE": 0,
                "ARC": 0,
                "CIRCLE": 0,
                "LWPOLYLINE": len(points),
            },
            "max_deviation_mm": 0.0,
            "rms_deviation_mm": 0.0,
            "bounds_mm": [
                min(point[0] for point in translated),
                min(point[1] for point in translated),
                max(point[0] for point in translated),
                max(point[1] for point in translated),
            ],
            "fallback_ring_ids": [],
        }
    else:
        stats = review.geometry.stats
        geometry_values = {
            "ring_count": stats.ring_count,
            "hole_count": stats.hole_count,
            "source_vertices": stats.source_vertices,
            "segments": stats.segments,
            "entity_counts": dict(review.dxf.entity_counts),
            "max_deviation_mm": stats.max_deviation_mm,
            "rms_deviation_mm": stats.rms_deviation_mm,
            "bounds_mm": list(stats.bounds_mm),
            "fallback_ring_ids": list(stats.fallback_ring_ids),
        }
    output = None
    if status == "success" and dxf_path is not None:
        output = {
            "units": "mm",
            "audit_ok": review.dxf.audit_ok,
            "dxf_sha256": review.dxf.sha256,
            "path": str(dxf_path),
        }
    report_diagnostics = [
        {key: value for key, value in asdict(item).items() if value is not None}
        for item in diagnostics
    ]
    report_values: JsonObject = {
        "schema": 1,
        "operation": "export",
        "status": status,
        "inputs": values["inputs"],
        "input_sha256": canonical_digest(values["inputs"]),
        "rings_sha256": rings.digest,
        "source_settings": source_settings,
        "effective_settings": _effective_settings(settings),
        "review_subject": review.subject.as_dict(),
        "review_sha256": review.review_sha256,
        "diagnostics": report_diagnostics,
        "timings_ms": {},
        "detection": None,
        "geometry": geometry_values,
        "output": output,
        "measurements": [],
        "thickness_mm": None,
    }
    document = app.encode_contract(Slot.REPORT, report_values)
    if isinstance(document, app.Failure):
        raise ContractError(document.diagnostics[0])
    return document.value.data


def _aliases(path: Path, inputs: tuple[Path, ...]) -> bool:
    target = path.resolve()
    for source in inputs:
        if target == source.resolve():
            return True
        try:
            if path.samefile(source):
                return True
        except FileNotFoundError:
            pass
    return False


def _unique_paths(paths: tuple[Path | None, ...]) -> bool:
    existing = [path for path in paths if path is not None]
    return len({path.resolve() for path in existing}) == len(existing)


def run_export(args: Namespace) -> tuple[Diagnostic, ...]:
    """Resolve archived rings, review the exact candidate and publish atomically."""
    try:
        settings = _settings(args)
    except ContractError as error:
        return (error.detail,)
    loaded = app.load_contract(Slot.RINGS, args.rings)
    if isinstance(loaded, app.Failure):
        return loaded.diagnostics
    rings = loaded.value
    inputs = (args.rings, *(() if args.settings is None else (args.settings,)))
    outputs = (args.out, args.report, args.review_overlay)
    if not _unique_paths(outputs) or any(
        _aliases(path, inputs) for path in outputs if path is not None
    ):
        return (diagnostic("INVALID_PATH", "export"),)
    if args.preview_only:
        if args.out is not None or args.reviewed is not None or args.report is None:
            return (diagnostic("INVALID_ARGUMENT", "cli"),)
    elif args.out is None:
        return (diagnostic("INVALID_ARGUMENT", "cli"),)
    try:
        review_result = app.preview_baseline(
            rings,
            _reconstruction_settings(settings),
            expected_holes=settings.expected_holes,
            allow_unverified=args.allow_unverified,
            report_requested=args.report is not None,
        )
    except ContractError as error:
        return (error.detail,)
    if isinstance(review_result, app.Failure):
        return review_result.diagnostics
    review = review_result.value

    if args.preview_only:
        try:
            report_data = _report(
                rings,
                review,
                settings,
                args,
                status="preview",
                diagnostics=review.publication_blocks,
            )
        except ContractError as error:
            return (error.detail,)
        if args.review_overlay is not None:
            overlay_error = app.atomic_publish(
                args.review_overlay, review.overlay_png, overwrite=args.overwrite
            )
            if overlay_error is not None:
                return (overlay_error,)
        report_error = app.atomic_publish(
            args.report, report_data, overwrite=args.overwrite
        )
        return () if report_error is None else (report_error,)

    out_path = args.out
    assert out_path is not None
    try:
        success_report_data: bytes | None = (
            None
            if args.report is None
            else _report(
                rings,
                review,
                settings,
                args,
                status="success",
                dxf_path=out_path,
            )
        )
    except ContractError as error:
        return (error.detail,)
    publication_diagnostics = app.publish_baseline(
        rings,
        review,
        settings=_reconstruction_settings(settings),
        expected_holes=settings.expected_holes,
        out_path=out_path,
        report_path=args.report,
        report_data=success_report_data,
        reviewed_sha256=args.reviewed,
        overwrite=args.overwrite,
        allow_unverified=args.allow_unverified,
    )
    if publication_diagnostics:
        return publication_diagnostics
    if args.review_overlay is not None:
        overlay_error = app.atomic_publish(
            args.review_overlay, review.overlay_png, overwrite=args.overwrite
        )
        if overlay_error is not None:
            return (overlay_error,)
    return ()
