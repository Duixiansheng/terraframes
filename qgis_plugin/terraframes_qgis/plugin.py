"""QGIS UI for the existing TerraFrames processing engine."""
from datetime import date
from pathlib import Path
import traceback

from qgis.PyQt.QtWidgets import (
    QAction, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from qgis.core import QgsApplication, QgsMessageLog, QgsRasterLayer, QgsProject, QgsTask, Qgis


TEMPORAL_TOOLS = {
    "trend": "Linear trend / 年化线性趋势",
    "variability": "Inter-month variability / 月际波动",
    "extremes": "Extreme month timing / 极值月份",
    "absolute_change": "Absolute change / 两期绝对差值",
    "percent_change": "Percent change / 两期相对变化",
    "yearly_compare": "Same-month year on year / 同月同比",
}
INPUT_TOOLS = {
    "grid_audit": "Reference-grid audit / 参考格网体检",
    "duplicate_audit": "Exact duplicates / 重复文件核查",
    "metadata_audit": "Band metadata audit / 波段元数据核查",
    "calendar_audit": "Acquisition calendar / 影像日期日历",
}
PAIR_TOOLS = {"absolute_change", "percent_change"}
LEGACY_TOOLS = {"inventory", "align", "monthly"}
DYNAMIC_TOOLS = TEMPORAL_TOOLS.keys() | INPUT_TOOLS.keys()


class JobDialog(QDialog):
    def __init__(self, iface):
        super().__init__(iface.mainWindow())
        self.setWindowTitle("TerraFrames – GeoTIFF processing")
        self.resize(640, 300)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.form = form
        layout.addLayout(form)
        self.operation = QComboBox()
        for label, value in [("Inventory / 影像盘点", "inventory"),
                             ("Grid alignment / 格网对齐", "align"),
                             ("Monthly composite / 月度合成", "monthly"),
                             ("Coverage audit / 时序覆盖诊断", "coverage")]:
            self.operation.addItem(label, value)
        for value, label in {**INPUT_TOOLS, **TEMPORAL_TOOLS}.items():
            self.operation.addItem(label, value)
        form.addRow("Operation / 操作", self.operation)
        self.folder = QLineEdit()
        self.reference = QLineEdit()
        self.output = QLineEdit()
        form.addRow("Input folder / 输入目录", self.path_row(self.folder, False))
        ref_row = self.path_row(self.reference, True)
        current = QPushButton("Use active raster")
        current.clicked.connect(lambda: self.use_layer(iface))
        ref_row.layout().addWidget(current)
        self.ref_row = ref_row
        form.addRow("Reference / 参考影像", ref_row)
        form.addRow("Output folder / 输出目录", self.path_row(self.output, False))
        self.resampling = QComboBox()
        self.resampling.addItems(["nearest", "bilinear", "average"])
        form.addRow("Resampling / 重采样", self.resampling)
        self.workers = QSpinBox()
        self.workers.setRange(1, 32)
        self.workers.setValue(2)
        form.addRow("Workers / 并行数", self.workers)
        self.memory = QSpinBox()
        self.memory.setRange(128, 16384)
        self.memory.setValue(512)
        form.addRow("Memory budget (MiB)", self.memory)
        self.band = QSpinBox()
        self.band.setRange(1, 65535)
        form.addRow("Source band / 源波段", self.band)
        self.minimum = QSpinBox()
        self.minimum.setRange(1, 65535)
        self.minimum.setValue(2)
        self.minimum.setToolTip("Minimum valid observations per pixel and month. Input is the monthly-composite folder.")
        form.addRow("Minimum observations / 每月最少有效观测", self.minimum)
        self.month_a = QLineEdit()
        self.month_b = QLineEdit()
        self.month_a.setPlaceholderText("YYYY-MM")
        self.month_b.setPlaceholderText("YYYY-MM")
        form.addRow("Baseline month / 基期", self.month_a)
        form.addRow("Target month / 目标期", self.month_b)
        self.year = QSpinBox()
        self.year.setRange(0, 9999)
        self.year.setSpecialValueText("Latest available year / 最新可用年")
        form.addRow("Target year / 目标年", self.year)
        self.recursive = QCheckBox("Include subfolders / 包含子目录")
        self.recursive.setChecked(True)
        form.addRow(self.recursive)
        self.load = QCheckBox("Load completed rasters into QGIS / 加载成果")
        form.addRow(self.load)
        layout.addWidget(QLabel("Inputs are read-only. Use a separate output folder."))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.operation.currentIndexChanged.connect(self.sync)
        self.sync()

    def path_row(self, edit, file_mode):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(edit)
        button = QPushButton("Browse…")
        def browse():
            if file_mode:
                value, _ = QFileDialog.getOpenFileName(self, "Reference GeoTIFF", edit.text(), "GeoTIFF (*.tif *.tiff)")
            else:
                value = QFileDialog.getExistingDirectory(self, "Select folder", edit.text())
            if value:
                edit.setText(value)
        button.clicked.connect(browse)
        layout.addWidget(button)
        return row

    def use_layer(self, iface):
        layer = iface.activeLayer()
        if isinstance(layer, QgsRasterLayer):
            source = Path(layer.source())
            if source.is_file() and source.suffix.lower() in (".tif", ".tiff"):
                self.reference.setText(str(source))
                if not self.folder.text():
                    self.folder.setText(str(source.parent))
                return
        QMessageBox.warning(self, "TerraFrames", "Select a local GeoTIFF raster layer first.")

    def sync(self):
        op = self.operation.currentData()
        self.ref_row.setEnabled(op in LEGACY_TOOLS or op == "grid_audit")
        self.resampling.setEnabled(op in ("align", "monthly"))
        self.memory.setEnabled(op in ("align", "monthly"))
        self.workers.setEnabled(op in LEGACY_TOOLS)
        self.band.setEnabled(op in ("monthly", "coverage", "metadata_audit") or op in TEMPORAL_TOOLS)
        self.minimum.setEnabled(op == "coverage" or op in TEMPORAL_TOOLS)
        self.load.setEnabled(op not in INPUT_TOOLS and op != "inventory")
        for widget, enabled in ((self.month_a, op in PAIR_TOOLS),
                                (self.month_b, op in PAIR_TOOLS),
                                (self.year, op == "yearly_compare")):
            label = self.form.labelForField(widget)
            widget.setVisible(enabled)
            if label is not None:
                label.setVisible(enabled)

    def validate(self):
        try:
            op = self.operation.currentData()
            needs_ref = op in LEGACY_TOOLS or op == "grid_audit"
            if not all(e.text().strip() for e in (self.folder, self.output)) or (needs_ref and not self.reference.text().strip()):
                raise ValueError("Select the input and output folders, and a reference where required.")
            folder, output = (Path(e.text().strip()).resolve() for e in (self.folder, self.output))
            reference = Path(self.reference.text().strip()).resolve() if needs_ref else None
            if not folder.is_dir():
                raise ValueError("Input folder must exist.")
            if reference is not None and (not reference.is_file() or reference.suffix.lower() not in (".tif", ".tiff")):
                raise ValueError("Reference must be a local GeoTIFF.")
            if output == folder or folder.is_relative_to(output):
                raise ValueError("Output must not be the input folder or its ancestor.")
            if reference is not None and reference.is_relative_to(output):
                raise ValueError("Reference must not be inside the output folder.")
            if output.exists() and not output.is_dir():
                raise ValueError("Output must be a directory.")
            month_a, month_b = self.month_a.text().strip(), self.month_b.text().strip()
            if op in PAIR_TOOLS:
                try:
                    dates = [date.fromisoformat(value + "-01") for value in (month_a, month_b)]
                    if not all(len(value) == 7 for value in (month_a, month_b)) or dates[0] >= dates[1]:
                        raise ValueError()
                except ValueError:
                    raise ValueError("Select two months as YYYY-MM, with baseline before target.") from None
            if op == "yearly_compare" and self.year.value() == 1:
                raise ValueError("The target year must be at least 2, or select latest.")
            self.config = dict(operation=self.operation.currentData(), folder=folder,
                               reference=reference, output=output, workers=self.workers.value(),
                               memory_mib=self.memory.value(), band=self.band.value(), minimum=self.minimum.value(),
                               resampling=self.resampling.currentText(),
                               recursive=self.recursive.isChecked(),
                               load=self.load.isEnabled() and self.load.isChecked(),
                               month_a=month_a, month_b=month_b, year=self.year.value())
            if self.config["operation"] == "inventory" and (output / "inventory.csv").exists():
                raise ValueError("inventory.csv already exists. Select a new output folder.")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "TerraFrames", str(exc))
            return
        self.accept()


class ProcessingTask(QgsTask):
    def __init__(self, config, callback):
        super().__init__("TerraFrames: " + config["operation"], QgsTask.CanCancel)
        self.config, self.callback = config, callback
        self.report = None
        self.error = ""
        self.user_error = ""

    def run(self):
        try:
            from .engine.inventory import Cancelled, inventory
            from .engine.batch_processing import execute_batch
            from .engine.temporal import monthly
            c = self.config
            output = c["output"]
            output.mkdir(parents=True, exist_ok=True)
            def progress(done, total, name):
                self.setProgress(100.0 * done / max(1, total))
            common = dict(workers=c["workers"], recursive=c["recursive"],
                          stopped=self.isCanceled, progress=progress)
            if c["operation"] == "inventory":
                try:
                    self.report = inventory(c["folder"], c["reference"], output / "inventory.csv",
                                            exclude=output, **common)
                except Cancelled:
                    return False
            elif c["operation"] == "coverage":
                from .engine.coverage import audit_coverage
                try:
                    self.report = audit_coverage(c["folder"], output, band=c["band"],
                                                 minimum=c["minimum"], recursive=c["recursive"],
                                                 stopped=self.isCanceled, progress=progress)
                except Cancelled:
                    return False
            elif c["operation"] in DYNAMIC_TOOLS:
                try:
                    self.report = self.run_diagnostic(c, progress)
                except Cancelled:
                    return False
                except (OSError, ValueError) as exc:
                    self.user_error = str(exc)
                    self.error = traceback.format_exc()
                    return False
            else:
                common.update(memory_mib=c["memory_mib"], resampling=c["resampling"])
                function = execute_batch if c["operation"] == "align" else monthly
                if c["operation"] == "monthly":
                    common["band"] = c["band"]
                self.report = function(c["folder"], c["reference"], output, **common)
            return not self.isCanceled() and not self.report.get("cancelled", False)
        except Exception:
            self.error = traceback.format_exc()
            return False

    def run_diagnostic(self, config, progress):
        name = config["operation"]
        kwargs = dict(band=config["band"], minimum=config["minimum"], recursive=config["recursive"],
                      stopped=self.isCanceled, progress=progress)
        if name in INPUT_TOOLS:
            from .engine.input_diagnostics import calendar_audit, duplicate_audit, grid_audit, metadata_audit
            operation = dict(calendar_audit=calendar_audit, duplicate_audit=duplicate_audit,
                             grid_audit=grid_audit, metadata_audit=metadata_audit)[name]
            kwargs["reference"] = config["reference"]
        elif name in PAIR_TOOLS or name == "yearly_compare":
            from .engine.month_comparison import absolute_change, percent_change, yearly_compare
            operation = dict(absolute_change=absolute_change, percent_change=percent_change,
                             yearly_compare=yearly_compare)[name]
            kwargs.update(month_a=config["month_a"], month_b=config["month_b"], year=config["year"])
        else:
            from .engine.temporal_diagnostics import extremes, trend, variability
            operation = dict(extremes=extremes, trend=trend, variability=variability)[name]
        return operation(config["folder"], config["output"], **kwargs)

    def finished(self, success):
        if self.callback is not None:
            self.callback(self, success)


class TerraFramesPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.task = None

    def initGui(self):
        self.action = QAction("TerraFrames", self.iface.mainWindow())
        self.action.triggered.connect(self.open)
        self.iface.addPluginToMenu("&TerraFrames", self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        if self.task is not None:
            self.task.callback = None
            self.task.cancel()
            self.task = None
        if self.action is not None:
            self.iface.removePluginMenu("&TerraFrames", self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None

    def open(self):
        if self.task is not None:
            QMessageBox.information(self.iface.mainWindow(), "TerraFrames", "A task is running. Use QGIS Task Manager to cancel.")
            return
        try:
            import numpy
            import rasterio
            import PIL
        except Exception as exc:
            QMessageBox.warning(self.iface.mainWindow(), "TerraFrames",
                "NumPy, Rasterio and Pillow must be available in QGIS Python. "
                "Do not replace the QGIS GDAL/NumPy environment.\n" + str(exc))
            return
        dialog = JobDialog(self.iface)
        try:
            if dialog.exec_() != QDialog.Accepted:
                return
            config = dialog.config
        finally:
            dialog.deleteLater()
        self.task = ProcessingTask(config, self.done)
        QgsApplication.taskManager().addTask(self.task)

    def done(self, task, success):
        self.task = None
        bar = self.iface.messageBar()
        report = task.report or {}
        jobs = report.get("jobs", [])
        output = task.config["output"]
        if task.error:
            QgsMessageLog.logMessage(task.error, "TerraFrames", Qgis.Critical)
            bar.pushMessage("TerraFrames", getattr(task, "user_error", "") or
                            "Task failed. See Log Messages for details.", level=Qgis.Critical)
            return
        if not success:
            if task.isCanceled() or report.get("cancelled", False):
                committed = sum(row.get("state") == "completed" for row in jobs)
                detail = f" {committed} new outputs written. Reports: {output}" if report else ""
                bar.pushMessage("TerraFrames", f"Task cancelled.{detail}", level=Qgis.Warning)
            else:
                bar.pushMessage("TerraFrames", "Task failed. See Log Messages for details.", level=Qgis.Critical)
            return

        operation = task.config["operation"]
        files = report.get("files", 0)
        if operation == "inventory":
            failed = report.get("counts", {}).get("读取失败", 0)
            all_failed = bool(files) and failed == files
            unit = "inputs"
        else:
            failed = sum(row.get("state") == "failed" for row in jobs)
            all_failed = bool(jobs) and failed == len(jobs)
            unit = "months" if operation == "monthly" else "inputs"
        omitted = len(report.get("omitted", []))
        loaded = 0
        not_loaded = 0
        if task.config["load"] and operation != "inventory":
            for row in jobs:
                if row.get("state") in ("completed", "reused") and row.get("output"):
                    path = Path(row["output"])
                    if path.suffix.lower() not in (".tif", ".tiff"):
                        continue
                    existing = any(layer.source() == str(path) for layer in QgsProject.instance().mapLayers().values())
                    if existing:
                        continue
                    layer = QgsRasterLayer(str(path), path.stem)
                    if layer.isValid():
                        QgsProject.instance().addMapLayer(layer)
                        loaded += 1
                    else:
                        not_loaded += 1
        status = "No successful jobs" if all_failed else "Finished with issues" if failed or omitted or not_loaded else "Finished"
        text = f"{status}: {files} inputs, {failed} failed"
        if unit == "months":
            text += f" ({unit})"
        text += f", {omitted} omitted, {loaded} loaded."
        if operation == "coverage":
            text += f" {len(report.get('missing_months', []))} calendar month(s) without a composite."
        if not_loaded:
            text += f" {not_loaded} outputs could not be loaded."
        level = Qgis.Critical if all_failed else Qgis.Warning if failed or omitted or not_loaded else Qgis.Success
        bar.pushMessage("TerraFrames", f"{text} Reports: {output}", level=level, duration=12)
