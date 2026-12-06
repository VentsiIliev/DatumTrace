# Desktop responsiveness and Work Area processing

Issue [#29](https://github.com/VentsiIliev/DatumTrace/issues/29) records T11, T12 and T38 for A5. The inputs are synthetic. The measurements do not establish physical capture accuracy or a supported part envelope.

## Procedure

Install the Python 3.11 development and GUI extras with `python -m pip install -e '.[dev,gui,gui-test]'`. Run each mode as a separate process, in order, from the checkout with other benchmark and test processes stopped.

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src .venv/bin/python benchmarks/desktop_responsiveness.py cancel > /tmp/datumtrace-29-cancel.json
QT_QPA_PLATFORM=offscreen PYTHONPATH=src .venv/bin/python benchmarks/desktop_responsiveness.py full-frame > /tmp/datumtrace-29-full.json
QT_QPA_PLATFORM=offscreen PYTHONPATH=src .venv/bin/python benchmarks/desktop_responsiveness.py cropped > /tmp/datumtrace-29-cropped.json
```

- **T11.** Open the real CAD export dialog on an archived software fixture. Pause its background publication call at a test barrier before it can commit. Record a precise 20 ms Qt heartbeat for one second while the worker is paused, including the gaps at the beginning and end of the observation. Click the real Cancel button while the worker is active, then release the barrier and check the cancellation diagnostic and absent DXF. CI exercises the same Cancel control during a slow job and checks the outcome without a timing threshold.
- **T12.** Each preview run starts immediately before submission to the production single worker and ends after the first Qt paint of the updated overlay in a 960 × 540 preview widget. It includes the worker's default 250 ms debounce, production detection, full-size PNG generation, the 30 ms GUI completion poll, and PNG decoding, scaling and painting. The initial request in each process contains its first remap. The 30 following requests measure a warm process. The implementation builds the remap for every request. With 30 warm observations the nearest-rank p95 is the 29th sorted sample.
- **T38.** Both modes use the same generated 1920 × 1080 frame, nonidentity calibration, fixed threshold of 128, dark foreground, flat field off and a 10 px safety margin. Both contain the same L-shaped outer ring and one hole. The cropped rectangle covers `[640, 1280) × [300, 780)` in undistorted pixel coordinates. Compare the detector's valid selected centers and crop footprint as well as time inside the facade. Undistortion and overlay generation still operate on the full frame. Recorded times apply to this input and runtime.

The preview harness exercises the production facade and worker and paints the actual detector output. The workspace's Detect action is still a placeholder, so the finished workspace's request-to-paint path and its on-screen release checks remain pending.

## Results on IlV, 6 December 2026

Intel Core i7-13620H (10 cores, 16 logical CPUs), 31 GiB visible RAM, Ubuntu 24.04.3 LTS, Linux 6.14.0-rt3 x86-64. Python 3.11.14, Qt 6.12.1 with the offscreen platform, OpenCV 5.1.0.95 with 14 threads, NumPy 2.4.6, SciPy 1.17.1, scikit-image 0.26.0 and Shapely 2.2.0. See the [complete samples and input fingerprints](desktop-performance-samples.json).

| Mode | Crop pixels | Valid selected centers | First-map preview | Warm preview median | Warm preview p95 | First-map detect | Warm detect median | Warm detect p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full frame | 2,073,600 | 2,073,600 (100%) | 3,512.5 ms | 3,707.9 ms | 3,816.1 ms | 3,244.7 ms | 3,439.6 ms | 3,528.8 ms |
| Cropped Work Area | 307,200 | 307,200 (14.81%) | 800.7 ms | 800.2 ms | 831.7 ms | 522.2 ms | 521.6 ms | 546.3 ms |

T11 met the 100 ms gap limit on this machine. The largest observed gap was 21.0 ms. Qt dispatched Cancel in 0.26 ms, while the worker was still paused. After the worker resumed, it reported cancellation and produced no DXF.

T12's measured warm p95 was below 1.0 s for the cropped Work Area and above it for full-frame mode. All 62 timed preview requests produced a full-size overlay and the expected topology. The full-frame result misses the A5 timing target. The on-screen workspace run, camera and physical checks, and manual FreeCAD checks were skipped.

An untimed rerun compared the two modes point by point. Both returned 1,192 outer vertices and 220 hole vertices in the same order. The largest displacement was 2.85 × 10⁻¹⁴ mm, within the 10⁻⁶ mm comparison tolerance. The sample file keeps separate geometry hashes because the floating-point coordinates differed at that scale.

## Software verification

```bash
PYTHONPATH=src QT_QPA_PLATFORM=offscreen PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q docs/contracts/test_contracts.py docs/reference tests
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m mypy src/datumtrace
.venv/bin/python -m build --no-isolation --wheel --sdist --outdir /tmp/datumtrace-m6a4/dist
```

Python 3.11.14 passed all 256 tests. Ruff and mypy passed. The wheel and sdist built successfully. The installed wheel's `datumtrace --version` and `datumtrace --help` ran from outside the checkout in a Python 3.11 environment without PySide6 or a display.
