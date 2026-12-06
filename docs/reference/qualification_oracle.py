"""Runnable synthetic G2 join fixture, separate from the future accuracy CLI."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from itertools import product


def capture_key(record):
    return (
        record["part_id"],
        record["position_id"],
        record["repeat"],
        record["session_id"],
    )


def synthetic_dataset():
    start = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
    end = start + timedelta(hours=2)
    session_id = "synthetic-qualification"
    parts = {
        "P1": {"eligible": True, "expected_holes": 4, "width": "60.00"},
        "P2": {"eligible": True, "expected_holes": 1, "width": "52.00"},
        "P3": {"eligible": False, "expected_holes": 0, "width": "72.00"},
    }
    reference = {
        part: [
            str(Decimal(values["width"]) + Decimal(offset))
            for offset in ("-0.01", "0.00", "0.01")
        ]
        for part, values in parts.items()
    }
    frames, observations = [], []
    for i, (part, position, repeat) in enumerate(
        product(parts, ("center", "left", "right"), range(1, 11)), start=1
    ):
        key = f"{part}/{position}/{repeat}"
        frame = {
            "part_id": part,
            "position_id": position,
            "repeat": repeat,
            "session_id": session_id,
            "image_sha256": sha256(key.encode("ascii")).hexdigest(),
            "captured_at": (start + timedelta(minutes=i)).isoformat(),
        }
        frames.append(frame)
        signed = (
            Decimal(repeat - 6) / 100 if parts[part]["eligible"] else Decimal("0.80")
        )
        observations.append(
            {
                **frame,
                "feature_id": "width",
                "kind": "outer_width",
                "geometry_source": "measured_rings",
                "status": "measured",
                "value_mm": str(Decimal(parts[part]["width"]) + signed),
                "observed_holes": parts[part]["expected_holes"],
            }
        )
    return {
        "classification": "synthetic_reference_only",
        "parts": parts,
        "reference_readings_mm": reference,
        "sessions": {
            session_id: {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "start_passed": True,
                "end_passed": True,
            }
        },
        "frames": frames,
        "observations": observations,
    }


def evaluate_fixture(dataset):
    """Compare the synthetic width dataset with independent expected properties."""
    submitted = {}
    duplicates = set()
    for observation in dataset["observations"]:
        key = (
            *capture_key(observation),
            observation["feature_id"],
            observation["geometry_source"],
        )
        if key in submitted:
            duplicates.add(key)
        submitted[key] = observation

    errors, flags = [], []
    eligible_count = 0
    a2 = True
    for frame in dataset["frames"]:
        part = dataset["parts"][frame["part_id"]]
        if not part["eligible"]:
            continue
        eligible_count += 1
        key = (*capture_key(frame), "width", "measured_rings")
        observation = submitted.get(key)
        session = dataset["sessions"][frame["session_id"]]
        captured = datetime.fromisoformat(frame["captured_at"])
        start, end = (
            datetime.fromisoformat(session[side]) for side in ("start", "end")
        )
        if not (
            session["start_passed"]
            and session["end_passed"]
            and start <= captured <= end
        ):
            flags.append(("verification_bracket", key))
        elif key in duplicates:
            flags.append(("duplicate", key))
        elif observation is None or observation["status"] != "measured":
            flags.append(("missing_or_blocked", key))
        elif (
            observation["image_sha256"] != frame["image_sha256"]
            or observation["kind"] != "outer_width"
        ):
            flags.append(("artifact_mismatch", key))
        else:
            readings = dataset["reference_readings_mm"][frame["part_id"]]
            reference_mean = sum(map(Decimal, readings)) / len(readings)
            errors.append(abs(Decimal(observation["value_mm"]) - reference_mean))
            a2 &= observation["observed_holes"] == part["expected_holes"]
    mae = sum(errors) / len(errors) if errors else None
    maximum = max(errors, default=None)
    return {
        "eligible_count": eligible_count,
        "measured_eligible_count": len(errors),
        "mae_mm": str(mae) if mae is not None else None,
        "max_mm": str(maximum) if maximum is not None else None,
        "a1_fixture_pass": bool(
            not flags
            and mae is not None
            and mae <= Decimal("0.25")
            and maximum <= Decimal("0.50")
        ),
        "a2_fixture_pass": not flags and a2,
        "failures": flags,
    }


if __name__ == "__main__":
    dataset = synthetic_dataset()
    print(
        json.dumps(
            {"dataset": dataset, "expected_summary": evaluate_fixture(dataset)},
            indent=2,
        )
    )
