# DatumTrace package review candidate

Issue #33 · 7 December 2026 · Source commit `8415bbdf73e6d3107145c8c09cc86b6f7acb2a81`

The core and GUI checks below used Ubuntu 24.04.3 LTS on x86-64, Linux `6.14.0-rt3`, glibc `2.39`, Python `3.11.14`, pip `24.0`, build `1.6.1`, isolated setuptools `84.2.1`, and Twine `7.0.0`. This is the tested system. The Linux tags in the dependency inventory describe the downloaded wheels. Minimum supported system libraries still need a separate check.

| Artifact | SHA-256 |
| --- | --- |
| `datumtrace-0.1.0-py3-none-any.whl` | `c24398c80a5a1f375ef8bdac0bec065e8f94edf78abc71477781e31a7d0e18f2` |
| `datumtrace-0.1.0.tar.gz` | `70c8da66686f95b1842c6eb9766e732d5557773920bb33da94d0cc59ad9e8f2b` |

The local review bundle is in `data/local/release-review-8415bbd/`. It contains the exact artifacts, `SHA256SUMS`, pip install reports, the native file inventory, and the synthetic export evidence. Verify it with `sha256sum -c SHA256SUMS` from that directory. The current package metadata identifies the candidate as `0.1.0`.

## Verification

- Exported the tracked tree with `git archive HEAD`, excluding local project files. Ran `python -m build --outdir DIST SOURCE` against the extracted commit. The isolated wheel build used the sdist. Ran `python -m twine check --strict DIST/*` successfully on both files.
- Created separate Python 3.11 virtual environments. From a temporary directory, installed the exact wheel and the same wheel with `[gui]` using `python -m pip install --report FILE WHEEL`. Both passed `python -m pip check` with `PYTHONPATH` unset. Both resolved the same core wheel hashes. The core environment had no PySide6 and exactly one `cv2` provider, `opencv-contrib-python-headless==5.1.0.95`.
- With `DISPLAY`, `WAYLAND_DISPLAY`, and `PYTHONPATH` unset, ran the core console entry point with `--version` and `--help`. Previewed and then exported `docs/contracts/fixtures/synthetic_rings.json` offline using `--no-fit --allow-unverified` and the preview digest. Reopening with ezdxf found one closed four-vertex R2010 `LWPOLYLINE` on `OUTER` in millimetres. FreeCADCmd 1.1.4 independently imported one polyline with 27 × 27 mm bounds and reported no unsupported features in this sample.
- Using the installed wheel and PySide6 6.12.1, showed the workspace and drove archived-ring review and DXF export offscreen, under Xvfb/X11, and on the Ubuntu X11 desktop. The three previews passed the archive review and export audit. These checks cover the synthetic offline interaction. Physical camera capture, calibration and Work Area operation, manual FreeCAD checks of the fitted modes, and physical qualification were outside this package check.
- Ran `env -u PYTHONPATH QT_QPA_PLATFORM=offscreen PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q docs/contracts/test_contracts.py docs/reference tests` with 280 passes. Ruff lint and format checks and `mypy src/datumtrace` passed.

## Dependency review

[Exact dependency inventory](package-dependencies-8415bbd.tsv) records the core and GUI wheels, artifact hashes, PyPI origins, declared license metadata and notice paths found in the artifacts. The local bundle includes `native-components.tsv` with 725 file-level entries from the installed wheel records, including Qt plugins and shared libraries. File-level component license mapping remains pending. The DatumTrace wheel includes its own MIT license under `datumtrace-0.1.0.dist-info/licenses/LICENSE` and refers to dependencies through package metadata.

| Area | Observed | Pending review |
| --- | --- | --- |
| Qt | Tested the community wheels retrieved separately from PyPI. The `gui` extra resolved PySide6, Essentials, Addons, Shiboken, PDF and WebEngine. The inventory records their declared license alternatives. | Choose the distribution channel and applicable license terms. Map the Qt components and any required notices, corresponding-source access, replacement/relinking terms, or commercial entitlement to that channel. The metadata and smoke tests leave these decisions open. |
| OpenCV | One headless contrib wheel. Its notices are listed in the inventory. It ships FFmpeg libraries, AV1/VPx codecs and OpenBLAS among its native libraries. | Review the bundled codec and runtime terms and notice obligations for the selected channel. |
| Numeric and geometry | Inventory includes NumPy and SciPy native runtimes, Shapely's GEOS libraries and notices, and ezdxf. | Map native libraries to the notices and confirm obligations for the exact wheels. |
| Project assets | The candidate was assembled from tracked source and packaging files. The offline check used the repository's synthetic contract fixture. | Review the provenance and proposed license of any additional public demo assets under #34. |

References for channel review include [Qt’s community and commercial distributions](https://doc.qt.io/qtforpython-6/commercial/index.html), [Qt’s open-source obligations](https://www.qt.io/development/open-source-lgpl-obligations), and [OpenCV’s Python wheel packaging](https://github.com/opencv/opencv-python).

Issue #33 remains pending the exact channel and component/license review. The evidence supports an unpublished build candidate. Validated publication under #35 requires the remaining release and physical evidence and explicit owner approval.
