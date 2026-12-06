# DATUMTRACE | Scope

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.



## Revision 1.2 — work area amendment

Add ROI-001–ROI-015 and A9 from `15-work-area.md` to required MVP scope. Manual rectangle and four-point convex quadrilateral, persistent selection, safety boundary and shared GUI/CLI path are required. Arbitrary polygons and automatic panel detection are deferred.

## Original plan reference

# 1. Scope and success criteria

The project is a finished showcase of machine-vision engineering: calibration, metric geometry, CAD export and a measured accuracy figure, built independently of any employer or customer asset.

In scope

One flat, opaque part per image on a known plane, backlit, 100-300 mm in the longest dimension

Fixed camera module on a rigid mount, LED backlight panel, ChArUco board for calibration

Outer boundary plus internal holes, exported as a millimetre DXF

Full desktop app (PySide6): main workspace, calibration wizard, export dialog

Headless CLI over the same core, used for tests and batch runs

Measured accuracy report on at least three physical reference parts

Out of scope

Thick-part parallax correction, 3D reconstruction, multiple parts per image

Industrial camera SDKs, PLC or robot control, cloud or licensing features

Metrology-grade claims: results are reported for the tested setup only

Acceptance criteria

| ID | Criterion | Target | Evidence |
| --- | --- | --- | --- |
| A1 | Hole and outer dimensions vs caliper, 10 repeats at 3 positions | max abs error at most 0.5 mm; mean abs error at most 0.25 mm (provisional) | accuracy table in the README |
| A2 | Topology preserved | 0 lost holes, 0 merged parts on 3 reference parts | pytest + manual review |
| A3 | DXF validity | units mm, layers OUTER/HOLES, audit clean, reopens in FreeCAD with bounds within 0.05 mm of the model | round-trip test |
| A4 | Entity reduction | LINE/ARC/CIRCLE output has at most 5% of the polyline vertex count at 0.1 mm tolerance | benchmark script |
| A5 | Responsiveness | preview of a 2 MP image under 1 s, UI never blocks | timing on the dev machine, median and p95 |
| A6 | Reproducibility | same image + same settings gives byte-identical geometry JSON | determinism test |

The A1 targets are design goals set before any measurement. The M1 spike replaces them with measured values; the README reports the measured values only.
