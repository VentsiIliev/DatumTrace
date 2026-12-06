# DATUMTRACE | Vision

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## Implementation requirements (proposed)
Perform undistortion with unchanged K; crop explicitly only after undistortion according to WorkArea; never rescale. Optional flat-field uses same-profile undistorted empty image, float division by max(flat,1), normalized to median flat intensity, clipped to [0,255]; reject incompatible flat frame. Smooth once with sigma 1 px using masked convolution, compute Otsu within the valid mask and contours on the same smoothed grayscale; use explicit threshold if provided. Reject constant/degenerate images and contours touching ROI/image border; never close an open clipped path by inventing an edge. Reject near-zero absolute homogeneous w. Valid hull expansion 5% about centroid is provisional; record validated bounds and block points beyond approved region. Filtering must not delete expected holes silently: report every dropped ring and require review for any topology-changing removal. Multiple disjoint outer components are unsupported unless a single component and descendants are explicitly selected. A touching-part merge cannot reliably be detected by component count alone; require operator/reference review, report uncertainty. Preserve measured rings independently of fitting. Diagnostic codes: NO_PART, OPEN_RING, MULTIPLE_OUTERS, HOLE_REVIEW, INVALID_TOPOLOGY, OUTSIDE_REGION, STALE_CALIBRATION, EXPOSURE_WARNING, FIT_FALLBACK. Error diagnostics block export; warnings requiring review block until acknowledged against current input/settings hash.

## Revision 1.2 — work area amendment

Insert `vision/roi.py` after full-size undistortion, before flat-field, Gaussian and threshold. Crop to bounding rectangle and apply exact polygon/remap validity mask; normalized masked convolution and masked histogram exclude outside pixels. Boundary contact is checked before filtering; never pad or close clipped paths. Restore offset before H; retain full-frame overlay. See `15-work-area.md` for normative processing and diagnostics.

## Original plan reference

# 6. Processing pipeline

The pipeline is deterministic and every stage output can be saved for inspection. Parameters below are defaults; each lives in Settings and in settings.json.

| # | Stage | Method | Default parameters | Output |
| --- | --- | --- | --- | --- |
| 1 | Acquire | Camera frame or imported PNG/JPEG; keep the original unmodified | Size must equal the profile size | Frame |
| 2 | Undistort | cv2.initUndistortRectifyMap with K and dist, new matrix equal to K (no rescale), cached maps, bilinear remap | alpha = 0 | Undistorted grayscale |
| 3 | Flatten (optional) | Divide by a stored empty-panel image to remove backlight non-uniformity | Off by default, on if panel varies over 10% | Flattened grayscale |
| 4 | Threshold level | Otsu on a 2 px Gaussian-smoothed image, manual override | sigma = 1.0 px, polarity = dark on light | Level (gray value) |
| 5 | Contour extraction | Subpixel iso-contours at the level with scikit-image find_contours on the grayscale; no morphological closing (it moves edges) | Rings shorter than 20 px dropped | Rings in pixels |
| 6 | Hierarchy | Nesting depth by point-in-polygon: even depth outer, odd depth hole | Depth up to 3 supported | Roles and parents |
| 7 | Metric transform | cv2.perspectiveTransform with H; reject points with near-zero w or outside the validated region (board hull plus 5%) | Reject w below 1e-6 | MetricRings in mm |
| 8 | Filter | Drop rings below the minimum area | min_area = 5 mm2 | Filtered rings |
| 9 | Normalise | Remove duplicate vertices, close loops, outer counter-clockwise, holes clockwise | Duplicate distance 1e-6 mm | Clean rings |
| 10 | Corner detection | Turning angle on the ring smoothed over a 0.5 mm window; vertices above the angle become corners | corner_angle = 25 degrees | Corner indices |
| 11 | Fit | Split at corners; per span try line, then circle arc (Kasa algebraic fit, geometric refinement); whole-ring circle if the residual passes | tolerance = 0.10 mm; arc span at least 10 degrees; radius 0.5-5000 mm | Primitives |
| 12 | Fallback | Spans that fail the fit use Douglas-Peucker in mm at the same tolerance and are flagged | tolerance = 0.10 mm | Polyline primitives |
| 13 | Validate | Shapely validity, no self-intersection, holes inside the outer, area change at most 0.5%, max deviation from the source ring at most tolerance plus 0.02 mm | See section 10 | Warnings or errors |
| 14 | Export | DXF contract of section 4 | Origin = lower-left | ExportResult |

Failure policy. The pipeline never repairs geometry silently beyond the tolerance. Each failure returns a diagnostic with an overlay that marks the offending region.

| Condition | Detection | Behaviour |
| --- | --- | --- |
| No part found | No ring above the minimum area | Error, show mask, suggest threshold or polarity change |
| Two parts merged or touching | More than one depth-0 ring | Warn; export only if the user selects one ring |
| Hole lost | Hole count differs from the manual expectation or area drops by more than 0.5% | Warn, block export until reviewed |
| Self-intersecting ring | Shapely is_valid false | Error, show crossing points |
| Calibration stale | Image size, camera settings or verification error out of range | Block export, link to the wizard |
| Part outside validated region | Points outside board hull plus 5% | Error, show the region on the overlay |
| Fit unreliable | Residual above tolerance for a span | Keep polyline fallback, mark span in the overlay |
| Exposure out of range | Background below 230 or silhouette above 30 gray | Warn in the capture dialog |

Performance budget (2 MP, development machine, to be benchmarked). Undistort with cached maps and threshold under 60 ms, subpixel contours under 250 ms, transform, simplify and fit under 250 ms, validation under 100 ms, giving a preview target under 1 s. The first undistortion builds the maps once per profile.
