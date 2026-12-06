"""T47 runtime tests using independent synthetic fixtures and archived reports."""

import csv
import json
import runpy
import subprocess
import sys
from copy import deepcopy
from math import cos, sin, tau
from pathlib import Path

import ezdxf
import numpy as np
import pytest

from datumtrace.export.cad import _ring_polygons
from datumtrace.export.dxf import _serialize_drawing
from datumtrace.project.wire import canonical_digest, raw_digest
from datumtrace.report.features import (
    Boundary,
    Feature,
    Landmark,
    RoundHole,
    measure_features,
    register_datums,
)
from datumtrace.report.geometry import reopened_boundaries

_DOCS = Path(__file__).resolve().parents[1] / "docs"


def _write(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture(scope="module")
def oracle():
    functions = runpy.run_path(str(_DOCS / "reference/qualification_oracle.py"))
    dataset = functions["synthetic_dataset"]()
    return dataset, functions["evaluate_fixture"](dataset)


def _archive(tmp_path, dataset, case):
    runs = tmp_path / "runs"
    runs.mkdir()
    example = json.loads(
        (_DOCS / "contracts/fixtures/preview.report.json").read_bytes()
    )
    session_id, bracket = next(iter(dataset["sessions"].items()))
    start = example["inputs"]["verification"] | {
        "session_id": session_id,
        "verified_at": bracket["start"].replace("+00:00", "Z"),
    }
    end = start | {
        "verified_at": bracket["end"].replace("+00:00", "Z"),
        "status": "failed" if case == "verification" else "passed",
    }
    example["inputs"]["verification"] = start
    plan = {
        "schema": 1,
        "protocol_id": "synthetic-90",
        "setup_id": "synthetic",
        "repeats_per_position": 10,
        "positions": [
            {"position_id": name, "x_mm": 0.0, "y_mm": 0.0}
            for name in ("left", "center", "right")
        ],
        "parts": [
            {
                "part_id": part,
                "eligible_a1": properties["eligible"],
                "thickness_mm": 3.0,
                "expected_holes": properties["expected_holes"],
                "features": [
                    {
                        "feature_id": "width",
                        "kind": "outer_width",
                        "landmark_ids": ["datum"],
                    }
                ],
            }
            for part, properties in dataset["parts"].items()
        ],
        "frames": [
            {key: value for key, value in frame.items() if key != "captured_at"}
            for frame in dataset["frames"]
        ],
        "sessions": [
            {
                "session_id": session_id,
                "start_verification": start,
                "end_verification": end,
            }
        ],
    }
    if case == "bracket_time":
        end["verified_at"] = start["verified_at"]
    if case == "missing_roster":
        plan["frames"].pop(0)
    if case == "roster_hash":
        plan["frames"][0]["image_sha256"] = "0" * 64
    _write(tmp_path / "plan.json", plan)
    with (tmp_path / "reference.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ["part_id", "feature_id", "kind", "reading", "mm", "instrument_id"]
        )
        for part, readings in dataset["reference_readings_mm"].items():
            for index, value in enumerate(readings, 1):
                writer.writerow(
                    [part, "width", "outer_width", index, value, "synthetic-caliper"]
                )
            if case == "reference" and part == "P1":
                writer.writerow([part, "width", "outer_width", 3, 60, "duplicate"])
    for index, observation in enumerate(dataset["observations"]):
        if index == 0 and case == "missing":
            continue
        run = deepcopy(example)
        inputs = run["inputs"]
        inputs["image_sha256"] = observation["image_sha256"]
        inputs["capture"].update(
            image_sha256=observation["image_sha256"],
            session_id=session_id,
            captured_at=observation["captured_at"].replace("+00:00", "Z"),
            verification_sha256=canonical_digest(start),
        )
        measurement = {
            key: value
            for key, value in observation.items()
            if key not in {"observed_holes", "image_sha256", "captured_at"}
        }
        measurement["value_mm"] = float(measurement["value_mm"])
        holes = observation["observed_holes"]
        if index == 0:
            if case == "session":
                measurement["session_id"] = "wrong-session"
            elif case == "feature":
                measurement["kind"] = "outer_height"
            elif case == "blocked":
                measurement.update(status="blocked", value_mm=None)
            elif case == "topology":
                holes -= 1
        run.update(
            operation="detect",
            status="success",
            review_subject=None,
            review_sha256=None,
            input_sha256=canonical_digest(inputs),
            rings_sha256=canonical_digest(measurement),
            measurements=[measurement],
            detection={
                "valid_pixel_count": 3600,
                "bbox_px": [0, 0, 60, 60],
                "selected_fraction": 1.0,
            },
        )
        run["geometry"].update(hole_count=holes, ring_count=holes + 1)
        if index == 0 and case == "report_hash":
            run["input_sha256"] = "0" * 64
        _write(runs / f"{index}.report.json", run)
        if index == 0 and case == "duplicate":
            run["measurements"].append(measurement | {"value_mm": 61})
            _write(runs / "0.report.json", run)
        if index == 0 and case in {"dxf", "unpaired_dxf"}:
            dxf = ezdxf.new("R2010")
            dxf.units = 4
            dxf.modelspace().add_lwpolyline(
                [(0, 0), (59.95, 0), (59.95, 20), (0, 20)], close=True
            )
            data = _serialize_drawing(dxf)
            (runs / "part.dxf").write_bytes(data)
            subject = example["review_subject"] | {"rings_sha256": run["rings_sha256"]}
            run.update(
                operation="export",
                review_subject=subject,
                review_sha256=canonical_digest(subject),
                output={
                    "units": "mm",
                    "audit_ok": True,
                    "path": "original/location/part.dxf",
                    "dxf_sha256": raw_digest(data) if case == "dxf" else "0" * 64,
                },
                measurements=[
                    measurement | {"geometry_source": "reopened_dxf", "value_mm": 60.25}
                ],
            )
            _write(runs / "reopened.report.json", run)
    return runs


@pytest.mark.parametrize(
    ("case", "code", "a1", "a2", "problem"),
    [
        ("ok", 0, True, True, None),
        ("dxf", 0, True, True, None),
        ("unpaired_dxf", 2, True, True, "unpaired_dxf"),
        ("missing", 4, False, False, "missing_observation"),
        ("missing_roster", 4, False, False, "missing_roster_frame"),
        ("duplicate", 4, False, False, "duplicate_observation"),
        ("session", 2, False, False, "session_mismatch"),
        ("roster_hash", 2, False, False, "image_hash_mismatch"),
        ("report_hash", 2, False, False, "invalid_report_provenance"),
        ("feature", 2, False, False, "feature_kind_mismatch"),
        ("blocked", 4, False, False, "blocked_or_unavailable"),
        ("verification", 4, False, False, "failed_verification_bracket"),
        ("bracket_time", 4, False, False, "capture_outside_verification_bracket"),
        ("reference", 4, False, True, "invalid_or_missing_reference"),
        ("topology", 4, True, False, None),
    ],
)
def test_accuracy_cli(tmp_path, oracle, case, code, a1, a2, problem):
    dataset, expected = oracle
    runs = _archive(tmp_path, dataset, case)
    output = tmp_path / "results.json"
    args = [
        sys.executable,
        "-c",
        "from datumtrace.cli import main; main()",
        "accuracy",
        "--runs",
        str(runs),
        "--protocol",
        str(tmp_path / "plan.json"),
        "--reference",
        str(tmp_path / "reference.csv"),
        "-o",
        str(output),
    ]
    completed = subprocess.run(args, capture_output=True, text=True, check=False)
    assert completed.returncode == code, completed.stderr
    result = json.loads(output.read_bytes())
    assert result["qualification"] == "owner_review_required"
    assert result["a1_passed"] is a1
    assert result["a2_passed"] is a2
    measured = result["groups"]["measured_rings"]
    assert measured["eligible"]["expected_count"] == 60
    assert measured["stress_only"]["expected_count"] == 30
    assert len(result["topology"]) == 180
    if problem:
        assert any(problem in row["problems"] for row in result["observations"])
    if case == "duplicate":
        rejected = [
            row
            for row in result["observations"]
            if "duplicate_observation" in row["problems"]
        ]
        assert [row["submission"]["measurement"]["value_mm"] for row in rejected] == [
            59.95,
            61,
        ]
        assert measured["eligible"]["count"] == 59
    if case == "ok":
        assert measured["eligible"]["count"] == expected["measured_eligible_count"]
        assert measured["eligible"]["mae_mm"] == float(expected["mae_mm"])
        assert measured["eligible"]["max_abs_error_mm"] == float(expected["max_mm"])
        assert measured["stress_only"]["mae_mm"] == 0.80
        repeatability = measured["eligible"]["repeatability"]
        assert len(repeatability) == 6
        assert repeatability[0]["sample_stddev_mm"] == pytest.approx(0.03027650354)
        assert any(row["signed_error_mm"] == -0.05 for row in result["observations"])
        initial = output.read_bytes()
        duplicate_destination = subprocess.run(args, capture_output=True, check=False)
        assert duplicate_destination.returncode == 5
        assert output.read_bytes() == initial
    if case == "dxf":
        assert result["groups"]["reopened_dxf"]["eligible"]["mae_mm"] == 0.25


def _transform(point, angle=0.43):
    x, y = point
    return (16 + x * cos(angle) - y * sin(angle), 8 + x * sin(angle) + y * cos(angle))


def _landmarks():
    template = tuple(
        Landmark(name, point)
        for name, point in zip(
            ("origin", "x", "third", "fourth"),
            ((0, 0), (30, 0), (5, 22), (17, 11)),
            strict=True,
        )
    )
    observed = tuple(
        Landmark(item.id, _transform(item.point_mm)) for item in reversed(template)
    )
    return template, observed


def test_named_rigid_registration():
    template, observed = _landmarks()
    registration = register_datums(template, observed, 0.01)
    assert registration.max_residual_mm < 1e-10
    assert registration.to_part(_transform((3, 7))) == pytest.approx((3, 7))
    reflected = tuple(
        Landmark(item.id, (-item.point_mm[0], item.point_mm[1])) for item in observed
    )
    swapped = (
        Landmark(observed[0].id, observed[1].point_mm),
        Landmark(observed[1].id, observed[0].point_mm),
        *observed[2:],
    )
    for bad in (reflected, swapped, observed[:-1], (*observed[:-1], observed[0])):
        with pytest.raises(ValueError):
            register_datums(template, bad, 0.01)


def test_rotated_measured_features_and_ambiguous_round_holes():
    registration = register_datums(*_landmarks(), 0.01)
    # Include original points on every supporting side for the reference fit.
    corners = ((0, 0), (30, 0), (30, 20), (0, 20))
    rectangle = tuple(
        _transform(point)
        for index, start in enumerate(corners)
        for point in np.linspace(start, corners[(index + 1) % 4], 20, endpoint=False)
    )
    boundaries = [
        Boundary(0, "outer", rectangle),
        Boundary(
            1,
            "hole",
            tuple(
                _transform((6 + cos(t), 5 + sin(t)))
                for t in np.linspace(0, tau, 80, endpoint=False)
            ),
        ),
        Boundary(
            2,
            "hole",
            tuple(
                _transform((13 + 2 * cos(t), 5 + 2 * sin(t)))
                for t in np.linspace(0, tau, 98, endpoint=False)
            ),
        ),
        Boundary(
            3,
            "hole",
            tuple(_transform(p) for p in ((19, 12), (26, 12), (26, 14), (19, 14))),
        ),
    ]
    features = [
        Feature("width", "outer_width"),
        Feature("height", "outer_height"),
        Feature("diameter", "hole_diameter", ("small",)),
        Feature("spacing", "hole_center_distance", ("large", "small")),
        Feature("slot", "slot_length", axis=(1, 0)),
        Feature("reference", "reference_long_side"),
    ]
    holes = [RoundHole("small", (6, 5), 1), RoundHole("large", (13, 5), 1)]
    reviewed = {"small": 1, "large": 2, "slot": 3}
    measured = measure_features(
        boundaries, registration, features, round_holes=holes, reviewed=reviewed
    )
    assert [feature.value_mm for feature in measured] == pytest.approx(
        [30, 20, 2, 7, 7, 30]
    )
    assert measured[2].fit_rms_mm < 1e-10
    with pytest.raises(ValueError, match="swapped"):
        measure_features(
            boundaries,
            registration,
            features,
            round_holes=holes,
            reviewed={"small": 2, "large": 1, "slot": 3},
        )
    ambiguous = [RoundHole(hole.id, hole.center_mm, 8) for hole in holes]
    with pytest.raises(ValueError, match="More than one"):
        measure_features(
            boundaries, registration, features, round_holes=ambiguous, reviewed=reviewed
        )


@pytest.mark.parametrize("mode", ["arc", "bulge"])
def test_reopened_dxf_uses_analytic_extrema_and_restores_origin(mode):
    drawing = ezdxf.new("R2010")
    drawing.units = 4
    drawing.layers.new("OUTER")
    drawing.layers.new("HOLES")
    model = drawing.modelspace()
    outer = model.add_lwpolyline(
        [(-15, -12), (15, -12), (15, 12), (-15, 12)],
        close=True,
        dxfattribs={"layer": "OUTER"},
    )
    hole = model.add_circle((0, -6), 2.0, dxfattribs={"layer": "HOLES"})
    layer = {"layer": "HOLES"}
    if mode == "bulge":
        slot = (
            model.add_lwpolyline(
                [(-4, 3, 0), (4, 3, 1), (4, 5, 0), (-4, 5, 1)],
                format="xyb",
                close=True,
                dxfattribs=layer,
            ),
        )
    else:
        slot = (
            model.add_line((-4, 3), (4, 3), dxfattribs=layer),
            model.add_arc((4, 4), 1, 270, 90, dxfattribs=layer),
            model.add_line((4, 5), (-4, 5), dxfattribs=layer),
            model.add_arc((-4, 4), 1, 90, 270, dxfattribs=layer),
        )
    assert len(_ring_polygons(slot)) == 1
    data = _serialize_drawing(drawing)
    groups = {
        6: [outer.dxf.handle],
        7: [hole.dxf.handle],
        8: [entity.dxf.handle for entity in slot],
    }
    origin = (16, 8)
    boundaries = reopened_boundaries(
        data,
        dxf_sha256=raw_digest(data),
        origin_plane_mm=origin,
        reviewed_entity_groups=groups,
    )
    registration = register_datums(*_landmarks(), 0.01)
    center = registration.to_part((16, 2))
    features = [
        Feature("diameter", "hole_diameter", ("round",)),
        Feature("slot", "slot_length", axis=(cos(0.43), -sin(0.43))),
    ]
    measured = measure_features(
        boundaries,
        registration,
        features,
        round_holes=[RoundHole("round", center, 0.01)],
        reviewed={"round": 7, "slot": 8},
    )
    assert [feature.value_mm for feature in measured] == pytest.approx(
        [4, 10], abs=1e-12
    )
    with pytest.raises(ValueError, match="recorded hash"):
        reopened_boundaries(
            data,
            dxf_sha256="0" * 64,
            origin_plane_mm=origin,
            reviewed_entity_groups=groups,
        )
