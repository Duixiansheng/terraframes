# TerraFrames for QGIS 3.44 LTR

TerraFrames inventories GeoTIFF collections, aligns them to a reference grid,
and produces monthly means and per-pixel valid-observation counts. It uses the
same engine as the standalone TerraFrames CLI. The plugin is experimental.

## Test the preview

1. From the repository root, run `python qgis_plugin/build_zip.py`.
2. In QGIS, select **Plugins → Manage and Install Plugins → Install from ZIP**
   and choose `qgis_plugin/terraframes_qgis-preview.zip`.
3. Open **Plugins → TerraFrames**. Choose the operation, an input directory,
   a local reference GeoTIFF and a separate output directory. For alignment or
   monthly composites, optionally enable **Load completed rasters into QGIS**.

NumPy, Rasterio and Pillow must be importable **in QGIS's Python**, not just in
a separate terminal Python. Use Rasterio built for the matching GDAL/NumPy stack
from the same package channel where possible. Do not overwrite QGIS's bundled
GDAL or NumPy to install the plugin. Linux has been tested with QGIS 3.44.16,
GDAL 3.10.3, Rasterio 1.4.3, NumPy 2.2.4 and Pillow 11.1.0. Windows OSGeo4W and
macOS dependency setup have not yet been verified.

## Outputs and recovery

- Inventory writes `inventory.csv` and reports files it could not read.
- Alignment writes TIFFs, a report and SQLite receipts. Rerun with the same
  inputs and settings in the same output directory to reuse verified TIFFs.
- Monthly composites intentionally do not overwrite existing TIFFs and do not
  have alignment-style receipts. Use a new directory for a clean rerun.
- Cancel from the QGIS Task Manager. New jobs stop being submitted. Jobs that
  already started may finish or be cancelled at a raster-block boundary; the
  resulting report records already committed alignment and monthly products.

## Release checklist (no upload performed by the builder)

- Confirm the owner-approved public contact email, homepage, source and tracker links.
  The plugin and its bundled engine are licensed [GPL-2.0-or-later](terraframes_qgis/README.md#license).
- Verify on Windows and macOS, and try a representative real dataset as well
  as the synthetic regression cases.
- Confirm the published source matches the packaged files. After completing
  review, set `experimental=False` for a stable release and run
  `python qgis_plugin/build_zip.py --release` locally.
- Only upload after the repository owner approves publishing.

From the repository root:
`python -m unittest -v test_processing` and
`python -m unittest discover -s qgis_plugin -p test_build_zip.py -v`.

## Time-series coverage audit (0.2.0 development)

Choose **Coverage audit / 时序覆盖诊断**. Supply the directory of TerraFrames
monthly composite GeoTIFFs (not the original scenes), the original source band,
and minimum valid observations per pixel per month. No reference is needed;
all inputs must already have the same grid. Months without a composite between
the first and last available month count as unsupported, but the tool cannot
infer missing months outside that range. Duplicates and mismatched grids stop
rather than silently selecting or resampling a file.

The output folder contains `coverage-audit/coverage.tif` with bands for months
with any valid observation, months meeting the threshold, and longest
consecutive unsupported streak. Zero is meaningful. `monthly-coverage.csv`
distinguishes a missing monthly file from an existing file with incomplete
coverage. Percentages use the entire output grid, not an AOI mask. Counts
measure support in the input observations, not independence or cloud quality.
