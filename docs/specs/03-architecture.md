# Architecture

Revision 1.3

Use a `src` layout and setuptools. The CLI calls the plain-Python `app` facade. The desktop entry point loads the optional GUI, whose business operations and shared types come exclusively from that facade. Domain modules and the facade import no Qt. Camera access and GUI imports occur only when an operation explicitly needs them.

| Module | Responsibility |
| --- | --- |
| `capture` | V4L2 diagnostics, camera and file sources, immutable grayscale frames and byte provenance |
| `calibration` | Intrinsics, plane mapping, quality and reference feature measurement |
| `vision` | Undistortion, Work Area rasterization, preprocessing, contours and pixel diagnostics |
| `geometry` | Shared immutable types, metric transform, rings, fitting and validation |
| `export` | DXF encoding, audit, independent re-read and staged publication |
| `project` | Versioned schemas, project assets, manifest and atomic persistence |
| `report` | Full-size overlays, measurement reports and accuracy comparison |
| `app` | Orchestration, state and revision rules, review, worker queue and public API |
| `ui` | Qt widgets, viewport mapping and signal adapter |

Copy arrays at public ownership boundaries and expose read-only buffers with no shared writable backing. Pass settings, session and Work Area explicitly. No global mutable settings. UI widgets are touched only on the UI thread. Use one worker and marshal immutable results back through the UI adapter. Pure or fixture-based tests run without a camera, display or private assets.

Runtime dependencies are OpenCV contrib headless (only one OpenCV distribution), NumPy, SciPy, scikit-image, Shapely and ezdxf. The GUI extra adds PySide6. Development tools include pytest, pytest-qt, Ruff, mypy and build.
