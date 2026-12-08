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
and `gui-test` supplies pytest-qt. Start the desktop with `datumtrace gui`.

## Desktop workflow

On first use, open **Setup → Camera settings…**, select your V4L2 camera and
click **Start camera**. DatumTrace remembers the device and requested size and
opens the live feed automatically on subsequent launches. The settings dialog
reads the negotiated mode and current driver controls. Use **Apply camera
controls** to send edits to the device and read back the result. A control
marked unavailable or inactive is shown without an editor. The camera driver
determines which settings persist after a disconnect.

**Use fast MJPG preview when starting the camera** is preselected for a saved
resolution above 640 × 480 unless you have already saved a preference. Fast
preview is for framing. **Capture** and **Setup → Calibrate…** automatically
switch to an uncompressed stream at the same requested size. Camera settings
also offers **Switch to uncompressed** for setting up camera presets.
If the driver cannot negotiate MJPG at that size, DatumTrace opens the
uncompressed mode and shows what it negotiated.

Menu controls show only the options advertised by the driver. To set manual
focus or white balance, switch its automatic control to **Off** and apply that
change first. The dialog rereads the camera and exposes the manual value when
the driver makes it available.

In an uncompressed measurement session, use **Camera preset** to save separate
**Calibration** and **Part capture** control settings. Set the physical camera
controls, apply them, then choose **Save current controls** for the selected
preset. **Apply preset** restores the saved settings for that camera and mode
and verifies the readbacks after fresh frames. If values change, verify the new
session before converting. Part capture still requires controls compatible with
the saved calibration.

Use **Setup → Calibrate…** for the measured board and reference procedure.
The wizard reads the live camera settings and also supports importing an
offline diagnostics report. In **Board views**, enter the number of printed
squares in each direction, the measured X and Y square pitches, the ArUco marker
side and dictionary, and the measurement record ID. Use the live preview to
capture at least 25 training views and five separate hold-out views across
different positions and tilts. Capture the plane board and independently
measured reference in their own steps. The wizard saves each full-resolution
image under the workspace's `calibration-captures/` folder. Import controls are
available for existing definitions and images. The wizard restores the last
valid board definition for this workspace. If training coverage fails, it lists
the missing parts of the image on the Board Views page. **View fit log…** on
Board views and Intrinsics review opens the latest attempt, including diagnostics,
available RMS values and the selected inputs. Logs are saved as JSON in the
session's `calibration-captures/<session>/fit-logs/` directory.
In the **Work Area** step, capture the clear backlight and select **Set Work
Area…**. Draw inside the dark frame and choose **Apply to calibration**.
Continue to **Reference verification** and place the measured rectangle
inside the selection. Saving calibration also saves the Work Area.
The wizard saves the last successful intrinsics in the workspace.
Choose **Reuse saved intrinsics** on **Board views** to continue with the same
camera and settings. The wizard also saves a passing plane fit. Choose
**Reuse saved plane mapping** if the mount and work surface have stayed
fixed. Continue through Work Area and reference verification. See the
[temporary workflow testing limit](docs/specs/05-calibration.md#intrinsics).
For workflow testing, use **Setup → Advanced calibration limits…** or
**Advanced limits…** in the wizard. Changes apply to the next fit and are saved
with its calibration evidence. **Restore Defaults** restores the application defaults.

**Setup → Work Area…** edits a frozen capture and
records the selected region for the verified setup. [Calibration](docs/specs/05-calibration.md)
and [Work Area](docs/specs/15-work-area.md) describe the checks.

Save calibration once for the fixed setup. **Convert** automatically uses the
workspace's saved calibration. To check a reopened camera session with the
same setup, place the independent reference, take a **Capture**, and use
**Setup → Verify camera session…**. Remove the reference after it passes.
For workflow testing, **Setup → Reuse saved reference for workflow testing**
lets you resume after a restart with matching camera readbacks and a passing
test reference. Turn it off when the setup changes.
Use **Setup → Calibrate…** again when the setup needs recalibration.
With setup verified, the operator workflow is:

1. **Capture** saves the full-resolution image and shows it in the camera pane.
   Click **Back to live view** to return to the feed.
2. **Convert** runs detection and CAD reconstruction and opens the DXF preview
   beside the camera pane. Scroll to zoom, drag to pan, and toggle **Vertices**
   to show or hide snap points. **Setup → CAD fit tolerance…** refits the same
   measured rings when you change the tolerance.
3. **Export…** saves the displayed candidate after you inspect it and choose a destination.

The status bar shows how long **Convert** took through the preview update.
Launch `datumtrace gui` from a terminal to see a timestamped timing breakdown
for each conversion. The worker logs preparation, detection, CAD fitting and DXF
checks, vector preview preparation, and saving in milliseconds. Failed attempts
include their stage and diagnostic code. To keep the output, run
`datumtrace gui 2>&1 | tee conversion.log`.

DatumTrace manages the local workspace under
`${XDG_DATA_HOME:-$HOME/.local/share}/datumtrace/workspace`. Each capture preserves
the original PNG and its device, mode, control readbacks, UTC time, SHA-256,
and session ID. Use `datumtrace gui --project PATH` to reuse an existing
DatumTrace folder. Profiles saved by an older wizard need to be saved with
their reference definition before using the live session check.

## DXF review

Follow the [offline quickstart](docs/offline-quickstart.md) to reproduce a synthetic DXF with the CLI.

Choose **File → Review archived rings…** to review a standalone rings file without a camera. To try the standalone flow, open `docs/contracts/fixtures/synthetic_rings.json`,
choose a DXF and JSON report destination, and enable unverified export. Inspect
the overlay and geometry summary, accept the current candidate, and choose
**Export DXF**. Changing the target or origin requires a new review. Run
`deactivate` to exit the virtual environment.
