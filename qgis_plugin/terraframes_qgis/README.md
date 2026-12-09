# TerraFrames for QGIS

TerraFrames inventories local GeoTIFFs, aligns them to a reference grid, and
computes monthly means and valid-observation counts. Use the TerraFrames menu
or toolbar action. Choose a local reference GeoTIFF and a separate output folder.

Requires NumPy, Rasterio and Pillow in the QGIS Python environment. Use compatible
builds and do not replace QGIS's GDAL or NumPy to install these dependencies.
The QGIS 3.44 Linux preview was tested. See the
[installation and recovery guide](https://github.com/Duixiansheng/terraframes/tree/qgis-plugin-preview/qgis_plugin)
for tested versions and known limits.

Alignment can reuse verified results from a previous run in the same folder.
Monthly processing does not overwrite existing composites. Cancel from QGIS Task
Manager; running workers may take until a block boundary to stop.
