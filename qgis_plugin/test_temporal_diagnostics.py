"""Synthetic GeoTIFF regression tests for monthly diagnostics."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin

from terraframes_qgis.engine.inventory import Cancelled
from terraframes_qgis.engine.temporal import monthly
from terraframes_qgis.engine.temporal_diagnostics import trend, variability, extremes


class TemporalDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.inputs = self.root / "monthly"
        self.inputs.mkdir()
        self.output = self.root / "output"

    def make(self, date, values, counts, *, band=1, offset=0, units=None, directory=None, description=True):
        path = (directory or self.inputs) / f"{date}-band-{band}-mean-count.tif"
        v = np.tile(np.array(values, dtype="float64"), (257, 1))
        n = np.tile(np.array(counts, dtype="float64"), (257, 1))
        with rasterio.open(path, "w", driver="GTiff", width=v.shape[1], height=v.shape[0],
                           count=2, crs="EPSG:32648", dtype="float64", nodata=np.nan,
                           transform=from_origin(510000 + offset, 3860000, 10, 10)) as dst:
            dst.write(v, 1)
            dst.write(n, 2)
            if description:
                dst.set_band_description(2, "valid_observations")
            if units:
                dst.set_band_unit(1, units)
        return path

    def existing(self):
        self.make("2023-12", [100, 7, np.nan, 5], [10, 2, 2, 1], units="m")
        self.make("2024-01", [102, 7, 10, np.nan], [2, 2, 1, 0], units="m")
        self.make("2024-04", [108, 2, 14, 15], [3, 2, 2, 0], units="m")
        self.make("2024-06", [112, 0, 16, -9], [2, 1, 2, 1], units="m")
        self.make("2024-08", [1, 2, 3, 4], [0, 0, 0, 0], band=2)

    def test_trend_actual_calendar_missing_months_and_per_pixel_support(self):
        self.existing()
        result = trend(self.inputs, self.output, minimum=2)
        self.assertEqual((result["first_month"], result["last_month"], result["files"]),
                         ("2023-12", "2024-06", 4))
        with rasterio.open(result["jobs"][0]["output"]) as r:
            data = r.read()[:, 256, :]  # second output block
            self.assertAlmostEqual(data[0, 0], 24.0)
            self.assertAlmostEqual(data[0, 1], np.polyfit([0, 1, 4], [7, 7, 2], 1)[0] * 12.0)
            np.testing.assert_array_equal(data[1], [4, 3, 2, 0])
            self.assertTrue(np.isnan(data[0, 2:]).all())
            self.assertEqual(r.units[0], "m/year")
        with self.assertRaises(FileExistsError):
            trend(self.inputs, self.output)

    def test_variability_is_sample_sd_not_population_sd_or_weighted(self):
        self.existing()
        result = variability(self.inputs, self.output)
        with rasterio.open(result["jobs"][0]["output"]) as r:
            data = r.read()[:, 200, :]
            expected = [np.std(a, ddof=1) for a in ([100, 102, 108, 112], [7, 7, 2], [14, 16])]
            np.testing.assert_allclose(data[0], [*expected, np.nan])
            np.testing.assert_array_equal(data[1], [4, 3, 2, 0])

    def test_extreme_months_ties_use_earliest(self):
        self.existing()
        result = extremes(self.inputs, self.output)
        with rasterio.open(result["jobs"][0]["output"]) as r:
            data = r.read()[:, 100, :]
            np.testing.assert_array_equal(data[:, 1], [7, 202312, 2, 202404])
            np.testing.assert_array_equal(data[:, 2], [16, 202406, 14, 202404])
            self.assertTrue(np.isnan(data[:, 3]).all())

    def test_validation_and_no_partial_publish(self):
        self.make("2024-01", [1], [2])
        with self.assertRaisesRegex(ValueError, "at least 3"):
            trend(self.inputs, self.output)
        self.make("2024-02", [1], [2], offset=1)
        with self.assertRaisesRegex(ValueError, "Grid mismatch"):
            variability(self.inputs, self.output)
        self.make("2024-02", [1], [-1])
        with self.assertRaisesRegex(ValueError, "Invalid observation counts"):
            extremes(self.inputs, self.output)
        self.assertEqual(list(self.output.iterdir()), [])
        self.make("2024-02", [1], [2])
        completed = []
        with self.assertRaises(Cancelled):
            extremes(self.inputs, self.output, stopped=lambda: bool(completed),
                     progress=lambda *args: completed.append(args))
        self.assertTrue(completed)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_ambiguous_files_and_bad_product_are_rejected(self):
        self.make("2024-01", [1], [2], description=False)
        with self.assertRaisesRegex(ValueError, "not a TerraFrames"):
            extremes(self.inputs, self.output)
        nested = self.inputs / "nested"
        nested.mkdir()
        self.make("2024-01", [1], [2], directory=nested)
        with self.assertRaisesRegex(ValueError, "Duplicate monthly composite"):
            extremes(self.inputs, self.output)

    def test_diagnostics_follow_actual_monthly_engine_outputs(self):
        raw = self.root / "scenes"
        raw.mkdir()
        reference = None
        for day, value in (("20240101", 1), ("20240110", 3), ("20240301", 5),
                           ("20240310", 7), ("20240501", 9), ("20240510", 11)):
            path = raw / f"source-{day}.tif"
            reference = reference or path
            with rasterio.open(path, "w", driver="GTiff", width=4, height=3,
                               count=1, crs="EPSG:32648", dtype="float32", nodata=-999,
                               transform=from_origin(510000, 3860000, 10, 10)) as dst:
                image = np.full((3, 4), value, dtype=np.float32)
                image[0, 0] = -999
                dst.write(image, 1)
                dst.set_band_unit(1, "m")
        report = monthly(raw, reference, self.inputs, workers=2)
        self.assertTrue(all(job["state"] == "completed" for job in report["jobs"]), report)
        expected = ((trend, [24.0, 3]), (variability, [4.0, 3]),
                    (extremes, [10, 202405, 2, 202401]))
        for operation, check in expected:
            result = operation(self.inputs, self.output)
            with rasterio.open(result["jobs"][0]["output"]) as src:
                data = src.read()
                np.testing.assert_allclose(data[:, 2, 3], check)
                self.assertTrue(np.isnan(data[0, 0, 0]))
