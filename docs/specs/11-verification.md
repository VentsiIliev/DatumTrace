# DATUMTRACE | Verification

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## Agent verification additions (proposed)
Tests T1–T18 retain identifiers; T13/T14 deferred as above. Add T19 invalid schema/nonfinite arrays, T20 border clipping/open contour, T21 stale asynchronous result discarded, T22 failed audit preserves destination, T23 duplicate/unknown parent and wrong winding, T24 source hashes and deterministic ordering, T25 camera unavailable/unsupported controls, T26 partial calibration rejected, T27 fit fallback cannot bypass topology, T28 clockwise arc/bulge round trip. Synthetic fixtures use seeded noise and explicit metric ground truth; distinguish exact polygon tests from raster accuracy. T4 0.02 px target is provisional and must specify anti-aliasing and threshold; report failure, never tune test to pass. Physical protocol retains 90 captures, three caliper readings per feature, separate biases; P2 1.5 mm not 1 mm as stated in error budget. Record actual thickness and board plane offset. CI skips hardware only with explicit markers; run unit/roundtrip/offscreen GUI tests, lint and package build; performance logged on named machine, not unstable hosted-runner hard gate. FreeCAD import manual until automated independently. A1–A8 must each map to tests/evidence and status; no measurement claims from synthetic tests.

## Revision 1.2 — work area amendment

Add A9 and T29–T38 from `15-work-area.md`. Cover outside-pixel isolation, offset correctness, quad geometry, boundary clipping, persistence, GUI revisions, CLI parity, calibration compatibility, polarity/flat-field, and performance measurement. Run synthetic tests in CI; hardware checks remain separate. No claimed test passes until implemented.

## Original plan reference

# 10. Verification plan

The plan separates correctness tests, which run on synthetic data in CI, from accuracy tests, which run on physical parts and produce the numbers published in the README.

Automated tests (pytest, run in CI)

| ID | Test | Method | Pass condition |
| --- | --- | --- | --- |
| T1 | Homography round trip | Synthetic board image with known H | Corner error under 0.01 mm |
| T2 | Axis convention | Asymmetric L-shaped synthetic part | Output is not mirrored, Y up, origin lower-left |
| T3 | Topology | Rectangle, circle, nested rings with 1-3 holes | Ring count and roles correct, bounds exact within 0.01 mm |
| T4 | Subpixel contour | Anti-aliased circle of known radius | Radius error under 0.02 px |
| T5 | Fit | Synthetic lines, arcs, circles with 0.03 mm noise | Correct primitive kinds, residual at most the tolerance |
| T6 | Fallback | Free-form spline outline | Polyline fallback used, flagged, deviation within tolerance |
| T7 | Validation rules | Self-intersecting and open rings | Export refused with a diagnostic |
| T8 | DXF round trip | Write, audit, reopen with ezdxf | Units 4, layers present, bounds and ring count equal |
| T9 | Determinism | Same input twice | Identical geometry.json |
| T10 | Stale calibration | Wrong image size, edited settings | Export blocked, exit code 3 |
| T11 | UI smoke | pytest-qt, offscreen | Main window, wizard and export dialog open, a job runs and finishes without blocking |
| T12 | Performance guard | 2 MP synthetic image | Pipeline median under 1.0 s, logged |

Physical accuracy protocol

Reference parts: P1 acrylic 3 mm (three holes of 6, 10 and 20 mm, an 8 x 30 mm slot, four corner radii), P2 sheet metal 1.5 mm with irregular outline, P3 plywood or printed plate 6 mm for the thickness test. Each is laser-cut, printed or machined independently of the camera.

Reference values: measure every feature three times with calipers (resolution 0.01 mm), record the mean and spread in reference_measurements.csv; features are outer width, outer height, each hole diameter, one hole-to-hole distance and the slot length.

Captures: 10 captures per part at each of 3 positions (centre, left, right) with a small rotation change, 90 images in total, same exposure, camera untouched; the session starts and ends with the verification length.

Processing: run datumtrace run on every image with default settings, then datumtrace accuracy.

Statistics, per feature: signed error e = measured minus reference, mean absolute error, maximum absolute error, repeatability standard deviation over the 10 captures; outer and hole biases reported separately.

Variants: pixel-level against subpixel contours; fit on against fit off (entity count and deviation); parts at the field edge.

Failure fixtures: out-of-focus image, shadow on one side, board missing, two parts overlapping; each must warn and block export.

Acceptance. A1 to A6 of section 1 are checked from this protocol. If A1 fails, the README states the measured numbers, the dominant error source from section 7 and the setup change that would fix it; the target is never edited to match the result.
