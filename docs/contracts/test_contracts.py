"""Offline conformance checks for the P0 specification and fixture oracles."""

import ast
import csv
import hashlib
import json
import math
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError, validators

ROOT = Path(__file__).parent
FIXTURES = ROOT / "fixtures"
SCHEMAS = ROOT / "schemas"


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key: {key}")
        result[key] = value
    return result


def finite_float(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"nonfinite number: {token}")
    return value


def strict_json(data):
    value = json.loads(
        data.decode("utf-8"),
        object_pairs_hook=unique_object,
        parse_float=finite_float,
        parse_constant=finite_float,
    )
    # Encoding walks all decoded strings and rejects escaped lone surrogates.
    canonical_bytes(value)
    return value


def canonical_bytes(value):
    # This fixture oracle receives values already typed by the fixture authors.
    # Schema-specific integer/float normalization belongs to the runtime reader.
    def normalize(item):
        if isinstance(item, dict):
            return {key: normalize(child) for key, child in item.items()}
        if isinstance(item, list):
            return [normalize(child) for child in item]
        if isinstance(item, float) and item == 0:
            return 0.0
        return item

    text = json.dumps(
        normalize(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return (text + "\n").encode("utf-8")


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha(value):
    return sha_bytes(canonical_bytes(value))


def load(name):
    return strict_json((FIXTURES / name).read_bytes())


BUNDLE = strict_json((SCHEMAS / "types.schema.json").read_bytes())
EXPECTED = load("expected.json")


TIMESTAMP_FORMATS = FormatChecker()
# JSON Schema's standard integer accepts 1.0; DatumTrace also checks the token type.
CONTRACT_VALIDATOR = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
        "integer", lambda _checker, instance: type(instance) is int
    ),
)


@TIMESTAMP_FORMATS.checks("date-time", raises=ValueError)
def check_timestamp(value):
    if not isinstance(value, str):
        return True
    return datetime.fromisoformat(value).utcoffset() is not None


def validator(stem):
    entry = strict_json((SCHEMAS / f"{stem}.schema.json").read_bytes())
    # Resolve the shared URN from the local bundle before invoking jsonschema.
    # This works with Draft 2020-12 validators even without network resolution.
    base, fragment = entry["$ref"].split("#", 1)
    assert base == BUNDLE["$id"]
    root = {**BUNDLE, "$ref": f"#{fragment}"}
    return CONTRACT_VALIDATOR(root, format_checker=TIMESTAMP_FORMATS)


def registry():
    with (ROOT / "diagnostics.tsv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def test_schemas_and_entry_references():
    Draft202012Validator.check_schema(BUNDLE)
    for path in SCHEMAS.glob("*.schema.json"):
        if path.name == "types.schema.json":
            continue
        entry = strict_json(path.read_bytes())
        Draft202012Validator.check_schema(entry)
        _, name = entry["$ref"].rsplit("/", 1)
        assert name in BUNDLE["$defs"]
        validator(path.name.removesuffix(".schema.json"))


@pytest.mark.parametrize("filename, record", EXPECTED["artifacts"].items())
def test_fixture_bytes_and_structure(filename, record):
    raw = (FIXTURES / filename).read_bytes()
    assert sha_bytes(raw) == record["sha256"]
    if record["schema"] is not None:
        value = strict_json(raw)
        validator(record["schema"]).validate(value)
        assert canonical_bytes(value) == raw


def verify_capture_links(inputs):
    """Fixture-level predicate for the archived-capture identity checks."""
    capture = inputs["capture"]
    verification = inputs["verification"]
    selection = inputs["work_area"]
    captured_at = datetime.fromisoformat(capture["captured_at"])
    verified_at = datetime.fromisoformat(verification["verified_at"])
    error = abs(
        Decimal(str(verification["measured_mm"]))
        - Decimal(str(verification["reference_mm"]))
    )
    return (
        inputs["image_sha256"] == capture["image_sha256"]
        and inputs["calibration_sha256"]
        == capture["calibration_sha256"]
        == verification["calibration_sha256"]
        and capture["verification_sha256"] == sha(verification)
        and capture["session_id"] == verification["session_id"]
        and capture["pose_id"] == verification["pose_id"] == selection["pose_id"]
        and capture["imaging_signature"] == selection["imaging_signature"]
        and capture["image_size"] == selection["image_size"]
        and inputs["work_area_sha256"] == sha(selection)
        and verification["status"] == "passed"
        and captured_at >= verified_at
        and error <= Decimal("0.30")
    )


def test_capture_and_manifest_binding():
    profile = load("calibration.json")
    capture = load("capture.json")
    manifest = load("manifest.json")
    inputs = load("rings.json")["inputs"]
    calibration_fields = ("schema", "camera", "board", "intrinsics", "plane")
    calibration = {key: profile[key] for key in calibration_fields}
    imaging = {
        key: profile["camera"][key]
        for key in ("source_id", "image_size", "undistortion")
    }
    imaging.update({key: profile["intrinsics"][key] for key in ("K", "dist")})

    assert capture["calibration_sha256"] == sha(calibration)
    assert capture["imaging_signature"] == sha(imaging)
    assert capture["image_sha256"] == sha_bytes(
        (FIXTURES / manifest["source_path"]).read_bytes()
    )
    assert capture == load(manifest["capture_path"]) == inputs["capture"]
    assert inputs["verification"] == profile["verification"]
    assert inputs["verification"]["reference_sha256"] == sha(load("reference.json"))
    assert verify_capture_links(inputs)


@pytest.mark.parametrize(
    "field, value",
    [
        ("session_id", "wrong-session"),
        ("pose_id", "wrong-pose"),
        ("verification_sha256", "0" * 64),
        ("captured_at", "2026-12-06T09:29:00Z"),
    ],
)
def test_shape_valid_but_invalid_capture_evidence(field, value):
    handoff = load("rings.json")
    handoff["inputs"]["capture"][field] = value
    validator("rings").validate(handoff)
    assert not verify_capture_links(handoff["inputs"])


def test_review_changes_when_candidate_or_settings_change():
    subject = load("review_subject.json")
    report = load("preview.report.json")
    candidate = load("candidate.json")
    assert report["input_sha256"] == sha(report["inputs"])
    assert subject["rings_sha256"] == sha(load("rings.json"))
    assert subject["candidate_sha256"] == sha(candidate)
    assert report["review_subject"] == subject
    assert (
        EXPECTED["cases"]["archived_export"]["review_sha256"]
        == sha(subject)
        == report["review_sha256"]
    )

    changed_settings = deepcopy(subject)
    changed_settings["settings"]["tolerance_mm"] = 0.15
    assert sha(changed_settings) != sha(subject)
    candidate["rings"][0]["primitives"][0]["vertices_mm"][1][0] = 26.99
    assert sha(candidate) != subject["candidate_sha256"]


def test_stale_selection_is_not_malformed():
    stale = load("stale_work_area.json")
    capture = load("capture.json")
    validator("work_area").validate(stale)
    assert stale["imaging_signature"] == capture["imaging_signature"]
    assert stale["pose_id"] != capture["pose_id"]
    diagnostic = load("stale_work_area.report.json")["diagnostics"][0]
    assert diagnostic["code"] == EXPECTED["cases"]["stale_selection"]["code"]
    assert diagnostic["severity"] == "error"


def test_invalid_shapes_and_settings_patch():
    validator("settings_input").validate({"schema": 1})
    with pytest.raises(ValidationError):
        validator("settings").validate({"schema": 1})
    with pytest.raises(ValidationError):
        validator("settings_input").validate({"schema": 1, "threshold": True})
    with pytest.raises(ValidationError):
        validator("settings_input").validate({"schema": 1, "threshold": 128.0})
    with pytest.raises(ValidationError):
        validator("settings_input").validate({"schema": 1.0})
    with pytest.raises(ValidationError):
        validator("settings_input").validate({"schema": 2})
    with pytest.raises(ValidationError):
        validator("settings_input").validate({"schema": 1, "unrecognized": True})
    with pytest.raises(ValidationError):
        validator("manifest").validate(
            {**load("manifest.json"), "capture_path": "assets/../escape.json"}
        )
    with pytest.raises(ValidationError):
        validator("capture").validate(
            {**load("capture.json"), "captured_at": "2026-02-31T12:00:00Z"}
        )
    with pytest.raises(ValidationError):
        validator("capture").validate(
            {**load("capture.json"), "confirmation": "camera_acquired"}
        )
    independent = load("synthetic_rings.json")
    independent["inputs"]["capture"] = load("capture.json")
    with pytest.raises(ValidationError):
        validator("rings").validate(independent)


@pytest.mark.parametrize(
    "data",
    [
        b'{"a":1,"a":2}',
        b'{"nested":{"a":1,"a":2}}',
        b'{"a":NaN}',
        b'{"a":1e400}',
        b"\xef\xbb\xbf{}",
        b'{"a":"\\ud800"}',
    ],
)
def test_strict_json_rejects_bad_input(data):
    with pytest.raises(ValueError):
        strict_json(data)


def test_canonical_number_and_unicode_bytes():
    assert (
        canonical_bytes({"é": -0.0, "a": [1, 1.0, 1e-07]})
        == '{"a":[1,1.0,1e-07],"é":0.0}\n'.encode()
    )


def test_catalog_stub_and_wire_codes_agree():
    catalog = registry()
    codes = {entry["code"] for entry in catalog}
    assert len(codes) == len(catalog)
    assert codes == set(BUNDLE["$defs"]["diagnostic"]["properties"]["code"]["enum"])
    assert {stage for entry in catalog for stage in entry["stages"].split(",")} == set(
        BUNDLE["$defs"]["diagnostic"]["properties"]["stage"]["enum"]
    )
    api = ast.parse(
        (ROOT / "api.pyi").read_text(encoding="utf-8"), feature_version=(3, 11)
    )
    diagnostic_type = next(
        node
        for node in api.body
        if isinstance(node, ast.AnnAssign)
        and getattr(node.target, "id", None) == "DiagnosticCode"
    )
    assert codes == {constant.value for constant in diagnostic_type.value.slice.elts}
    assert all(entry["trigger"] and entry["action"] for entry in catalog)
    for entry in catalog:
        assert (entry["exit_code"] == "0") == (entry["severity"] != "error")
    by_code = {entry["code"]: entry for entry in catalog}
    for case in EXPECTED["cases"].values():
        if "code" in case:
            assert int(by_code[case["code"]]["exit_code"]) == case["exit_code"]
    diagnostic = load("stale_work_area.report.json")["diagnostics"][0]
    row = by_code[diagnostic["code"]]
    assert diagnostic["severity"] == row["severity"]
    assert diagnostic["stage"] in row["stages"].split(",")
    assert diagnostic["review_required"] == (row["review_required"] == "true")


def test_flat_field_and_protocol_examples_identify_their_inputs():
    flat = load("flat_field.json")
    capture = load("capture.json")
    assert flat["image_sha256"] == sha_bytes(
        (FIXTURES / flat["image_path"]).read_bytes()
    )
    for key in ("image_size", "imaging_signature", "session_id", "pose_id"):
        assert flat[key] == capture[key]
    protocol = load("protocol.json")
    keys = {
        (frame["part_id"], frame["position_id"], frame["repeat"])
        for frame in protocol["frames"]
    }
    assert len(keys) == len(protocol["frames"]) == 90
    session = protocol["sessions"][0]
    assert (
        session["start_verification"]["verified_at"]
        < session["end_verification"]["verified_at"]
    )
    assert session["session_id"] == capture["session_id"]


def test_preview_report_cannot_claim_a_published_dxf():
    report = load("preview.report.json")
    report["output"] = {"units": "mm", "audit_ok": True, "dxf_sha256": "0" * 64}
    with pytest.raises(ValidationError):
        validator("report").validate(report)
