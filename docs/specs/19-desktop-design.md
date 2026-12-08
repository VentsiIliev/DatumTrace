# Desktop screen and interaction specification

Revision 1.3 · M6a/M6r · [Desktop requirements](09-ui.md) · [Visual screen reference](../reference/desktop.html)

The HTML reference is a visual specification for the PySide6 application. Its illustrated measurements and states are synthetic. Implement the actual widgets against the Python facade and the interaction tables below.

## Layout

Use logical Qt coordinates. One pane switches between the live camera and the last
capture. A second pane opens when a DXF preview is ready. Both fit images to the
available space at their original aspect ratios. The action bar presents Capture, Convert, and Export in that
order. Setup contains device and controls, calibration, session verification, and
Work Area editing. Persist splitter sizes and theme as local UI preferences.

| Screen | Content in reading and tab order |
| --- | --- |
| Operator workspace | Shared pane for live feed and last capture, Back to live view, DXF preview after conversion, Capture/Convert/Export, and operation status. |
| Camera settings | Available V4L2 devices, path fallback, requested image size, negotiated mode, actual control values, and driver-advertised menu choices. Apply rereads the actual values and identifies any rejected setting. |
| Work Area dialog | Mode selector, frozen source viewport, zoom/fit actions, pixel/metric bounds, validity status, Reset, Cancel and Apply. Show the outside shade and safety band with separate patterns/colors. |
| Calibration wizard | Stage list, current pane, evidence summary, Back/Next or stage action, Cancel. Final Save requires verified state. Camera and reference actions have explicit source/pose controls. |
| Archived export dialog | Path and Browse, target and origin, topology and geometry summary, diagnostics, review action, Cancel and Export. Show explicit overwrite confirmation before submit. |

The default workspace uses app-managed immutable generations. The configured
camera opens on startup. Repeated captures share one acquisition session until
the stream closes or controls change. Camera I/O, encoding and conversion use
the serial workspace worker. New captures invalidate derived rings, reports
and review. The Work Area editor uses the last saved frame while the stream
remains open. Use CLI diagnostics for detailed uniformity measurements.

Fast preview requests MJPG at 30 FPS with a shallow driver buffer. It is an
optional framing stream. **Capture** and **Calibrate** automatically close it
and open an uncompressed stream with a new session identity. **Convert** uses the
workspace's saved calibration after that session is verified. Show the negotiated
preview format and any fallback to the uncompressed mode.

The operator can save and apply Calibration and Part capture control presets
for the current uncompressed mode. Presets verify the applied controls after
fresh frames. Changes start a new acquisition session. The calibration and
Work Area compatibility checks still apply to measurements.

Use the host's default UI font, a monospaced font for coordinates and hashes and a minimum 13 px logical base size on the reference layout. Provide neutral light and dark palettes. In both themes use distinct foreground, panel, selected, warning, error and stale states. All interactive controls have text labels or accessible names. Keep text contrast ≥4.5:1 and indicate warning, error and stale status with text as well as color. Preserve focus on the initiating control unless a dialog opens; return focus when it closes. Use native dialogs for opening/saving when supported.

## Viewports and Work Area

Source view accepts raw pixel preview; when a valid mapping is used, switch to a labeled **Undistorted** view without changing the project's original file. CAD preview always uses millimetres and Y up. Link selections by ring ID. For link navigation, map the source's full-size undistorted point through H. When uncalibrated or when the cursor is outside the mapped domain, keep pane navigation independent. Show measured and fitted outlines with distinct line styles. Tabs labeled Measured and Fit select one or both display layers without changing state. Keep geometry coordinates independent of display transforms.

Viewport pan and zoom are display operations. For pointer edits, invert the view transform from logical viewport coordinates into full-size undistorted pixel coordinates. Account for the rendered image device-pixel ratio exactly once. Use one immutable frame during an edit. Show the same draft even if new camera frames arrive in the worker. On rectangle drag, normalize opposite corners; for a quadrilateral, accept four ordered points and show the draft outline as points are added. Permit moving the whole shape and editing its handles. Prevent invalid Apply and show the first actionable validity reason. Display area and projected bounds only when the mapping is valid for their support. Bounds are extent, not side length. A raw draft displays pixel dimensions only.

Keyboard behavior: Tab follows the visual order. Space activates the focused control. Esc cancels an uncommitted draft without saving. Arrow keys move the selected handle by 1 px in image axes; Shift+arrow moves 10 px. The zoom/fit buttons, outline handle selector or native focus proxies provide keyboard access without relying on pointer-only hit targets. Reset creates a draft full-frame selection and requires Apply to commit. Use logical handle hit targets ≥18 px. On Apply of changed values, increment the revision under the project commit lock and invalidate dependent results. No-op Apply closes without bumping the revision.

## State transitions and acceptance

| Given and action | Observable result |
| --- | --- |
| Launch with a configured camera | Show the live feed and make Capture available when the first frame arrives. |
| Captured a raw frame | Preserve the original, display it in the camera pane, and make Convert available. Back to live view returns to the running stream. A missing or incompatible setup gives an actionable diagnostic. |
| Convert without a saved calibration | Show “System is not calibrated” and direct the operator to Setup → Calibrate. Keep the original capture. |
| Verified session and compatible capture and Work Area | Convert runs detection and reconstruction. The DXF pane shows the reopened vector geometry on a millimetre grid with fit, zoom, pan, and optional vertices. |
| Operator changes CAD fit tolerance | Refit the saved measured rings and refresh the DXF preview. Preserve the source and measured rings. The next export uses the new reviewed candidate. |
| Operator selects Export and a destination | The displayed digest is acknowledged for publication through the revision guard. An existing destination needs explicit overwrite confirmation. |
| Work Area draft open or stale | The modal editor keeps operator actions unavailable. Stale saved selections block conversion. A committed reset explicitly restores full-frame processing. |
| New capture or setup edit | Clear the converted preview on a new capture, committed Work Area change or calibration update. A driver control write starts a new acquisition session and requires verification before further conversion. |
| Reference check fails | Retain failed evidence in diagnostics, block new production detection and leave old captures as archived results. Calibration Save stays disabled. |
| Publish rejected by revision guard | Show “Project changed. Review the current result again.” Existing final output remains intact. |
| Close during pre-commit work | Cancel disposable tasks and release resources. A confirmed commit in progress completes or reports its partial result before close. |
| Verified DXF commits and report write fails | Show both facts, actual DXF path/hash and report failure. The project never records the report as current. |

## Wizard steps

1. **Camera and setup.** Read the device and mode of the current camera capture, or use the saved camera configuration. Show effective readbacks and allow a fresh read after changes or report import for offline setup. Continue only on supported session configuration and explicit fixed-control confirmation where required.
2. **Board views.** Enter the measured counts, X/Y pitches, marker side, printed dictionary and measurement ID, or import a board definition. Restore the last valid board definition for the workspace on reopen. Show a live camera view and separate training and hold-out capture actions and counts. Keep originals if a view is removed from the selected set. Existing folders are supported for offline fitting. Freeze hold-out assignment before fitting and show missing coverage on this page if the fit fails.
3. **Intrinsics review.** Display aggregate training/hold-out RMS and gate status. Failed fit shows evidence and returns to collection. Provide **View fit log…** on both pages for local diagnostics and input provenance from the latest attempt.
4. **Plane mapping.** Capture or browse to the board frame, show accepted corners, withheld corners, hull and residuals. Record board-plane offset and pose. Keep passing plane fits as local checkpoints. Reuse requires matching camera settings, board, intrinsics and confirmation that the physical pose stayed fixed. A pose change invalidates the appropriate selection.
5. **Work Area.** Capture the clear backlight or choose an image from the same setup. Review the selection on the frozen undistorted image and choose **Apply to calibration**. A compatible saved selection can be reused.
6. **Reference verification.** Enter or import the independently measured rectangle dimensions and capture or browse to its image. A reference captured in the wizard uses the current camera session. Show measured/declared feature and deviation. Save the profile and Work Area together after successful verification.

Offscreen automation asserts control states, focus order, revision/cancel semantics and output effects without requiring a camera. Onscreen release verification checks both themes, 100/150/200% display scaling and the viewport mapping, then runs the developer-machine A5 timing procedure. The 250 ms preview debounce remains part of that workflow.
