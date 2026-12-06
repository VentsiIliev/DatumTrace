# DATUMTRACE | Risks

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.



## Revision 1.2 — work area amendment

R11: clipping or artificial ROI edges corrupt geometry; mitigate with boundary contact checks before filtering, explicit blocking diagnostics, and manual confirmation of whole part. R12: stale work area or offset error causes inaccurate CAD; mitigate signature checks, full-frame H and T30/T33/T36. R13: outside pixels contaminate thresholds; mitigate normalized masked smoothing and T29/T37.

## Original plan reference

# 12. Risks and mitigations

| ID | Risk | Likelihood | Impact | Early signal | Mitigation | Owner milestone |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | Accuracy worse than 0.5 mm | Medium | High | G1 errors above 0.5 mm | Fix rig first, tighten board scale, correct edge bias, reduce field of view, state measured numbers | M1, M5 |
| R2 | Parallax from thick parts | Medium | High | Error grows with radius and thickness | Thickness limit in the README, centred placement, thickness test | M5 |
| R3 | Backlight non-uniformity shifts the threshold across the field | Medium | Medium | Gradient in empty-panel image | Flat-field division, uniform panel, mask check | M0, M2 |
| R4 | Camera or panel moves between the board shot and the part shot | Medium | High | Verification length drifts | Rigid mount, fixed marker drift check, verify at session start and end | M1, M6 |
| R5 | Arc fitting unstable on noisy contours | Medium | Medium | Many fallback spans | Corner-split spans, minimum span angle, robust refinement, polyline fallback | M4 |
| R6 | Y-axis or origin errors give mirrored DXF | Low | High | T2 fails | One flip location, asymmetric L-shaped test | M2 |
| R7 | DXF opens differently in other CAD tools | Low | Medium | Different bounds on reopen | R2010, test FreeCAD plus one more viewer | M3 |
| R8 | GUI work expands past 6 hours | High | Medium | Wizard not done after session 7 | App layer already tested, wizard reduced to a guided checklist with the same functions | M6 |
| R9 | Confidential material enters the repo | Low | High | Any file from work | Only independently made parts, images and code; review before publishing | All |
| R10 | Optional dependencies change (OpenCV ChArUco API) | Low | Low | CI failure | Pin versions after the spike, lock file in the repo | M0 |

Stop rules. If gate G1 fails twice, narrow the project to calibration and measurement with a smaller part size range. If GUI time exceeds 8 hours, ship the viewer with the workspace and export dialog and describe the wizard as a CLI procedure.
