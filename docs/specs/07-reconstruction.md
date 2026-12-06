# DATUMTRACE | Reconstruction

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## MVP implementation contract (proposed)
Retain detailed original extension design below, but MVP cascade is whole-ring circle, line, arc, polyline. Fit on original unsmoothed samples; resampling cannot replace the original ring for final validation. Represent arc as center, radius, start angle and signed sweep in radians internally; DXF uses degrees and CCW arcs, reverse endpoint ordering when sweep negative. Bulge = tan(signed_sweep/4). Use segment distances (not infinite-line distances) for acceptance. Reject nonfinite or ill-conditioned fit, zero-length spans, nonmonotone arc coverage. Deterministic tie-breaking by ring order and simpler model first. Snap joins only if both adjoining primitives remain within tolerance; otherwise revert or fallback entire ring. No independent per-span tolerance accumulation. Final two-way sampled deviation to original ring must be ≤ tolerance + 0.02 mm, candidate changes ≤ tolerance; sample at most 0.02 mm spacing including endpoints. Record that sampling is an estimate, not proof of continuous bound. Closure ≤0.001 mm and no topology changes, relative area change ≤0.5%; if no valid fallback exists, fail. Default bulge mode assembles each noncircle ring into one closed LWPOLYLINE including straight fallback segments; entities mode may use open constituent spans only within a validated closed chain. A4 counts line/arc segments, circle entities and polyline segments, not merely DXF record count; compare against original vertices on designated fixtures and report fallback honestly. Level 2 and SPLINE extension requires explicit ADR and revised tests. `fit_enabled=false` uses validated closed polyline. CAM fallback uses half tolerance. Translate once to CAD origin after validation, centroid = area centroid of material including holes.

## Original plan reference

# 6A. Entity reconstruction (stage 3)

Stage 3 turns each metric ring into the fewest and simplest CAD entities that stay within the tolerance of the measured contour, instead of writing every contour point. A ring becomes a CIRCLE, a chain of LINE and ARC segments, a SPLINE, or a polyline only where nothing simpler fits.

span model cascade - line, arc, spline, polyline

Algorithm

Resample the ring at 0.05 mm steps. A copy smoothed over 0.2 mm is used only to estimate curvature; all fits use the unsmoothed points.

Whole-ring test: fit a circle (algebraic, then geometric refinement). Accept as one CIRCLE if the maximum radial deviation is within the tolerance and the points cover 360 degrees.

Split into spans: corners where the turning angle over a 0.5 mm window exceeds corner_angle, plus line-to-arc breaks found with dominant-point detection (Nguyen and Debled-Rennesson, 2011). Then move each break up to 1 mm to minimise the total residual of its two neighbouring spans.

Fit each span with the cascade in the figure, simplest model first, using the maximum deviation (not the RMS) as the acceptance test.

Merge neighbours: lines with an angle difference of at most 1 degree and an offset of at most half the tolerance become one line; arcs with centres and radii within half the tolerance become one arc. A merge is kept only if the merged entity still stays within the tolerance.

Snap and regularize (levels below), re-checking the deviation after every change.

Assemble entities per ring (rules below).

Validate both ways: sample each entity every 0.02 mm and compute the maximum distance to the source ring and from the source ring back to the entities; check closure gaps, topology and entity counts.

Model selection rules

| Model | Accept when | DXF entity | Notes |
| --- | --- | --- | --- |
| Circle | Whole ring, radial deviation within tolerance, 360 degree coverage | CIRCLE | Holes and round bosses |
| Line | Maximum perpendicular deviation within tolerance, length at least 0.5 mm | LINE, or a bulge-0 vertex | Total least squares with trimmed outliers |
| Arc | Circle fit on the span, maximum deviation within tolerance, sweep at least 10 degrees, radius 0.5-5000 mm, at least 8 points | ARC, or a bulge vertex | Direction and sweep taken from the point order |
| Spline | Not a line or arc, target is cad, cubic B-spline least squares with error-driven knot insertion, maximum deviation within tolerance, at most 24 control points per spline | SPLINE (degree 3) | Closed SPLINE when the whole ring is free-form; tangent-continuous spans are fitted as one spline |
| Polyline | Everything else | LWPOLYLINE | Douglas-Peucker in mm at the tolerance; flagged in the report and the overlay |
| Ellipse | Not in the MVP | ELLIPSE | Later, for tilted circular features seen off-axis |

Regularization. Every change below must keep the two-way deviation within the tolerance, otherwise it is rejected and logged.

| Level | Changes | Default |
| --- | --- | --- |
| 0 | None; fitted primitives as they are | No |
| 1 | Snap endpoints of neighbours to one joint (gap at most half the tolerance); merge collinear lines and co-circular arcs; make a line tangent to an arc when the angle is at most 1 degree | Yes |
| 2 | Cluster equal radii (for example four corner radii), share centres of concentric circles, make lines within 0.3 degrees of an axis exactly horizontal or vertical | No, opt-in |

Assembly rules

A ring made only of lines and arcs becomes one closed LWPOLYLINE with bulges (polyline_mode bulge), or separate LINE and ARC entities (polyline_mode entities).

A ring that contains splines becomes ordered LINE, ARC and SPLINE entities with identical snapped endpoints, on its OUTER or HOLES layer, so CAD tools can JOIN them.

A circle is written as a CIRCLE on its layer.

Polyline fallback spans are written as LWPOLYLINE and listed in the report.

Output targets

| Target | Splines | Polylines | Use |
| --- | --- | --- | --- |
| cad (default) | auto: used where they beat a polyline | Bulge polylines for line and arc chains | Editing in CAD, portfolio demo |
| cam | Off; free-form spans become polylines at half the tolerance | Bulge polylines | Laser and CNC tools that read only lines, arcs and polylines |

Parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| tolerance_mm | 0.10 | Maximum two-way deviation |
| sample_step_mm | 0.05 | Resampling step |
| corner_angle_deg | 25 | Turning angle that makes a corner |
| min_segment_mm | 0.5 | Shortest span that gets its own entity |
| min_arc_angle_deg | 10 | Smallest arc sweep |
| arc_radius_range_mm | 0.5 to 5000 | Valid arc radii |
| line_merge_angle_deg | 1.0 | Merge and tangent snap angle |
| max_spline_controls | 24 | Control points per spline |
| regularize | 1 | Level 0, 1 or 2 |
| target | cad | cad or cam |
| splines | auto | auto, on or off |
| polyline_mode | bulge | bulge or entities |

Fixtures and expected output

| Fixture | Expected entities |
| --- | --- |
| Rectangle with 4 corner radii and 3 round holes | 4 LINE and 4 ARC (or one bulge polyline with 8 segments), 3 CIRCLE |
| Obround slot | 2 LINE and 2 ARC |
| Star with sharp corners | LINE only, no arcs |
| Gear-like teeth | Lines and arcs per tooth |
| Free-form leather pattern | Closed SPLINE or splines; polyline only where a spline fails |
| Key shape with mixed edges | A mix of LINE, ARC and SPLINE |

Added tests and acceptance

| ID | Test | Pass condition |
| --- | --- | --- |
| T13 | Free-form outline with 0.03 mm noise | SPLINE with at most 24 control points per spline, deviation within tolerance |
| T14 | Regularization level 2 on the rounded rectangle | 4 equal radii, deviation within tolerance |
| T15 | Chain closure on all fixtures | Closure gap at most 0.001 mm, endpoints identical |
| T16 | CAD import | Each entity type opens in FreeCAD or LibreCAD, counts match the report |
| T17 | Noise robustness at 0.05 mm | Same primitive kinds as without noise |
| T18 | Compression | Entity count at most 5% of the source vertex count (A4) |
| A7 | Two-way deviation on fixtures and reference parts | At most the tolerance plus 0.02 mm |
| A8 | Fixture table above | Expected entity kinds produced for every fixture |
