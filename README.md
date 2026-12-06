# DatumTrace

DatumTrace is a planned machine-vision tool that converts a calibrated backlit photo of a flat part to millimetre DXF.

[Engineering specifications and Word plan](README-specs.md)

## Python 3.11 foundation

Install the core package in a clean virtual environment and try the installed CLI.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install .
datumtrace --version
datumtrace --help
```

The CLI currently provides version and help. Both run headlessly. The optional
`gui` extra supplies PySide6 for future desktop work.

Use the `dev` extra for lint, contract and synthetic reference checks, and builds.
The `gui-test` extra supplies pytest-qt for future GUI tests alongside `gui`.

```bash
python -m pip install ".[dev]"
python -m ruff check .
python -m pytest -q docs/contracts/test_contracts.py docs/reference
python -m build
```
