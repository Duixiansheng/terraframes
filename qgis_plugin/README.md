# QGIS integration preview

Run `python qgis_plugin/build_zip.py` from the repository root. The builder checks Python syntax and verifies that the packaged engine matches the upstream source except for relative imports. The resulting `qgis_plugin/terraframes_qgis-preview.zip` can be tested locally.

Test checklist before public submission:
- Confirm the owner's GPL-compatible licensing choice and contact address; include LICENSE and update metadata.
- Test plugin loading/unloading on QGIS 3.44 and check compatible NumPy/Rasterio/Pillow against its GDAL stack.
- Run the upstream regression tests and compare inventory, grid alignment, resume receipts and monthly outputs from the plugin against the original CLI with synthetic and real datasets.
- Test cancellation, partial failures, existing outputs, Unicode paths and layer loading.
- Add Qt6/QGIS 4 support only after actual tests. Provide English documentation and check official requirements.
- Merge reviewed changes before publication so official source and ZIP match.

No changes to the existing desktop application or its release are included in this preview.
