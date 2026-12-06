# DATUMTRACE | Decisions

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.



## Revision 1.2 — work area amendment

D15 (accepted feature; proposed implementation defaults): manually selected work area in full undistorted pixel coordinates, rectangle/convex quadrilateral, crop plus mask, default 10 px boundary margin. Alternatives rejected for MVP: full-frame-only detection, automatic panel detection, four-point perspective warp. Rationale: exclude surrounding hardware without changing calibrated geometry. Revisit defaults if physical tests show excessive clipping or insufficient guard band. See `15-work-area.md`.

## Original plan reference

# 2. Key decisions

Every decision below is fixed for the build; the last column says what evidence would reopen it.

| ID | Decision | Choice | Alternatives rejected | Reason | Revisit if |
| --- | --- | --- | --- | --- | --- |
| D1 | Language and stack | Python 3.11, OpenCV 4.8+, NumPy, scikit-image, Shapely, ezdxf, pytest | C++ core | Fast to build, matches the portfolio goal, libraries cover every stage | Preview exceeds 1 s on 2 MP |
| D2 | GUI toolkit | PySide6 | PyQt6 | LGPL licence, same API; an existing PyQt6 contour editor can be ported with small changes | A needed widget exists only in PyQt6 |
| D3 | Illumination | Backlit silhouette on a diffuse LED panel | Front light, ring light | Highest contrast, no shadows, sharpest edge | Part is translucent or reflective |
| D4 | Plane scale | Two-shot: ChArUco board on the plane, then remove it and place the part, camera untouched | Board beside the part in one shot | The backlit panel is the plane, so the board cannot sit under the part | Pose drifts between shots, then add one fixed fiducial row beside the part |
| D5 | Intrinsics | ChArUco, 20-30 views, saved profile, reused until the lens or focus changes | Checkerboard only | ChArUco tolerates partial views and gives subpixel corners | RMS reprojection error above 0.5 px |
| D6 | Contour source | Subpixel iso-contour from the undistorted grayscale (scikit-image) | Pixel-level cv2.findContours | One pixel is about 0.1-0.2 mm for 100-300 mm parts, too coarse for the budget | Subpixel gains under 0.03 mm in the A/B test |
| D7 | Geometry output | Lines, arcs and circles with polyline fallback | Polyline only; splines | Clean CAD entities are the differentiator; fallback keeps correctness | Fit residual exceeds tolerance |
| D8 | Tolerance policy | One user tolerance in mm, default 0.10, applied to simplify and fit | Pixel-based tolerance | Metric units match CAD intent | None |
| D9 | Coordinate frame | Right-handed XY, Y up, origin at lower-left of the part bounding box, flip applied once | Image frame in the DXF | Avoids mirrored output, the most common bug in this task | None |
| D10 | DXF version | R2010, $INSUNITS = 4, layers OUTER and HOLES | R12, R2018 | Opens in every common CAD tool | A target CAD rejects it |
| D11 | Concurrency | One worker thread plus a job queue with cancellation, results returned as immutable objects | Multiprocessing | Heavy steps are NumPy/OpenCV calls that release the GIL; simpler | Preview exceeds 1 s |
| D12 | Persistence | Project folder: manifest.json, source image, calibration.json, geometry.json, settings.json, schema version | SQLite | Human-readable, diffable, portfolio-friendly | Projects exceed 100 files |
| D13 | Independence | No employer code, images or calibration procedures; only public algorithms | Reuse of internal tools | Confidentiality and a clean portfolio | None |
| D14 | Licence | MIT | GPL | Maximum visibility | A dependency requires otherwise |
