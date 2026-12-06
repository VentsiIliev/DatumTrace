"""Exercise the synthetic dataset and rigid datum correspondence."""

from decimal import Decimal

import numpy as np
import pytest
from qualification_oracle import evaluate_fixture, synthetic_dataset


def test_synthetic_dataset_has_full_roster_and_isolates_thickness_stress():
    dataset = synthetic_dataset()
    assert len({frame["image_sha256"] for frame in dataset["frames"]}) == 90
    summary = evaluate_fixture(dataset)
    assert summary["eligible_count"] == summary["measured_eligible_count"] == 60
    assert Decimal(summary["mae_mm"]) == Decimal("0.025")
    assert Decimal(summary["max_mm"]) == Decimal("0.05")
    assert summary["a1_fixture_pass"]
    assert summary["a2_fixture_pass"]


@pytest.mark.parametrize(
    "case", ["missing", "duplicate", "mismatched_hash", "bad_end_verification"]
)
def test_failed_identity_or_session_cannot_disappear_in_the_join(case):
    dataset = synthetic_dataset()
    if case == "missing":
        dataset["observations"].pop(0)
    elif case == "duplicate":
        dataset["observations"].append(dataset["observations"][0].copy())
    elif case == "mismatched_hash":
        dataset["observations"][0]["image_sha256"] = "0" * 64
    else:
        next(iter(dataset["sessions"].values()))["end_passed"] = False
    result = evaluate_fixture(dataset)
    assert result["failures"]
    assert not result["a1_fixture_pass"]
    assert not result["a2_fixture_pass"]


def test_topology_failure_is_separate_from_dimensional_accuracy():
    dataset = synthetic_dataset()
    dataset["observations"][0]["observed_holes"] -= 1
    summary = evaluate_fixture(dataset)
    assert summary["a1_fixture_pass"]
    assert not summary["a2_fixture_pass"]


def test_proper_rigid_registration_disallows_reflected_or_swapped_labels():
    template = np.array([[0.0, 0.0], [30.0, 0.0], [5.0, 22.0], [17.0, 11.0]])
    angle = 0.43
    target = template @ [
        [np.cos(angle), -np.sin(angle)],
        [np.sin(angle), np.cos(angle)],
    ] + [16.0, 8.0]

    def residual(observed):
        source_centered = template - template.mean(axis=0)
        observed_centered = observed - observed.mean(axis=0)
        u, _, vt = np.linalg.svd(source_centered.T @ observed_centered)
        correction = np.diag([1.0, np.linalg.det(u @ vt)])
        proper_rotation = u @ correction @ vt
        assert np.linalg.det(proper_rotation) == pytest.approx(1.0)
        return np.linalg.norm(
            source_centered @ proper_rotation - observed_centered, axis=1
        ).max()

    assert residual(target) < 1e-10
    assert residual(target * [-1, 1]) > 1.0
    assert residual(target[[1, 0, 2, 3]]) > 1.0
