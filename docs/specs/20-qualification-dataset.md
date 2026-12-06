# Qualification dataset and feature correspondence

Revision 1.3 · M5 · [G2 evidence requirements](11-verification.md) · [Runnable synthetic dataset](../reference/README.md)

## 1. Capture plan and source inventory

Before collection, record rig ID, calibration digests, declared supported footprint and thickness, parts, feature IDs, expected holes, positions and repeat count. Record which parts are eligible and which are stress-only. P1, P2 and P3 and the 3 × 3 × 10 capture plan remain as specified. Keep original encoded captures under immutable identities. Record a start and end verification for every session and keep timestamp ordering and session IDs. Take three independently identified reference readings per feature and store all three, even when reporting their mean.

The [P0 protocol](../contracts/schemas/protocol.schema.json) is the finalized capture roster after image hashes and reference brackets are available. The feature template described below is M5 fixture input and accompanies the protocol in the evidence directory. Keep the approved plan, template and completed roster together. Additional boundary/thickness evidence is reported with the qualification plan; it cannot be selected after observing errors as a replacement for a failed eligible capture.

## 2. Template and correspondence

For each fixture store the ordered part-frame landmarks as `{id, point_mm}` with unique IDs. Provide at least three noncollinear, distinguishable datums. Define the part frame using a declared origin and positive datum x direction; Y is the right-handed perpendicular. For every run, retain the corresponding observed landmark points in plane millimetres, the landmark labels, and the feature-to-ring mapping with the image and rings hashes. The mapping is an explicit harness input and is reviewed against an overlay. A ring's canonical index is an output reference, never its feature identity.

Fit a proper rigid transform from template to observed landmarks using centered 2D orthogonal Procrustes/SVD, with determinant +1. Never fit a free scale, shear or reflection. Apply the inverse transform to the measured and reopened DXF geometry using the original origin transform where required. Compare maximum landmark residual to a fixture-specific tolerance declared in the plan before capture. Reject missing, repeated, collinear, swapped or unresolved correspondences. For round holes compare each fitted center against the expected registered center and its declared association radius; require an unambiguous one-to-one mapping. If more than one assignment meets the declared association tolerances, block that observation instead of breaking a semantic tie by ring ID.

| Feature | Measurand in registered part frame |
| --- | --- |
| Outer width / height | Max minus min along datum x / y using the complete outer boundary. For arcs and circles include analytic interior axis extrema. |
| Hole diameter | Geometric circle fit to all measured hole points; report diameter and fit residual. On reopened geometry evaluate the same geometric feature; use analytic circle data where applicable. |
| Hole center distance | Euclidean distance between the two declared fitted centers. Feature order does not change magnitude. |
| Slot length | Max minus min along the slot axis declared in the fixture template, using the matched slot ring including any arc extrema. |
| Reference long side | Mean of the two opposite long supporting edge lengths from [reference verification](16-calibration-algorithms.md#4-reference-rectangle). |

## 3. Exact join and acceptance

Join the reference mean to each declared observation by `part_id,feature_id,kind`. Join the run to the roster by `part,position,repeat,session,image_sha256`. Within a run, `feature_id,geometry_source` is unique. Check both verification records are passing, identify the same session and enclose the capture time. Invalid references, mismatches, blocked and missing eligible rows remain visible as failures. Preserve individual observations instead of silently deduplicating. Determine topology by comparing the reviewed outer/hole inventory to the declared fixture, including rejected or missing captures. Report separately for measured rings and reopened DXF and for A1-eligible and stress-only sets.

For valid eligible measured-ring observations compute signed error `measured-reference_mean`, pooled MAE `sum(abs(e))/N` and maximum absolute error. Evaluate both unchanged A1 limits. Group by part, feature and position to report repeatability with sample standard deviation, denominator n−1. Also report the count of eligible observations and blocked entries. A2 requires the full expected topology for every eligible capture. A missing row cannot disappear via an inner join, and no stress-only observation contributes to A1.

## 4. Executable synthetic qualification case

The reference runner creates the 90-row synthetic capture roster in memory. It deliberately encodes known width errors of −0.05 to +0.04 mm on the two eligible parts and a larger, segregated stress error. Tests assert 60 eligible observations, known MAE and maximum values, and missing, duplicate, wrong-hash, failed-session and topology-failure cases. Another test fits a known rotated landmark set and rejects a reflected or swapped mapping. These are deterministic oracles for the future harness. The real dataset must contain source photos and independently measured references before the owner can approve G2.

## 5. Running the offline comparison

Use the qualification harness functions `register_datums` and `measure_features`
from `datumtrace.report.features`. Supply labels and coordinates in the declared
part frame and the corresponding labeled observations in the plane frame. Use
`measured_boundaries` from `datumtrace.report.geometry` on canonical rings. For
DXF, use `reopened_boundaries` with the published digest, the recorded CAD origin
in plane millimetres and reviewed groups of DXF entity handles. Review the
feature-to-boundary mapping separately for each source and archive those mappings,
landmark residuals, fit residuals, and the bound image and rings hashes alongside
the per-run reports. For slot features use the feature ID as the mapping key.
For round holes use their declared hole IDs and specify the required hole IDs on
diameter and spacing features.

Write the resulting values as P0 `measurements` records in the per-run reports,
with the reviewed outer/hole inventory in `geometry.ring_count` and
`geometry.hole_count`. When measured and reopened inventories differ, use
separate reports. On measurement failure retain the named records with their
blocked status and diagnostic. Archive each reopened DXF beside its report,
using the filename from `output.path`. The comparison verifies the DXF bytes
against `output.dxf_sha256`.

```bash
datumtrace accuracy --runs evidence/runs --reference evidence/reference.csv \
  --protocol evidence/protocol.json -o accuracy-results.json
```

The command searches recursively for `report.json` and `*.report.json`. It
writes a new results file with original submitted rows, expected observations
even when missing, reference readings and spreads, and topology by capture and
source. It groups error and repeatability statistics by source and eligibility.
A DXF comparison may be absent and is marked as such. A1 and A2 are computed
from eligible measured-ring evidence. Diagnostic outcomes can still produce a
results file. Owner review of the actual rig, photos, and independently measured
references is required for G2.
