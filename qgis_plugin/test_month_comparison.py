"""Synthetic map and ledger checks for month comparison."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin
from terraframes_qgis.engine.inventory import Cancelled
from terraframes_qgis.engine.month_comparison import absolute_change, percent_change, yearly_compare


class MonthComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.input = root / "input"
        self.input.mkdir()
        self.output = root / "out"

    def _write(self, month, values, counts, *, offset=0, dest=None, source_band=1, unit="K"):
        dest = dest or self.input
        path = dest / f"{month}-band-{source_band}-mean-count.tif"
        values = np.tile(np.asarray(values, dtype="float64"), (260, 1))
        counts = np.tile(np.asarray(counts, dtype="float64"), (260, 1))
        with rasterio.open(path, "w", driver="GTiff", width=values.shape[1], height=260, count=2,
                           dtype="float64", nodata=np.nan, crs="EPSG:32648",
                           transform=from_origin(500000 + offset, 3860000, 10, 10)) as ds:
            ds.write(values, 1)
            ds.write(counts, 2)
            ds.set_band_description(1, "mean")
            ds.set_band_description(2, "valid_observations")
            ds.set_band_unit(1, unit)

    def test_absolute_pairs_not_individual_coverage(self):
        self._write("2023-11", [10, 20, 0, np.nan, -2], [2, 1, 2, 2, 2])
        self._write("2024-02", [20, 30, 3, 7, -5], [2, 2, 1, 2, 3])
        r = absolute_change(self.input, self.output, month_a="2023-11", month_b="2024-02")
        with rasterio.open(r["jobs"][0]["output"]) as result:
            self.assertEqual(result.units[0], "K")
            np.testing.assert_allclose(result.read(1)[259], [10, np.nan, np.nan, np.nan, -3])
        self.assertEqual(r["comparison_pixels"], 520)

    def test_percent_masks_near_zero_and_keeps_direction(self):
        self._write("2024-02", [10, -2, 0, 1e-13, 5], [2, 2, 2, 2, 1])
        self._write("2024-03", [20, -1, 2, 3, 7], [2, 2, 2, 2, 2])
        r = percent_change(self.input, self.output, month_a="2024-02", month_b="2024-03")
        with rasterio.open(r["jobs"][0]["output"]) as result:
            self.assertEqual(result.units[0], "%")
            np.testing.assert_allclose(result.read(1)[256], [100, 50, np.nan, np.nan, np.nan])
        self.assertEqual(r["excluded_baseline_pixels"], 520)

    def test_yearly_ledger_includes_missing_and_maps_paired_month(self):
        self._write("2023-01", [10, 20], [2, 1])
        self._write("2024-01", [12, 25], [2, 2])
        self._write("2024-03", [4, 5], [2, 2])
        self._write("2025-01", [-99, -99], [2, 2], source_band=2)
        r = yearly_compare(self.input, self.output, year=0)
        self.assertEqual((r["year"], len(r["jobs"]), len(r["omitted"])), (2024, 1, 11))
        with rasterio.open(r["jobs"][0]["output"]) as result:
            np.testing.assert_allclose(result.read(1)[10], [2, np.nan])
        with open(r["ledger"], encoding="utf-8-sig", newline="") as f:
            ledger = list(csv.DictReader(f))
        self.assertEqual(len(ledger), 12)
        self.assertEqual(ledger[0]["status"], "paired")
        self.assertEqual(ledger[0]["paired_mean_difference"], "2.0")
        self.assertEqual(ledger[1]["status"], "missing_both")
        self.assertEqual(ledger[2]["status"], "missing_reference")

    def test_reject_grid_units_duplicate_and_bad_counts(self):
        self._write("2024-02", [4], [2])
        compare = dict(month_a="2024-02", month_b="2024-03")
        for kwargs in ({"offset": 1}, {"unit": "m"}):
            self._write("2024-03", [9], [2], **kwargs)
            with self.assertRaisesRegex(ValueError, "Grid or mean-band units"):
                absolute_change(self.input, self.output, **compare)
        self._write("2024-03", [9], [2.5])
        with self.assertRaisesRegex(ValueError, "Invalid observation counts"):
            absolute_change(self.input, self.output, **compare)
        self.assertEqual(list(self.output.iterdir()), [])
        subdir = self.input / "nested"
        subdir.mkdir()
        self._write("2024-03", [9], [2], dest=subdir)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            absolute_change(self.input, self.output, **compare)

    def test_cancel_mid_raster_then_no_overwrite(self):
        self._write("2024-02", [4], [2])
        self._write("2024-03", [9], [2])
        kwargs = dict(month_a="2024-02", month_b="2024-03")
        progress = []
        with self.assertRaises(Cancelled):
            absolute_change(self.input, self.output, **kwargs, stopped=lambda: bool(progress),
                            progress=lambda *args: progress.append(args))
        self.assertEqual(len(progress), 1)
        self.assertEqual(list(self.output.iterdir()), [])
        absolute_change(self.input, self.output, **kwargs)
        with self.assertRaises(FileExistsError):
            absolute_change(self.input, self.output, **kwargs)


if __name__ == "__main__":
    unittest.main()
