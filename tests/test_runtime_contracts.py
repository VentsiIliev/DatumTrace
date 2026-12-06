"""Conformance of the installed adapters against the independent P0 fixtures."""

import csv
import json
from datetime import datetime
from io import StringIO
from pathlib import Path
from typing import get_args

import pytest

from datumtrace import app, cli
from datumtrace.project.wire import canonical_digest, decode_document, pointer_for

CONTRACTS = Path(__file__).resolve().parents[1] / "docs" / "contracts"
FIXTURES = CONTRACTS / "fixtures"
GOLDEN = json.loads((FIXTURES / "expected.json").read_bytes())["artifacts"]


def _document(name: str, slot: app.Slot) -> app.WireDocument:
    result = app.load_contract(slot, FIXTURES / name)
    assert isinstance(result, app.Ok), result
    return result.value


@pytest.mark.parametrize(
    ("name", "record"),
    [(name, record) for name, record in GOLDEN.items() if record["schema"]],
)
def test_runtime_round_trips_golden_artifacts(name, record):
    slot = app.Slot(record["schema"])
    source = (FIXTURES / name).read_bytes()
    document = _document(name, slot)
    assert document.data == source
    assert document.digest == record["sha256"]
    assert app.encode_contract(slot, document.as_dict()) == app.Ok(document)
    value = json.loads(source)
    human_input = json.dumps(value, indent=2).encode()
    assert app.decode_contract(slot, human_input) == app.Ok(document)


@pytest.mark.parametrize(
    ("data", "code", "pointer"),
    [
        (b'{"schema":1,"nested":{"a":1,"a":2}}', "INVALID_JSON", None),
        (b'{"schema":1,"x":"\\ud800"}', "INVALID_JSON", None),
        (b'{"schema":1,"x":"\xff"}', "INVALID_JSON", None),
        (b'{"schema":1,"x":1e400}', "INVALID_JSON", None),
        (b'{"schema":1,"x":NaN}', "INVALID_JSON", None),
        (b'{"schema":1,"x":' + b"9" * 309 + b"}", "INVALID_JSON", None),
        (b'{"schema":1,}', "INVALID_JSON", None),
        (b'\xef\xbb\xbf{"schema":1}', "INVALID_JSON", None),
        (b'{"schema":2}', "UNSUPPORTED_SCHEMA", "/schema"),
        (b'{"schema":true}', "INVALID_SCHEMA", "/schema"),
        (b'{"schema":1.0}', "INVALID_SCHEMA", "/schema"),
        (b"{}", "INVALID_SCHEMA", "/schema"),
        (b'{"schema":1,"threshold":128.0}', "INVALID_SCHEMA", "/threshold"),
        (b'{"schema":1,"unexpected":true}', "INVALID_SCHEMA", ""),
    ],
)
def test_strict_runtime_errors(data, code, pointer):
    result = app.decode_contract(app.Slot.SETTINGS_INPUT, data)
    assert isinstance(result, app.Failure)
    (detail,) = result.diagnostics
    assert (detail.code, detail.pointer) == (code, pointer)
    assert app.exit_code(result.diagnostics) == 2


def test_number_timestamp_and_unicode_normalization():
    source = _document("capture.json", app.Slot.CAPTURE)
    values = source.as_dict()
    values["captured_at"] = "2026-12-06T09:31:00.000000Z"
    assert app.encode_contract(app.Slot.CAPTURE, values) == app.Ok(source)
    for invalid in (
        "2026-02-31T12:00:00Z",
        "2026-12-06T09:31:60Z",
        "2026-12-06T09:31:00+00:00",
    ):
        values["captured_at"] = invalid
        result = app.encode_contract(app.Slot.CAPTURE, values)
        assert isinstance(result, app.Failure)
        assert result.diagnostics[0].pointer == "/captured_at"

    result = app.decode_contract(
        app.Slot.SETTINGS_INPUT,
        '{"schema":1,"tolerance_mm":2,"work_area_path":"é.json"}'.encode(),
    )
    assert isinstance(result, app.Ok)
    assert (
        result.value.data
        == '{"schema":1,"tolerance_mm":2.0,"work_area_path":"é.json"}\n'.encode()
    )

    board = _document("board.json", app.Slot.BOARD)
    values = board.as_dict()
    values["square_x_mm"] = 20
    assert app.encode_contract(app.Slot.BOARD, values) == app.Ok(board)
    assert pointer_for(["field/~", 0]) == "/field~1~0/0"


@pytest.mark.parametrize(
    ("field", "unexpected"),
    [
        ("image_sha256", "0" * 64),
        ("calibration_sha256", "0" * 64),
        ("session_id", "wrong-session"),
        ("pose_id", "wrong-pose"),
        ("verification_sha256", "0" * 64),
        ("captured_at", "2026-12-06T09:29:00Z"),
    ],
)
def test_archived_evidence_semantics_are_separate_from_shape(field, unexpected):
    values = _document("rings.json", app.Slot.RINGS).as_dict()
    values["inputs"]["capture"][field] = unexpected
    data = json.dumps(values).encode()
    assert decode_document(app.Slot.RINGS, data).slot is app.Slot.RINGS
    result = app.decode_contract(app.Slot.RINGS, data)
    assert isinstance(result, app.Failure)
    assert result.diagnostics[0].code == "ARTIFACT_MISMATCH"
    assert result.diagnostics[0].pointer == "/inputs/capture/" + field


@pytest.mark.parametrize(("measured", "passes"), [(30.30, True), (30.300001, False)])
def test_archived_verification_uses_inclusive_decimal_residual(measured, passes):
    values = _document("rings.json", app.Slot.RINGS).as_dict()
    inputs = values["inputs"]
    inputs["verification"]["measured_mm"] = measured
    inputs["capture"]["verification_sha256"] = canonical_digest(inputs["verification"])
    result = app.encode_contract(app.Slot.RINGS, values)
    assert isinstance(result, app.Ok) is passes
    if isinstance(result, app.Failure):
        assert result.diagnostics[0].pointer == "/inputs/verification/measured_mm"


def test_capture_binding_and_archive_remain_distinct():
    profile = _document("calibration.json", app.Slot.CALIBRATION)
    capture = app.capture_record(_document("capture.json", app.Slot.CAPTURE))
    assert app.calibration_digest(profile) == capture.calibration_sha256
    assert app.imaging_signature(profile) == capture.imaging_signature

    image = (FIXTURES / "part.png").read_bytes()
    time = datetime.fromisoformat("2026-12-06T09:31:00Z")

    def check(profile, image=image):
        return app.contract_result(
            lambda: app.check_capture_evidence(
                capture,
                profile,
                image_bytes=image,
                image_size=capture.image_size,
                source_id=capture.source_id,
                session_id=capture.session_id,
                operation_time=time,
            )
        )

    assert check(profile) == app.Ok(None)
    assert (
        check(profile, image=b"another image").diagnostics[0].code
        == "ARTIFACT_MISMATCH"
    )
    altered = profile.as_dict()
    altered["verification"]["status"] = "stale"
    stale = app.encode_contract(app.Slot.CALIBRATION, altered)
    assert isinstance(stale, app.Ok)
    assert check(stale.value).diagnostics[0].code == "STALE_CALIBRATION"
    assert (
        _document("rings.json", app.Slot.RINGS).as_dict()["inputs"]["kind"]
        == "verified_capture"
    )


def test_stale_saved_selection_and_archived_selection_mismatch():
    capture = app.capture_record(_document("capture.json", app.Slot.CAPTURE))
    stale = _document("stale_work_area.json", app.Slot.WORK_AREA)
    result = app.contract_result(lambda: app.check_work_area_binding(stale, capture))
    assert isinstance(result, app.Failure)
    assert result.diagnostics[0].code == "STALE_WORK_AREA"
    assert app.exit_code(result.diagnostics) == 3

    values = _document("rings.json", app.Slot.RINGS).as_dict()
    values["inputs"]["work_area"] = stale.as_dict()
    values["inputs"]["work_area_sha256"] = stale.digest
    result = app.encode_contract(app.Slot.RINGS, values)
    assert isinstance(result, app.Failure)
    assert result.diagnostics[0].code == "ARTIFACT_MISMATCH"


def test_reader_does_not_repair_ring_winding():
    values = _document("rings.json", app.Slot.RINGS).as_dict()
    points = values["rings"][0]["points_mm"]
    points[1:] = reversed(points[1:])
    result = app.encode_contract(app.Slot.RINGS, values)
    assert isinstance(result, app.Failure)
    assert result.diagnostics[0].code == "INVALID_RINGS"


def test_settings_paths_and_false_zero_and_null_overrides(tmp_path):
    base = tmp_path / "config"
    base.mkdir()
    patch = base / "settings.json"
    patch.write_text(
        '{"schema":1,"threshold":128,"fit_enabled":true,"work_area_path":"saved.json",'
        '"flat_field_path":"flat.json","expected_holes":2,"tolerance_mm":0.2}',
        encoding="utf-8",
    )
    cli_settings = app.resolve_cli_settings(patch, cwd=tmp_path)
    assert cli_settings.work_area_path == base / "saved.json"
    assert cli_settings.flat_field_path == base / "flat.json"
    assert cli_settings.corner_angle_deg == 25.0

    overrides = app.resolve_cli_settings(
        patch,
        cwd=tmp_path,
        overrides={
            "threshold": 0,
            "fit_enabled": False,
            "expected_holes": 0,
            "work_area_path": None,
            "flat_field_path": "explicit.json",
        },
    )
    assert (overrides.threshold, overrides.fit_enabled, overrides.expected_holes) == (
        0,
        False,
        0,
    )
    assert overrides.tolerance_mm == 0.2
    assert overrides.work_area_path is None
    assert overrides.flat_field_path == tmp_path / "explicit.json"
    assert app.resolve_cli_settings().threshold == "auto"
    assert app.resolve_cli_settings(FIXTURES / "settings_input.json", cwd=tmp_path) == (
        app.load_project_settings(Path("settings.json"), FIXTURES)
    )
    missing_values = app.contract_result(
        lambda: app.load_project_settings(patch, tmp_path)
    )
    assert isinstance(missing_values, app.Failure)
    assert missing_values.diagnostics[0].code == "INVALID_SCHEMA"


def test_project_settings_reject_symlink_escape(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    external = tmp_path / "outside.json"
    external.touch()
    (project / "area.json").symlink_to(external)
    values = _document("settings.json", app.Slot.SETTINGS).as_dict()
    values["work_area_path"] = "area.json"
    (project / "settings.json").write_text(json.dumps(values), encoding="utf-8")
    result = app.contract_result(
        lambda: app.load_project_settings(Path("settings.json"), project),
    )
    assert isinstance(result, app.Failure)
    assert result.diagnostics[0].code == "INVALID_PATH"


def test_diagnostics_catalog_metadata_and_cli_precedence():
    with (CONTRACTS / "diagnostics.tsv").open(encoding="utf-8") as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    assert set(get_args(app.DiagnosticCode)) == {row["code"] for row in rows}
    for row in rows:
        stage = row["stages"].split(",")[0]
        detail = app.diagnostic(row["code"], stage)
        assert detail.severity == row["severity"]
        assert detail.review_required == (row["review_required"] == "true")
        assert app.exit_code((detail,)) == int(row["exit_code"])

    details = (
        app.diagnostic("WRITE_FAILED", "export"),
        app.diagnostic("OPEN_RING", "vision", ring_id=0, region_px=(1, 2, 3, 4)),
        app.diagnostic("ROI_BOUNDARY_CONTACT", "vision", ring_id=2),
        app.diagnostic(
            "ARTIFACT_MISMATCH",
            "project",
            pointer="/inputs/capture",
            artifact="rings.json",
        ),
    )
    stream = StringIO()
    assert cli.write_diagnostics(details, stream) == 2
    first, clipping, opened, write = map(json.loads, stream.getvalue().splitlines())
    assert first["pointer"] == "/inputs/capture"
    assert first["artifact"] == "rings.json"
    assert clipping["code"] == "ROI_BOUNDARY_CONTACT"
    assert opened["region_px"] == [1, 2, 3, 4]
    assert write["code"] == "WRITE_FAILED"
    assert "region_px" not in first


def test_cli_argument_failure_is_structured(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["datumtrace", "--unknown"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    error = json.loads(captured.err)
    assert error["code"] == "INVALID_ARGUMENT"
    assert error["stage"] == "cli"
    assert error["severity"] == "error"


def test_unexpected_error_is_adapted_without_publishing_a_traceback():
    def unexpected():
        raise RuntimeError("internal implementation information")

    result = app.contract_result(unexpected)
    assert isinstance(result, app.Failure)
    (detail,) = result.diagnostics
    assert (detail.code, detail.stage) == ("INTERNAL_ERROR", "app")
    assert app.exit_code(result.diagnostics) == 5
    assert "internal implementation information" not in detail.message
