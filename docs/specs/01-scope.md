# Product scope

Revision 1.3

## MVP

- One flat, opaque, backlit part per image. The topology is one material outer boundary and zero or more direct holes. The released size, placement and thickness limits come from qualification on the actual rig.
- Fixed USB camera and diffuse LED panel, ChArUco calibration and independent verification per capture session.
- Linux desktop workspace, calibration wizard, Work Area editor and export dialog. The headless CLI shares the application facade and supports independently invoking the three stages.
- Millimetre DXF, measured reports, reproducible samples and physical evidence on at least three reference parts. The thickness stress specimen is part of the evidence. It is eligible for A1 only if the qualification protocol declares it within the supported envelope before evaluating it.
- ROI-001–ROI-015 and A9 are required. See [Work Area Selection](15-work-area.md).

Deferred: multi-part selection, disconnected material islands, thick-part parallax correction, stitching, 3D, batch UI, automatic panel detection, polygon or perspective-warp ROI, splines, level 2 regularization, industrial SDKs, PLC and robot integration, kerf compensation, cloud and licensing features. Offline CLI invocations may be scripted. Accuracy claims apply only to the tested setup and envelope.

## Acceptance

| ID | Criterion |
| --- | --- |
| A1 | Over all predeclared eligible capture-feature observations, maximum absolute error ≤ 0.50 mm and mean absolute error ≤ 0.25 mm. Report per-part and per-feature statistics as well. Stage 2 measured geometry is the gate input. Stage 3 measurement changes are reported separately. Missing or blocked eligible captures fail the gate. |
| A2 | Complete expected topology on every predeclared eligible capture. Zero lost holes and zero accepted merged parts in those fixtures, with a recorded comparison to the expected inventory. |
| A3 | R2010 DXF, millimetres, correct layers, clean audit and topology-preserving re-read. Manual FreeCAD import agrees with model bounds within 0.05 mm. |
| A4 | On the designated P1 and P2 compression fixtures, output segment count ≤ 5% of the fixed, original Stage 2 vertex count per fixture at 0.10 mm tolerance. See [Reconstruction](07-reconstruction.md). |
| A5 | Warm 2 MP preview end-to-end p95 < 1.0 s on the named development machine. Record median, p95 and cold timings. GUI responsiveness uses the separate event-loop check in [Verification](11-verification.md). |
| A6 | Equivalent image bytes, calibration and session evidence, effective detection settings and algorithm identity yield byte-identical canonical `rings.json` in the same pinned runtime. |
| A7 | Final sampled two-way deviation from the original measured ring ≤ effective tolerance + 0.02 mm, topology preserved and closure valid. |
| A8 | Designated CAD fixtures produce the expected fitted entities or a valid, flagged fallback where the fixture expects one. |
| A9 | Work Area isolation, offset, compatibility, clipping, persistence and GUI/CLI parity meet [Work Area Selection](15-work-area.md). |

[Verification](11-verification.md) maps the acceptance criteria to procedures, tests and gate outcomes.
