# DATUMTRACE | Delivery

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.



## Revision 1.2 — work area amendment

Include a sample `work_area.json`, reproducible CLI example, selection and clipping failure screenshots, and measured processed-pixel counts; document that fully excluded parts cannot be detected and full-frame undistortion remains possible.

## Original plan reference

# 13. Portfolio deliverables

The repository is the proof of competence in camera calibration, machine vision and CAD geometry, so each deliverable answers one question a reviewer would ask.

| Deliverable | Question it answers | Content |
| --- | --- | --- |
| README | What is this and does it work? | One-line summary, before and after image, pipeline figure, accuracy table with measured numbers, three-command quickstart, limitations |
| Accuracy report (docs/results.md) | How accurate is it and how do you know? | Setup photo, protocol, per-feature error table, outer and hole bias, thickness test, failure cases |
| Architecture note (docs/architecture.md) | Is it well engineered? | The layer diagram, dependency rule, data objects, decision table from section 2 |
| Sample data | Can I reproduce it? | 3 reference part photos, calibration profile, expected DXF and report |
| Demo video, 60-90 s | What does it look like in use? | Part under the camera, capture, overlay, CAD preview, export, open in FreeCAD, measure one dimension |
| Case study page | What was hard? | The error budget, the parallax finding, the fit-versus-polyline result with entity counts |
| Tests and CI badge | Is it maintained? | T1-T12 in GitHub Actions, pinned dependencies |

Positioning lines for the profile and README

Machine-vision pipeline from calibrated camera to metric CAD geometry, with measured accuracy

Camera intrinsic and plane calibration with ChArUco, hold-out validation and error budget

Python, OpenCV, NumPy, Shapely, ezdxf, PySide6, pytest

Publishing checklist

☐ Every image, part and line of code is independently created

☐ README numbers copied from results.md, not from memory

☐ Limitations section lists thickness, plane, backlight and part size limits

☐ Licence file and pinned requirements present

☐ Demo video shows an independent CAD tool measuring the exported file

☐ The name DatumTrace is checked for trademark conflicts, or replaced with a neutral name
