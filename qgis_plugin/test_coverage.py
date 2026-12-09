import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import rasterio
from rasterio.transform import from_origin

from terraframes_qgis.engine.coverage import audit_coverage
from terraframes_qgis.engine.inventory import Cancelled


class CoverageTests(unittest.TestCase):
    def setUp(self):
        working = TemporaryDirectory()
        self.addCleanup(working.cleanup)
        self.root = Path(working.name)
        self.src = self.root / "in"
        self.src.mkdir()
        self.out = self.root / "out"

    def make(self, month, counts=(2, 1, 0), offset=0, band=1, folder=None):
        values = np.tile(np.array(counts, dtype="float64"), (260, 1))
        path = (folder or self.src) / f"{month}-band-{band}-mean-count.tif"
        with rasterio.open(path, "w", driver="GTiff", height=values.shape[0], width=values.shape[1],
                           count=2, dtype="float64", nodata=np.nan, crs="EPSG:32648",
                           transform=from_origin(510000 + offset, 3860000, 10, 10)) as dst:
            dst.write(np.full_like(values, 7), 1)
            dst.write(values, 2)
            dst.set_band_description(2, "valid_observations")
        return path

    def test_missing_months_low_support_and_nodata(self):
        self.make("2023-12", (2, 1, 0))
        self.make("2024-02", (2, 0, np.nan))
        self.make("2024-03", (1, 0, 2))
        self.make("2024-08", band=2)
        result = audit_coverage(self.src, self.out, minimum=2)
        self.assertEqual(result["missing_months"], ["2024-01"])
        out = Path(result["jobs"][0]["output"])
        with rasterio.open(out) as src:
            expected = np.array([[3, 1, 1], [2, 0, 1], [1, 4, 3]])
            np.testing.assert_array_equal(src.read()[:, 259, :], expected)
            self.assertIsNone(src.nodata)  # Entirely unsupported is meaningful, not NoData.
        with (out.parent / "monthly-coverage.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[1]["status"], "missing_composite")
        self.assertEqual(rows[0]["observed_pixels"], "520")
        self.assertEqual(rows[0]["supported_percent_of_grid"], "33.3333")

    def test_duplicate_and_mismatched_grid(self):
        self.make("2024-01")
        self.make("2024-02", offset=1)
        with self.assertRaisesRegex(ValueError, "Grid mismatch"):
            audit_coverage(self.src, self.out)
        sub = self.src / "dup"
        sub.mkdir()
        self.make("2024-01", folder=sub)
        with self.assertRaisesRegex(ValueError, "Duplicate composite"):
            audit_coverage(self.src, self.out)

    def test_bad_count_and_cancellation_publish_nothing(self):
        self.make("2024-01", (1.5, 1, 0))
        with self.assertRaisesRegex(ValueError, "Invalid observation counts"):
            audit_coverage(self.src, self.out)
        self.assertEqual(list(self.out.iterdir()), [])
        self.make("2024-01")
        progress = []
        with self.assertRaises(Cancelled):
            audit_coverage(self.src, self.out, stopped=lambda: bool(progress),
                           progress=lambda *args: progress.append(args))
        self.assertTrue(progress)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_no_overwrite(self):
        self.make("2024-01")
        audit_coverage(self.src, self.out)
        with self.assertRaises(FileExistsError):
            audit_coverage(self.src, self.out)
