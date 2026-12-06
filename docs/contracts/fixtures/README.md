# Contract walkthroughs and golden files

All data in this directory is synthetic test material. The camera controls, ChArUco fit and reference result are fabricated to exercise the `verified_capture` branch in isolation. They do not establish G1, G2, calibrated coverage, accuracy or a production-verified capture. `part.png` is a generated 64 × 64 grayscale image. `rings.json` and the candidate are outputs of a contract test double, so their geometry is a boundary checkpoint for tests, not the output of the future detector.

The [fixture inventory](expected.json) records the exact SHA-256 of every JSON or PNG fixture and names its entry schema. JSON fixtures are canonical one-line UTF-8. To read one interactively, run `python3 -m json.tool PATH`. Keep the committed bytes intact.

## 1. Verified capture to measured rings

**Given** the fixture image, [profile](calibration.json) and a capture attested for its verified session at 09:31 UTC, resolve [partial settings](settings_input.json) and [full-frame Work Area](work_area.json). The [project manifest](manifest.json) is a second way to load the same record; it pairs the source with [capture.json](capture.json). Its null Work Area path intentionally denotes explicit full-frame processing after resolution.

**When** a test adapter runs production detection against these matching snapshots and injects the known measured ring at the detector boundary, **then** the handoff equals [rings.json](rings.json), exit is 0 and no DXF is written. Assert original image hash, verification digest, binding to the same pose and session, and correct effective Work Area digest. Mutate the capture's session while keeping the verification data intact. The document still meets the basic schema but an archived handoff must fail ARTIFACT_MISMATCH. Mutate live setup without updating issuing evidence and production detection must fail its compatibility check. Keep those two test cases distinct.

Future command shape, exercised with a contract test double once the application exists:

```bash
datumtrace detect part.png --profile calibration.json --settings settings_input.json \
  --capture-session fixture-session --captured-at 2026-12-06T09:31:00Z \
  --confirm-setup --work-area work_area.json -o new-rings.json
```

## 2. Archived rings to reviewed DXF

**Given** [archived measured rings](rings.json) and the resolved settings, no camera or live calibration is consulted. **When** reconstruction yields the [closed 27 mm square candidate](candidate.json), preview returns the [review subject](review_subject.json) and digest in the [preview report](preview.report.json). Validate the digest even if the commands run in separate processes.

After inspecting the preview, copy the exact `review_sha256` into `--reviewed`. The app recomputes it before export. With the same settings, a passing DXF audit eventually gives exit 0. Exercise the audit stage with a test double until M3 supplies the actual writer. Change the tolerance to 0.15 without re-reviewing and assert REVIEW_MISMATCH, exit 4, prior DXF unchanged. This check is required even if the tighter or looser settings happened to produce identical vertices.

```bash
datumtrace export rings.json --settings settings_input.json --expected-holes 0 \
  --preview-only --report new-preview.json --review-overlay review.png

datumtrace export rings.json --settings settings_input.json --expected-holes 0 \
  --reviewed REVIEW_SHA256_FROM_NEW_PREVIEW -o part.dxf
```

The [independent synthetic rings](synthetic_rings.json) have different provenance and therefore a different review digest. They additionally require `--allow-unverified` and a report destination at publication. Using the verified fixture digest for them does not authorize an export. Explicit opt-in never bypasses malformed archived evidence, topology or geometry checks.

## 3. Stale Work Area blocks measured output

**Given** the same source and verification but [a saved selection with an old pose](stale_work_area.json), the selected document remains structurally valid and its imaging signature still matches. **When** detection tries to use it, **then** return STALE_WORK_AREA and exit 3, with no new rings or DXF. Optionally publish a diagnostic report of the shape in [stale_work_area.report.json](stale_work_area.report.json). The source, saved selection and any earlier output remain intact. Explicit full-frame selection can run a new operation after the other setup checks pass.

```bash
datumtrace detect part.png --profile calibration.json --settings settings_input.json \
  --capture-session fixture-session --captured-at 2026-12-06T09:31:00Z \
  --confirm-setup --work-area stale_work_area.json --report failure.json -o new-rings.json
```

## Additional schema examples

[Flat-field metadata](flat_field.json) identifies the generated [empty panel image](empty_panel.png) and the fixture capture setup. Its existence does not enable correction for the main rings fixture. [Qualification protocol](protocol.json) shows the shape of the three-part, 90-capture plan and bracket records. Its image hashes are placeholders. It is a schema fixture, not a runnable qualification dataset or a physical result. A runnable measurement dataset belongs to P1.

## Run the available checks

From the repository root with Python 3.11+ and local `pytest` and `jsonschema` installed:

```bash
python -m pytest -q docs/contracts/test_contracts.py
```

These checks validate schemas, fixture bytes, stored hashes, diagnostic consistency and representative archive/review identity rules. The command snippets are future application-level scenarios. Running the conformance suite neither runs them nor generates a real DXF or physical measurement.
