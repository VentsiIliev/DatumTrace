# Packaging, distribution and dependency review

Revision 1.3 · P2 · M7 · [Release deliverables](14-delivery.md)

This specification establishes a release procedure and evidence requirements. It does not publish an artifact, select a commercial license, or claim that any distribution has passed review.

## 1. Build targets and installation

The MVP release targets the supported Linux and Python 3.11 configuration. Record the distro, architecture, minimum system libraries and tested camera/FreeCAD versions from the actual release matrix. Do not claim environments that have not been tested.

| Target | Contents | Verification |
| --- | --- | --- |
| Source distribution | Project code, license files and build metadata sufficient to build the wheel. Public sample data may be a separate release artifact. | Build a wheel from the sdist in isolation and confirm required package assets are present. |
| Core wheel | CLI and application/domain Python modules. Runtime dependencies are declared rather than copied. | Install into a clean environment from outside repository root. Run `datumtrace --version`, headless help and the offline sample. Confirm no Qt import or display requirement for headless commands. |
| GUI extra | Same project distribution with the optional approved Qt dependency set. | Install the pinned GUI environment separately. Check startup offscreen and in a real supported Linux desktop. Run import, capture, Work Area, verification, review and export interactions. |
| Samples | Independently sourced images, settings, archived rings, reports, DXF and a version-matched walkthrough. | Verify hashes, run the archived sample without the rig, and compare the documented expected outputs. Keep synthetic and physically verified samples clearly labeled. |

Use the setuptools `src` layout and a `datumtrace` console entry point defined in `pyproject.toml` when M0a creates the package. Keep the project version in one source. Dependency constraints for clean install are defined by the declared supported matrix. Record exact package filenames, platform tags and hashes in the release evidence. Avoid relying on globally installed packages. Vendor or bundle binaries only under a separately reviewed release plan. [PyPA packaging guide](https://packaging.python.org/en/latest/tutorials/packaging-projects/)

## 2. Dependency inventory and license review

Build the inventory from the resolved artifacts separately for CLI and GUI. One row per direct/transitive Python dependency or bundled native component records name, version, wheel/platform, origin URL/hash, declared license expression, license/notice paths, distribution mode, obligations to review, evidence link and reviewer status. Inspect the built wheels and native libraries, including dynamically loaded plugins. A package index classifier does not replace the license text and contents of the artifact actually shipped. Keep DatumTrace's own MIT license, dependency notices and sample licenses identifiable. Use package license expression metadata for the distribution it describes. [PyPA license expressions](https://packaging.python.org/en/latest/specifications/license-expression/)

| Review area | Required action before distribution |
| --- | --- |
| Qt for Python | Choose the packaging/channel and applicable edition explicitly. Inventory PySide6, Shiboken and actual Qt modules/plugins. Review the terms and applicable redistribution, notice, library replacement/relinking or source obligations for the selected distribution. If choosing a commercial edition, verify the approved installation source and entitlement. |
| OpenCV and codecs | Inspect the chosen headless contrib wheel, its notices and shipped codecs/native components. Keep only the one approved OpenCV Python distribution in the environment. |
| Numeric and geometry stack | Inspect NumPy, SciPy, scikit-image, Shapely/GEOS and ezdxf plus their resolved transitive packages and native libraries. Record the license texts from the intended platform artifacts. |
| Assets and documentation | Record authorship, rights or independently produced provenance for captures, reference parts, documentation, fonts, icons and example DXF. Keep employer/customer material out of public packages. |

Qt documents both community and commercial distributions. Select the track after reviewing the actual modules and distribution channel with the owner and an appropriate reviewer. A community install, separately installed dependency, one-file bundle and app-store package can have different review requirements. Keep this release step pending until the exact packages and channel are known. [Qt for Python distribution information](https://doc.qt.io/qtforpython-6/commercial/index.html) · [Qt open-source obligations](https://www.qt.io/development/open-source-lgpl-obligations) · [OpenCV wheel project](https://github.com/opencv/opencv-python)

## 3. Build and publication gates

1. Start from the approved immutable commit. Record package versions and dependency/artifact hashes. Run the conformance, round-trip, lint and supported test matrix. Record tooling versions and skipped manual/hardware checks.
2. Build the sdist and wheel in an isolated environment; check both using the chosen packaging validation tool. Install the exact built wheel into clean CLI and GUI environments. Open the sample DXF independently in FreeCAD and retain observed results.
3. Attach versioned README, release notes, artifact SHA-256, license inventory and qualification status. A validated MVP release needs owner-reviewed G1 and passing A1/A2 G2, plus the required release evidence. An experimental demonstration is labeled visibly and reports actual limitations.
4. Obtain owner approval for naming, channel, license determination and exact artifacts before publication. Use the approved account/channel and least-privilege publishing credentials. Verify the downloadable artifact hashes after publication. If the channel allows withdrawal, preserve the evidence bundle and mark a defective release withdrawn rather than silently replacing identical version identifiers.

No release channels or formats beyond the above are committed by this spec. Standalone bundles, distro packaging and commercial distribution are later decisions after the dependency and entitlement review.
