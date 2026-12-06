"""Headless application facade for P0 document and diagnostics adapters."""

import logging
from collections.abc import Callable
from pathlib import Path

from datumtrace.diagnostics import (
    ContractError,
    Diagnostic,
    DiagnosticCode,
    Failure,
    Ok,
    Result,
    T,
    diagnostic,
    exit_code,
    order_diagnostics,
)
from datumtrace.project.evidence import (
    CaptureRecord,
    Verification,
    calibration_digest,
    capture_record,
    check_capture_evidence,
    check_work_area_binding,
    imaging_signature,
)
from datumtrace.project.semantics import validate_relationships
from datumtrace.project.settings import (
    CliOverrides,
    ResolvedSettings,
    load_project_settings,
    resolve_cli_settings,
)
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    decode_document,
    encode_document,
    read_document,
)

__all__ = [
    "CaptureRecord",
    "CliOverrides",
    "Diagnostic",
    "DiagnosticCode",
    "Digest",
    "Failure",
    "Ok",
    "ResolvedSettings",
    "Result",
    "Slot",
    "Verification",
    "WireDocument",
    "calibration_digest",
    "capture_record",
    "check_capture_evidence",
    "check_work_area_binding",
    "contract_result",
    "decode_contract",
    "diagnostic",
    "encode_contract",
    "exit_code",
    "imaging_signature",
    "load_contract",
    "load_project_settings",
    "order_diagnostics",
    "resolve_cli_settings",
]


def contract_result(operation: Callable[[], T]) -> Result[T]:
    """Adapt a contract failure to the shared facade result."""
    try:
        return Ok(operation())
    except ContractError as error:
        return Failure((error.detail,))
    except Exception:
        logging.getLogger(__name__).debug(
            "Unexpected contract adapter failure", exc_info=True
        )
        return Failure((diagnostic("INTERNAL_ERROR", "app"),))


def load_contract(slot: Slot, path: Path) -> Result[WireDocument]:
    def load() -> WireDocument:
        document = read_document(slot, path)
        validate_relationships(document, artifact=str(path))
        return document

    return contract_result(load)


def decode_contract(slot: Slot, data: bytes) -> Result[WireDocument]:
    def decode() -> WireDocument:
        document = decode_document(slot, data)
        validate_relationships(document)
        return document

    return contract_result(decode)


def encode_contract(slot: Slot, values: JsonObject) -> Result[WireDocument]:
    def encode() -> WireDocument:
        document = encode_document(slot, values)
        validate_relationships(document)
        return document

    return contract_result(encode)
