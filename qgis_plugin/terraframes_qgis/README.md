# TerraFrames for QGIS – experimental preview

Local GeoTIFF inventory, reference-grid alignment (including resume receipts), and monthly mean / valid-observation count compositing. The engine is copied from the desktop project with package-relative imports; no numerical algorithm changes are intended.

Use the TerraFrames menu after installing the preview ZIP via QGIS Plugins > Manage and Install Plugins > Install from ZIP. Select an input folder, a local reference GeoTIFF (or the active raster), and a separate output folder. Choose the operation and run it. QGIS Task Manager handles cancellation. Output reports remain on disk; optional layer loading only adds valid completed rasters, never removes existing layers.

Requires a QGIS 3.44 Python environment with compatible NumPy, Rasterio and Pillow. No libraries are installed automatically. Avoid installing binary packages blindly into QGIS. The desktop project's pinned versions are not a guarantee of compatibility with QGIS's bundled GDAL.

Preview limitations: full reference extent only; sample-book previews, crop window, detailed per-job UI, Qt6/QGIS 4 and cross-platform runtime tests are not included yet. Monthly products cannot be overwritten; choose a fresh output folder. Alignment can resume from its own receipts. Input rasters are opened read-only.

Not ready for public submission: the upstream repository has no LICENSE, author contact and release permission require owner confirmation, and runtime testing on QGIS has not been completed. Do not upload this preview to the official repository. AI assisted the integration.
