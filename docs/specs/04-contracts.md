# Data and stage contracts

Revision 1.3

## Operations and frames

The facade exposes `calibrate_intrinsics(training, holdout, board)`, `calibrate_plane(frame, intrinsics, board, setup)`, `verify_reference(frame, candidate, reference, session)`, `detect(frame, profile, settings, *, work_area=None)`, `reconstruct(rings, settings)` and `export_dxf(geometry, request)`. Calibration operations return stage-appropriate profiles. Detection returns rings or blocking diagnostics, plus an available overlay and provenance. Reconstruction returns candidate primitives grouped by original ring ID with validation statistics. Export returns publication status, output hashes, bounds and audit result. A typed diagnostic has `code`, `severity` (`info|warning|error`), `stage`, `message`, and `review_required`. Optional `ring_id` and `region_px` locate the issue. Stages never share writable arrays.

Frame fields are the copied H × W uint8 grayscale image, source kind (`camera|file|synthetic`), source ID, negotiated dimensions, acquisition time when known and SHA-256 of the original encoded bytes when persisted. Preserve original bytes separately. Coordinates are finite float64 pairs. Raw and undistorted images use integer pixel centers, x right and y down. Undistortion uses unchanged K. H maps full-size undistorted (x, y) into millimetres, x right and y up, with the board origin at its lower left. Restore the crop offset once before H. Translate once from the plane frame into the CAD frame.

## File conventions

Each top-level file object carries integer `schema: 1`. Every field listed below is required unless marked optional or nullable. Unknown keys and enum members in normative objects, duplicate keys, invalid types, unsupported schemas and nonfinite numbers fail validation. Exception for explicit legacy Work Area import is in [Work Area](15-work-area.md). Hash format is 64 lowercase hex characters. Arrays preserve order. Use UTF-8 compact JSON with lexicographically sorted keys, one trailing LF, full float64 round-trip precision and normalized negative zero. Normalize integers versus floats according to the field type before serializing. Timestamps are UTC RFC 3339 strings. Null status fields are explicit. Hash original source bytes directly and normalized JSON objects using the canonical serialization. Effective input hashes exclude paths, timings, report prose and UI state. Profile file bytes can additionally be recorded in the report.

### `board.json` and `calibration.json`

Board fields: positive integers `squares_x` and `squares_y`; positive millimetre floats `square_x_mm`, `square_y_mm`, `marker_mm` (less than either pitch); `dictionary` string; `measurement_id` string. Measure both pitch axes. The MVP board uses 12 × 9 squares, nominal pitch 20 mm, nominal marker side 15 mm and DICT_5X5_100. Record the measured pitches and independent board measurement evidence.

| Profile key | Value |
| --- | --- |
| `camera` | `source_id` string, `image_size` [width,height] positive integers, `controls` object, `undistortion` literal `same_k_bilinear_v1`. The controls object contains `focus`, `focus_auto`, `exposure`, `exposure_auto`, `gain`, `white_balance`, `white_balance_auto`. Unknown readbacks are null. Numeric values use native device units and auto flags are booleans. |
| `board` | Board object above. |
| `intrinsics` | Null before fitting, otherwise `K` finite 3 × 3, `dist` five finite coefficients ordered k1,k2,p1,p2,k3, `training_sha256`, `holdout_sha256` arrays of final input hashes, `excluded_sha256` array, `training_rms_px`, `holdout_rms_px` nonnegative floats, `status` `passed\|failed`. |
| `plane` | Null before mapping, otherwise `H` finite 3 × 3, `image_sha256`, integer arrays `training_ids`, `inlier_ids`, `holdout_ids`, `holdout_errors_mm` array in hold-out ID order, `hull_mm` convex vertex array, `pose_id` string, `board_plane_offset_mm` signed float, `status` `passed\|failed`. Failed fits may use null H, hull and errors. |
| `verification` | Null before verification, otherwise the verification record below. |
| `created_at` | Profile creation timestamp. |

For a failed intrinsics fit, K, dist and missing RMS values may be null. Passing profiles require valid matrices, consistent dimensional metadata and the calibration gates in [Calibration](05-calibration.md). Calibration digest hashes the canonical camera, board, intrinsics and plane fields plus schema. Verification digest hashes the canonical verification record independently of the calibration digest.

The session verification record carries `session_id`, `pose_id`, `calibration_sha256`, `reference_sha256`, `reference_image_sha256`, `reference_id`, `feature_id`, `reference_mm` (positive), `measured_mm` (positive or null), `verified_at` and `status` (`passed|failed|stale`). A passed record requires measured value and residual ≤ 0.30 mm. For an eligible capture the archive stores the passed record and capture timestamp together. A change to the live profile does not modify an archived record.

`reference.json` contains `reference_id`, `feature_id`, `kind: "rectangle_long_side"`, `length_mm` and `short_side_mm` with `length_mm > short_side_mm > 0`, and `measurement_id` identifying the independent measurement. The short-side value disambiguates the artifact and is recorded in evidence.

### Settings, Work Area and project manifest

`settings.json` fields and defaults are in [CLI and storage](10-cli.md). `work_area.json` is defined in [Work Area](15-work-area.md). The project manifest stores `revision` (nonnegative integer), `created_at`, project-root-relative `source_path`, `profile_path`, `settings_path`, `work_area_path`, `rings_path`, `report_path` (nullable strings) and `review_sha256` (nullable hash). A manifest Work Area path and the settings reference must agree. See the [commit protocol](10-cli.md).

### `rings.json`

Root keys are `schema`, `frame: "plane_mm"`, `inputs` and `rings`. Inputs contain:

- `kind` is `verified_capture|unverified|synthetic`. `image_sha256`, `calibration_sha256`, `verification`, `captured_at` and `work_area` are nullable for independent inputs. Verified capture requires all five, with a matching passed record, capture timestamp at or after verification, and the same session and pose at capture. Match inputs.calibration_sha256 to verification.calibration_sha256 and work_area.pose_id to verification.pose_id.
- `work_area_sha256` (null iff `work_area` is null), `flat_field_sha256` (null when off), `algorithm_id` (nonempty string including pinned runtime identity), `settings` (only effective detection settings: threshold, polarity, flatten), `threshold_level` (actual finite gray level or null for independent inputs), and `diagnostics` (array of stable provenance diagnostic entries with message omitted) are required. Store effective Work Area even in full-frame mode. Blocking detection never produces rings.
- The effective input digest is the canonical SHA-256 of `inputs`. Diagnostic entries include stable `code`, `severity`, `stage`, `review_required` and optional ring or region location. Sort by stage, code, ring ID and region coordinates with absent values first.

Ring fields are `id` (nonnegative integer), `role` (`outer|hole`), `parent` (null for outer, 0 for direct holes), `closed: true`, `points_mm` (≥3 distinct finite pairs, implicit closure). Exactly one outer has ID 0. Winding is CCW outer and CW holes. Rotate to the lexicographically smallest point, sort hole rings by canonical coordinates, then assign sequential IDs. Reject touching or crossing boundaries, disconnected islands, wrong winding, wrong parent, repeats and noncanonical ordering on read. Bounds, area and perimeter are derived.

Valid synthetic example for an offline geometry test:

```json
{"schema":1,"frame":"plane_mm","inputs":{"kind":"synthetic","image_sha256":null,"calibration_sha256":null,"verification":null,"captured_at":null,"work_area":null,"work_area_sha256":null,"flat_field_sha256":null,"algorithm_id":"fixture-v1","settings":{"threshold":"auto","polarity":"dark_on_light","flatten":false},"threshold_level":null,"diagnostics":[]},"rings":[{"id":0,"role":"outer","parent":null,"closed":true,"points_mm":[[0.0,0.0],[30.0,0.0],[30.0,20.0],[0.0,20.0]]}]}
```

The example shows the field shape. Canonically serialize it before using it as a golden byte fixture. Provenance is local session evidence, with no external authentication implied.

### `report.json`

Required root fields: `schema`, `operation` (`detect|run|export`), `status` (`success|failed|preview`), `inputs` (rings provenance or null if unavailable), `input_sha256` (effective input digest or null), `rings_sha256` (canonical rings hash or null), `source_settings` and `effective_settings` (settings object or null), `diagnostics` (full diagnostic list), `timings_ms` (map of stage strings to nonnegative floats), `detection` and `geometry` (nullable), `output` (nullable), `measurements` and `thickness_mm` (nullable float). Display paths may be included in the output object.

- Detection contains `valid_pixel_count`, `bbox_px` as [x0,y0,x1,y1], and `selected_fraction` in [0,1] of the full image using valid selected centers. Effective threshold, margin and Work Area are in provenance.
- Geometry contains `ring_count`, `hole_count`, `source_vertices`, `segments`, `entity_counts` by DXF entity name, `max_deviation_mm`, `rms_deviation_mm`, `bounds_mm` as [xmin,ymin,xmax,ymax], and `fallback_ring_ids`. Spatial values are finite.
- Output contains `units: "mm"`, `audit_ok` boolean, `dxf_sha256` hash or null and optional `path`. Measurement records are defined in [Verification](11-verification.md). Report bytes can vary with timings and paths.
