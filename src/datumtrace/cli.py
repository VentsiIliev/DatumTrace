"""Command-line entry point for DatumTrace."""

from __future__ import annotations

import json
import sys
from argparse import ArgumentParser
from dataclasses import asdict
from importlib.metadata import version
from typing import TYPE_CHECKING, NoReturn, TextIO

if TYPE_CHECKING:
    from datumtrace.app import Diagnostic


def write_diagnostics(details: tuple[Diagnostic, ...], stream: TextIO) -> int:
    """Render one complete diagnostic per line and return the shared exit code."""
    from datumtrace.app import exit_code, order_diagnostics

    for detail in order_diagnostics(details):
        record = {
            key: value for key, value in asdict(detail).items() if value is not None
        }
        # Escaped Unicode is valid UTF-8 JSON and independent of the terminal locale.
        print(json.dumps(record, allow_nan=False, separators=(",", ":")), file=stream)
    return exit_code(details)


class _Parser(ArgumentParser):
    def error(self, message: str) -> NoReturn:
        from datumtrace.app import diagnostic

        detail = diagnostic("INVALID_ARGUMENT", "cli", message)
        raise SystemExit(write_diagnostics((detail,), sys.stderr))


def main() -> None:
    """Parse the command-line options."""
    parser = _Parser(
        prog="datumtrace",
        description="Convert calibrated backlit photographs of flat parts to millimetre DXF.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version('datumtrace')}",
        help="show the installed version and exit",
    )
    parser.parse_args()
