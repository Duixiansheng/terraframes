"""Audit calendar gaps and observation support in TerraFrames monthly composites."""
from contextlib import ExitStack
import csv
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np
import rasterio

from .inventory import Cancelled

PRODUCT = re.compile(r"(\d{4})-(0[1-9]|1[0-2])-band-(\d+)-mean-count\.tif", re.I)
PRODUCT_DIR = "coverage-audit"
MAX_MONTHS = 240


def _month(i):
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def audit_coverage(folder, destination, *, band=1, minimum=2, recursive=True,
                   stopped=lambda: False, progress=None):
    """Produce a block-wise reliability map and monthly coverage table without resampling."""
    folder, destination = Path(folder).resolve(), Path(destination).resolve()
    if not folder.is_dir():
        raise ValueError("Select the folder containing TerraFrames monthly composites.")
    if destination == folder or folder.is_relative_to(destination):
        raise ValueError("Output must not be the input folder or its ancestor.")
    if band < 1 or minimum < 1:
        raise ValueError("Source band and minimum observations must be positive.")
    final = destination / PRODUCT_DIR
    if final.exists():
        raise FileExistsError("coverage-audit already exists. Choose a new output folder.")

    def check():
        if stopped():
            raise Cancelled("Coverage audit cancelled.")

    products = {}
    for path in (folder.rglob("*") if recursive else folder.iterdir()):
        check()
        if path.is_relative_to(destination) or not path.is_file():
            continue
        match = PRODUCT.fullmatch(path.name)
        if not match or int(match[3]) != band:
            continue
        year, month = int(match[1]), int(match[2])
        if year < 1:
            raise ValueError(f"Invalid month in {path.name}")
        key = year * 12 + month - 1
        if key in products:
            raise ValueError(f"Duplicate composite for {_month(key)}: {products[key]} and {path}")
        products[key] = path
    if not products:
        raise ValueError(f"No TerraFrames monthly composites found for source band {band}.")
    start, end = min(products), max(products)
    periods = range(start, end + 1)
    if len(periods) > MAX_MONTHS:
        raise ValueError(f"Calendar span exceeds {MAX_MONTHS} months; split the audit into shorter periods.")
    counts = {t: [0, 0] for t in periods}
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".terraframes-coverage-", dir=destination) as temporary:
        stage = Path(temporary) / PRODUCT_DIR
        stage.mkdir()
        with rasterio.Env(GDAL_CACHEMAX=64 * 1024**2), ExitStack() as handles:
            source = {}
            ref = None
            for t, path in sorted(products.items()):
                check()
                src = handles.enter_context(rasterio.open(path))
                if src.count != 2 or src.descriptions[1] != "valid_observations" or src.crs is None:
                    raise ValueError(f"{path.name} is not a georeferenced TerraFrames mean/count product.")
                grid = (src.width, src.height, src.crs, src.transform)
                if ref is not None and grid != ref:
                    raise ValueError(f"Grid mismatch for {path.name}; recompute using the same reference.")
                ref = grid
                source[t] = src
            width, height, crs, transform = ref
            with rasterio.open(stage / "coverage.tif", "w", driver="GTiff", width=width,
                               height=height, crs=crs, transform=transform, count=3,
                               dtype="uint16", tiled=True, blockxsize=256, blockysize=256,
                               compress="deflate", BIGTIFF="IF_SAFER") as dst:
                for n, label in enumerate(("observed_months", "supported_months", "longest_unsupported_streak"), 1):
                    dst.set_band_description(n, label)
                dst.update_tags(first_month=_month(start), last_month=_month(end),
                                minimum_observations=str(minimum), source_band=str(band))
                total = ((width + 255) // 256) * ((height + 255) // 256)
                for block, (_, window) in enumerate(dst.block_windows(1), 1):
                    check()
                    shape = (int(window.height), int(window.width))
                    observed, supported, run, longest = (np.zeros(shape, dtype="uint16") for _ in range(4))
                    for t in periods:
                        check()
                        if t in source:
                            m = source[t].read(2, window=window, masked=True)
                            available = ~np.ma.getmaskarray(m)
                            value = m.data
                            if np.any(available & (~np.isfinite(value) | (value < 0) | (value != np.floor(value)))):
                                raise ValueError(f"Invalid observation counts for {_month(t)}.")
                            has_any = available & (value > 0)
                            meets = available & (value >= minimum)
                            observed += has_any
                            supported += meets
                            counts[t][0] += int(np.count_nonzero(has_any))
                            counts[t][1] += int(np.count_nonzero(meets))
                            run += 1
                            run[meets] = 0
                        else:
                            run += 1
                        np.maximum(longest, run, out=longest)
                    for k, array in enumerate((observed, supported, longest), 1):
                        dst.write(array, k, window=window)
                    if progress:
                        progress(block, total, "coverage")
        with (stage / "monthly-coverage.csv").open("w", encoding="utf-8-sig", newline="") as f:
            table = csv.writer(f)
            table.writerow(("month", "status", "observed_pixels", "supported_pixels",
                            "supported_percent_of_grid", "grid_pixels", "minimum_observations"))
            for t, (observed, supported) in counts.items():
                table.writerow((_month(t), "available" if t in products else "missing_composite",
                                observed, supported, round(100 * supported / (width * height), 4),
                                width * height, minimum))
        check()
        if final.exists():
            raise FileExistsError("coverage-audit already exists.")
        stage.rename(final)
    return dict(operation="coverage", files=len(products), missing_months=[_month(t) for t in periods if t not in products],
                jobs=[dict(state="completed", output=str(final / "coverage.tif"))])
