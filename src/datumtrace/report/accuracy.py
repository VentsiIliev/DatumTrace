"""Join archived qualification observations to the complete declared roster."""

from collections import defaultdict
from collections.abc import Iterable
from csv import DictReader
from csv import Error as CsvError
from dataclasses import asdict, dataclass
from decimal import Decimal
from math import isfinite
from pathlib import Path
from statistics import mean, stdev
from typing import TypeAlias

from datumtrace.diagnostics import (
    ContractError,
    Diagnostic,
    diagnostic,
    order_diagnostics,
)
from datumtrace.project.evidence import Verification
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.wire import (
    JsonObject,
    Slot,
    canonical_digest,
    parse_timestamp,
    pointer_for,
    raw_digest,
    read_document,
)

_REFERENCE_HEADER = ("part_id", "feature_id", "kind", "reading", "mm", "instrument_id")
_SOURCES = ("measured_rings", "reopened_dxf")
CaptureKey: TypeAlias = tuple[str, str, int]
FeatureKey: TypeAlias = tuple[str, str, str]
ObservationKey: TypeAlias = tuple[CaptureKey, str, str]


@dataclass(frozen=True)
class Submitted:
    path: Path
    index: int
    run: JsonObject
    measurement: JsonObject
    paired_dxf: bool
    archive_valid: bool


def _unique(
    rows: Iterable[JsonObject], key: str, protocol: Path
) -> dict[str, JsonObject]:
    indexed = {}
    for row in rows:
        identity = row[key]
        if identity in indexed:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    f"Repeated protocol {key}: {identity}.",
                    artifact=str(protocol),
                )
            )
        indexed[identity] = row
    return indexed


def _capture_key(row: JsonObject) -> CaptureKey:
    return row["part_id"], row["position_id"], row["repeat"]


def _load_references(path: Path) -> list[JsonObject]:
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = DictReader(stream, strict=True)
            if tuple(reader.fieldnames or ()) != _REFERENCE_HEADER:
                raise ContractError(
                    diagnostic(
                        "INVALID_SCHEMA",
                        "project",
                        "Invalid reference CSV header.",
                        artifact=str(path),
                    )
                )
            return [
                {
                    "line": reader.line_num,
                    **{key: row.get(key) for key in _REFERENCE_HEADER},
                    "extra_columns": row.get(None),
                }
                for row in reader
            ]
    except (OSError, UnicodeError, CsvError) as error:
        raise ContractError(
            diagnostic("INPUT_READ_FAILED", "project", str(error), artifact=str(path))
        ) from error


def _valid_reading(row: JsonObject) -> bool:
    try:
        value = float(row["mm"])
    except (TypeError, ValueError):
        return False
    return (
        isfinite(value)
        and value > 0
        and bool(row["instrument_id"] and row["instrument_id"].strip())
        and row["extra_columns"] is None
    )


def _reference_results(
    readings: list[JsonObject], features: Iterable[FeatureKey]
) -> tuple[dict[FeatureKey, Decimal], list[JsonObject]]:
    indexed: dict[tuple[str, str], list[JsonObject]] = defaultdict(list)
    for row in readings:
        indexed[row["part_id"], row["feature_id"]].append(row)
    summaries, means = [], {}
    for part, feature, kind in features:
        rows = indexed.pop((part, feature), [])
        valid = (
            len(rows) == 3
            and {row["reading"] for row in rows} == {"1", "2", "3"}
            and all(row["kind"] == kind and _valid_reading(row) for row in rows)
        )
        result: JsonObject = {
            "part_id": part,
            "feature_id": feature,
            "kind": kind,
            "readings": rows,
            "status": "valid" if valid else "invalid_or_missing",
            "mean_mm": None,
            "spread_mm": None,
        }
        if valid:
            values = [Decimal(row["mm"]) for row in rows]
            reference_mean = mean(values)
            means[part, feature, kind] = reference_mean
            result.update(
                mean_mm=float(reference_mean),
                spread_mm=float(max(values) - min(values)),
            )
        summaries.append(result)
    for (part, feature), rows in indexed.items():
        summaries.append(
            {
                "part_id": part,
                "feature_id": feature,
                "status": "undeclared",
                "readings": rows,
            }
        )
    return means, summaries


def _session_problem(
    inputs: JsonObject, session: JsonObject | None, session_id: str
) -> str | None:
    if session is None:
        return "missing_verification_bracket"
    start, end = session["start_verification"], session["end_verification"]
    if any(record["session_id"] != session_id for record in (start, end)):
        return "verification_session_mismatch"
    if not all(
        Verification._from_values(record).has_passing_residual()
        for record in (start, end)
    ):
        return "failed_verification_bracket"
    capture = inputs["capture"]
    timestamps = [
        parse_timestamp(value)
        for value in (start["verified_at"], capture["captured_at"], end["verified_at"])
    ]
    if not timestamps[0] <= timestamps[1] <= timestamps[2]:
        return "capture_outside_verification_bracket"
    if capture["verification_sha256"] != canonical_digest(start) or any(
        start[field] != end[field]
        for field in (
            "calibration_sha256",
            "pose_id",
            "reference_sha256",
            "reference_id",
            "feature_id",
        )
    ):
        return "verification_artifact_mismatch"
    return None


def _paired_dxf(run: JsonObject, report_path: Path) -> bool:
    output = run["output"]
    if not output or not output["audit_ok"] or not output["dxf_sha256"]:
        return False
    declared_path = output.get("path")
    filename = Path(declared_path).name if declared_path else ""
    if filename in {"", ".", ".."}:
        return False
    # The archive is movable. Use only a sibling filename and reject symlinks.
    path = report_path.with_name(filename)
    try:
        return (
            not path.is_symlink()
            and raw_digest(path.read_bytes()) == output["dxf_sha256"]
        )
    except OSError:
        return False


def _submission_problems(
    row: Submitted,
    frame: JsonObject,
    feature: JsonObject,
    session: JsonObject | None,
) -> list[str]:
    submitted = row.measurement
    run = row.run
    problems = [] if row.archive_valid else ["invalid_report_provenance"]
    inputs = run["inputs"]
    if submitted["session_id"] != frame["session_id"]:
        problems.append("session_mismatch")
    if submitted["kind"] != feature["kind"]:
        problems.append("feature_kind_mismatch")
    if (
        run["status"] != "success"
        or submitted["status"] != "measured"
        or any(detail["severity"] == "error" for detail in run["diagnostics"])
    ):
        problems.append("blocked_or_unavailable")
    if inputs and inputs["image_sha256"] != frame["image_sha256"]:
        problems.append("image_hash_mismatch")
    if not run["rings_sha256"]:
        problems.append("missing_rings_hash")
    if not inputs or not inputs["capture"]:
        problems.append("missing_capture_provenance")
    else:
        if inputs["capture"]["session_id"] != frame["session_id"]:
            problems.append("capture_session_mismatch")
        bracket_problem = _session_problem(inputs, session, frame["session_id"])
        if bracket_problem:
            problems.append(bracket_problem)
    if submitted["geometry_source"] == "reopened_dxf" and not row.paired_dxf:
        problems.append("unpaired_dxf")
    return problems


def _metrics(errors: list[Decimal]) -> JsonObject:
    absolute = [abs(error) for error in errors]
    return {
        "count": len(errors),
        "mae_mm": float(mean(absolute)) if absolute else None,
        "max_abs_error_mm": float(max(absolute)) if absolute else None,
    }


def _summarize(accepted: list[tuple[JsonObject, Decimal]], expected: int) -> JsonObject:
    per_part: dict[str, list[Decimal]] = defaultdict(list)
    per_feature: dict[tuple[str, str, str], list[Decimal]] = defaultdict(list)
    per_position: dict[tuple[str, str, str, str], list[Decimal]] = defaultdict(list)
    for row, error in accepted:
        part, feature, kind, position = (
            row["part_id"],
            row["feature_id"],
            row["kind"],
            row["position_id"],
        )
        per_part[part].append(error)
        per_feature[part, feature, kind].append(error)
        per_position[part, feature, kind, position].append(error)
    return {
        **_metrics([error for _, error in accepted]),
        "expected_count": expected,
        "blocked_count": expected - len(accepted),
        "parts": [
            {"part_id": part, **_metrics(values)}
            for part, values in sorted(per_part.items())
        ],
        "features": [
            {"part_id": part, "feature_id": feature, "kind": kind, **_metrics(values)}
            for (part, feature, kind), values in sorted(per_feature.items())
        ],
        "repeatability": [
            {
                "part_id": part,
                "feature_id": feature,
                "kind": kind,
                "position_id": position,
                "count": len(values),
                "sample_stddev_mm": float(stdev(values)) if len(values) >= 2 else None,
            }
            for (part, feature, kind, position), values in sorted(per_position.items())
        ],
    }


_IDENTITY_PROBLEMS = frozenset(
    {
        "session_mismatch",
        "invalid_report_provenance",
        "feature_kind_mismatch",
        "image_hash_mismatch",
        "capture_session_mismatch",
        "verification_session_mismatch",
        "verification_artifact_mismatch",
        "rings_hash_mismatch",
        "unpaired_dxf",
    }
)


def evaluate_accuracy(
    runs: Path, reference: Path, protocol: Path
) -> tuple[JsonObject, tuple[Diagnostic, ...]]:
    """Evaluate the archived roster and preserve the original submitted rows."""
    document = read_document(Slot.PROTOCOL, protocol)
    plan = document.as_dict()
    parts = _unique(plan["parts"], "part_id", protocol)
    positions = _unique(plan["positions"], "position_id", protocol)
    sessions = _unique(plan["sessions"], "session_id", protocol)
    features = {
        part: _unique(row["features"], "feature_id", protocol)
        for part, row in parts.items()
    }
    frames: dict[CaptureKey, list[JsonObject]] = defaultdict(list)
    for frame in plan["frames"]:
        frames[_capture_key(frame)].append(frame)
    means, references = _reference_results(
        _load_references(reference),
        (
            (part, feature, row["kind"])
            for part in parts
            for feature, row in features[part].items()
        ),
    )

    if not runs.is_dir():
        raise ContractError(
            diagnostic("INPUT_NOT_FOUND", "project", artifact=str(runs))
        )
    submissions: dict[ObservationKey, list[Submitted]] = defaultdict(list)
    details: list[Diagnostic] = []
    input_reports = []
    unclassified_report_error = False
    report_paths = set(runs.rglob("*.report.json")) | set(runs.rglob("report.json"))
    for path in sorted(report_paths):
        try:
            run_document = read_document(Slot.REPORT, path)
        except ContractError as error:
            details.append(error.detail)
            unclassified_report_error = True
            continue
        run = run_document.as_dict()
        archive_valid = True
        try:
            validate_relationships(run_document, artifact=str(path))
        except ContractError as error:
            details.append(error.detail)
            archive_valid = False
            unclassified_report_error |= not run["measurements"]
        input_reports.append({"path": str(path), "sha256": run_document.digest})
        paired_dxf = any(
            row["geometry_source"] == "reopened_dxf" for row in run["measurements"]
        ) and _paired_dxf(run, path)
        for index, row in enumerate(run["measurements"]):
            key = _capture_key(row), row["feature_id"], row["geometry_source"]
            submissions[key].append(
                Submitted(path, index, run, row, paired_dxf, archive_valid)
            )

    expected: dict[tuple[str, bool], int] = defaultdict(int)
    accepted: dict[tuple[str, bool], list[tuple[JsonObject, Decimal]]] = defaultdict(
        list
    )
    observations: list[JsonObject] = []
    topology: list[JsonObject] = []
    roster_keys = {
        (part, position, repeat)
        for part in parts
        for position in positions
        for repeat in range(1, plan["repeats_per_position"] + 1)
    }
    eligible_roster_fault = unclassified_report_error
    for extra in sorted(frames.keys() - roster_keys):
        details.append(
            diagnostic(
                "ARTIFACT_MISMATCH", "accuracy", f"Undeclared roster entry: {extra!r}."
            )
        )
        eligible_roster_fault |= extra[0] not in parts or parts[extra[0]]["eligible_a1"]

    has_dxf = any(key[2] == "reopened_dxf" for key in submissions)
    for capture_key in sorted(roster_keys):
        part, position, repeat = capture_key
        eligible = parts[part]["eligible_a1"]
        candidates = frames.get(capture_key, [])
        frame = candidates[0] if len(candidates) == 1 else None
        roster_problem = (
            "missing_roster_frame"
            if not candidates
            else "duplicate_roster_frame"
            if frame is None
            else None
        )
        capture = {
            "part_id": part,
            "position_id": position,
            "repeat": repeat,
            "session_id": frame["session_id"] if frame else None,
            "image_sha256": frame["image_sha256"] if frame else None,
            "eligible_a1": eligible,
        }
        session = sessions.get(frame["session_id"]) if frame else None
        ring_hashes = {
            submitted.run["rings_sha256"]
            for feature in features[part]
            for submitted in submissions.get(
                (capture_key, feature, "measured_rings"), ()
            )
            if submitted.run["rings_sha256"] is not None
        }
        for source in _SOURCES:
            group = source, eligible
            inventory = set()
            valid_topology = True
            for feature, definition in sorted(features[part].items()):
                rows = submissions.pop((capture_key, feature, source), [])
                expected[group] += 1
                problems = [roster_problem] if roster_problem else []
                if len(rows) != 1:
                    problems.append(
                        "duplicate_observation" if rows else "missing_observation"
                    )
                row_problems = []
                for row in rows:
                    individual = (
                        _submission_problems(row, frame, definition, session)
                        if frame
                        else []
                    )
                    if len(ring_hashes) > 1 or (
                        source == "reopened_dxf"
                        and ring_hashes
                        and row.run["rings_sha256"] not in ring_hashes
                    ):
                        individual.append("rings_hash_mismatch")
                    if row.run["geometry"] is None:
                        individual.append("missing_topology_inventory")
                    row_problems.append(individual)
                valid_topology &= not problems and not any(row_problems)
                reference_mean = means.get((part, feature, definition["kind"]))
                if reference_mean is None:
                    problems.append("invalid_or_missing_reference")
                originals: list[Submitted | None] = list(rows) if rows else [None]
                for original, individual in zip(
                    originals, row_problems or [[]], strict=True
                ):
                    geometry = original.run["geometry"] if original else None
                    if geometry is not None:
                        inventory.add(
                            (
                                geometry["ring_count"] - geometry["hole_count"],
                                geometry["hole_count"],
                            )
                        )
                    result: JsonObject = {
                        **capture,
                        "feature_id": feature,
                        "kind": definition["kind"],
                        "geometry_source": source,
                        "problems": problems + individual,
                        "submission": _submission_values(original)
                        if original
                        else None,
                        "reference_mean_mm": float(reference_mean)
                        if reference_mean is not None
                        else None,
                        "signed_error_mm": None,
                    }
                    if (
                        not result["problems"]
                        and original is not None
                        and reference_mean is not None
                    ):
                        signed = (
                            Decimal(str(original.measurement["value_mm"]))
                            - reference_mean
                        )
                        result["signed_error_mm"] = float(signed)
                        accepted[group].append((result, signed))
                    observations.append(result)
            expected_inventory = (1, parts[part]["expected_holes"])
            topology.append(
                {
                    **capture,
                    "geometry_source": source,
                    "expected_outers": 1,
                    "expected_holes": expected_inventory[1],
                    "observed_inventories": sorted(inventory),
                    "passed": valid_topology and inventory == {expected_inventory},
                }
            )

    undeclared = [
        _submission_values(row) for rows in submissions.values() for row in rows
    ]
    eligible_undeclared = any(
        key[2] == "measured_rings"
        and (key[0][0] not in parts or parts[key[0][0]]["eligible_a1"])
        for key in submissions
    )
    if undeclared:
        details.append(
            diagnostic(
                "ARTIFACT_MISMATCH", "accuracy", "Undeclared observations are present."
            )
        )
    groups = {
        source: {
            cohort: _summarize(accepted[source, eligible], expected[source, eligible])
            for cohort, eligible in (("eligible", True), ("stress_only", False))
        }
        for source in _SOURCES
    }
    measured = groups["measured_rings"]["eligible"]
    errors = [abs(error) for _, error in accepted["measured_rings", True]]
    eligible_topology = [
        row
        for row in topology
        if row["eligible_a1"] and row["geometry_source"] == "measured_rings"
    ]
    failed_identity = any(
        _IDENTITY_PROBLEMS.intersection(row["problems"]) for row in observations
    )
    if failed_identity:
        details.append(
            diagnostic(
                "ARTIFACT_MISMATCH",
                "accuracy",
                "Run provenance or identity conflicts with the qualification inputs.",
            )
        )
    roster_valid = (
        not eligible_roster_fault
        and not eligible_undeclared
        and sum(part["eligible_a1"] for part in parts.values()) >= 2
    )
    a1 = bool(
        roster_valid
        and not measured["blocked_count"]
        and errors
        and mean(errors) <= Decimal("0.25")
        and max(errors) <= Decimal("0.50")
    )
    a2 = bool(
        roster_valid
        and eligible_topology
        and all(row["passed"] for row in eligible_topology)
    )
    if measured["blocked_count"]:
        details.append(
            diagnostic(
                "MEASUREMENT_FAILED",
                "accuracy",
                "Eligible measured-ring observations are missing or blocked.",
            )
        )
    if not (a1 and a2):
        details.append(
            diagnostic(
                "ACCURACY_GATE_FAILED",
                "accuracy",
                "The A1 or A2 calculation on the supplied data failed.",
            )
        )
    ordered = order_diagnostics(tuple(details))
    return {
        "schema": 1,
        "protocol_id": plan["protocol_id"],
        "protocol_sha256": document.digest,
        "qualification": "owner_review_required",
        "a1_passed": a1,
        "a2_passed": a2,
        "reopened_dxf_submitted": has_dxf,
        "groups": groups,
        "topology": topology,
        "observations": observations,
        "reference_readings": references,
        "input_reports": input_reports,
        "undeclared_observations": undeclared,
        "protocol_frames": plan["frames"],
        "diagnostics": [asdict(detail) for detail in ordered],
    }, ordered


def _submission_values(row: Submitted) -> JsonObject:
    run = row.run
    inputs = run["inputs"] or {}
    return {
        "report_path": str(row.path),
        "pointer": pointer_for(("measurements", row.index)),
        "run_status": run["status"],
        "measurement": row.measurement,
        "image_sha256": inputs.get("image_sha256"),
        "rings_sha256": run["rings_sha256"],
        "capture": inputs.get("capture"),
        "output": run["output"],
        "geometry": run["geometry"],
    }
