# Implementation roadmap

Revision 1.3

| Ticket | Deliverable and exit |
| --- | --- |
| M0a | Package, version CLI, CI, boundary checks and typed schema ownership. Implement from the [P0 contracts, parser checks and golden files](../contracts/README.md). Run those checks before integrating downstream consumers. |
| M0b | Camera/file source adapters, V4L2 diagnostics, uncalibrated preview statistics, rig inventory and owner-supplied reference artifacts. Support raw full-frame diagnostics. |
| M1a | [Intrinsics algorithm](16-calibration-algorithms.md) and synthetic geometry/coverage tests. |
| M1b | Plane mapping and reference-only measurement operation, archive evidence and physical G1. The reference path supplies enough silhouette extraction for the calibration spike. |
| M2r | Work Area model, parser/hash, mask/boundary policy and CLI resolver. Can start with synthetic fixtures after the calibration interface is frozen. |
| M2a | [Vision algorithms and pixel checkpoints](17-vision-algorithms.md), metric ring contract, normalization, topology and diagnostics. |
| M2b | Detect/run wiring, provenance and overlay, Stage 2 part-dimension feasibility spike after G1. If the accuracy spike fails, fix the rig or return to the owner for a revised envelope. |
| M3 | Validated polyline DXF and publication. Can start from synthetic rings after the contract freezes. |
| M4 | [CAD fitting, validation and DXF round-trip](18-cad-algorithms.md) against frozen fixtures. |
| M5 | [Physical qualification and feature correspondence](20-qualification-dataset.md), A/B comparisons, accuracy and topology reports, G2, ROI and performance measurements. |
| M6a | [Desktop screen and interaction designs](19-desktop-design.md), revision-safe jobs, workspace, calibration wizard, export and review. |
| M6r | Work Area editor, including raw draft interaction, compatibility, persistence and parity tests. Requires M2r and M6a job/revision infrastructure. |
| M7 | Documentation, independent CAD opening, sample inputs/outputs, demonstration and [distribution checks](21-commercial-delivery.md). |

Physical and synthetic evidence can be developed on independent tracks. No hardware status can be inferred from synthetic tests. Never shrink scope, remove the wizard or change a gate as a schedule workaround without owner approval. If G1 repeatedly fails, record the observed failure modes and ask the owner to approve a rig or envelope change. Historical estimates of 29 hours predate the current specification. Re-estimate after G1 and the feasibility spike.
