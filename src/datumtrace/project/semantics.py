"""Semantic validation for persisted P0 documents after shape validation."""

from math import ceil, floor, hypot, isfinite

from datumtrace.diagnostics import ContractError, DiagnosticCode, diagnostic
from datumtrace.project.evidence import (
    Verification,
    calibration_digest,
    check_archive_inputs,
)
from datumtrace.project.wire import JsonObject, Slot, WireDocument, canonical_digest


def _check(
    condition: bool,
    code: DiagnosticCode,
    pointer: str,
    message: str,
    artifact: str | None,
) -> None:
    if not condition:
        raise ContractError(
            diagnostic(code, "project", message, pointer=pointer, artifact=artifact)
        )


def _work_area(values: JsonObject, artifact: str | None, prefix: str = "") -> None:
    width, height = values["image_size"]
    vertices = [tuple(point) for point in values["vertices_px"]]
    bounded = all(
        -0.5 <= x <= width - 0.5 and -0.5 <= y <= height - 0.5 for x, y in vertices
    )
    if bounded and len(set(vertices)) == 4 and vertices[0] == min(vertices):
        edges = [
            (end[0] - start[0], end[1] - start[1])
            for start, end in zip(vertices, vertices[1:] + vertices[:1])
        ]
        cross = [
            x * next_y - y * next_x
            for (x, y), (next_x, next_y) in zip(edges, edges[1:] + edges[:1])
        ]
        convex = all(turn > 0 for turn in cross)
        rectangle = all(x == 0 or y == 0 for x, y in edges)
        full_frame = set(vertices) == {
            (-0.5, -0.5),
            (width - 0.5, -0.5),
            (width - 0.5, height - 0.5),
            (-0.5, height - 0.5),
        }
        if (
            convex
            and (rectangle or values["selection_mode"] == "quadrilateral")
            and (values["enabled"] or full_frame)
        ):
            if rectangle:
                margin = values["boundary_margin_px"]
                for axis in (0, 1):
                    bounds = [point[axis] for point in vertices]
                    _check(
                        floor(min(bounds) + margin) + 1
                        <= ceil(max(bounds) - margin) - 1,
                        "INVALID_WORK_AREA",
                        prefix + "/boundary_margin_px",
                        "The margin leaves no usable pixel centers.",
                        artifact,
                    )
            return
    _check(
        False,
        "INVALID_WORK_AREA",
        prefix + "/vertices_px",
        "Expected an in-bounds convex selection or the full-frame reset rectangle.",
        artifact,
    )


def _rings(values: JsonObject, artifact: str | None) -> None:
    from shapely.geometry import LinearRing, Polygon  # type: ignore[import-untyped]

    coordinates: list[list[tuple[float, float]]] = []
    for index, ring in enumerate(values["rings"]):
        pointer = f"/rings/{index}"
        _check(
            ring["id"] == index
            and ring["role"] == ("hole" if index else "outer")
            and ring["parent"] == (0 if index else None),
            "INVALID_RINGS",
            pointer,
            "Invalid ring ID, role, or parent.",
            artifact,
        )
        points = [tuple(point) for point in ring["points_mm"]]
        boundary = LinearRing(points)
        area = Polygon(boundary).area
        _check(
            len(set(points)) == len(points)
            and points[0] == min(points)
            and boundary.is_simple
            and boundary.is_ccw == (index == 0)
            and isfinite(area)
            and area > 0,
            "INVALID_RINGS",
            pointer + "/points_mm",
            "The ring is degenerate or has noncanonical winding or start.",
            artifact,
        )
        coordinates.append(points)
    holes = coordinates[1:]
    _check(
        holes == sorted(holes),
        "INVALID_RINGS",
        "/rings",
        "Holes are out of order.",
        artifact,
    )
    polygon = Polygon(coordinates[0], holes)
    _check(
        polygon.is_valid,
        "INVALID_RINGS",
        "/rings",
        "Invalid polygon topology.",
        artifact,
    )
    boundaries = [polygon.exterior, *polygon.interiors]
    for index, boundary in enumerate(boundaries):
        _check(
            all(not boundary.intersects(other) for other in boundaries[:index]),
            "INVALID_RINGS",
            f"/rings/{index}",
            "Ring boundaries touch or intersect.",
            artifact,
        )


def _board(board: JsonObject, artifact: str | None, prefix: str = "") -> None:
    _check(
        board["marker_mm"] < min(board["square_x_mm"], board["square_y_mm"]),
        "INVALID_SCHEMA",
        prefix + "/marker_mm",
        "Marker must be smaller than both pitches.",
        artifact,
    )


def _profile(document: WireDocument, values: JsonObject, artifact: str | None) -> None:
    _board(values["board"], artifact, "/board")
    intrinsics, plane, verification = (
        values[key] for key in ("intrinsics", "plane", "verification")
    )
    if intrinsics is not None:
        split = [
            digest
            for key in ("training_sha256", "holdout_sha256", "excluded_sha256")
            for digest in intrinsics[key]
        ]
        _check(
            len(set(split)) == len(split),
            "INVALID_SCHEMA",
            "/intrinsics",
            "Training, hold-out and exclusions must be disjoint by hash.",
            artifact,
        )
        if intrinsics["status"] == "passed":
            k = intrinsics["K"]
            _check(
                k[0][0] > 0
                and k[1][1] > 0
                and (k[0][1], k[1][0]) == (0.0, 0.0)
                and k[2] == [0.0, 0.0, 1.0]
                and intrinsics["dist"][4] == 0,
                "INVALID_SCHEMA",
                "/intrinsics",
                "Invalid passing intrinsics record.",
                artifact,
            )
    if plane is not None:
        _check(
            intrinsics is not None and intrinsics["status"] == "passed",
            "INVALID_SCHEMA",
            "/plane",
            "Plane mapping requires passing intrinsics.",
            artifact,
        )
        _check(
            set(plane["inlier_ids"]).issubset(plane["training_ids"])
            and set(plane["holdout_ids"]).isdisjoint(plane["training_ids"])
            and (
                plane["holdout_errors_mm"] is None
                or len(plane["holdout_errors_mm"]) == len(plane["holdout_ids"])
            ),
            "INVALID_SCHEMA",
            "/plane",
            "Inconsistent plane training or hold-out evidence.",
            artifact,
        )
        if plane["status"] == "passed":
            _plane_fit(plane, values["board"], artifact)
    if verification is not None:
        _check(
            plane is not None and plane["status"] == "passed",
            "INVALID_SCHEMA",
            "/verification",
            "Verification requires a passing plane mapping.",
            artifact,
        )
        if verification["status"] == "passed":
            _check(
                verification["calibration_sha256"] == calibration_digest(document)
                and verification["pose_id"] == plane["pose_id"]
                and Verification._from_values(verification).has_passing_residual(),
                "ARTIFACT_MISMATCH",
                "/verification",
                "Passing verification conflicts with the profile or its residual limit.",
                artifact,
            )


def _plane_fit(plane: JsonObject, board: JsonObject, artifact: str | None) -> None:
    from numpy.linalg import slogdet
    from shapely.geometry import Polygon  # type: ignore[import-untyped]

    sign, log_abs_det = slogdet(plane["H"])
    errors = plane["holdout_errors_mm"]
    inliers = plane["inlier_ids"]
    training = plane["training_ids"]
    holdout = plane["holdout_ids"]
    hull = Polygon(plane["hull_mm"])
    corner_count = (board["squares_x"] - 1) * (board["squares_y"] - 1)
    _check(
        bool(sign != 0 and isfinite(log_abs_det))
        and len(holdout) == (len(training) + len(holdout) + 4) // 5
        and all(index < corner_count for index in training + holdout)
        and len(inliers) * 5 >= len(training) * 4
        and hypot(*errors) <= 0.10 * len(errors) ** 0.5
        and hull.is_valid
        and isfinite(hull.area)
        and hull.area > 0
        and hull.equals(hull.convex_hull),
        "INVALID_SCHEMA",
        "/plane",
        "Invalid passing plane evidence.",
        artifact,
    )


def validate_relationships(
    document: WireDocument, *, artifact: str | None = None
) -> None:
    """Check P0 relationships using the evidence contained in the artifact."""
    values = document.as_dict()
    slot = document.slot
    if slot is Slot.BOARD:
        _board(values, artifact)
    elif slot is Slot.CALIBRATION:
        _profile(document, values, artifact)
    elif slot is Slot.REFERENCE:
        _check(
            values["length_mm"] > values["short_side_mm"],
            "INVALID_SCHEMA",
            "/length_mm",
            "The reference length must exceed the short side.",
            artifact,
        )
    elif slot is Slot.WORK_AREA:
        _work_area(values, artifact)
    elif slot in (Slot.RINGS, Slot.REPORT):
        inputs = values["inputs"]
        if inputs is not None:
            _provenance(inputs, artifact)
        if slot is Slot.RINGS:
            _rings(values, artifact)
        else:
            _report(values, artifact)


def _provenance(inputs: JsonObject, artifact: str | None) -> None:
    check_archive_inputs(inputs, artifact=artifact)
    if inputs["work_area"] is not None:
        _work_area(inputs["work_area"], artifact, "/inputs/work_area")
    _diagnostics(inputs["diagnostics"], artifact, "/inputs/diagnostics", stored=True)


def _diagnostics(
    records: list[JsonObject],
    artifact: str | None,
    prefix: str,
    *,
    stored: bool = False,
) -> None:
    for index, record in enumerate(records):
        try:
            expected = diagnostic(record["code"], record["stage"])
        except ValueError as error:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    str(error),
                    pointer=f"{prefix}/{index}/stage",
                    artifact=artifact,
                )
            ) from error
        _check(
            record["severity"] == expected.severity
            and record["review_required"] == expected.review_required
            and (not stored or expected.severity != "error"),
            "INVALID_SCHEMA",
            f"{prefix}/{index}",
            "Diagnostic fields conflict with the registry.",
            artifact,
        )


def _report(values: JsonObject, artifact: str | None) -> None:
    inputs = values["inputs"]
    subject = values["review_subject"]
    _diagnostics(values["diagnostics"], artifact, "/diagnostics")
    if inputs is not None:
        _check(
            canonical_digest(inputs) == values["input_sha256"],
            "ARTIFACT_MISMATCH",
            "/input_sha256",
            "Report input hash does not match its provenance.",
            artifact,
        )
    if subject is not None:
        _check(
            canonical_digest(subject) == values["review_sha256"]
            and subject["rings_sha256"] == values["rings_sha256"],
            "ARTIFACT_MISMATCH",
            "/review_sha256",
            "Report review evidence conflicts.",
            artifact,
        )
