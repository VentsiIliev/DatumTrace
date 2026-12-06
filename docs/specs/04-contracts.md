# DATUMTRACE | Contracts

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## Normative interface additions (proposed)
Public application operations: `calibrate_intrinsics(images, board) -> CalibrationProfile`, `calibrate_plane(frame, profile) -> CalibrationProfile`, `verify_reference(frame, profile, length_mm) -> CalibrationProfile`, `detect(frame, profile, settings) -> DetectionResult`, `reconstruct(rings, settings) -> GeometryResult`, `export_dxf(geometry, path, overwrite=False) -> ExportResult`. Exact Python type names may be refined in a contract-only PR before consumers are built. DetectionResult includes metric rings, diagnostics, overlay and provenance. All coordinates float64; image arrays uint8 grayscale; WorkArea follows the revision 1.2 contract below. Convert row/column contour output to x/y and add ROI offset once. Rings contain at least three distinct finite vertices; implicit closure (no duplicated terminal vertex), closed=true, unique nonnegative integer id, parent null only at depth zero; parent is smallest containing ring. Roles follow depth parity. Normalize winding and rotate to lexicographically smallest point; sort rings by depth then canonical coordinates, assign stable ids. Reject touching or crossing boundaries. JSON UTF-8, sorted keys, compact separators, LF terminal newline, no NaN/Inf; preserve full float precision; normalize negative zero. Hash original bytes with SHA-256. Geometry JSON excludes timestamps, machine paths and timings. Reject unsupported schema versions and unknown required enum values; never silently migrate. Profile has explicit intrinsics/plane/verification statuses; incomplete profiles may be persisted but never qualify for metric export. Store measured board dimensions, camera controls, valid hull, residuals, session verification and capture provenance. Existing illustrative JSON values are not valid fixtures. Stage 3 accepts independently supplied metric fixtures, but production output must distinguish synthetic/unverified provenance from verified capture. No fake valid calibration.

## Revision 1.2 — work area amendment

Replace rectangular-only ROI contract with immutable WorkArea from `15-work-area.md`: schema 1, image size, full undistorted pixel vertices, selection mode, margin, imaging signature and enabled flag. `detect(frame, profile, settings, *, work_area=None)` receives resolved immutable selection. `settings.work_area_path` replaces `roi` in new writers; legacy rectangle import only as specified. `rings.json` and reports carry effective selection and hash. Crop offsets restored once; stage 3 never applies ROI.

## Original plan reference

# 4. Interfaces and data contracts

All data crossing a module boundary is an immutable typed object (frozen dataclass), so workers can return results to the UI thread without sharing state.

Repository layout

```
datumtrace/
  pyproject.toml, README.md, LICENSE
  docs/            design notes, figures, results
  data/            sample photos, calibration profile, reference_measurements.csv
  src/datumtrace/
    app/           controller.py, jobs.py, events.py
    ui/            main_window.py, workspace.py, wizard.py, export_dialog.py, theme.py
    capture/       sources.py (CameraSource, FileSource)
    calibration/   intrinsics.py, plane.py, quality.py
    vision/        undistort.py, segment.py, contours.py
    geometry/      model.py, simplify.py, fit.py, validate.py, transform.py
    export/        dxf.py
    project/       storage.py, schema.py
    report/        overlay.py, accuracy.py
    cli.py
  tests/           unit, fixtures, roundtrip, ui smoke
```

Core data objects

| Object | Fields | Produced by | Consumed by |
| --- | --- | --- | --- |
| Frame | image (H x W uint8), source_id, width, height, timestamp | capture | calibration, vision |
| CalibrationProfile | K (3x3), dist (5), image_size, rms_px, H (3x3, image to mm), plane_residuals_mm, board_spec, created_at | calibration | vision, geometry |
| Mask | binary image, threshold, polarity, roi | vision.segment | vision.contours |
| Ring | points_px (N x 2, subpixel), role (outer or hole), parent_id, closed | vision.contours | geometry |
| MetricRing | points_mm (N x 2), role, parent_id, area_mm2, perimeter_mm | geometry.transform | simplify, fit, validate |
| Primitive | kind (line, arc, circle, polyline), params, max_residual_mm, source_ring_id | geometry.fit | export |
| GeometryResult | rings, primitives, warnings, stats (vertex count before and after, max deviation) | geometry | ui, export, report |
| ExportResult | path, units, bounds_mm, entity_counts, audit_ok | export | ui, cli |
| Settings | threshold, polarity, roi, min_area_mm2, tolerance_mm, fit_enabled, corner_angle_deg, origin_mode | ui, cli | all stages |

Dependency rule. geometry, calibration and export never import Qt. ui imports app only. app calls the other packages through small functions that take and return the objects above.

Coordinate frames

| Frame | Origin and axes | Used for |
| --- | --- | --- |
| Image frame | Top-left, x right, y down, pixels (subpixel floats) | overlays, mask |
| Undistorted image frame | Same, after remap with K and dist | contour extraction |
| Plane frame | Board origin, x right, y up, millimetres, from H | metric geometry |
| CAD frame | Part bounding box lower-left, x right, y up, millimetres | DXF output |

Transforms: undistortion once at the start; image to plane by H; plane to CAD by one translation. The y flip lives only in H construction (board model has y up); no other module flips axes. Scale is never applied twice after rectification.

calibration.json (schema version 1)

```
{
  "schema": 1,
  "camera": {"id": "cam0", "width": 2592, "height": 1944, "focus_locked": true},
  "intrinsics": {"K": [[0,0,0],[0,0,0],[0,0,1]], "dist": [0,0,0,0,0], "rms_px": 0.0, "views": 25},
  "plane": {"H": [[1,0,0],[0,1,0],[0,0,1]], "board": {"squares_x": 12, "squares_y": 9, "square_mm": 20.0, "marker_mm": 15.0, "dictionary": "DICT_5X5_100"}, "verification_mm": {"reference": 0.0, "measured": 0.0}},
  "created_at": "2026-12-05T00:00:00Z"
}
```

Values shown are placeholders for the schema; real numbers come from the M1 spike. The profile is invalid if the image size differs from the capture size, or if the plane verification error exceeds 0.3 mm.

DXF contract

$INSUNITS = 4 (mm), R2010, modelspace only

Layers: OUTER (closed outer boundary), HOLES (closed inner boundaries), optional DEBUG (not written by default)

Entities: LINE, ARC, CIRCLE or closed LWPOLYLINE; no open boundaries

Origin: lower-left of the bounding box unless origin_mode says centroid

Written to a temporary file, audited with ezdxf, reopened, bounds and ring count compared, then renamed

Existing file requires explicit overwrite
