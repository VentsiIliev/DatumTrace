# DATUMTRACE | Error Budget

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.



## Original plan reference

# 7. Error budget

The 0.5 mm target is plausible for 100-300 mm parts only if the largest terms below are controlled; the figures are design estimates for a 0.13 mm pixel and are replaced by measurements in milestone M5.

| Source | Estimate (1 sigma, mm) | Cause | Mitigation |
| --- | --- | --- | --- |
| Edge localisation | 0.03 | Subpixel contour noise, about 0.2 px | Smoothing sigma 1 px; compare with pixel-level baseline |
| Threshold bias | 0.08 | Iso-level shifts the silhouette; outer edges grow and holes shrink by the same amount | Report outer and hole bias separately; optional edge-offset correction measured on a reference part |
| Lens distortion residual | 0.04 | Model error, about 0.3 px at the image edge | RMS at most 0.5 px, hold-out views, keep parts inside the validated region |
| Homography fit | 0.05 | Corner detection noise and board flatness | At least 30 corners, hold-out residual check |
| Board scale | 0.10 | Printed or printed-3D square size error; 0.03% over 300 mm is 0.1 mm | Measure ten squares with calipers, store the corrected square size |
| Part thickness parallax | 0 to 0.75 | Silhouette edge is above the plane | Thin parts, centred placement, longer working distance; see formula below |
| Camera pose drift between shots | 0.03 | Mount creep, vibration | Rigid mount, drift check on a fixed marker |
| Reference instrument | 0.03 | Caliper resolution and reading | Same operator, 3 readings per dimension |

Parallax for a part of thickness t whose edge is at lateral distance r from the optical axis, seen from camera height h above the plane:

```
\delta \approx t \cdot \frac{r}{h}
```

Example: t = 3 mm, r = 150 mm, h = 600 mm gives 0.75 mm at the field edge, which is why the plan limits part thickness and records it in every result. The same part centred at r = 50 mm gives 0.25 mm.

Combined estimate. The independent terms add in quadrature. Without parallax, the sum of edge localisation, threshold bias, lens, homography, board scale and drift is about 0.15 mm (1 sigma), so about 0.3 mm at 2 sigma, inside the 0.5 mm target. Parallax is the term that can break the target, so it is controlled by the capture rules and tested on parts of 1, 3 and 6 mm thickness in M5.

Rule for reporting. Results state mean error, maximum error and repeatability for each part and thickness, and separate reference-instrument uncertainty, repeatability and systematic bias.
