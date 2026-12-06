# Vision algorithms and pixel oracles

Revision 1.3 · M2r–M2b · [Work Area requirements](15-work-area.md) · [Executable reference cases](../reference/README.md)

## 1. Image domain and remap

Use the grayscale H × W bytes issued by the facade. Preserve original image bytes and decoded dimensions. All image geometry is defined in full-size undistorted (x,y) coordinates with y down and integer centers. Build maps with the accepted K as both old and new camera matrix, no rectifying rotation and unchanged image size. Use bilinear remap. A map entry is valid only when every active sampling tap is inside the source. When using OpenCV's fixed interpolation table, derive activity from the same quantized map and horizontal/vertical fraction indices as remap. A tap with exactly zero interpolation weight contributes no support requirement. A destination pixel mapped exactly to the last source center therefore needs only that source center. Invalid pixels can have arbitrary display intensity. They are never used as measurements.

## 2. Mask, crop and filter

1. Rasterize the polygon at integer centers using closed half-planes and canonical image winding. A rectangle with pixel-edge vertices is subject to the same rule as a quadrilateral. Derive the minimal half-open crop from polygon-selected centers. Intersect the crop's selected mask with valid remap support. Save the crop offset (x0,y0). Validate the Work Area's pose/signature before processing.
2. Compute the safety distance as the minimum of distance to the selection perimeter, image edges and any invalid-remap center. A distance of exactly `margin` belongs to the rejection band. For contour segments use minimum segment-to-edge or segment-to-point distance over the entire segment. The band is a test mask, never an input erosion. Reject if no valid center survives strictly outside the band. Negative distances or coordinates inside excluded areas never generate artificial edges.
3. Flat field, when enabled, is corrected as specified in the Work Area contract. Each used F value is finite and greater than zero. Compute the median over exactly the valid selected centers. Then apply the separable Gaussian with weights `exp(-i*i/2)/sum(exp(-k*k/2))` for `i,k=-4..4`, float64. Run convolution on zero-outside-mask intensities and the float mask. Divide the numerator by the denominator only at valid centers. An internal missing pixel may reduce support and affect neighboring valid samples but its intensity never leaks into their result.
4. Manual threshold consumes the floating smoothed values directly. Auto threshold computes a histogram on `clip(floor(value+0.5), 0, 255)`. For each possible occupied split with nonempty left/right classes maximize `(S_left*N - S_total*N_left)^2/(N_left*N_right)`. Use exact integer cross-multiplication when comparing rational scores, including ties. Choose the lowest integer bin k among maxima and apply level `k+0.5` to **floating** smoothed values. A single bin or unusable data is ROI_EMPTY.

## 3. Contours and topology

Define signed score `level-I` for dark parts or `I-level` for light parts. Values greater than zero are foreground. Equality is background. Foreground components use 8-connectivity. Marching squares uses the signed values and connects the high side at saddle cases, with valid cell support. Corner samples of exactly zero use the background pairing; interpolation keeps the genuine zero-level endpoints. Intersections along a positive-to-nonpositive cell edge occur at `t=s_a/(s_a-s_b)`, measured from a to b. Do not create a segment using an invalid cell, synthetic padding, or a path from the selection edge.

Check foreground centers and contours for safety contact before other contour validity checks. With contact emit ROI_BOUNDARY_CONTACT; an open path with no established contact is OPEN_RING. Use the catalog for all failures. Restore (x0,y0) exactly once, then apply H and verify the full segments against the qualified domain. When canonicalizing, remove only adjacent exact duplicates and the explicit repeated last vertex. Reject other repeats, touching boundaries and unsupported nested material. One outer must contain each hole strictly. Keep every valid hole irrespective of area. Normalize to CCW outer and CW holes in plane millimetres, rotate each array to its lexicographically smallest point and sort holes by canonical coordinates. FIT and export settings must not affect these results.

## 4. Fixture checkpoints

| Case | Assert before CAD fitting |
| --- | --- |
| Edge interpolation and zero ties | Exact intersection on hand-defined sample cells. Both polarities label zero as background. A diagonal saddle connects only the high foreground pair. |
| Masked smoothing | An impulse and constant image with a missing neighbor match closed-form numerator/denominator values. Changing pixels outside the valid selection cannot change any valid smoothed output. |
| Auto threshold | Exact threshold with nonadjacent histogram peaks and a range of maximizing bins. Reject empty, constant and invalid effective data. |
| Crop and remap | Fixed Q with nonzero crop offset produces matching projected points when compared in full-size coordinates; a real fractional remap reads only positive-weight source taps and may use raw pixels across the intended undistorted boundary. |
| Clipping and opening | Contact tests include pixel and segment interiors, invalid-remap centers, and equality at margin. Assert diagnostic, no rings and no changed DXF. |
| Whole-scene metric | Sample generated small dark/light images with a holed rectangle, ROI-preserving distractor, boundary-clipped part and constant panel. Verify intermediate mask shape, diagnostic and topology. Preserve T4 as an investigation of subpixel bias with the locked fixture and measured radius error. |

### Locked T4 circle investigation

Generate a 60 × 52 grayscale array with a 15.70 px radius disc centered at (28.25,24.50). Supersample each pixel on a 16 × 16 midpoint grid and round to uint8 between silhouette 20 and background 240. Use full valid support, standard masked smoothing and manual level 130. Compute the mean radial distance of original marching-squares vertices (exclude the repeated closure) and, separately, mean radial distance of the 4-neighbor interior foreground boundary centers. In the numerical reference run the subpixel estimate was 15.66576 px (absolute bias about 0.03424 px) and the pixel-center estimate was 15.25111 px (about 0.44889 px bias). The originally proposed 0.02 px investigation target was not reached on this locked input. Keep the fixture and report the observed bias. A1 still depends on physical measurement and has its own unchanged limits.

The [reference suite](../reference/README.md) provides executable fixtures and exact oracles at named numeric checkpoints. Tests of the future detector must feed the same raw/mask inputs into production code and compare against those checkpoints. A runtime benchmark and the physical accuracy gates require their own evidence.
