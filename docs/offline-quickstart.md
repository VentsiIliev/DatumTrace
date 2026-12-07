# Reproduce a DatumTrace DXF offline

This example starts with an archived synthetic square in millimetres. It demonstrates geometry review and DXF export without a camera or calibration files. The [fixture documentation](contracts/fixtures/README.md) records its origin. See the [package review](evidence/package-review-8415bbd.md) for the tested versions and independent import result.

Run the following from the DatumTrace checkout on Linux with Python 3.11 and virtual environment support. The commands create an isolated workspace and preserve all results there.

```bash
sample_dir=$(mktemp -d)
python3.11 -m venv "$sample_dir/venv"
"$sample_dir/venv/bin/python" -m pip install .
cp docs/contracts/fixtures/synthetic_rings.json "$sample_dir/"
cd "$sample_dir"
```

Generate a preview and inspect `overlay.png` and `preview.json`. The preview records the hash of the geometry and settings you are reviewing.

```bash
./venv/bin/datumtrace export synthetic_rings.json \
  --no-fit --allow-unverified --preview-only \
  --report preview.json --review-overlay overlay.png
```

After reviewing the candidate, publish it with the matching hash. The baseline `--no-fit` mode preserves the measured ring vertices. `--allow-unverified` identifies the archived input as suitable for this synthetic example. The report retains its provenance.

```bash
review=$(./venv/bin/python -c 'import json; print(json.load(open("preview.json"))["review_sha256"])')
./venv/bin/datumtrace export synthetic_rings.json \
  --no-fit --allow-unverified --reviewed "$review" \
  --report export.json -o sample.dxf
```

Open `sample.dxf` in FreeCAD and inspect the bounds. Expect one closed four-vertex polyline on the `OUTER` layer with 27 × 27 mm bounds and no holes. `export.json` records the successful audit and the SHA-256 of your generated DXF. The example verifies export of synthetic geometry. Camera accuracy, Work Area coverage, and the supported physical envelope require separate rig measurements.
