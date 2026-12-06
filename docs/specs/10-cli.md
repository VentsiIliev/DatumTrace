# DATUMTRACE | Cli

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## CLI and storage amendments (proposed)
Exit 0 means successful requested operation (not only DXF); 2 input/argument errors; 3 invalid/stale calibration; 4 geometry/quality failure; 5 export/audit/I/O failure. argparse or equivalent, stderr diagnostics, no GUI imports for headless commands. Add `diagnostics` command (device, output directory) in M0/M1; `--target cad|cam`, `--polyline-mode bulge|entities`, `--regularize 0|1` on export/run; spline options reserved for extension. CLI flags override supplied settings file, then defaults; reject invalid ranges, threshold outside 0–255, nonpositive tolerance, negative area, ROI outside bounds. `--overwrite` required for existing DXF; write temp in destination directory, audit/reopen/check chain and bounds, publish atomically; preserve existing file on failure. Project manifest references relative paths only; reject traversal; write JSON atomically; preserve original imported bytes (source filename/extension recorded); project folder is canonical, .dtrace packaging deferred. `report.json` includes diagnostic codes/severity, provenance, source/effective settings, hashes, stage timing, ring/primitive counts, maximum and RMS deviation, bounds, audit, thickness when known. Do not claim deterministic report bytes if path/timing differs.

## Revision 1.2 — work area amendment

Canonical `work_area.json` referenced by manifest/settings.work_area_path. `detect` and `run` accept mutually exclusive `--work-area FILE`, `--roi X Y W H`, `--full-frame`, plus `--roi-margin PX`. Explicit CLI overrides stored selection; stage 3 does not accept these flags. Persist provenance and hash; exit codes 2/3/4 as defined in `15-work-area.md`. New writers omit legacy roi.

## Original plan reference

# 9. CLI and configuration

The CLI is the first interface built and the one the tests use; the GUI calls the same app-layer functions.

| Command | Purpose | Key options |
| --- | --- | --- |
| datumtrace calibrate intrinsics | Compute K and distortion from a folder of board images | --images DIR, --board board.json, -o calibration.json |
| datumtrace calibrate plane | Add the plane homography from one board image | --image FILE, --profile calibration.json |
| datumtrace verify | Measure an independent reference length and store the residual | --image FILE, --length MM, --profile calibration.json |
| datumtrace run | Stages 2 and 3 chained: image to DXF | IMAGE, --profile, -o part.dxf, --tolerance 0.10, --threshold auto or N, --polarity dark or light, --min-area 5, --fit or --no-fit, --origin lower-left or centroid, --overlay PNG, --report JSON, --overwrite |
| datumtrace detect | Stage 2: image to rings.json and overlay | IMAGE, --profile, --threshold auto or N, --polarity dark or light, --min-area 5, --roi, --overlay PNG, -o rings.json |
| datumtrace export | Stage 3: rings.json to DXF | RINGS, -o part.dxf, --tolerance 0.10, --fit or --no-fit, --origin lower-left or centroid, --report JSON, --overwrite |
| datumtrace accuracy | Compare repeated runs with caliper values | --runs DIR, --reference reference_measurements.csv, -o results.md |
| datumtrace gui | Open the desktop app | --project DIR |

Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success, DXF written and audited |
| 2 | Invalid arguments or missing file |
| 3 | Calibration invalid or stale |
| 4 | Geometry failed validation (details in the report) |
| 5 | Export or audit failed |

settings.json (schema version 1)

```
{
  "schema": 1,
  "threshold": "auto",
  "polarity": "dark_on_light",
  "roi": null,
  "min_area_mm2": 5.0,
  "tolerance_mm": 0.10,
  "fit_enabled": true,
  "corner_angle_deg": 25.0,
  "origin_mode": "lower_left",
  "flatten": false
}
```

Run report (report.json). Contains input hash, profile hash, settings, stage timings, ring counts, vertex count before and after fitting, entity counts, max and RMS deviation, warnings, the DXF path and the audit result. The same input, profile and settings give an identical report apart from timings, which makes results reproducible and diffable.

Project folder (GUI). manifest.json (schema, created, last opened), source.png, calibration.json, settings.json, geometry.json, exports/ (DXF files with timestamps). Editing an earlier setting marks all later stages stale, and a stale preview is shown with a visible badge until recomputed.
