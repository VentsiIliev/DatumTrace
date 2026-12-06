# CLI, settings and storage

Revision 1.3

## Commands

| Command | Contract |
| --- | --- |
| `datumtrace --version` | Print installed package version. |
| `datumtrace diagnostics --device DEVICE --out DIR` | Inventory controls, negotiate resolution and optionally save a source capture and statistics. Report unknown controls. |
| `datumtrace calibrate intrinsics --images DIR --holdout DIR --board FILE -o PROFILE` | Fit and report training and hold-out views. Deduplicate inputs by bytes across the two sets. |
| `datumtrace calibrate plane --image FILE --profile PROFILE --pose-id ID` | Add or replace the plane stage atomically. Invalidate previous verification. |
| `datumtrace verify --image FILE --reference REF --profile PROFILE --session-id ID` | Verify the declared reference feature. Write the evidence atomically for either pass or quality failure. |
| `datumtrace detect IMAGE --profile PROFILE -o RINGS` | Write canonical rings on success and optionally `--overlay PNG` and `--report JSON`. |
| `datumtrace export RINGS` | Create a review-bound offline DXF from canonical rings. Fitting defaults on; `--no-fit` preserves every measured vertex. Preview with `--preview-only --report JSON`; publish with the matching `--reviewed SHA256`. Fitted output supports closed bulge polylines or ordered LINE/ARC/CIRCLE entities and is reopened for topology and fidelity checks before publication. |
| `datumtrace run IMAGE --profile PROFILE` | Chain detection and export. Requires topology review. Optional overlay and report. |
| `datumtrace export RINGS` | Reconstruct independently from canonical rings. Requires topology review and accepts no image, calibration or ROI flags. |
| `datumtrace accuracy --runs DIR --reference CSV --protocol FILE -o RESULTS` | Compare archived [qualification observations](20-qualification-dataset.md#5-running-the-offline-comparison), preserve failures, and calculate the A1 and A2 results. |
| `datumtrace gui --project DIR` | Open or create a project folder. Load Qt only for this command. |

For a file capture without a project record, detect/run require `--capture-session ID --captured-at UTC --confirm-setup`. The user attests that the file belongs to the verified session and matches the supplied profile and imaging setup. The capture time cannot predate verification or be in the future. If any attestation or evidence fails, no production rings are produced. Trusted project capture records provide the same inputs without those flags. The records are referenced by `capture_path` in the project manifest and checked against the source asset and accepted profile. This attestation confirms setup for a saved Work Area. A mismatched signature or pose still requires a new selection, explicit ROI shorthand or explicit full frame.

Use `--reviewed SHA256` on run/export after inspecting a preview. The submitted digest must equal the current review subject digest. It binds the canonical rings hash, canonical CAD candidate hash, reconstruction ID, effective reconstruction settings and optional expected hole count. `--expected-holes N` is optional, nonnegative, and an actual count mismatch always blocks export. Qualification supplies the expected inventory. For headless inspection, run/export support `--preview-only --report JSON` and optional `--review-overlay PNG`. Preview mode does not take a DXF destination or review acknowledgment. Publication mode requires `-o DXF`. The review overlay draws measured and candidate geometry together in the plane frame. A valid preview writes the review digest to the report and may report publication blocks, without writing a DXF. Without acknowledgement publication fails with REVIEW_REQUIRED. A well-formed but different digest fails with REVIEW_MISMATCH. GUI acknowledgement binds to the same snapshot. For synthetic or unverified standalone metric rings, additionally require `--allow-unverified --report FILE`. A malformed verified record is an input error and cannot be bypassed with the flag. Capture-time verification evidence in an archived rings file remains usable after the live rig is invalidated.

Set `--settings FILE` on detect/run/export. CLI accepts a versioned partial settings object. Persisted project settings contain all fields. Explicit flags override applicable values from the file, which override the defaults. Recognize `--threshold auto|0..255`, `--polarity dark|light`, `--flat-field FILE`, `--fit|--no-fit`, `--tolerance MM`, `--origin lower-left|centroid`, `--target cad|cam`, `--polyline-mode bulge|entities`, `--regularize 0|1`, `--splines off`, and `--overwrite`. ROI flags and precedence are in [Work Area](15-work-area.md). Offer fit options only on run/export and image options only on detect/run. The relative Work Area and flat-field paths in a CLI settings file resolve against that file's directory. Project paths resolve from the project root.

| `settings.json` field | Default and constraint |
| --- | --- |
| `threshold`, `polarity` | Defaults `"auto"` and `"dark_on_light"`. Also accept integer 0–255 or polarity `"light_on_dark"` respectively. |
| `work_area_path`, `flat_field_path` | null or relative paths to the selection and flat-field record |
| `flatten` | false, must have a compatible flat-field record when true |
| `fit_enabled`, `tolerance_mm`, `corner_angle_deg` | true, 0.10 (>0 finite), 25.0 (>0 and <180 finite) |
| `origin_mode`, `target`, `polyline_mode` | `"lower_left"` (`"centroid"` also allowed), `"cad"` or `"cam"`, `"bulge"` or `"entities"` |
| `regularize`, `splines` | 1 (0 or 1), `"off"` |
| `expected_holes` | null or a nonnegative integer for review/export |

The flat-field record is schema 1 with `image_path`, `image_sha256`, `imaging_signature`, `pose_id`, `session_id` and `image_size`. Resolve its image path relative to the project root or standalone record directory. `--flat-field` selects the record and enables correction. Verify the source hash and require capture-session, pose and imaging compatibility. Only the consumed detection settings and effective Work Area/hash enter rings provenance. `min_area_mm2` and pixel-perimeter removal are outside the 1.3 schema.

## Exit codes and diagnostics

| Exit | Meaning |
| --- | --- |
| 0 | Requested operation completed. |
| 2 | Invalid argument, input file, schema, mismatched artifact digests or invalid work-area geometry. |
| 3 | Missing, incompatible or stale calibration/session or saved Work Area. |
| 4 | Quality, geometry or review failure, including a failed reference check, expected topology mismatch and all blocking clipping diagnostics. |
| 5 | Destination I/O, overwrite, audit or publication failure. |

Evaluate input syntax/schema before setup, setup before processing quality, and quality/review before destination publication. Apply the phase and exit precedence in the [diagnostic contract](../contracts/diagnostics.md). Write one full JSON diagnostic per line to stderr. On a quality failure a requested diagnostic overlay/report may be written but production rings and a new DXF may not be published. Warnings are descriptive unless specified as review-required. `FIT_FALLBACK` is an explicit warning. Stale and blocking quality diagnostics cannot be acknowledged away.

## Persistence and commit points

Projects are canonical folders. Preserve original bytes in an immutable asset. Stage changed JSON and assets in a new revision generation, flush them before atomically replacing root `manifest.json`, and flush the parent directory after the commit. The old manifest and its assets remain readable until the switch. References are root-relative, cannot traverse outside the root, and cannot escape through symbolic links. Resolve and verify paths before use. Serialize project writes under the project commit lock and check the expected revision at publication. On interrupted save, reopen the last committed manifest. A settings path and manifest Work Area path disagreeing is an input error. Project packaging as one file is deferred.

For CLI DXF export, prepare the audited DXF and, if requested, stage and flush its report with the prospective DXF hash before publishing. Without overwrite use an atomic no-replace publication on the same filesystem. A concurrent writer cannot be overwritten. With explicit overwrite use atomic replacement. Audit, validation, staging and stale revision failures preserve the previous DXF. For verified capture, once the DXF is published, publish its report separately. If report publication fails afterward, exit 5 and report `DXF_PUBLISHED_REPORT_FAILED` with the actual DXF path/hash on stderr. Do not remove the committed DXF or present an older report as current. For synthetic or unverified input, publish the mandatory provenance report first. Report publication failure leaves the DXF untouched. If DXF publication then fails, exit 5 with `UNPAIRED_REPORT`, identify the committed report and classify it as unpaired until its prospective hash matches an actual exported file. A failed operation may write requested diagnostics to a report path under the same overwrite rules. Verify report hash pairing on read. Signal cancellation before the commit leaves destinations untouched.
