# Verification and traceability

Revision 1.3

Use the [qualification dataset and correspondence specification](20-qualification-dataset.md) and the [reference suite](../reference/README.md) for executable synthetic checks.

## Physical qualification

Predeclare the fixture plan before evaluation. Record the rig, validated region, envelope and placements. Use P1, a 3 mm acrylic rounded rectangle with three round holes (nominal diameters 6, 10 and 20 mm) and an 8 × 30 mm slot; P2, a 1.5 mm irregular sheet-metal outline; and P3, a 6 mm plate for stress testing. Record actual thickness and dimensions. Use independently manufactured parts and instrument values. Predeclare feature applicability and expected topology including slots. At least two of these fixtures must qualify inside the requested envelope. If the rig cannot support both, redesign the qualifying fixtures and secure owner review before testing. Capture 10 repeats at center, left and right for each part, with small rotations, 90 captures total. Test the boundary of the claimed footprint and the claimed thickness limit explicitly. Record induced changes if an extra fixture is needed. Verify the reference at both ends of each session. Failure at the end invalidates qualification evidence for the session.

Reference CSV header is `part_id,feature_id,kind,reading,mm,instrument_id`. Record three independent readings per feature with reading indices 1–3, then use their mean and report spread. Unique key is (part_id, feature_id, reading). Kinds are `outer_width|outer_height|hole_diameter|hole_center_distance|slot_length|reference_long_side`. Each object in the schema-1 protocol file's `parts` array has `part_id`, `eligible_a1`, `thickness_mm`, `expected_holes`, and `features` (array of `{feature_id,kind,landmark_ids}`). Root also includes `protocol_id`, `setup_id`, `positions` (array of `{position_id,x_mm,y_mm}`), `repeats_per_position: 10`, and `frames` (array of `{part_id,position_id,repeat,session_id,image_sha256}`). Root `sessions` is an array of `{session_id,start_verification,end_verification}` with both records in the verification format from [Contracts](04-contracts.md). All eligible capture timestamps must fall inside the verified bracket. Digests and IDs must match reports. Do not pool sessions with failed start/end verification.

Landmarks are bound to each ring or feature during fixture setup using a registered part-frame template and recorded IDs. Initialize registration from three labeled noncollinear fixture landmarks. Record per-run correspondence independently of ring index. Reject ambiguous or swapped feature identities. Define an oriented part frame for outer width/height, with extents along the declared datum directions. For the reference rectangle use the average of both fitted long sides from adjacent-line intersections. For hole diameter use a geometric circle fit to all original ring samples and report residual. Use those centers for hole spacing. For slot length take end-to-end extent along the predeclared long axis. Repeat the same measurement definitions on the re-read DXF for Stage 3 comparisons. The accuracy tool joins records and reports observations. The qualification harness supplies explicit landmark correspondences and invokes the same measurement functions on measured and reconstructed geometry.

Report measurement records are objects with `part_id`, `feature_id`, `kind`, `position_id`, `repeat` (positive integer), `session_id`, `geometry_source` (`measured_rings|reopened_dxf`), `status` (`measured|blocked|unavailable`) and `value_mm` (finite positive float or null). Include the image hash in the parent report provenance. An ordinary run without a declared measurement plan emits an empty measurement array. Unique observation key is (part, position, repeat, session, feature, geometry source). Duplicate keys, wrong feature kinds, missing rows, blocked eligible runs and hash or session mismatches cannot be dropped from the gate. Report signed error, MAE, maximum absolute error and per-position sample standard deviation over the repeats. Unavailable features, failures and out-of-envelope results stay visible. A1 uses only predeclared eligible Stage 2 observations. Compare pixel/subpixel, fit on/off and field-position effects without changing acceptance thresholds.

## Acceptance matrix

| Requirement | Required evidence |
| --- | --- |
| G1 | T1, T2, T26, T41–T43 and physical intrinsics, plane and reference records signed off by owner |
| G2, A1 | Physical protocol, T47 join and failures, measured A1 thresholds from [Scope](01-scope.md) |
| G2, A2 | T3, T7, T23, T44 and topology inventory review of each eligible capture |
| A3 | T8, T15, T16, T22, T28, T46 and T48 |
| A4 | T18 with frozen P1/P2 input hashes and counts |
| A5 | T11, T12 and T38 on named developer machine |
| A6 | T9, T19, T24 and T35 |
| A7 | T5–T8, T15, T27, T28, T45–T46 |
| A8 | T5, T6, T17 and designated reconstruction fixtures |
| ROI-001–ROI-006 | T31, T33–T35 and manual selection demo |
| ROI-007–ROI-010 | T20, T29–T32, T37, T39–T40 |
| ROI-011–ROI-015, A9 | T29–T37, T39–T40 and selection/clipping screenshots, per [Work Area](15-work-area.md) |

## Test inventory

| ID | Test and oracle |
| --- | --- |
| T1–T3 | Known H fit (corner error <0.01 mm); asymmetric L with correct Y and origin; exact topology and bounds on ring fixtures with expected holes. |
| T4 | Subpixel circular fixture. Freeze supersampling, pixel phase, manual threshold and preprocessing first. Investigate the provisional 0.02 px radius-error target and report results, including the pixel baseline. |
| T5–T7 | Seeded noise, expected line/arc/circle spans; flagged free-form fallback; self-intersection and open ring block. |
| T8–T10 | DXF re-read units, layers, ring geometry, bounds; canonical determinism; stale calibration blocked with exit 3. |
| T11 | Offscreen UI actions, slow job and a 20 ms heartbeat. During a controllable slow worker, no event-loop gap greater than 100 ms on the named dev machine and Cancel remains actionable. CI verifies state and worker behavior without wall-clock gating. |
| T12 | Measure from accepted request through visible updated preview, including 250 ms debounce when exercised, with at least 30 runs on a fixed 2 MP dataset. Record median and nearest-rank p95 for warm runs and first-map cold timings separately. A5 applies to warm p95. |
| T13–T14 | Deferred with spline and level 2 extensions. |
| T15–T18 | Closed chain; independent FreeCAD import of each entity mode; seeded fit robustness at 0.05 mm noise; frozen-input A4 count. |
| T19–T24 | Malformed/nonfinite schema; open or border touch; obsolete result discarded; failed audit preserves DXF; unknown/duplicate parents and wrong winding; canonical hash and path independence. |
| T25–T28 | Unavailable camera/unsupported readback; partial calibration blocked; fallback cannot bypass topology; clockwise, signed-bulge and ARC re-read. |
| T29–T38 | Detailed Work Area fixtures and performance procedure in [Work Area](15-work-area.md). |
| T39–T40 | Exact-threshold plateaus and diagonal saddles in both polarities, manual and Otsu; nonidentity remap demonstrating raw sample support while guaranteed undistorted isolation holds. |
| T41 | Reference first verifies with accepted stages but no prior verification. Rotated plate exercises the named dimension. Wrong or failed reference keeps production blocked. |
| T42 | Camera/mount or control changes, same-pose H refit, file setup confirmation, archived verified export and explicit opt-in for independent unverified/synthetic rings. |
| T43 | Clustered plane inliers, coverage, duplicate hold-out images, scale-equivalent H and projective pole crossing. |
| T44 | Disconnected island, two outers, touching holes, tiny valid hole and merged silhouette with/without visible cue. Verify blocked known mismatch and explicit review path for ambiguous cases. |
| T45 | Narrow webs, near tangencies, closure and local deviation; preserve original measured rings when fit settings change. |
| T46 | DXF sweeps above 180°, across zero and negative; mixed fallback, closing bulge, topology independent of matching bounds. |
| T47 | Accuracy join with rotated references, swapped feature IDs, missing repeats, duplicate observations and failed end verification. |
| T48 | Interrupted generation commit, competing no-overwrite writers, obsolete revision before publish, report publication failure after a verified DXF commits, and mandatory report failure before an unverified DXF commits. |

## P0 conformance checks

| ID | Contract and oracle |
| --- | --- |
| T49 | D21: register schemas offline, reject unsupported or malformed documents, distinguish partial settings, and reproduce canonical fixture bytes and hashes. |
| T50 | D22: reject changed archive capture/verification identity with valid JSON shape, preserve archived evidence after live staleness and block a mismatched Work Area. |
| T51 | D23: preview emits exact review digest, identical replay uses it, and changed candidate or settings cannot publish. |
| T52 | D24: catalog codes match the typed facade and wire enums. Assert phase precedence, emitted metadata, exit codes and unchanged destinations for blocked operations. |

The [P0 fixture tests](../contracts/test_contracts.py) prove schema, hash and catalog properties. The [scenario walkthrough](../contracts/fixtures/README.md) defines additional expected runtime behavior for M0a and downstream tickets. T49–T52 include checks to implement against the actual adapters once they exist.

CI runs unit, synthetic, round-trip and offscreen tests, Ruff and package build/install. Explicitly mark hardware, manual FreeCAD and developer performance checks. Test physical failure fixtures for out-of-focus, one-sided shadow, missing board and overlap. Missing board during calibration is blocking. Focus, shadow and overlap are not universally identifiable from one silhouette. Record observed detection behavior and prevent publication on a declared fixture/quality mismatch. Current status is planning only, with no passing implementation or physical gate evidence.

## Reference suite links and evidence boundaries

| Ticket | Reference inputs and evidence |
| --- | --- |
| M1a/M1b, T1/T2/T41–T43 | [Known projected camera views and board conventions](../reference/test_calibration_reference.py). Physical G1 still requires the actual rig and reference. |
| M2r–M2b, T20/T29–T40 | [Synthetic image and numerical pixel cases](../reference/test_vision_reference.py). Full detector integration, timing and physical accuracy remain stage checks. |
| M3/M4, T5–T8/T15–T18/T28/T45–T46 | [DXF interchange and finite arc examples](../reference/test_cad_reference.py). Production fitting, topology verification and FreeCAD round trip remain required. |
| M5, T47 | [Synthetic dataset generator](../reference/qualification_oracle.py) and [join/registration checks](../reference/test_qualification_reference.py). [Runtime CLI and measurement checks](../../tests/test_accuracy.py) use the independent 90-row oracle and verify the archived report join, rigid registration and reopened curves. Numeric oracle results cannot qualify the rig. |
| M6a/M6r, T11/T21/T34 | [Screen designs](../reference/desktop.html) and [interaction states](19-desktop-design.md). GUI test coverage requires the real PySide6 application. |
| M6a-4, T11/T12/T38 | [Named-machine desktop and Work Area measurements](../evidence/desktop-performance.md), with raw samples, timing endpoints and remaining workspace checks. |
| M7 | [Build, installation and publication matrix](21-commercial-delivery.md). Record the real artifact hashes and approved dependency review before release. |

## Revision 1.3 review resolutions

| Review IDs | Governing contract | Verification |
| --- | --- | --- |
| C1–C2 | D16–D17, calibrated hull, independent reference operation | G1, T30, T36, T41, T43 |
| C3–C4 | D18–D19, archive provenance and release gates | G2, T42, T47 |
| H1–H2, M1 | Foreground ties, mask support and ROI boundaries | A9, T29–T40 |
| H3–H4 | Calibration fit, session events and compatibility | T26, T33, T36, T41–T43 |
| H5, H9 | Supported topology, preserve measured rings and validate fitted geometry | A2, A7, T44–T45 |
| H6–H7 | Versioned stage handoffs and accuracy join | A6, T19, T24, T35, T47 |
| H8, H10 | DXF re-read, atomic commit and failure semantics | A3, T8, T22, T28, T46, T48 |
| M2–M3 | Frozen compression, CAD and performance fixtures | A4–A5, A8, T4, T12, T17–T18, T38 |
| M4 | M0b diagnostics, M6r editor and owner-controlled scope changes | Ticket exits in the [roadmap](12-roadmap.md) |
| D29 | Work Area editor preview and compatibility attestation | T33–T35; unbound drafts remain blocked by the shared resolver |
| D30 | Desktop CAD review and guarded publication | T48, T51 and [offscreen export checks](../../tests/test_gui_export.py) for CLI digest parity, acknowledgment, overwrite, obsolete revision, cancellation and partial publication |
| D31 | Offline qualification comparison with separated sources and cohorts | T47 and the [runtime accuracy suite](../../tests/test_accuracy.py) |
| D32 | Desktop live preview, raw camera acquisition and atomic project storage | [Offscreen preview and capture checks](../../tests/test_gui_workspace.py) and [acquisition provenance checks](../../tests/test_capture.py). On the rig, verify device and mode, two captures in one session, reopen, and release on close. These checks cover operation of the camera workflow. G1 and G2 require their own physical evidence. |
| D33 | Calibration setup diagnostics and fixed controls | [Offscreen calibration setup check](../../tests/test_gui_workspace.py) covers missing and malformed inputs, enabled automatic controls, and proceeding with a matching report after confirming fixed operation for unreadable controls. |
| D34 | Operator desktop workflow | [Synthetic camera workflow](../../tests/test_reference_verification.py) covers auto-preview, driver readbacks, capture, the new-session block, reference verification, conversion, revision-bound DXF export, and clearing the result after another capture. Physical acceptance remains governed by G1 and G2. |
| D35 | Driver-advertised camera controls | [Adapter test](../../tests/test_capture.py) blocks missing menu indices before a driver write. The [desktop workflow test](../../tests/test_reference_verification.py) checks named menu choices, recovery from a rejected write, and session invalidation. |
| D36 | GUI calibration definitions and acquisition | [Offscreen wizard check](../../tests/test_gui_workspace.py) covers direct dimensions, live preview, role-specific lossless captures, the independent hold-out count, and preserving an original when removing a view from the fit. T1, T2, T41–T43 and physical G1 still assess the calibration evidence. |
| D37 | Fast framing and measurement stream isolation | [Offscreen workspace check](../../tests/test_gui_workspace.py) covers compressed preview, capture blocking, switching to a new uncompressed session, and then saving an original. At 1280 × 720 on the SPCA2650, offscreen preview delivery measured 30.0 FPS in MJPG and 5.0 FPS in YUYV over approximately three seconds each. No qualification images were collected. |
| D38 | Camera presets and reusable board setup | [Offscreen operator test](../../tests/test_reference_verification.py) covers separate preset values, exact readback on apply and re-verification before conversion. [Wizard test](../../tests/test_gui_workspace.py) covers restoring board entries. [Intrinsics tests](../../tests/test_intrinsics.py) cover reporting missing coverage with the existing gate. |
| D39 | Intrinsics fit diagnostics | [Intrinsics tests](../../tests/test_intrinsics.py) verify that quality diagnostics identify the failed RMS limit and that a failed attempt retains a local log with input provenance. |
| D40 | Temporary intrinsics workflow limit and checkpoint | [Intrinsics tests](../../tests/test_intrinsics.py) verify fitting and loading a profile above 0.50 px under the temporary limit, rejection for a different camera setup, and enforcement of the independent hold-out gate. G1 still requires a training RMS of at most 0.50 px. |
| D41 | Advanced calibration limits | [Intrinsics tests](../../tests/test_intrinsics.py) and [plane tests](../../tests/test_plane.py) cover explicit overrides and reloading evidence with the configured limits. |
| D42 | Automatic acquisition for Capture and Calibrate | [Offscreen workspace check](../../tests/test_gui_workspace.py) exercises both actions from fast preview and verifies they each open a new uncompressed session. [Operator workflow check](../../tests/test_reference_verification.py) covers reference verification and reuse of the saved calibration for conversion. |
| D43 | Work Area before reference verification | [Wizard tests](../../tests/test_gui_workspace.py) cover the separate step and backlight capture. [Editor tests](../../tests/test_gui_work_area.py) cover applying the selection to calibration without a separate confirmation. [Reference verification test](../../tests/test_reference_verification.py) covers dark-frame exclusion, clipping and stale selections, atomic storage, and the verification digest in converted rings. |
| D44 | Plane mapping checkpoint | [Plane test](../../tests/test_plane.py) covers saving and resuming passing evidence with matching intrinsics and rejecting a changed setup. |
| D45 | Rounded reference plates | [Reference tests](../../tests/test_reference_verification.py) cover rounded rectangular silhouettes at multiple angles, rejection of oval outlines, and a declared dimension outside tolerance. |
| D46 | Temporary reference tolerance | [Reference test](../../tests/test_reference_verification.py) checks strict and testing tolerances, rejection beyond ±2.00 mm, and preservation of the testing limit through conversion. |
| D47 | Rounded corner export | [Reconstruction test](../../tests/test_reconstruction.py) checks fitted radii, sampled deviation, native ARC and nonzero bulge output for a rounded rectangle. |
| D48 | Vector preview and CAD fit tolerance | [Operator test](../../tests/test_reference_verification.py) checks vector display and the vertices toggle. [Reconstruction tests](../../tests/test_reconstruction.py) cover DXF arc decoding and publication after refitting unchanged measured rings. |
| D49 | Reuse of workflow reference | [Reference test](../../tests/test_reference_verification.py) covers reuse across sessions, preservation of original reference evidence, and rejection without opt-in, after a failed check, with strict verification, or with different controls. |
| D50 | Curve recovery on mixed outlines | [Reconstruction tests](../../tests/test_reconstruction.py) cover tangent rounded corners and a concave notch exported with a negative bulge. |
