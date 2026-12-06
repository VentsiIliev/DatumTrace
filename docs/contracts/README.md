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
