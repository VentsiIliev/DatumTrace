# Diagnostic codes and command behavior

The [TSV catalog](diagnostics.tsv) is the normative registry. A row declares the stable code, its phase, severity, command exit value, review bit, allowed emitting stages, trigger and suggested operator action. Stage describes where the condition was classified, not where the message was rendered.

## Emit and preserve

- Create the diagnostic at the boundary that has enough context to classify it. Propagate its code and location through the facade. Presentation adapters may translate the explanatory message, but code, severity, review flag and exit policy stay fixed.
- Use `pointer` for a JSON Pointer or `artifact` for a display path when known. A pixel location uses continuous full-size undistorted pixel coordinates `[xmin,ymin,xmax,ymax]`. A ring identifier refers to the measured ring when assigned. Unavailable optional locations are omitted in JSON.
- Emit full diagnostics in reports and CLI stderr. In the CLI, write one UTF-8 JSON object per line to stderr for each diagnostic. Keep JSON reports and other requested outputs separate from stderr. For rings provenance retain only nonblocking codes, their stable fields and geometric location. Exclude localized messages, pointers and artifact paths.
- Choose the first reached blocking phase in this order: input, setup, quality, review, publication. Stop before executing a later phase. Control checks can stop execution at a cancellation checkpoint or revision guard. An unexpected exception can reach the adapter at any stage and becomes INTERNAL_ERROR there. Order simultaneous diagnostics in one phase by registry row order, then stage, ring ID, region and pointer, absent first. The first blocking diagnostic supplies the exit code. Warnings have exit 0 and do not authorize bypass of a blocking condition.
- For schema shape errors choose the most specific known contract code for the slot. Use UNSUPPORTED_SCHEMA for a plain integer version outside the supported set, INVALID_SCHEMA for missing or wrongly typed version, INVALID_WORK_AREA for an invalid schema-1 Work Area, and INVALID_RINGS for semantic errors in otherwise structurally valid persisted rings. Compare archive hash and identity mismatches under ARTIFACT_MISMATCH before applying an unverified export opt-in.

## Distinguish similar cases

| Cases | How to choose |
| --- | --- |
| Stale Work Area vs malformed Work Area | Structurally and geometrically valid but incompatible or unbound selection is STALE_WORK_AREA. Invalid geometry or invalid fields are INVALID_WORK_AREA once the schema version is known. A saved path missing on disk is INPUT_NOT_FOUND. An explicit local override can avoid reading that saved file. |
| Open path vs clipping | Emit ROI_BOUNDARY_CONTACT when an independent foreground/segment boundary test establishes contact, even if the contour is also open. If the path is open without established contact, emit OPEN_RING. Both block metric rings. |
| Empty support vs no part | ROI_EMPTY is failed or unusable support/threshold data. NO_PART means usable segmentation without a measurable foreground part. |
| Read failure vs write failure | Input reads and input decode failures are exit 2. Destination write/staging/audit/publication failures are exit 5. Camera acquisition failures use CAMERA_UNAVAILABLE. |
| Wrong review vs bad shape | REVIEW_MISMATCH means evidence of review differs from the current deterministic digest. Ring, fit, calibration and Work Area failures remain errors even if a matching review is supplied. |
| First reference vs stale production setup | A reference operation can proceed with passing intrinsic and plane stages and no previous verification. A fresh verification measurement that fails is REFERENCE_FAILED. Production detection with unusable verification fails STALE_CALIBRATION. |
| Partial publication | DXF_PUBLISHED_REPORT_FAILED is a committed verified DXF with a subsequent report failure. UNPAIRED_REPORT is an independent export whose mandatory report committed before the DXF write failed. COMMIT_DURABILITY_UNKNOWN applies when a final name committed but its directory flush could not be confirmed. Report known actual paths and hashes. |

Requested overlays and diagnostic reports may be written for a failure if their paths are valid, distinct and eligible under overwrite rules. Keep measured rings and DXF destinations untouched on detection failure or a failed export preflight. Naming a destination existing is only an error when the command reaches its publication phase and attempts a non-overwriting commit. An internal GUI preview superseded by an edit is discarded without surfacing an error dialog. A canceled explicit request or rejected stale publication retains its typed diagnostic.
