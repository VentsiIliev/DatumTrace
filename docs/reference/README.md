# Reference checks and screen designs

The reference suite is executable documentation for P1. It is independent of the still-unimplemented application package. The Python cases use synthetic data, analytical values and local library calls. They do not measure the physical rig, publish a package, or establish G1, G2, runtime performance or production CAD export.

| Reference | Contents |
| --- | --- |
| [Calibration](test_calibration_reference.py) | Measured-board point convention, 25 synthetic training views and five fixed hold-out views, known intrinsics/distortion, deterministic hold-out IDs, H orientation and projective-domain examples, rotated reference geometry. |
| [Vision](test_vision_reference.py) | Generated grayscale scenes in dark and light polarities, one-hole mask, outside distractor, boundary-clipped input, exact saddle and plateau boundaries, masked blur and fractional remap. |
| [CAD](test_cad_reference.py) | Finite-line distance, independent signed/big/cross-zero bulge calculations and an actual ezdxf closed-ring write/reopen with a closing bulge. |
| [Qualification](qualification_oracle.py) | Emits a JSON dataset with 90 synthetic capture rows, reference readings, brackets, observations and expected dimensional/topology summary. Its [tests](test_qualification_reference.py) cover valid and failed joins and proper rigid datum registration. |
| [Desktop screen reference](desktop.html) | Workspace, Work Area, calibration, export and capture diagnostics mockups in both themes. Open the HTML directly. Pair with the [interaction specification](../specs/19-desktop-design.md). |

Run from the root with Python, pytest, OpenCV contrib headless, NumPy, SciPy, scikit-image, ezdxf and jsonschema:

```bash
python -m pytest -q docs/contracts/test_contracts.py docs/reference
python docs/reference/qualification_oracle.py > /tmp/datumtrace-qualification-fixture.json
```

When wiring a production module, add integration tests that pass these inputs to that module and compare results to the independent oracles. Keep the hardware, end-to-end FreeCAD and desktop checks in the [verification specification](../specs/11-verification.md). In particular, the reference calibration test exercises fixed known camera data, rather than an actual printed-board capture or the final production robust-fit loop.

The installed package's synthetic CAD fitting integration checks live in [`tests/test_reconstruction.py`](../../tests/test_reconstruction.py). They cover no-fit vertex preservation, sharp-line fitting, full-circle fitting, diagnostic polyline fallback, fitted LINE/ARC/CIRCLE output, signed bulge output, major arcs crossing zero, and entity re-read validation. The export-review tests also exercise review-bound CLI publication in entity mode. These cases do not replace the physical P1/P2 fixture matrix, independent topology review or manual FreeCAD check.

Project generation and worker concurrency checks are in [`tests/test_project_generation.py`](../../tests/test_project_generation.py) and [`tests/test_app_jobs.py`](../../tests/test_app_jobs.py). They cover immutable assets, atomic revision changes, stale revision rejection, serialized publication guards, preview replacement, explicit job priority and obsolete result cancellation. The optional PySide6 workspace and five-stage calibration wizard are implemented in `datumtrace.ui.desktop`; Qt remains unloaded by the headless CLI. CI checks the workspace stages and pre-verification save gate offscreen. Display scaling, viewport mapping and responsiveness still require onscreen verification.

## Verification of the specification fixtures

The P0 contract checks were run with CPython 3.11. The combined reference suite was run with the available CPython 3.12 environment using OpenCV 4.11.0, NumPy 1.26.4, SciPy 1.11.4, scikit-image 0.25.2 and ezdxf 1.4.3. That development environment has multiple installed OpenCV distribution records. It is not the isolated single-wheel headless release environment required by the architecture. Rerun the same cases there as part of implementation verification. The local T4 disc result is documented with its observed bias in the [vision algorithms](../specs/17-vision-algorithms.md#locked-t4-circle-investigation).
