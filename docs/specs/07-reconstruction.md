# CAD reconstruction and DXF

Revision 1.3

The [CAD algorithm specification](18-cad-algorithms.md) freezes the proposal, fitting, snapping and fallback workflow for the M3–M4 fixtures.

## Fit and validate

Fit the original unsmoothed plane samples. A 0.05 mm cyclic resample and 0.2 mm smoothing window may be used for curvature and split proposals. Locate corners with a 0.5 mm turning-angle window and the default 25° threshold. Detect candidate line-to-arc transitions from changes in curvature, and permit moving a split by up to 1 mm to reduce the adjacent maximum residual without changing cyclic order. Exact split estimator and tie handling are defined in the linked CAD algorithm specification. Tie-break by original traversal order and then simpler model.

Try whole-ring circle only with full monotone coverage and residual within tolerance. For each span try a finite TLS line (minimum 0.5 mm), then a geometrically refined circle arc (at least eight samples, 10° minimum sweep and radius 0.5–5000 mm). Represent arcs internally as center, radius, start angle and signed sweep in radians. Reject repeated endpoint and full-circle arcs, ill-conditioning, nonfinite outputs and nonmonotone coverage. Use distance to the finite segment or finite swept curve. Outliers excluded during solving are still included in validation. If fitting fails, use Douglas–Peucker polyline fallback in plane units and flag it. When fitting is disabled the original measured ring is the validated polyline.

Regularization 0 keeps the fit apart from mandatory assembly of shared joints. Level 1 additionally permits merging adjacent collinear or co-circular spans and tangent snapping at line-to-arc joins within 1°. Candidate joins move by at most half the effective tolerance. Candidate adjustments, including merges, must meet the effective tolerance against the original span. Verify both neighboring spans after any join adjustment. If a valid ring cannot be assembled, retry with whole-ring fallback. If it still fails, block export. CAM rings using fallback are rebuilt and validated using half the requested tolerance. CAD and CAM reject spline options other than explicit `off`.

Validate each assembled ring against its own source using sampled point-to-curve distance both ways at ≤0.02 mm spacing including endpoints. Record maximum and RMS sampled distances. Final maximum ≤ effective tolerance + 0.02 mm. Report sampling as an estimate. Require closure gaps ≤0.001 mm in the re-read DXF and common endpoint coordinates internally. Relative enclosed area change ≤0.5% for each ring. Reject crossing, tangency, overlap, changed containment or zero-clearance between rings. Use analytic segment/arc intersection and distance checks or a bounded approximation that rejects uncertainty about topology. Run these checks on fallback as well. This MVP measures original geometry and preserves topology within the specified checks. A quantitative minimum web or hole size claim requires separate physical evidence.

## Assembly and re-read

- R2010, modelspace, `$INSUNITS=4`, OUTER and HOLES layers. Optional DEBUG is off by default. Translate once after validation. Lower-left origin is the original measured outer bounds. Centroid origin is the measured material centroid including hole subtraction.
- CIRCLE for an accepted full circle. In bulge mode, each other ring is one closed LWPOLYLINE, including straight fallback segments. Starting-vertex bulge is `tan(signed_sweep/4)`; straight segments use zero. Include the last-to-first segment.
- In entities mode, emit ordered LINE and ARC records for fitted spans and LINE records for each straight fallback segment. A ring built entirely as polyline fallback or with fitting disabled may use one closed LWPOLYLINE. Reverse ARC endpoint ordering for negative signed sweep when encoding DXF's CCW degrees. Constituent open spans are permitted only as part of one unambiguous closed chain.
- Stage a temporary DXF in the destination directory. Audit and reopen it. Reassemble chains on each layer, require degree two at every constituent joint, check entity inventory and ring count, then recompute topology, bounds, closure and deviation. Bounds match the pre-write analytic model within 0.001 mm. An independent manual FreeCAD check uses A3's 0.05 mm tolerance. Publish under the rules in [CLI and storage](10-cli.md).

## Fit acceptance fixtures

| Fixture | Expected result |
| --- | --- |
| Rounded rectangle with three round holes | 4 lines and 4 arcs or the equivalent bulge chain, plus 3 circles |
| Obround slot | 2 lines and 2 arcs |
| Sharp star | Straight spans |
| Gear-like teeth | Lines and arcs per predeclared tooth pattern |
| Free-form and mixed key outlines | Valid flagged polyline fallback for the free-form regions, with line/arc spans where they pass validation |
| Short, noisy, near-collinear arc or narrow web | Valid geometry or flagged fallback, with rejection if topology or tolerances cannot be certified |

For A4 freeze the P1 and P2 source rings and their original Stage 2 vertex counts before comparing. Count each line, arc, circle and individual polyline segment as one. Report absolute counts, ratio, and fallback per fixture. A single DXF record with many bulge segments counts all segments. Do not densify input for A4.
