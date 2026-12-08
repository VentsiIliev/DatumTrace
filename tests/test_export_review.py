"""Offline review binding and no-replace DXF/report publication checks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import ezdxf
import pytest

from datumtrace import app, cli
from datumtrace.project.generation import ProjectStore

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"
RINGS = FIXTURES / "synthetic_rings.json"
SETTINGS = FIXTURES / "settings_input.json"


def _preview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    report = tmp_path / "preview.json"
    overlay = tmp_path / "review.png"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(RINGS),
            "--settings",
            str(SETTINGS),
            "--allow-unverified",
            "--expected-holes",
            "0",
            "--preview-only",
            "--report",
            str(report),
            "--review-overlay",
            str(overlay),
        ],
    )
    cli.main()
    result = app.load_contract(app.Slot.REPORT, report)
    assert isinstance(result, app.Ok)
    values = result.value.as_dict()
    assert values["status"] == "preview"
    assert values["output"] is None
    assert overlay.is_file()
    return values["review_sha256"], overlay


def test_offline_preview_binds_review_to_candidate_and_settings(
    tmp_path, monkeypatch
) -> None:
    review_sha256, _ = _preview(tmp_path, monkeypatch)
    assert len(review_sha256) == 64


def test_export_requires_matching_review_and_publishes_paired_report(
    tmp_path, monkeypatch
) -> None:
    review_sha256, _ = _preview(tmp_path, monkeypatch)
    dxf_path = tmp_path / "part.dxf"
    report_path = tmp_path / "export.json"
    argv = [
        "datumtrace",
        "export",
        str(RINGS),
        "--settings",
        str(SETTINGS),
        "--allow-unverified",
        "--expected-holes",
        "0",
        "--reviewed",
        review_sha256,
        "--report",
        str(report_path),
        "-o",
        str(dxf_path),
    ]
    monkeypatch.setattr("sys.argv", argv)
    cli.main()
    report = app.load_contract(app.Slot.REPORT, report_path)
    assert isinstance(report, app.Ok)
    report_values = report.value.as_dict()
    assert report_values["status"] == "success"
    assert report_values["review_sha256"] == review_sha256
    assert (
        report_values["output"]["dxf_sha256"]
        == sha256(dxf_path.read_bytes()).hexdigest()
    )
    reopened = ezdxf.readfile(dxf_path)
    assert reopened.dxfversion == "AC1024"
    assert reopened.units == 4
    assert len(reopened.modelspace().query("LWPOLYLINE")) == 1

    mismatch_path = tmp_path / "mismatch.dxf"
    mismatch_report = tmp_path / "mismatch.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(RINGS),
            "--settings",
            str(SETTINGS),
            "--allow-unverified",
            "--expected-holes",
            "0",
            "--reviewed",
            "0" * 64,
            "--report",
            str(mismatch_report),
            "-o",
            str(mismatch_path),
        ],
    )
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 4
    assert not mismatch_path.exists()


def test_publish_revision_guard_blocks_obsolete_project(tmp_path) -> None:
    rings_result = app.load_contract(app.Slot.RINGS, RINGS)
    settings = app.resolve_cli_settings(SETTINGS)
    assert isinstance(rings_result, app.Ok)
    rings = rings_result.value
    reconstruction_settings = app.ReconstructionSettings(
        settings.fit_enabled,
        settings.tolerance_mm,
        settings.corner_angle_deg,
        settings.origin_mode,
        settings.target,
        settings.polyline_mode,
        settings.regularize,
        settings.splines,
    )
    reviewed = app.preview_baseline(
        rings,
        reconstruction_settings,
        expected_holes=None,
        allow_unverified=True,
        report_requested=True,
    )
    assert isinstance(reviewed, app.Ok)
    review = reviewed.value
    store = ProjectStore.create(
        tmp_path / "project", created_at=datetime(2026, 12, 6, tzinfo=UTC)
    )
    edit = store.commit(expected_revision=0, assets={"source_path": b"source"})
    assert isinstance(edit, app.Ok)

    output = tmp_path / "obsolete.dxf"
    report_path = tmp_path / "obsolete.json"
    source = app.load_contract(app.Slot.SETTINGS_INPUT, SETTINGS)
    assert isinstance(source, app.Ok)
    report_data = app.build_export_report(
        rings,
        review,
        settings,
        source_settings=source.value,
        status="success",
        dxf_path=output,
    )
    diagnostics = app.publish_baseline(
        rings,
        review,
        settings=reconstruction_settings,
        expected_holes=None,
        out_path=output,
        report_path=report_path,
        report_data=report_data,
        reviewed_sha256=review.review_sha256,
        overwrite=False,
        allow_unverified=True,
        revision_guard=store.revision_guard(0),
    )
    assert [item.code for item in diagnostics] == ["OBSOLETE_REVISION"]
    assert not output.exists()
    assert not report_path.exists()


def test_fitted_entity_export_is_review_bound_and_reopened(
    tmp_path, monkeypatch
) -> None:
    settings_path = tmp_path / "fit-settings.json"
    settings_path.write_text(
        json.dumps({"schema": 1, "fit_enabled": True, "polyline_mode": "entities"}),
        encoding="utf-8",
    )
    preview_path = tmp_path / "fit-preview.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(RINGS),
            "--settings",
            str(settings_path),
            "--allow-unverified",
            "--expected-holes",
            "0",
            "--preview-only",
            "--report",
            str(preview_path),
        ],
    )
    cli.main()
    preview = app.load_contract(app.Slot.REPORT, preview_path)
    assert isinstance(preview, app.Ok)
    preview_values = preview.value.as_dict()
    assert (
        preview_values["review_subject"]["reconstruction_id"] == "datumtrace-cad-fit-v3"
    )
    assert preview_values["geometry"]["entity_counts"]["LINE"] == 4

    dxf_path = tmp_path / "fitted.dxf"
    report_path = tmp_path / "fitted-report.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(RINGS),
            "--settings",
            str(settings_path),
            "--allow-unverified",
            "--expected-holes",
            "0",
            "--reviewed",
            preview_values["review_sha256"],
            "--report",
            str(report_path),
            "-o",
            str(dxf_path),
        ],
    )
    cli.main()
    reopened = ezdxf.readfile(dxf_path)
    assert len(reopened.modelspace().query("LINE")) == 4
    assert len(reopened.modelspace().query("ARC CIRCLE LWPOLYLINE")) == 0


def test_changed_settings_invalidate_review_digest(tmp_path, monkeypatch) -> None:
    review_sha256, _ = _preview(tmp_path, monkeypatch)
    changed_settings = tmp_path / "changed-settings.json"
    changed_settings.write_text(
        json.dumps({"schema": 1, "fit_enabled": False, "tolerance_mm": 0.15}),
        encoding="utf-8",
    )
    destination = tmp_path / "changed-settings.dxf"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(RINGS),
            "--settings",
            str(changed_settings),
            "--allow-unverified",
            "--expected-holes",
            "0",
            "--reviewed",
            review_sha256,
            "--report",
            str(tmp_path / "changed-settings-report.json"),
            "-o",
            str(destination),
        ],
    )
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 4
    assert not destination.exists()


def test_independent_export_requires_explicit_opt_in_and_report(
    tmp_path, monkeypatch
) -> None:
    review_sha256, _ = _preview(tmp_path, monkeypatch)
    destination = tmp_path / "blocked.dxf"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(RINGS),
            "--settings",
            str(SETTINGS),
            "--reviewed",
            review_sha256,
            "-o",
            str(destination),
        ],
    )
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 4
    assert not destination.exists()


def test_independent_report_is_marked_unpaired_when_dxf_cannot_commit(
    tmp_path, monkeypatch
) -> None:
    review_sha256, _ = _preview(tmp_path, monkeypatch)
    dxf_path = tmp_path / "exists.dxf"
    dxf_path.write_bytes(b"prior artifact")
    report_path = tmp_path / "prospective.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "export",
            str(RINGS),
            "--settings",
            str(SETTINGS),
            "--allow-unverified",
            "--expected-holes",
            "0",
            "--reviewed",
            review_sha256,
            "--report",
            str(report_path),
            "-o",
            str(dxf_path),
        ],
    )
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 5
    report = app.load_contract(app.Slot.REPORT, report_path)
    assert isinstance(report, app.Ok)
    assert report.value.as_dict()["output"]["dxf_sha256"]
    assert dxf_path.read_bytes() == b"prior artifact"
