"""Strict, offline wire validation and canonical serialization."""

import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import cache
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from typing import Any, NewType, cast

from jsonschema import Draft202012Validator, FormatChecker, validators  # type: ignore[import-untyped]
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from datumtrace.diagnostics import ContractError, DiagnosticCode, diagnostic

Digest = NewType("Digest", str)
JsonObject = dict[str, Any]


class Slot(StrEnum):
    BOARD = "board"
    CALIBRATION = "calibration"
    CANDIDATE = "candidate"
    CAPTURE = "capture"
    FLAT_FIELD = "flat_field"
    MANIFEST = "manifest"
    PROTOCOL = "protocol"
    REFERENCE = "reference"
    REPORT = "report"
    REVIEW_SUBJECT = "review_subject"
    RINGS = "rings"
    SETTINGS = "settings"
    SETTINGS_INPUT = "settings_input"
    WORK_AREA = "work_area"


def _unique_object(pairs: list[tuple[str, Any]]) -> JsonObject:
    result: JsonObject = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key {key!r}.")
        result[key] = value
    return result


def _finite_float(value: str | int) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("JSON numbers must be finite binary64 values.")
    return 0.0 if number == 0 else number


def _scalar(value: Any) -> Any:
    if isinstance(value, str):
        value.encode("utf-8")
    elif type(value) is int:
        _finite_float(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite binary64 values.")
        return 0.0 if value == 0 else value
    return value


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("JSON object keys must be strings.")
        return {_scalar(key): _clean(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(child) for child in value]
    return _scalar(value)


def strict_json(data: bytes) -> Any:
    value = json.loads(
        data.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_float=_finite_float,
        parse_constant=_finite_float,
    )
    return _clean(value)


def canonical_bytes(value: Any) -> bytes:
    """Encode already typed wire values, including the final LF."""
    text = json.dumps(
        _clean(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return (text + "\n").encode("utf-8")


def raw_digest(data: bytes) -> Digest:
    return Digest(sha256(data).hexdigest())


def canonical_digest(value: Any) -> Digest:
    return raw_digest(canonical_bytes(value))


def parse_timestamp(value: str) -> datetime:
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{6})?Z", value
    ):
        raise ValueError("Expected a UTC timestamp with zero or six fractional digits.")
    return datetime.fromisoformat(value)


def _timestamp(value: object) -> bool:
    if isinstance(value, str):
        parse_timestamp(value)
    return True


FORMATS = FormatChecker()
FORMATS.checks("date-time", raises=ValueError)(_timestamp)
WireValidator = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
        "integer",
        lambda _checker, instance: type(instance) is int,
    ),
)


@cache
def _registry() -> tuple[Registry, dict[str, JsonObject]]:
    resources = files("datumtrace").joinpath("_contract_data", "schemas")
    schemas = {
        file.name.removesuffix(".schema.json"): strict_json(file.read_bytes())
        for file in resources.iterdir()
        if file.name.endswith(".schema.json")
    }
    registry = Registry().with_resources(
        (schema["$id"], DRAFT202012.create_resource(schema))
        for schema in schemas.values()
    )
    return registry, schemas


def _matching_schemas(
    value: Any,
    schema: JsonObject,
    resolver: Any,
    validator: Any,
) -> Iterable[tuple[JsonObject, Any]]:
    """Yield the schema and the constraints that apply to this validated value."""
    yield schema, resolver
    if "$ref" in schema:
        resolved = resolver.lookup(schema["$ref"])
        yield from _matching_schemas(
            value, resolved.contents, resolved.resolver, validator
        )
    for branch in schema.get("allOf", ()):
        yield from _matching_schemas(value, branch, resolver, validator)
    for keyword in ("anyOf", "oneOf"):
        for branch in schema.get(keyword, ()):
            if validator.evolve(schema=branch, _resolver=resolver).is_valid(value):
                yield from _matching_schemas(value, branch, resolver, validator)
    if "if" in schema:
        condition = validator.evolve(schema=schema["if"], _resolver=resolver)
        branch = schema.get("then" if condition.is_valid(value) else "else")
        if branch is not None:
            yield from _matching_schemas(value, branch, resolver, validator)


def _normalize(
    value: Any,
    constraints: list[tuple[JsonObject, Any]],
    validator: Any,
) -> Any:
    active = [
        item
        for schema, resolver in constraints
        for item in _matching_schemas(value, schema, resolver, validator)
    ]
    if isinstance(value, dict):
        normalized = {}
        for key, child in value.items():
            properties = [
                (entry, resolver)
                for schema, resolver in active
                if isinstance(
                    entry := schema.get("properties", {}).get(
                        key, schema.get("additionalProperties")
                    ),
                    dict,
                )
            ]
            normalized[key] = _normalize(child, properties, validator)
        return normalized
    if isinstance(value, list):
        normalized_items = []
        for index, child in enumerate(value):
            items = []
            for schema, resolver in active:
                prefix = schema.get("prefixItems", ())
                entry = prefix[index] if index < len(prefix) else schema.get("items")
                if isinstance(entry, dict):
                    items.append((entry, resolver))
            normalized_items.append(_normalize(child, items, validator))
        return normalized_items
    if type(value) is int:
        types = [schema.get("type") for schema, _ in active]
        if "number" in types and "integer" not in types:
            return _finite_float(value)
    if isinstance(value, str) and any(
        schema.get("format") == "date-time" for schema, _ in active
    ):
        return parse_timestamp(value).isoformat().replace("+00:00", "Z")
    return value


def pointer_for(path: Iterable[str | int]) -> str:
    return "".join(
        "/" + str(part).replace("~", "~0").replace("/", "~1") for part in path
    )


@dataclass(frozen=True, slots=True)
class WireDocument:
    """A validated, immutable wire snapshot tied to a document slot."""

    slot: Slot
    data: bytes

    @property
    def digest(self) -> Digest:
        return raw_digest(self.data)

    def as_dict(self) -> JsonObject:
        return cast(JsonObject, json.loads(self.data))


def decode_document(
    slot: Slot, data: bytes, *, artifact: str | None = None
) -> WireDocument:
    try:
        value = strict_json(data)
    except (ValueError, OverflowError, RecursionError) as error:
        raise ContractError(
            diagnostic("INVALID_JSON", "project", str(error), artifact=artifact)
        ) from error
    if not isinstance(value, dict) or type(value.get("schema")) is not int:
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA",
                "project",
                "Expected an integer schema version.",
                pointer="/schema",
                artifact=artifact,
            )
        )
    if value["schema"] != 1:
        raise ContractError(
            diagnostic(
                "UNSUPPORTED_SCHEMA",
                "project",
                pointer="/schema",
                artifact=artifact,
            )
        )

    registry, schemas = _registry()
    schema = schemas[slot.value]
    validator = WireValidator(schema, registry=registry, format_checker=FORMATS)
    validation_error = next(validator.iter_errors(value), None)
    if validation_error is not None:
        code: DiagnosticCode = (
            "INVALID_WORK_AREA" if slot is Slot.WORK_AREA else "INVALID_SCHEMA"
        )
        raise ContractError(
            diagnostic(
                code,
                "project",
                validation_error.message,
                pointer=pointer_for(validation_error.absolute_path),
                artifact=artifact,
            )
        )
    normalized = _normalize(
        value, [(schema, registry.resolver(schema["$id"]))], validator
    )
    return WireDocument(slot, canonical_bytes(normalized))


def read_document(slot: Slot, path: Path) -> WireDocument:
    try:
        data = path.read_bytes()
    except OSError as error:
        code: DiagnosticCode = (
            "INPUT_NOT_FOUND"
            if isinstance(error, FileNotFoundError)
            else "INPUT_READ_FAILED"
        )
        raise ContractError(diagnostic(code, "project", artifact=str(path))) from error
    return decode_document(slot, data, artifact=str(path))


def encode_document(slot: Slot, value: JsonObject) -> WireDocument:
    """Validate a typed mapping before writing its canonical snapshot."""
    try:
        data = canonical_bytes(value)
    except (ValueError, OverflowError, RecursionError, TypeError) as error:
        raise ContractError(
            diagnostic("INVALID_JSON", "project", str(error))
        ) from error
    return decode_document(slot, data)
