# Architecture and product decisions

Revision 1.3

| ID | Accepted decision |
| --- | --- |
| D1 | Python 3.11 with OpenCV contrib headless, NumPy, SciPy, scikit-image, Shapely and ezdxf. Pin tested versions after feasibility. |
| D2 | PySide6 as an optional GUI dependency. |
| D3 | Backlit opaque silhouette, diffuse LED panel, fixed USB camera. |
| D4 | Two-shot plane mapping with a ChArUco board. Reference verification binds to a capture session. A fixed marker row may be used when installed. |
| D5 | ChArUco intrinsics with frozen model selection before independent evaluation, then plane mapping with independent corner hold-out. |
| D6 | Subpixel iso-contours from masked, smoothed undistorted grayscale. One foreground predicate for labels, clipping and contour extraction. |
| D7 | LINE, ARC, CIRCLE and closed LWPOLYLINE. Explicit fallback and validation against original measured rings. |
| D8 | Metric fitting tolerance 0.10 mm by default. CAM uses half that tolerance for rings containing fallback, including final validation of the assembled ring. |
| D9 | Plane and CAD axes are right-handed with Y up. Origin translation is applied once at DXF assembly. |
| D10 | R2010 DXF, millimetres and OUTER/HOLES layers. Reopen and validate reconstructed geometry before publication. |
| D11 | One worker, cooperative cancellation and revision checks before accepting results or publishing files. |
| D12 | Project folder, immutable generations and an atomic manifest commit. Original image bytes are preserved. |
| D13 | Independently created public samples and code. |
| D14 | MIT for project code. Record dependency and asset licenses separately. |
| D15 | Mandatory manual rectangle or convex quadrilateral in undistorted pixel coordinates, with crop, mask and a default 10 px safety margin. |
| D16 | **C1.** Keep the current board. Qualify the envelope inside the supported Work Area and observed calibration hull. Defer the 300 mm target. |
| D17 | **C2.** A reference-only measurement operation runs after intrinsics and plane validation. Only a passing reference verification unlocks production detection. |
| D18 | **C3.** Verified-at-capture rings export offline. Synthetic and unverified metric inputs require explicit opt-in and a labeled report. |
| D19 | **C4.** A1 and A2 gate a validated release. An experimental demonstration can report failures. Thickness stress observations outside the predeclared envelope are reported separately. |
| D20 | One material outer and direct holes in MVP. Block unsupported components and islands. Use expected topology or operator review for ambiguity and potential touching-part merges. |

## P0 contract decisions

| ID | Accepted refinement |
| --- | --- |
| D21 | Use locally registered Draft 2020-12 schemas, typed canonical bytes and separate semantic checks. CLI settings patches and persisted resolved settings use separate schemas. |
| D22 | Persist explicit capture evidence linking source bytes, capture session/pose and verification digest. Archive verified rings carry the immutable capture and verification pair. |
| D23 | CLI publication requires the current preview digest. It binds measured rings, the actual CAD candidate, reconstruction identity and resolved reconstruction settings. |
| D24 | Use the diagnostic catalog as the source for code metadata and precedence in both CLI and GUI. Preserve failure effects on destinations and report partial publication explicitly. |

## P1 algorithm refinements

| ID | Decision |
| --- | --- |
| D25 | Use measured Y-up ChArUco correspondence coordinates, a deterministic numeric fit and a separately verified reference rectangle. Apply the existing G1 thresholds. |
| D26 | Define remap validity by active nonzero-weight bilinear taps, use one masked score for labels/contours, and test required checkpoints with generated pixel scenes. |
| D27 | Keep measured rings immutable and validate deterministic finite CAD candidates, including joints and fallbacks, against original geometry and CAD reopen. |
| D28 | Record feature correspondences explicitly and register with a proper rigid transform. Keep synthetic qualification examples separate from physical evidence. |
| D29 | Generate Work Area editor previews through the shared facade undistortion path. Bind a changed selection only after an explicit file setup confirmation against a verified calibration; otherwise persist it as an unbound draft. |
| D30 | Desktop DXF publication uses the shared offline candidate digest and report encoding. A project export holds the generation revision guard at publication. Approve an overwrite only for the named existing destination. |
| D31 | Apply D28 through an offline accuracy facade using the existing P0 protocol and per-run report shapes. Publish a separate complete comparison of measured rings and hash-paired reopened DXF for owner review. |
| D32 | Desktop camera acquisition shares the V4L2 adapter and serial workspace worker. A project generation stores each lossless raw capture with local receipt metadata. Verified capture issuance and the G1/G2 requirements still apply to metric use. |
| D33 | The calibration CLI and desktop use the same raw camera diagnostics reader. The wizard shows control readbacks and checks the existing fixed-control requirement before board-view collection. |
| D34 | The desktop uses an app-managed workspace and the operator sequence Capture, Convert, Export. Setup owns V4L2 controls, calibration, Work Area and session verification. Save the reference definition alongside the profile and capture device control evidence alongside each original. Choosing the export destination acknowledges the displayed candidate digest for a revision-guarded publish. |
| D35 | V4L2 settings use the driver's listed menu entries and verify writes by readback. A rejected write identifies its control and triggers a refresh of the effective settings. An attempted driver write begins a new acquisition session because earlier settings in the same request may have changed. |
| D36 | Calibration forms create the existing board and reference contracts. Live acquisition uses the workspace camera with the confirmed settings and archives full-resolution originals under their selected roles. The training and hold-out split and all calibration thresholds follow the existing procedure. |
| D37 | Allow MJPG for fast framing. Measurement and calibration capture use a separate uncompressed session. Reopening the stream starts a new session and retains the existing verification requirements. |
| D38 | Store camera control presets per device, image mode, and role. Apply fixed-control presets only at operator request. Verify readbacks after fresh frames and retain the existing session and imaging compatibility checks. Keep the last valid board definition in workspace-scoped preferences and report missing training coverage on Board Views. |
| D39 | Keep a local log for desktop intrinsics attempts with the declared image split, source hashes, setup, available fit results and diagnostics. Show both aggregate RMS values and limits when an RMS gate fails. Keep the revision 1.3 acceptance gates. |
| D40 | Owner-approved temporary workflow testing uses aggregate training RMS ≤ 1.00 px in the fitter and profile schema. This permits testing the plane and reference steps. Training RMS ≤ 0.50 px remains the G1 qualification criterion. Save passing intrinsics as a workspace-local checkpoint and resume only with matching camera settings. Plane mapping and reference verification remain required. |
| D41 | Desktop advanced settings configure intrinsics RMS limits and plane inlier and hold-out limits for workflow testing. Preserve the selected limits with each affected fit and validate reloaded evidence against them. Qualification uses the documented calibration criteria. |
| D42 | Capture and Calibrate automatically switch fast framing to uncompressed acquisition. Reuse the workspace calibration for conversion. Verify each new acquisition session with the saved reference and allow intentional recalibration in Setup. |
| D43 | Give Work Area its own step after plane mapping and before reference verification. Apply confirms the selection on the undistorted image, and a compatible saved selection can be reused. Reference verification uses the production Work Area pixel and boundary checks and records the selection digest. Commit the area with the verified calibration. |
| D44 | Keep a passing plane fit independently of reference verification. Resume only with matching camera settings, board and intrinsics and operator confirmation that the pose stayed fixed. Reference verification remains required. |
| D45 | Accept rounded rectangular references with four measurable straight side sections. Propose the side locations from the enclosing rectangle and fit them using original straight-side samples. Keep the existing independent dimension tolerances and report measured dimensions when they fail. |
| D46 | Owner-approved temporary desktop workflow testing uses ±2.00 mm for the two independently declared reference dimensions. Record the tolerance in verification evidence and reuse it for that profile's session checks. The wizard also offers the standard ±0.30 mm criterion, which remains required for G1. |
| D47 | Recover tangent rounded corners as endpoint-constrained arcs from validated fallback spans on outlines with long straight sides. Preserve the tolerance, topology, and fallback diagnostics. |
| D48 | Render the desktop DXF preview from reopened export primitives with mm coordinates and optional vertex markers. Expose CAD fit tolerance in Setup and refit current measured rings without replacing them. |
| D49 | Allow workspace opt-in to reuse a passing workflow-testing reference across acquisition sessions when the operator confirms the physical setup is fixed and recorded camera readbacks match. Retain the original reference observations and record their session. Strict verification and failed checks remain ineligible. |
| D50 | Recover finite lines and arcs from contiguous fallback chords on general outlines, including concave spans. Check original samples against the same effective tolerance and keep detected corners and topology. |

D16–D18 record owner-confirmed decisions. The remaining review resolutions were made under the owner's delegation for revision 1.3. Reopen a decision through an ADR and update the traceability table in [Verification](11-verification.md). The owner signs off on the measured envelope, G1, G2, and any later change to release scope or accuracy claims.
