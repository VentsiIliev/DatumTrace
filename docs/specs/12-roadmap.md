# DATUMTRACE | Roadmap

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## Implementation tickets (proposed sequencing)
M0a foundation: package/install/CLI version/CI, dependency boundaries, specs and ADRs. M0b diagnostics: mockable capture source, image import, histogram/uniformity, physical inventory and rig checks. M1a calibration intrinsics and synthetic tests; M1b plane mapping and independent verification; G1 physical owner sign-off. M2a image pipeline and canonical rings JSON; M2b transform/topology/overlay and detect CLI; G2 physical evidence. M3 basic validated polyline DXF and atomic audit, stage 3 can start from synthetic rings before M2. M4 fitting and bulges, closure and deviation tests. M5 physical and comparison reports; M6 GUI facade/job queue and screens; M7 release docs and samples. Each ticket requires input/output contract, tests (including negative paths), changes limited to affected modules, reproducible commands, and evidence. Owner performs hardware checks and approves scope changes; agent must report blocked gates rather than invent results. Historical 29 h estimate excludes expanded spec/agent QA and optional splines; re-estimate after M1. No claim that current repository is initialized remotely.

## Revision 1.2 — work area amendment

Add M2r before M2a (core ROI model/processing/CLI), and M6r after job/revision infrastructure (editor/persistence/state). M0b diagnostics includes raw draft; M5/M7 include physical ROI checks and demo. See `15-work-area.md` for deliverables and dependencies. Re-estimate 29-hour baseline after feasibility; no new duration committed.

## Original plan reference

# 11. Work breakdown

The build totals 29 hours in eight milestones. The milestones are grouped into the three delivery stages at the top of this plan. Gate G1 ends stage 1 and checks the calibration; gate G2 ends stage 2 and decides what the README may claim about accuracy. The physical captures of M5 are split: the accuracy half runs in stage 2, the fit and round-trip half in stage 3.

| Milestone | Tasks | Deliverable | Hours | Exit criterion |
| --- | --- | --- | --- | --- |
| M0 Setup | Repo and pyproject, CI with pytest; build reference parts P1-P3; caliper measurements into reference_measurements.csv; fix camera, panel and board on the mount; lock camera settings | Repo skeleton, 3 measured parts, stable rig | 2 | Empty-panel histogram uniform within 10%; 3 sharp part photos |
| M1 Feasibility spike | Intrinsic calibration script (25 views); plane homography from one board image; script from photo to hole and outer dimensions in mm; first comparison with calipers | calibration.json, spike notebook, first error table | 4 | Gate G1: RMS at most 0.5 px, hold-out at most 0.1 mm RMS, verification length error at most 0.3 mm; the part-dimension check of the spike opens stage 2, and errors above 0.5 mm there mean the rig is fixed before M2 |
| M2 Vision and geometry core | undistort, segment, subpixel contours, hierarchy, metric transform, normalise, simplify, validate; data classes; tests T1-T4, T7, T9 | Core library with tests | 4 | Reference parts give correct ring counts and bounds in tests |
| M3 DXF export and CLI | dxf.py, atomic write, audit and reopen; CLI run, calibrate, verify; settings and report JSON; tests T8, T10 | datumtrace run produces a DXF that opens in FreeCAD | 3 | A3 met; exit codes implemented |
| M4 Fitting | corner detection, line and arc fitting, whole-ring circles, polyline fallback, entity statistics; tests T5, T6 | LINE/ARC/CIRCLE output with before and after counts | 4 | A4 met on P1 and P2; fallback flagged correctly |
| M5 Physical validation | 90 captures, accuracy command, pixel vs subpixel and fit on vs off comparison, thickness test, failure fixtures | results.md, error plots, failure screenshots | 3 | Gate G2: A1 and A2 evaluated and reported with measured numbers |
| M6 Desktop app | Main workspace, background job queue, overlays and mask toggles, calibration wizard, export dialog, stale-state handling, theme; tests T11, T12 | datumtrace gui runs the full workflow | 6 | A5 met; export blocked on invalid state; wizard saves a valid profile |
| M7 Documentation and demo | README with results, architecture figure, 60-90 s demo recording, sample DXFs, case study, limitations | Public-ready repo | 3 | A new user reproduces the sample result from the README |

Suggested sessions

| Session | Stage | Hours | Work |
| --- | --- | --- | --- |
| 1 | 1 Calibration | 3 | M0 rig and reference parts, start intrinsic calibration |
| 2 | 1 Calibration | 3 | Finish intrinsics, plane mapping, verification length, wizard; decide gate G1 |
| 3 | 2 Image processing | 4 | Part-photo spike, undistort, threshold, subpixel contours, hierarchy |
| 4 | 2 Image processing | 4 | Metric transform, checks, overlay, detect command; tests T1-T4, T7, T9 |
| 5 | 2 Image processing | 3 | 90 captures, accuracy analysis, workspace and job queue; decide gate G2 |
| 6 | 3 Contour to DXF | 4 | Corner split, line and arc fitting, polyline fallback; tests T5, T6 |
| 7 | 3 Contour to DXF | 5 | DXF write and audit, export command, FreeCAD round trip, fit comparison, export dialog |
| 8 | Cross-cutting | 3 | README, demo recording, case study (M7) |

Session hours add up to 29, the same as the stage totals in the overview at the top.

Scope control. Anything not named in a milestone goes to the "later" list in the README: splines, batch mode, stitching, kerf offset, robot path export, ROS2 output. If M1 fails the gate twice, the plan is reduced to calibration and measurement only, with the DXF stage kept as the final output.
