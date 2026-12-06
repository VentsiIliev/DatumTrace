"""Command-line entry point for DatumTrace."""

from argparse import ArgumentParser
from importlib.metadata import version


def main() -> None:
    """Parse the command-line options."""
    parser = ArgumentParser(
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
