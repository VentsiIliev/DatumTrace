# Desktop screen and interaction specification

Revision 1.3 · M6a/M6r · [Desktop requirements](09-ui.md) · [Visual screen reference](../reference/desktop.html)

The HTML reference is a visual specification for the PySide6 application. Its illustrated measurements and states are synthetic. Implement the actual widgets against the Python facade and the interaction tables below.

## Layout

Use logical Qt coordinates. At 1280 × 820, place a top command bar and a bottom status bar around a horizontal splitter. The left pane begins at 264 px with controls and diagnostics. The center and right panes share the remaining width for Source and CAD previews, with a default 55/45 split. Minimum remembered pane widths are 224, 320 and 300 px. At narrower widths, keep the controls collapsible and switch the previews to a tab pair instead of truncating export actions. Persist splitter sizes and theme as local UI preferences, outside project revision and review digest.

| Screen | Content in reading and tab order |
| --- | --- |
| Workspace | Menu and project name, Import/Capture/Work Area/Calibrate/Detect/Optimize/Export, active settings, Source preview, CAD preview, ring inspector and task status. Place actionable problems in the side pane next to the affected action. |
| Work Area dialog | Mode selector, frozen source viewport, zoom/fit actions, pixel/metric bounds, validity status, Reset, Cancel and Apply. Show the outside shade and safety band with separate patterns/colors. |
| Calibration wizard | Stage list, current pane, evidence summary, Back/Next or stage action, Cancel. Final Save requires verified state. Camera and reference actions have explicit source/pose controls. |
| Export dialog | Path and Browse, target and origin, topology and geometry summary, diagnostics, review action, Cancel and Export. Show explicit overwrite confirmation before submit. |
| Capture diagnostics | Device, mode, actual readbacks, known/unknown control labels, image preview, uniformity and clipping observations, Capture original, Work Area and Close. Display unknown values as “Unavailable”. |

The workspace **Capture** dialog supports raw live preview and project acquisition.
Camera I/O and PNG encoding run on the serial workspace worker with at most one
pending frame operation. A refreshable dropdown lists V4L2 image-capture devices
by name and prefers stable device paths. An explicit path can also be entered.
The operator explicitly starts the selected device and
can preview before opening a project. With a project open, repeated captures
share one acquisition session until Stop or Close. Each shot commits a new source
generation and invalidates derived rings, reports, and review. Work Area editing
inside the dialog uses the last saved frame and pauses preview updates until the
editor closes. Use CLI diagnostics for detailed control readbacks and uniformity.

Use the host's default UI font, a monospaced font for coordinates and hashes and a minimum 13 px logical base size on the reference layout. Provide neutral light and dark palettes. In both themes use distinct foreground, panel, selected, warning, error and stale states. All interactive controls have text labels or accessible names. Keep text contrast ≥4.5:1 and indicate warning, error and stale status with text as well as color. Preserve focus on the initiating control unless a dialog opens; return focus when it closes. Use native dialogs for opening/saving when supported.

## Viewports and Work Area

Source view accepts raw pixel preview; when a valid mapping is used, switch to a labeled **Undistorted** view without changing the project's original file. CAD preview always uses millimetres and Y up. Link selections by ring ID. For link navigation, map the source's full-size undistorted point through H. When uncalibrated or when the cursor is outside the mapped domain, keep pane navigation independent. Show measured and fitted outlines with distinct line styles. Tabs labeled Measured and Fit select one or both display layers without changing state. Keep geometry coordinates independent of display transforms.

Viewport pan and zoom are display operations. For pointer edits, invert the view transform from logical viewport coordinates into full-size undistorted pixel coordinates. Account for the rendered image device-pixel ratio exactly once. Use one immutable frame during an edit. Show the same draft even if new camera frames arrive in the worker. On rectangle drag, normalize opposite corners; for a quadrilateral, accept four ordered points and show the draft outline as points are added. Permit moving the whole shape and editing its handles. Prevent invalid Apply and show the first actionable validity reason. Display area and projected bounds only when the mapping is valid for their support. Bounds are extent, not side length. A raw draft displays pixel dimensions only.

Keyboard behavior: Tab follows the visual order. Space activates the focused control. Esc cancels an uncommitted draft without saving. Arrow keys move the selected handle by 1 px in image axes; Shift+arrow moves 10 px. The zoom/fit buttons, outline handle selector or native focus proxies provide keyboard access without relying on pointer-only hit targets. Reset creates a draft full-frame selection and requires Apply to commit. Use logical handle hit targets ≥18 px. On Apply of changed values, increment the revision under the project commit lock and invalidate dependent results. No-op Apply closes without bumping the revision.

## State transitions and acceptance

| Given and action | Observable result |
| --- | --- |
| New project, no frame | Source shows “Import an image or capture a frame.” Detect, Optimize and Export disabled. Capture opens available-device workflow. |
| Loaded raw frame, no accepted calibration | Source and diagnostics remain available, CAD reports “Verify calibration to measure.” Raw Work Area drafts are allowed. |
| Verified setup, compatible source, compatible Work Area | Detect enabled. A current successful result enables Optimize and makes measured CAD visible. |
| Valid geometry, review missing | Export dialog can be opened to inspect evidence. Its final Export action is disabled until the current preview hash has been accepted. |
| Work Area draft open or stale | Main export is disabled with the reason. Cancel restores the prior selection. Reset Apply creates a new full-frame generation. |
| Detection changes while optimization is running | Clear review immediately. Keep old drawing marked stale. Discard out-of-date worker results, even if they complete without error. |
| Reconstruction-only change | Keep measured rings. Invalidate candidate and review, trim obsolete queued preview jobs and run the latest requested preview. |
| Reference check fails | Retain failed evidence in diagnostics, block new production detection and leave old captures as archived results. Calibration Save stays disabled. |
| Publish rejected by revision guard | Show “Project changed. Review the current result again.” Existing final output remains intact. |
| Close during pre-commit work | Cancel disposable tasks and release resources. A confirmed commit in progress completes or reports its partial result before close. |
| Verified DXF commits and report write fails | Show both facts, actual DXF path/hash and report failure. The project never records the report as current. |

## Wizard steps

1. **Camera and setup.** Read the device and mode of the current camera capture, or use the saved camera configuration. Show effective readbacks and allow a fresh read after changes or report import for offline setup. Continue only on supported session configuration and explicit fixed-control confirmation where required.
2. **Board views.** Show separate training/hold-out counts, accepted/rejected reasons, coverage grid and replacements. Freeze hold-out assignment before fitting.
3. **Intrinsics review.** Display aggregate training/hold-out RMS and gate status. Failed fit shows evidence and returns to collection.
4. **Plane mapping.** Capture board frame, show accepted corners, withheld corners, hull and residuals. Record board-plane offset and pose. A pose change invalidates the appropriate selection.
5. **Reference verification.** Choose the independent reference, acquire an image, show measured/declared feature and deviation. Save accepted profile only on successful verification.

Offscreen automation asserts control states, focus order, revision/cancel semantics and output effects without requiring a camera. Onscreen release verification checks both themes, 100/150/200% display scaling and the viewport mapping, then runs the developer-machine A5 timing procedure. The 250 ms preview debounce remains part of that workflow.
