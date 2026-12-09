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


## License

SPDX-License-Identifier: GPL-2.0-or-later

This QGIS plugin, including the TerraFrames engine copies bundled in its
`engine/` directory, is free software: you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the Free
Software Foundation, either version 2 of the License, or (at your option) any
later version. See [LICENSE](LICENSE) for the complete version 2 text and
warranty disclaimer.

This notice covers the QGIS plugin distribution only. It does not change the
licensing status of other files, assets or standalone releases in this repository.
