# DATUMTRACE | Architecture

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## Implementation rules (proposed)
Use src layout, Python 3.11, setuptools, opencv-contrib-python-headless (only one OpenCV distribution), NumPy, SciPy, scikit-image, Shapely, ezdxf; GUI extra PySide6; dev extra pytest, pytest-qt, Ruff, mypy. Pin tested versions after feasibility. `app` owns orchestration and public facade; UI and CLI call it. Shared immutable contracts live in `geometry/model.py` initially; move only through ADR. Array inputs are copied and write-protected at boundaries; frozen dataclass alone is insufficient. No camera access or Qt imports at module import time. Domain functions accept explicit settings and return results or typed diagnostics; no global mutable settings. No domain module calls UI. CI must run without camera, display or private assets.

## Revision 1.2 — work area amendment

Add `vision/roi.py` and `ui/work_area_editor.py`; immutable `WorkArea` in `geometry/model.py`; `app` owns commit, compatibility and invalidation; `project` owns atomic persistence. No Qt in ROI core. Full-frame calibration independent of selection. See `15-work-area.md` for responsibilities.

## Original plan reference

# 3. Architecture

architecture - 4 layers, 6 domain modules

The UI and the CLI are two front ends over one application layer, which calls independent domain modules. The geometry core is the project's centre: it holds the metric transform, simplification, fitting and validation, and it is tested without a camera, a window or a CAD program.

Qt appears only in the UI layer; domain modules never import it

One worker thread runs jobs; a job returns an immutable result object that the UI thread renders

Calibration, vision and export call OpenCV, scikit-image and ezdxf through small functions, so each can be replaced or mocked in tests
