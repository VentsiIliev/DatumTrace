# Error budget

Revision 1.3

These are planning estimates for a nominal 0.13 mm pixel. Replace estimates in the results report with measured evidence where possible. Record effective local scale across the measured region because a projective rig does not have one exact pixel-to-mm scale.

| Source | Planning estimate and check |
| --- | --- |
| Edge localization | 0.03 mm. Compare pixel and subpixel pipelines on the same captures. |
| Threshold bias | 0.08 mm. Report outer and hole signed bias separately, across illumination and position. |
| Lens residual | 0.04 mm. Evaluate independent views and spatial residuals. |
| Homography | 0.05 mm. Evaluate plane hold-out and independent reference checks. |
| Board scale | 0.10 mm. Measure pitch on both axes across several squares. |
| Thickness and board offset | Setup-dependent. Measure each specimen and reference surface offset. Keep the 6 mm stress data separately if outside the predeclared envelope. |
| Pose drift | 0.03 mm. Compare start/end verification and marker readings where available. |
| Reference instrument | 0.03 mm estimate. Record instrument resolution, condition and reading spread. |

First-order lateral parallax for edge height `t`, lateral position `r` and camera height `h` is approximately `t*r/h`. A 3 mm height at 150 mm from the optical axis with a 600 mm camera height gives 0.75 mm of estimated point displacement. Width and diameter error depend on displacement at both edges. Estimates are neither acceptance evidence nor allowances for shifting the reported measurements. Separate systematic bias, repeatability and reference uncertainty. Combine independent random contributions in quadrature only when independence is supported. Preserve measured rings and evaluate reconstruction deviation separately.
