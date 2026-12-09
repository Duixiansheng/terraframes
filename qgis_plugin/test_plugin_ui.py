"""Run with QGIS's Python: python -m unittest discover -s qgis_plugin -p test_plugin_ui.py"""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

try:
    from qgis.core import Qgis, QgsApplication
except ImportError:
    QgsApplication = None
else:
    from qgis.PyQt.QtCore import QCoreApplication, QEvent, QTimer
    from qgis.PyQt.QtWidgets import QApplication, QMainWindow

    from terraframes_qgis.plugin import JobDialog, TerraFramesPlugin


@unittest.skipIf(QgsApplication is None, "Requires PyQGIS")
class PluginUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QgsApplication.instance() or QgsApplication([], True)

    def summary(self, operation, report, *, success=True, cancelled=False, error=""):
        iface = Mock()
        plugin = TerraFramesPlugin(iface)
        task = SimpleNamespace(
            error=error,
            isCanceled=lambda: cancelled,
            report=report,
            config={"operation": operation, "output": Path("output"), "load": False},
        )
        plugin.done(task, success)
        call = iface.messageBar().pushMessage.call_args
        return call.args[1], call.kwargs["level"]

    def test_inventory_counts_read_failures(self):
        text, level = self.summary("inventory", {"files": 5, "counts": {"读取失败": 1}})
        self.assertIn("1 failed", text)
        self.assertEqual(level, Qgis.Warning)

    def test_all_failed_are_not_reported_as_success(self):
        text, level = self.summary("inventory", {"files": 2, "counts": {"读取失败": 2}})
        self.assertIn("No successful jobs", text)
        self.assertEqual(level, Qgis.Critical)
        text, level = self.summary("monthly", {"files": 3, "jobs": [{"state": "failed"}]})
        self.assertIn("1 failed (months)", text)
        self.assertEqual(level, Qgis.Critical)

    def test_cancellation_and_unexpected_failures_are_distinct(self):
        text, level = self.summary(
            "align", {"cancelled": True, "jobs": [{"state": "completed"}]}, success=False,
        )
        self.assertIn("Task cancelled. 1 new outputs written.", text)
        self.assertEqual(level, Qgis.Warning)
        text, level = self.summary("inventory", None, success=False, error="Broken input")
        self.assertIn("Task failed.", text)
        self.assertEqual(level, Qgis.Critical)

    def test_rejected_dialogs_do_not_remain_in_main_window(self):
        try:
            import numpy  # noqa: F401
            import PIL  # noqa: F401
            import rasterio  # noqa: F401
        except ImportError:
            self.skipTest("Requires TerraFrames raster dependencies to open the dialog")
        window = QMainWindow()
        plugin = TerraFramesPlugin(SimpleNamespace(mainWindow=lambda: window))
        for _ in range(3):
            QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
            plugin.open()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(window.findChildren(JobDialog), [])
