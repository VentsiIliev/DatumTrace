# DatumTrace delivery baseline

Revision 1.3 · Approved planning baseline · 6 December 2026

The companion Markdown specifications are normative. The engineering plan in Word summarizes this baseline. Revision 1.2 and its wireframes are historical references. Build starts at M0a as described in the [roadmap](12-roadmap.md). The [P0 contract package](../contracts/README.md) is normative for wire formats, facade signatures and diagnostic behavior.

DatumTrace converts a calibrated backlit photograph of one flat, opaque part into millimetre DXF. It preserves the original image, the measured plane rings and the provenance of any fitted output. The MVP uses a fixed USB camera, an LED backlight and a ChArUco board. The CLI and PySide6 desktop app share the same application facade. Manual Work Area Selection is required.

| Stage | Handoff and completion |
| --- | --- |
| 1 · Calibration | A versioned profile with independently verified intrinsics and plane mapping. G1 requires the calibration and reference checks in [Calibration](05-calibration.md). |
| 2 · Detection | Canonical `rings.json` and an optional full-size overlay. G2 evaluates A1 and A2 on predeclared physical fixtures. The measured envelope is determined with the current rig. |
| 3 · Reconstruction | Audited DXF and optional run report. This stage accepts saved rings offline. Its geometry and interchange checks are A3, A4, A7 and A8. |
| Desktop and release | A5, A6 and A9, the physical evidence and reproducible samples in [Release deliverables](14-delivery.md). |

The supported envelope is the intersection of the selected Work Area, the valid undistortion support and the validated plane hull, subject to the Work Area boundary margin. With the current 12 × 9 board of 20 mm squares, qualify the actual footprint and supported thickness through physical tests. The board footprint is 240 × 180 mm and its observed corner hull is smaller. A 300 mm part remains a future target that requires a separately validated larger setup. Do not extrapolate the hull.

A supported-envelope A1 or A2 failure blocks a validated MVP release. The owner may publish a clearly labeled experimental portfolio demonstration with the measurements and limitations. A1 thresholds stay fixed across the spike, qualification and reporting. Synthetic evidence supports implementation and demonstrations. G1 and G2 require owner-reviewed physical evidence.

MVP DXF output is R2010 LINE, ARC, CIRCLE and closed LWPOLYLINE with bulges. Splines and regularization level 2 are deferred. The old 29-hour estimate is historical. Re-estimate after G1 and the feasibility spike.
