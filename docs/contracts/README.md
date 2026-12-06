# P0 contracts for implementers

Baseline: DatumTrace revision 1.3. This package refines the wire and application contracts for M0a. The product envelope, release gates, required Work Area and supported DXF entities are defined in the [delivery baseline](../specs/00-delivery.md). This package contains specifications and conformance fixtures. It supplies no camera, detector, CAD writer or application package.

## Start here

1. Read the [stage contract overview](../specs/04-contracts.md). Keep the original encoded image, the measured plane rings and the fitted CAD candidate separate.
2. Follow [file formats and validation](wire.md) when writing a reader, serializer or adapter. Use the [JSON schemas](schemas/) to check document shape.
3. Use [the Python API guide](api.md) and [typed signatures](api.pyi) for application boundaries. Keep Qt on the GUI side of the facade.
4. Use [diagnostic behavior](diagnostics.md) and the [machine-readable code catalog](diagnostics.tsv) for failure paths. A failure includes its effect on outputs and application state.
5. Walk through the [contract scenarios](fixtures/README.md). Their exact JSON and SHA-256 values are available for parser and serializer tests. The checks run without hardware.

## Implementation order for M0a

| Step | Work product | Completion check |
| --- | --- | --- |
| 1 | Load the Draft 2020-12 schema registry entirely from local resources. Choose the root from the operation or storage slot. Add strict JSON input decoding. | A valid document loads, while unknown keys, duplicate keys, malformed timestamps and an unsupported version produce deterministic errors. |
| 2 | Build typed readers and canonical writers. Keep persisted documents separate from runtime snapshots. | Fixtures reserialize to identical bytes and SHA-256. A partial CLI settings file resolves to the same effective values as a full one. |
| 3 | Add the diagnostic registry adapter and result types at the facade. | Each blocking code maps to exactly one CLI exit code. The GUI sees the same code, severity and structured location. |
| 4 | Add stage-facing contract tests with fake capture, detection and publication boundaries. | A verified capture binds to the matching evidence, archived rings do not query hardware, a stale Work Area blocks detection, and changed settings invalidate a review. |
| 5 | Verify handoff behavior before the first downstream consumer integrates. | Run these conformance tests and the M0a package and facade checks. Record any missing runtime checks. |

The full algorithms, UI transitions, physical qualification dataset and release packaging belong to later tickets. When a contract conflicts with an acceptance criterion, fix the contract and its examples through [the decision and traceability records](../specs/02-decisions.md) before implementing.

## Runtime adapters

Use `datumtrace.app.load_contract` for files and `decode_contract` for bytes,
passing the expected `Slot`. `encode_contract` validates values and produces a
canonical snapshot with bytes and a SHA-256 digest. Contract failures return
typed diagnostics. The wheel includes the normative schemas and registry for
offline use.

Run the runtime checks alongside the specification fixtures with
`python -m pytest -q docs/contracts/test_contracts.py docs/reference tests`.

## Headless capture diagnostics

On Linux, install `v4l2-ctl` from the system's v4l-utils package to inventory
control ranges and readbacks. An unavailable readback is reported as unknown.

```bash
datumtrace diagnostics --device /dev/video0 --out diagnostics
datumtrace diagnostics --device /dev/video0 --width 640 --height 480 \
  --capture --out empty-panel
```

Choose a new output directory. With `--capture`, the command saves the first
lossless PNG encoding of the acquired image as `capture.png` and records its
SHA-256 and receipt time in `diagnostics.json`. The report labels the preview
as raw and uncalibrated. For an empty-panel capture, use the histogram,
Laplacian variance, and `(p95 − p05) / median` uniformity to inspect the panel.
A zero median leaves uniformity unavailable. The command creates no calibration
or verification evidence.

Use `datumtrace.app.read_source` to obtain original file bytes alongside the
owned grayscale frame. `read_frame` returns the frame only. Attestation and
camera record issuance require an existing passing profile, matching explicit
setup and session information, and a valid capture time.

The synthetic capture cases in `tests/test_capture.py` exercise unavailable
devices and unsupported readback (T25), and file and camera issuance (T42).

A Python launcher can pass `open_camera` to `datumtrace.cli.main` or
`datumtrace.app.diagnose_camera` to reuse an existing camera class. The factory
takes the resolved device path, an optional `(width, height)` request, and a
capture flag. Return an open stream implementing `isOpened()`,
`get_properties()`, `capture()`, and `close()`. The property snapshot supplies
`width`, `height`, `fourcc`, and `backend_name`. DatumTrace checks the actual
mode and closes the stream when diagnostics finish.

## Intrinsics fitting

Use the diagnostics report for the same fixed setup as the calibration images.
Keep training and hold-out captures in separate directories and retain the
original encoded images.

```bash
datumtrace calibrate intrinsics --images training --holdout holdout \
  --board board.json --camera-diagnostics diagnostics/diagnostics.json -o calibration.json
```

Supply at least 25 training images, with replacements available for insufficient
or rejected views, and exactly five independent hold-out images. Use
`--confirm-fixed-controls` only after confirming that unreadable controls remain
fixed. The command writes a schema-1 profile, including failed fit evidence when
available. Plane mapping and reference verification remain unset. The runtime
checks are in `tests/test_intrinsics.py`.

## Image-to-plane calibration

With passing intrinsics, capture the board at the measurement plane using the
same camera setup. Supply the measured signed offset and the current pose ID.

```bash
datumtrace calibrate plane --image plane-board.png --profile calibration.json \
  --pose-id mounted-rig-01 --board-plane-offset-mm 0
```

The example offset of zero applies when the board face is at the measurement
plane. The command replaces the profile in place and clears prior reference
verification when it records a plane fit or failed fit evidence. The hull uses
only training inliers. Synthetic tests in `tests/test_plane.py` exercise the
orientation, outlier handling, hold-out gates, and projective-domain checks
from T1, T2, and T43.

## Independent reference verification

After passing intrinsics and plane fits, capture the independently measured
rectangle on the clear panel in the same fixed setup. Verification starts
with full-frame image support and applies the reference safety margin and
calibrated hull.

```bash
datumtrace verify --image reference.png --reference reference.json \
  --profile calibration.json --session-id fixed-setup-01
```

The command updates the calibration profile in place. It saves failed
measurement evidence as well as successful verification. A failed
verification blocks issuance for that setup. The synthetic runtime cases
are in `tests/test_reference_verification.py`.

## Work Area geometry and resolution

`datumtrace.geometry.model.WorkArea` is the immutable shared selection value.
Construct selections with `WorkArea.create`, use `WorkArea.full_frame` for an
explicit reset, and persist the canonical selection with `to_document()`.
`datumtrace.app.resolve_work_area` applies explicit selection or reset intent,
otherwise loads the configured file and requires matching image dimensions,
imaging signature and pose. A missing selection resolves to a bound full-frame
selection. An unbound or stale saved selection raises a structured diagnostic;
it is never replaced implicitly. `rasterize_work_area` returns the half-open
full-frame crop, selection mask, valid-remap mask, margin-filtered usable mask
and pixel counts. `boundary_contact` checks foreground samples against the
selection, image and remap safety bands. `datumtrace.app.analyze_pixels`
provides deterministic undistortion, Work Area masking, optional flat-field
correction, normalized Gaussian smoothing, exact auto-threshold selection,
foreground labels and original subpixel contour samples. It is a synthetic-safe
pixel operation; production capture verification, metric rings and verified
detection wiring are described below. `datumtrace.app.canonicalize_metric_rings`
projects those original full-frame samples through the calibrated homography,
checks the validated hull and strict containment, and returns one canonical
outer with every direct hole. It removes only adjacent exact duplicates and
the explicit closing point; it never simplifies or drops a measured vertex.

## Verified file detection

`datumtrace detect IMAGE --profile PROFILE` requires an explicit file-capture
session, UTC capture time and `--confirm-setup` attestation. It accepts a saved
`--work-area`, shorthand `--roi X Y W H`, or explicit `--full-frame`, plus
threshold, polarity and optional flat-field record. On success it writes a
canonical `rings.json`; optional `--overlay` and `--report` outputs use new
paths and do not load Qt. A failed operation emits structured diagnostics and
never publishes rings. `--settings` accepts a versioned partial settings file;
explicit detection flags override it, and settings file paths resolve relative
to that file. The implementation and tests use synthetic files and
do not establish physical validation.

```bash
datumtrace detect part.png --profile calibration.json \
  --capture-session fixed-setup-01 --captured-at 2026-12-06T09:30:00Z \
  --confirm-setup --work-area work_area.json -o rings.json \
  --overlay overlay.png --report report.json
```

## Baseline DXF serialization

`datumtrace.app.write_baseline_dxf` accepts a validated canonical rings
document. It writes one closed R2010 LWPOLYLINE per ring on `OUTER` and
`HOLES`, declares millimetre units, and translates the measured outer lower-left
to the origin once. It then audits and independently re-opens the in-memory
DXF, checking layers, entity inventory, closure and all original vertices
within 0.001 mm. This operation preserves every measured point and returns
bytes; it does not fit, simplify, or publish a file.

## Offline review-bound export

`datumtrace export RINGS` reads canonical rings without a camera or calibration
profile. The current baseline path requires fit-disabled settings and binds a
review digest to the rings and candidate hashes, reconstruction ID, settings
and expected hole count. Preview writes a report and optional overlay without
writing DXF. Publication requires the exact digest from that preview. Synthetic
or unverified rings also require `--allow-unverified` and a report. A verified
DXF is committed before its optional report; an independent report is committed
first and identifies the prospective DXF hash.

```bash
datumtrace export synthetic_rings.json --settings settings_input.json \
  --allow-unverified --expected-holes 0 --preview-only \
  --report preview.json --review-overlay review.png

datumtrace export synthetic_rings.json --settings settings_input.json \
  --allow-unverified --expected-holes 0 --reviewed REVIEW_SHA256 \
  --report export.json -o part.dxf
```
