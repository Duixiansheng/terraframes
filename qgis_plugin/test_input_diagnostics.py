"""Synthetic GeoTIFF tests for the four source-image QA operations."""
import csv
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin

from terraframes_qgis.engine.input_diagnostics import (
    calendar_audit, duplicate_audit, grid_audit, metadata_audit,
)
from terraframes_qgis.engine.inventory import Cancelled


class SourceDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.input = self.root / "影像"
        self.output = self.root / "质检"
        self.input.mkdir()

    def scene(self, name, *, west=100, north=150, width=3, height=2,
              dtype="int16", unit="km", scale=2.0, offset=3.0, date=None, folder=None):
        path = (folder or self.input) / name
        with rasterio.open(path, "w", driver="GTiff", height=height, width=width,
                           count=1, dtype=dtype, crs="EPSG:32648",
                           transform=from_origin(west, north, 10, 10)) as out:
            out.write(np.ones((height, width), dtype=dtype), 1)
            out.set_band_unit(1, unit)
            out.scales = (scale,)
            out.offsets = (offset,)
            if date:
                out.update_tags(ACQUISITION_DATE=date)
        return path

    def csv(self, report):
        with Path(report["report_path"]).open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def test_grid_audit_uses_real_alignment_routes(self):
        ref = self.scene("reference.tif", folder=self.root)
        self.scene("a-exact.tif")
        self.scene("b-crop.tif", west=90, north=160, width=5, height=4)
        self.scene("c-warp.tif", west=105)
        self.scene("d-no-overlap.tif", west=300)
        (self.input / "e-broken.tif").write_bytes(b"not a TIFF")
        report = grid_audit(self.input, self.output, reference=ref)
        exact, crop, warp, outside, bad = self.csv(report)
        self.assertEqual(report["routes"], {"exact": 1, "crop": 1, "warp": 2})
        self.assertEqual(exact["reference_bbox_overlap_fraction"], "1.0")
        self.assertEqual((crop["direct_window_col"], crop["direct_window_row"]), ("1", "1"))
        self.assertEqual(warp["alignment_route"], "warp")
        self.assertEqual(outside["reference_bbox_overlap_fraction"], "0.0")
        self.assertEqual(bad["state"], "failed")
        self.assertNotIn("output", report["jobs"][0])

    def test_duplicate_audit_hashes_equal_sizes_and_does_not_delete(self):
        first = self.scene("a.tif")
        second = self.input / "b.tif"
        shutil.copyfile(first, second)
        third = self.input / "c-same-size.tif"
        data = bytearray(first.read_bytes())
        data[-1] ^= 1
        third.write_bytes(data)
        self.scene("d-different-size.tif", width=4)
        report = duplicate_audit(self.input, self.output)
        a, b, c, d = self.csv(report)
        self.assertEqual((report["duplicate_groups"], report["duplicate_files"]), (1, 1))
        self.assertEqual(a["sha256"], b["sha256"])
        self.assertNotEqual(a["sha256"], c["sha256"])
        self.assertEqual(d["sha256"], "")
        self.assertEqual(b["group_representative"], str(first))
        self.assertTrue(all(p.exists() for p in (first, second, third)))

    def test_metadata_consistency_marks_outlier_and_absent_band(self):
        self.scene("a.tif")
        self.scene("b.tif")
        self.scene("c.tif", dtype="float32", unit="m", scale=4.0, offset=0.0)
        report = metadata_audit(self.input, self.output)
        rows = self.csv(report)
        self.assertEqual(report["mismatch_files"], 1)
        self.assertEqual(rows[2]["mismatch_fields"], "dtype|unit|scale|offset")
        self.assertEqual(rows[2]["modal_unit"], "km")
        self.assertEqual(rows[2]["modal_signature_files"], "2")
        bad = metadata_audit(self.input, self.root / "different", band=2)
        self.assertTrue(all(row["state"] == "failed" for row in bad["jobs"]))

    def test_calendar_prioritizes_tags_and_distinguishes_files_and_days(self):
        self.scene("imagery_20220102.tif", date="2023-12-05")
        self.scene("imagery_20231205.tif")
        self.scene("imagery_20240214.tif")
        self.scene("undated.tif")
        report = calendar_audit(self.input, self.output)
        rows = self.csv(report)
        self.assertEqual(report["missing_months"], ["2024-01"])
        self.assertEqual((report["observed_days"], report["repeated_dates"]), (2, 1))
        scenes = [r for r in rows if r["record_type"] == "scene"]
        self.assertEqual((scenes[0]["date"], scenes[0]["date_source"]), ("2023-12-05", "tag"))
        gap = [r for r in rows if r["month"] == "2024-01"][0]
        self.assertEqual(gap["status"], "missing_observation_dates")
        available = [r for r in rows if r["month"] == "2023-12"][0]
        self.assertEqual((available["files_in_month"], available["observed_days"]), ("2", "1"))
        self.assertEqual(len(report["omitted"]), 1)

    def test_cancellation_and_no_overwrite(self):
        self.scene("a_20240214.tif")
        progress = []
        with self.assertRaises(Cancelled):
            calendar_audit(self.input, self.output, stopped=lambda: bool(progress),
                           progress=lambda *args: progress.append(args))
        self.assertFalse(self.output.exists())
        output = calendar_audit(self.input, self.output)["report_path"]
        pre = Path(output).read_bytes()
        with self.assertRaises(FileExistsError):
            calendar_audit(self.input, self.output)
        self.assertEqual(Path(output).read_bytes(), pre)
