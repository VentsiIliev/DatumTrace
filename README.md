# DatumTrace

DatumTrace is a planned machine-vision tool that converts a calibrated backlit photo of a flat part to millimetre DXF.

[Engineering specifications and Word plan](README-specs.md)

## Local development setup

From the repository root in Linux Bash, use Python 3.11 with virtual environment support.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
env -u PYTHONPATH python -m pip install -r requirements.txt
datumtrace --version
datumtrace --help
python -m ruff check .
env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q docs/contracts/test_contracts.py docs/reference
env -u PYTHONPATH python -m build
```

These commands clear inherited Python paths for pip, pytest, and the build.
The pytest command also disables automatic loading of external plugins.
This keeps ROS plugins from another Python installation out of the tests.

The CLI currently provides version and help. Both run headlessly. For a core-only
install, use `python -m pip install .`. The optional `gui` extra supplies PySide6,
and `gui-test` supplies pytest-qt. Start the optional desktop with
`datumtrace gui`; open a project with `datumtrace gui --project PATH`. The
workspace supports project creation/opening, original image import, and the
five-stage calibration wizard. Capture, Work Area editing, detection,
reconstruction and export actions are shown for workflow orientation and are
implemented in their later work packages. The wizard reads diagnostic and
image evidence without opening a camera, then saves only a verified calibration
profile into the active project. Run `deactivate` to exit the virtual
environment.
