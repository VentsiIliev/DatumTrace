"""Verified synthetic detector handoff, provenance, overlay and failure checks."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from datumtrace import app, cli

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "fixtures"


def _verified_inputs():
    profile = app.load_contract(app.Slot.CALIBRATION, FIXTURES / "calibration.json")
    capture_doc = app.load_contract(app.Slot.CAPTURE, FIXTURES / "capture.json")
    work_area_doc = app.load_contract(app.Slot.WORK_AREA, FIXTURES / "work_area.json")
    source = app.read_source(FIXTURES / "part.png", source_id="fixture-camera")
    assert isinstance(profile, app.Ok)
    assert isinstance(capture_doc, app.Ok)
    assert isinstance(work_area_doc, app.Ok)
    assert isinstance(source, app.Ok)
    return (
        source.value.frame,
        profile.value,
        app.capture_record(capture_doc.value),
        app.WorkArea.from_document(work_area_doc.value),
    )


def test_verified_detection_builds_canonical_rings_provenance_and_overlay() -> None:
    frame, profile, capture, area = _verified_inputs()
    result = app.detect(
        frame,
        profile,
        app.DetectionSettings(128, "dark_on_light"),
        capture=capture,
        work_area=area,
    )
    assert result.status == "success", result.diagnostics
    assert result.rings is not None and result.stats is not None
    assert result.overlay_png is not None
    assert result.rings.inputs.kind == "verified_capture"
    assert result.rings.inputs.work_area_sha256 is not None
    assert result.rings.inputs.threshold_level == 128
    assert len(result.rings.rings) == 1
    document = result.rings.to_document()
    decoded = app.decode_contract(app.Slot.RINGS, document.data)
    assert isinstance(decoded, app.Ok)
    assert decoded.value.digest == document.digest
    overlay = cv2.imdecode(
        np.frombuffer(result.overlay_png, dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    assert overlay.shape[:2] == (64, 64)
    assert result.stats.bbox_px == (0, 0, 64, 64)


def test_detection_blocks_stale_selection_and_leaves_no_rings() -> None:
    frame, profile, capture, area = _verified_inputs()
    stale = app.WorkArea.create(
        enabled=area.enabled,
        image_size=area.image_size,
        selection_mode=area.selection_mode,
        vertices_px=area.vertices_px,
        boundary_margin_px=area.boundary_margin_px,
        imaging_signature=app.Digest("0" * 64),
        pose_id=area.pose_id,
    )
    result = app.detect(
        frame,
        profile,
        app.DetectionSettings(128, "dark_on_light"),
        capture=capture,
        work_area=stale,
    )
    assert result.status == "failed"
    assert result.rings is None
    assert result.diagnostics[0].code == "STALE_WORK_AREA"


def test_detection_requires_flat_field_settings_and_record_to_agree() -> None:
    frame, profile, capture, area = _verified_inputs()
    result = app.detect(
        frame,
        profile,
        app.DetectionSettings(128, "dark_on_light", flatten=True),
        capture=capture,
        work_area=area,
    )
    assert result.status == "failed"
    assert isinstance(result.diagnostics[0], app.Diagnostic)
    assert result.diagnostics[0].code == "INVALID_FLAT_FIELD"


def test_detection_rejects_mismatched_capture_record() -> None:
    frame, profile, capture, area = _verified_inputs()
    mismatched = replace(capture, image_sha256=app.Digest("0" * 64))
    result = app.detect(
        frame,
        profile,
        app.DetectionSettings(128, "dark_on_light"),
        capture=mismatched,
        work_area=area,
    )
    assert result.status == "failed"
    assert result.diagnostics[0].code == "ARTIFACT_MISMATCH"


def test_detect_cli_writes_rings_overlay_and_report_atomically(
    tmp_path, monkeypatch
) -> None:
    output = tmp_path / "rings.json"
    overlay = tmp_path / "overlay.png"
    report = tmp_path / "report.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "datumtrace",
            "detect",
            str(FIXTURES / "part.png"),
            "--profile",
            str(FIXTURES / "calibration.json"),
            "--capture-session",
            "fixture-session",
            "--captured-at",
            "2026-12-06T09:31:00Z",
            "--confirm-setup",
            "--work-area",
            str(FIXTURES / "work_area.json"),
            "--settings",
            str(FIXTURES / "settings_input.json"),
            "-o",
            str(output),
            "--overlay",
            str(overlay),
            "--report",
            str(report),
        ],
    )
    cli.main()
    rings = app.load_contract(app.Slot.RINGS, output)
    result_report = app.load_contract(app.Slot.REPORT, report)
    assert isinstance(rings, app.Ok)
    assert isinstance(result_report, app.Ok)
    assert result_report.value.as_dict()["status"] == "success"
    report_values = result_report.value.as_dict()
    assert report_values["source_settings"] == {
        "fit_enabled": False,
        "schema": 1,
        "threshold": 128,
    }
    assert report_values["effective_settings"]["threshold"] == 128
    assert cv2.imread(str(overlay)).shape[:2] == (64, 64)

    before = output.read_bytes()
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 5
    assert output.read_bytes() == before
