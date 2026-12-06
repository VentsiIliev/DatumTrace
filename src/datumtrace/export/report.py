"""Build the same canonical export report for the CLI and desktop."""

from dataclasses import asdict
from pathlib import Path
from typing import Literal

from datumtrace.diagnostics import Diagnostic, order_diagnostics
from datumtrace.export.review import BaselineReview
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.settings import ReconstructionSettings, ResolvedSettings
from datumtrace.project.wire import (
    JsonObject,
    Slot,
    WireDocument,
    canonical_digest,
    encode_document,
)


def _effective_settings(settings: ResolvedSettings) -> JsonObject:
    values = {"schema": 1, **asdict(settings)}
    values["work_area_path"] = None
    values["flat_field_path"] = None
    return values


def reconstruction_settings(settings: ResolvedSettings) -> ReconstructionSettings:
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


def build_export_report(
    rings: WireDocument,
    review: BaselineReview,
    settings: ResolvedSettings,
    *,
    source_settings: WireDocument | None = None,
    status: Literal["success", "preview"],
    diagnostics: tuple[Diagnostic, ...] = (),
    dxf_path: Path | None = None,
) -> bytes:
    values = rings.as_dict()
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
        for item in order_diagnostics(diagnostics)
    ]
    report_values: JsonObject = {
        "schema": 1,
        "operation": "export",
        "status": status,
        "inputs": values["inputs"],
        "input_sha256": canonical_digest(values["inputs"]),
        "rings_sha256": rings.digest,
        "source_settings": None
        if source_settings is None
        else source_settings.as_dict(),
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
    document = encode_document(Slot.REPORT, report_values)
    validate_relationships(document)
    return document.data
