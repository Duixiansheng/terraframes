"""TerraFrames QGIS integration."""
def classFactory(iface):
    from .plugin import TerraFramesPlugin
    return TerraFramesPlugin(iface)
