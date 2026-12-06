"""Resolve settings files and explicit options at the application boundary."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypedDict

from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.project.wire import JsonObject, Slot, encode_document, read_document

Threshold = int | Literal["auto"]
Polarity = Literal["dark_on_light", "light_on_dark"]


class CliOverrides(TypedDict, total=False):
    threshold: Threshold
    polarity: Polarity
    flatten: bool
    fit_enabled: bool
    tolerance_mm: float
    corner_angle_deg: float
    origin_mode: Literal["lower_left", "centroid"]
    target: Literal["cad", "cam"]
    polyline_mode: Literal["bulge", "entities"]
    regularize: Literal[0, 1]
    splines: Literal["off"]
    expected_holes: int | None
    work_area_path: Path | str | None
    flat_field_path: Path | str | None


@dataclass(frozen=True, slots=True)
class ResolvedSettings:
    threshold: Threshold
    polarity: Polarity
    flatten: bool
    fit_enabled: bool
    tolerance_mm: float
    corner_angle_deg: float
    origin_mode: Literal["lower_left", "centroid"]
    target: Literal["cad", "cam"]
    polyline_mode: Literal["bulge", "entities"]
    regularize: Literal[0, 1]
    splines: Literal["off"]
    expected_holes: int | None
    work_area_path: Path | None
    flat_field_path: Path | None


@dataclass(frozen=True, slots=True)
class ReconstructionSettings:
    fit_enabled: bool
    tolerance_mm: float
    corner_angle_deg: float
    origin_mode: Literal["lower_left", "centroid"]
    target: Literal["cad", "cam"]
    polyline_mode: Literal["bulge", "entities"]
    regularize: Literal[0, 1]
    splines: Literal["off"]


_DEFAULTS = {
    "schema": 1,
    "threshold": "auto",
    "polarity": "dark_on_light",
    "flatten": False,
    "fit_enabled": True,
    "tolerance_mm": 0.10,
    "corner_angle_deg": 25.0,
    "origin_mode": "lower_left",
    "target": "cad",
    "polyline_mode": "bulge",
    "regularize": 1,
    "splines": "off",
    "expected_holes": None,
    "work_area_path": None,
    "flat_field_path": None,
}
_PATH_KEYS = ("work_area_path", "flat_field_path")


def _resolved_path(
    value: object,
    base: Path,
    key: str,
    *,
    confined: bool = False,
) -> Path | None:
    if value is None:
        return None
    try:
        if not isinstance(value, (str, Path)) or not value:
            raise ValueError("Expected a nonempty path.")
        base = base.resolve()
        path = (base / value).resolve()
        if confined and not path.is_relative_to(base):
            raise ValueError("The path escapes the project root.")
    except (OSError, RuntimeError, ValueError) as error:
        raise ContractError(
            diagnostic(
                "INVALID_PATH",
                "project",
                str(error),
                pointer=f"/{key}",
            )
        ) from error
    return path


def _check_flat_field(values: JsonObject, flat_path: Path | None) -> None:
    if values["flatten"] and flat_path is None:
        raise ContractError(
            diagnostic(
                "INVALID_SCHEMA",
                "project",
                "Enabled flat-field correction requires a path.",
                pointer="/flat_field_path",
            )
        )


def resolve_cli_settings(
    settings_path: Path | None = None,
    *,
    overrides: CliOverrides | None = None,
    cwd: Path | None = None,
) -> ResolvedSettings:
    cwd = Path.cwd() if cwd is None else cwd
    overrides = {} if overrides is None else overrides
    patch: JsonObject = {}
    if settings_path is not None:
        settings_path = cwd / settings_path
        patch = read_document(Slot.SETTINGS_INPUT, settings_path).as_dict()
    values = {**_DEFAULTS, **patch}
    values.update(
        (key, item) for key, item in overrides.items() if key not in _PATH_KEYS
    )
    values = encode_document(Slot.SETTINGS, values).as_dict()
    paths = {}
    for key in _PATH_KEYS:
        if key in overrides:
            paths[key] = _resolved_path(overrides.get(key), cwd, key)
        else:
            base = cwd if settings_path is None else settings_path.parent
            paths[key] = _resolved_path(values[key], base, key)
    _check_flat_field(values, paths["flat_field_path"])
    values.pop("schema")
    return ResolvedSettings(**{**values, **paths})


def load_project_settings(settings_path: Path, project_root: Path) -> ResolvedSettings:
    path = _resolved_path(settings_path, project_root, "settings_path", confined=True)
    assert path is not None
    values = read_document(Slot.SETTINGS, path).as_dict()
    for key in _PATH_KEYS:
        values[key] = _resolved_path(values[key], project_root, key, confined=True)
    _check_flat_field(values, values["flat_field_path"])
    values.pop("schema")
    return ResolvedSettings(**values)
