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

The CLI can run headlessly. For a core-only install, use `python -m pip install .`.
The optional `gui` extra supplies PySide6,
and `gui-test` supplies pytest-qt. Start the optional desktop with
`datumtrace gui`; open a project with `datumtrace gui --project PATH`. The
workspace supports project creation/opening, camera preview and capture, original image import, a Work Area
editor with an undistorted view when calibration permits, and the five-stage
calibration wizard. Work Area drafts are committed as unbound project
selections unless the operator confirms the verified imaging setup; unbound
selections remain blocked for metric detection. The wizard reads diagnostic
and image evidence without opening a camera and saves a verified calibration
profile into the active project.

## Live camera

Run `datumtrace gui` with the `gui` extra installed. Choose **Capture**, select
a camera from the dropdown, and click **Start camera**. Use **Refresh** after
connecting a device, or choose **Enter device path manually…** to use an explicit
V4L2 path. Leave both size fields at
**Default** to use the driver mode, or set both to request a specific resolution.
The dialog shows the negotiated mode and remembers the device and requested size.

You can preview with no project open. To save images, choose **New project** and
select an empty folder, or choose **Open project** and select an existing project
folder before opening the camera dialog. Each click on **Capture** saves a lossless,
full-resolution PNG as the current source and retains earlier originals in the
project's generation folders. Use **Work Area…** after a capture to edit over the
saved frame. Live preview resumes when the editor closes.

Desktop captures are raw evidence. The adjacent `camera.json` records the device,
negotiated size and pixel format, UTC receipt time, SHA-256, and an acquisition
session ID shared by shots until the stream closes. Verified metric work still
requires the calibration and reference checks. See [Calibration](docs/specs/05-calibration.md).

Close the live preview and choose **Calibrate**. The wizard reads the camera and
resolution of the current desktop capture, or uses the last configured camera
when no camera capture is active. Use **Read camera again** after adjusting its
controls. **Import diagnostics report…** is available for offline calibration.

## DXF review

Follow the [offline quickstart](docs/offline-quickstart.md) to reproduce a synthetic DXF with the CLI.

Use **Export…** to review a project's current measured rings, or choose
**File → Review archived rings…** to review a standalone rings file without a
camera. To try the standalone flow, open `docs/contracts/fixtures/synthetic_rings.json`,
choose a DXF and JSON report destination, and enable unverified export. Inspect
the overlay and geometry summary, accept the current candidate, and choose
**Export DXF**. Changing the target or origin requires a new review. The
desktop Detect and Optimize actions are placeholders. Run
`deactivate` to exit the virtual environment.
