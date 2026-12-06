# DATUMTRACE | Delivery

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## Revision 1.2 — implementation baseline (proposed)
The original plan dated 5 December 2026 is preserved below as source material. The normative amendments in this file and the implementation rules at the end of each specification override conflicting original text. Product name DATUMTRACE; Python package and CLI `datumtrace`; Linux/PyCharm; USB webcam; existing LED panel; portfolio and potential commercial use; repository `VentsiIliev/DatumTrace`. Repository creation is confirmed; starter package prepared but remote write rejected (403). No physical or algorithm acceptance gates passed. The 29-hour estimate is historical, not a commitment. Proposed decisions require owner review; agents must not silently expand scope.

## Proposed scope resolution
MVP: LINE, ARC, CIRCLE, closed LWPOLYLINE, including bulges. Splines and regularization level 2 are extension tasks, not release blockers. Default CAD and CAM targets both disable splines in MVP; requesting on/auto is rejected until extension is enabled. T13 and T14 are deferred; T6 uses free-form polyline fallback; A8 free-form fixtures require valid fallback in MVP. Existing numerical accuracy targets are retained. The 12×9 board spans only 240×180 mm; do not claim a validated 300 mm field using this board alone. A larger measured board or reduced part envelope must be approved and verified. Do not extrapolate beyond validated region. Physical feasibility takes precedence over schedule.


## Revision 1.2 — work area amendment

Revision 1.2 adds manual Work Area Selection to the MVP. Stage 2 now runs full-resolution undistortion → work area crop/mask → flat-field and threshold → contours → metric rings. A9 and T29–T38 added. Read `15-work-area.md` as the controlling ROI contract; historical stage hours remain provisional. Stage 3 remains independent.

## Original plan reference

# DatumTrace Engineering Plan

Dec 5, 2026 · @Ventsi

DatumTrace turns a calibrated backlit photo of a flat 100-300 mm part into a validated millimetre DXF, and this plan fixes the decisions, interfaces, UI and build order for about 29 hours of work.

# Delivery stages

The project is built and tested as three stages that hand each other a file, so each stage can be finished, verified and shown on its own.

delivery stages - 3 stages, 2 handoff files

| Stage | Question it answers | Scope | Milestones and hours | Handoff out | CLI | Done when |
| --- | --- | --- | --- | --- | --- | --- |
| 1 Calibration | Where is the metric plane? | ChArUco intrinsics, plane homography, reference-length check, calibration wizard | M0 (2), calibration part of M1 (2.5), wizard from M6 (1.5) = 6 h | calibration.json | calibrate, verify | Gate G1: RMS at most 0.5 px, hold-out at most 0.1 mm RMS, verification length error at most 0.3 mm |
| 2 Image processing | Where is the part, in mm? | Undistort, flatten, threshold, subpixel contours, hierarchy, metric transform, checks, overlay, workspace UI | Part-photo spike of M1 (1.5), M2 (4), capture and accuracy half of M5 (2), workspace and job queue from M6 (3.5) = 11 h | rings.json, overlay.png | detect | Gate G2: A1 and A2 evaluated on measured data |
| 3 Contour to DXF | Which CAD entities describe it? | Corner split, line and arc fitting, polyline fallback, validation, DXF write and audit, export dialog | M3 (3), M4 (4), fit and round-trip half of M5 (1), export dialog from M6 (1) = 9 h | part.dxf, report.json | export | A3 and A4 met |
| Cross-cutting | Can others reproduce it? | README, demo recording, case study | M7 (3) = 3 h | Public repo | run (stages 2 and 3 chained) | A new user reproduces a sample result |

The four lines add up to 6 + 11 + 9 + 3 = 29 hours, the same total as section 11.

Handoff files. Stage 2 writes rings.json and stage 3 reads it, so stage 3 never needs a camera, an image or a calibration profile. The schema below is a placeholder shape; the real numbers come from stage 2.

```
{
  "schema": 1,
  "frame": "plane_mm",
  "inputs": {"image_sha256": "...", "profile_sha256": "...", "settings": {}},
  "rings": [
    {"id": 0, "role": "outer", "parent": null, "closed": true, "points_mm": [[0.0, 0.0], [160.0, 0.0]]},
    {"id": 1, "role": "hole", "parent": 0, "closed": true, "points_mm": [[40.0, 60.0]]}
  ],
  "stats": {"outer": 1, "holes": 3}
}
```

Why split this way

Each stage is tested against saved output of the previous one, so a failure points to one stage

Stage 3 can be developed from synthetic rings.json files in parallel with stage 2, which removes it from the camera critical path

Each stage is a portfolio piece: calibration with hold-out validation, a vision pipeline with measured accuracy, and a CAD conversion with a round-trip check

Stage 2 can use a nominal scale until stage 1 produces a real profile, and reports in mm only after the profile exists
