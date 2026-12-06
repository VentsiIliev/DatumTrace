"""Offline review and publication adapter for baseline DXF export."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path

from datumtrace import app
from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic


def _settings(args: Namespace) -> app.ResolvedSettings:
    overrides: app.CliOverrides = {}
    if args.fit_enabled is not None:
        overrides["fit_enabled"] = args.fit_enabled
    if args.expected_holes is not None:
        overrides["expected_holes"] = args.expected_holes
    return app.resolve_cli_settings(args.settings, overrides=overrides)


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
    loaded = app.load_contract(app.Slot.RINGS, args.rings)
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
            app.reconstruction_settings(settings),
            expected_holes=settings.expected_holes,
            allow_unverified=args.allow_unverified,
            report_requested=args.report is not None,
        )
    except ContractError as error:
        return (error.detail,)
    if isinstance(review_result, app.Failure):
        return review_result.diagnostics
    review = review_result.value

    source_settings = None
    if args.settings is not None:
        source = app.load_contract(app.Slot.SETTINGS_INPUT, args.settings)
        if isinstance(source, app.Failure):
            return source.diagnostics
        source_settings = source.value

    if args.preview_only:
        try:
            report_data = app.build_export_report(
                rings,
                review,
                settings,
                source_settings=source_settings,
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
            else app.build_export_report(
                rings,
                review,
                settings,
                source_settings=source_settings,
                status="success",
                dxf_path=out_path,
            )
        )
    except ContractError as error:
        return (error.detail,)
    publication_diagnostics = app.publish_baseline(
        rings,
        review,
        settings=app.reconstruction_settings(settings),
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
