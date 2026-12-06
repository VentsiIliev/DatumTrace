# Engineering risks

Revision 1.3

| Risk | Evidence and response |
| --- | --- |
| R1 · Accuracy misses target | Hold fixed A1 thresholds, report actual bias and coverage, and revisit rig or owner-approved envelope. |
| R2 · Thickness and board offset | Measure part height and the reference plane offset. Treat out-of-envelope stress results as stress evidence. |
| R3 · Illumination and threshold | Test both polarities, flat-field compatibility, exact-level plateaus and shifts with panel uniformity. |
| R4 · Mount, focus or control drift | Rigid mount, explicit pose/session events, start/end verification and marker check when installed. |
| R5 · Arc instability or fallback geometry | Test short spans, signed sweeps and narrow features. Validate topology again after fallback and DXF re-read. |
| R6 · Axes, crop offset or origin | Asymmetric fixtures, nonaffine transformation, one documented flip and exact crop offset restoration. |
| R7 · CAD import disagreement | Automated reconstruction from DXF and independent FreeCAD evidence. |
| R8 · GUI schedule | Keep job/state logic in the facade. A scope change requires owner approval. |
| R9 · Private material or dependency terms | Independently sourced parts, images, code and documented licenses. |
| R10 · Dependency changes | Freeze versions after the spike and use the pinned runtime in determinism tests. |
| R11 · ROI clipping or fully excluded part | Test effective boundary before filtering and require operator review of the full part. |
| R12 · Stale selection or session | Confirm setup explicitly, snapshot provenance, test pose changes and prevent stale publication. |
| R13 · Remap and ROI contamination | Specify isolation on the undistorted grid, test masked preprocessing and report raw interpolation support at the edge. |
| R14 · Touching parts form one silhouette | Require topology review and report observed limits. Use reference inventory where known. |
