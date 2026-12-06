"""Offline review subjects for measured-ring baseline exports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import cv2
import numpy as np
from numpy.typing import NDArray

from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic
from datumtrace.export.cad import _primitive_points, write_geometry_dxf
from datumtrace.export.dxf import BaselineDxf, write_baseline_dxf
from datumtrace.geometry.reconstruction import (
    Geometry,
    reconstruct,
    rings_from_document,
)
from datumtrace.project.settings import ReconstructionSettings
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    canonical_digest,
    encode_document,
)

_RECONSTRUCTION_ID = "datumtrace-baseline-polyline-v1"


@dataclass(frozen=True, slots=True)
class BaselineReview:
    dxf: BaselineDxf
    candidate: WireDocument
    subject: WireDocument
    review_sha256: Digest
    overlay_png: bytes
    publication_blocks: tuple[Diagnostic, ...]
    geometry: Geometry | None = None


def _settings_projection(settings: ReconstructionSettings) -> JsonObject:
    return {
        "fit_enabled": settings.fit_enabled,
        "tolerance_mm": settings.tolerance_mm,
        "corner_angle_deg": settings.corner_angle_deg,
        "origin_mode": settings.origin_mode,
        "target": settings.target,
        "polyline_mode": settings.polyline_mode,
        "regularize": settings.regularize,
        "splines": settings.splines,
    }


def _candidate(rings: WireDocument, dxf: BaselineDxf) -> WireDocument:
    values = rings.as_dict()
    translated = []
    for ring in values["rings"]:
        points = [
            [x - dxf.origin_mm[0], y - dxf.origin_mm[1]] for x, y in ring["points_mm"]
        ]
        translated.append(
            {
                "id": ring["id"],
                "fallback": False,
                "primitives": [
                    {
                        "kind": "polyline",
                        "vertices_mm": points,
                        "bulges": [0.0] * len(points),
                    }
                ],
            }
        )
    return encode_document(
        Slot.CANDIDATE,
        {
            "schema": 1,
            "frame": "cad_mm",
            "origin_plane_mm": list(dxf.origin_mm),
            "rings": translated,
        },
    )


def _review_overlay(
    rings: WireDocument, candidate: WireDocument, geometry: Geometry | None = None
) -> bytes:
    measured = [
        np.asarray(ring["points_mm"], dtype=np.float64)
        for ring in rings.as_dict()["rings"]
    ]
    candidate_values = candidate.as_dict()
    origin = np.asarray(candidate_values["origin_plane_mm"], dtype=np.float64)
    if geometry is None:
        proposed = [
            np.asarray(ring["primitives"][0]["vertices_mm"], dtype=np.float64) + origin
            for ring in candidate_values["rings"]
        ]
    else:
        proposed = [
            np.concatenate([_primitive_points(item)[:-1] for item in ring.primitives])
            + origin
            for ring in geometry.candidate.rings
        ]
    all_points = np.concatenate(measured + proposed)
    low = np.min(all_points, axis=0)
    high = np.max(all_points, axis=0)
    extent = np.maximum(high - low, 1e-9)
    scale = 700.0 / float(max(extent))
    image = np.full((800, 800, 3), 250, dtype=np.uint8)

    def canvas(path: NDArray[np.float64]) -> NDArray[np.int32]:
        xy = (path - low) * scale + 50.0
        xy[:, 1] = 750.0 - xy[:, 1]
        return np.rint(xy).astype(np.int32)

    for path in proposed:
        cv2.polylines(
            image,
            [canvas(path).reshape((-1, 1, 2))],
            True,
            (220, 92, 24),
            4,
            cv2.LINE_AA,
        )
    for index, path in enumerate(measured):
        contour = canvas(path).reshape((-1, 1, 2))
        color = (24, 132, 222) if index == 0 else (164, 96, 32)
        cv2.polylines(image, [contour], True, color, 1, cv2.LINE_AA)
        for vertex in contour[:, 0]:
            cv2.circle(image, tuple(map(int, vertex)), 2, (30, 30, 30), -1)
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise ContractError(diagnostic("INTERNAL_ERROR", "app"))
    return encoded.tobytes()


def preview_baseline(
    rings: WireDocument,
    settings: ReconstructionSettings,
    *,
    expected_holes: int | None,
    allow_unverified: bool,
    report_requested: bool,
) -> BaselineReview:
    """Build a path-free review subject for an explicit no-fit baseline."""
    if rings.slot is not Slot.RINGS:
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Expected canonical rings.")
        )
    geometry = None
    if settings.fit_enabled:
        geometry = reconstruct(rings_from_document(rings), settings)
        dxf = write_geometry_dxf(geometry)
        candidate = geometry.candidate.to_document()
        reconstruction_id = geometry.reconstruction_id
    else:
        dxf = write_baseline_dxf(rings, origin_mode=settings.origin_mode)
        candidate = _candidate(rings, dxf)
        reconstruction_id = _RECONSTRUCTION_ID
    values = rings.as_dict()
    hole_count = len(values["rings"]) - 1
    blocks: list[Diagnostic] = []
    if expected_holes is not None and hole_count != expected_holes:
        blocks.append(diagnostic("TOPOLOGY_MISMATCH", "app"))
    if values["inputs"]["kind"] != "verified_capture" and (
        not allow_unverified or not report_requested
    ):
        blocks.append(diagnostic("UNVERIFIED_EXPORT", "app"))
    subject = encode_document(
        Slot.REVIEW_SUBJECT,
        {
            "schema": 1,
            "rings_sha256": rings.digest,
            "candidate_sha256": candidate.digest,
            "reconstruction_id": reconstruction_id,
            "settings": _settings_projection(settings),
            "expected_holes": expected_holes,
        },
    )
    return BaselineReview(
        dxf=dxf,
        candidate=candidate,
        subject=subject,
        review_sha256=canonical_digest(subject.as_dict()),
        overlay_png=_review_overlay(rings, candidate, geometry),
        publication_blocks=tuple(blocks),
        geometry=geometry,
    )


def baseline_candidate_values(candidate: WireDocument) -> JsonObject:
    """Return the canonical candidate mapping for structured reports."""
    if candidate.slot is not Slot.CANDIDATE:
        raise ContractError(
            diagnostic("INVALID_SCHEMA", "project", "Expected a CAD candidate.")
        )
    return cast(JsonObject, candidate.as_dict())
