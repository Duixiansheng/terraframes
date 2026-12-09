"""Blockwise diagnostics of TerraFrames mean/count monthly GeoTIFFs."""
from contextlib import ExitStack
from pathlib import Path

import numpy as np
import rasterio

from .coverage import MAX_MONTHS, PRODUCT, _month
from .grid_processing import Grid, raster_output, require_affine
from .inventory import Cancelled

BANDS = {
    "trend": ("annualized_linear_slope", "usable_months"),
    "variability": ("sample_standard_deviation", "usable_months"),
    "extremes": ("maximum_value", "maximum_month_YYYYMM", "minimum_value", "minimum_month_YYYYMM"),
}


def _products(folder, destination, band, recursive, check):
    found = {}
    for path in (folder.rglob("*") if recursive else folder.iterdir()):
        check()
        if not path.is_file() or path.is_relative_to(destination):
            continue
        match = PRODUCT.fullmatch(path.name)
        if match is None or int(match[3]) != band:
            continue
        year, month = int(match[1]), int(match[2])
        if not year:
            raise ValueError(f"Invalid calendar year in {path.name}.")
        key = year * 12 + month - 1
        if key in found:
            raise ValueError(f"Duplicate monthly composite for {_month(key)}.")
        found[key] = path
    if not found:
        raise ValueError(f"No TerraFrames monthly composites found for source band {band}.")
    if len(found) > MAX_MONTHS:
        raise ValueError(f"Select no more than {MAX_MONTHS} monthly products for one diagnostic.")
    return sorted(found.items())


def _read(source, window, minimum, date):
    values, counts = source.read((1, 2), window=window, masked=True, out_dtype="float64").filled(np.nan)
    invalid = ~np.isnan(counts) & (~np.isfinite(counts) | (counts < 0) | (counts != np.floor(counts)))
    if np.any(invalid):
        raise ValueError(f"Invalid observation counts in {_month(date)}.")
    usable = np.isfinite(values) & (counts >= minimum)
    return values, usable


def _run(mode, folder, destination, *, band, minimum, recursive, stopped, progress):
    folder, destination = Path(folder).resolve(), Path(destination).resolve()
    if not folder.is_dir():
        raise ValueError("Select the folder containing TerraFrames monthly composites.")
    if destination == folder or folder.is_relative_to(destination):
        raise ValueError("Output must not be the input folder or its ancestor.")
    if band < 1 or minimum < 1:
        raise ValueError("Source band and minimum observations must be positive.")

    def check():
        if stopped():
            raise Cancelled("Temporal diagnostic cancelled.")

    products = _products(folder, destination, band, recursive, check)
    required = {"trend": 3, "variability": 2, "extremes": 1}[mode]
    if len(products) < required:
        raise ValueError(f"{mode.title()} requires at least {required} distinct monthly products.")
    output = destination / f"temporal-{mode}-band-{band}.tif"
    if output.exists():
        raise FileExistsError(f"{output.name} already exists. Choose a new output folder.")
    first, last = products[0][0], products[-1][0]
    with rasterio.Env(GDAL_CACHEMAX=64 * 1024**2), ExitStack() as handles:
        sources = []
        grid = None
        units = None
        for date, path in products:
            check()
            source = handles.enter_context(rasterio.open(path))
            require_affine(source)
            if source.count != 2 or source.descriptions[1] != "valid_observations":
                raise ValueError(f"{path.name} is not a TerraFrames mean/count product.")
            current_grid = Grid(source.crs, source.transform, source.width, source.height)
            if grid is not None and grid != current_grid:
                raise ValueError(f"Grid mismatch for {path.name}; recompute against the same reference.")
            if grid is not None and units != source.units[0]:
                raise ValueError(f"Value unit mismatch for {path.name}.")
            grid, units = current_grid, source.units[0]
            sources.append((date, source))
        destination.mkdir(parents=True, exist_ok=True)
        with raster_output(output, grid, len(BANDS[mode]), "float64", "deflate") as raster:
            for j, name in enumerate(BANDS[mode], 1):
                raster.set_band_description(j, name)
            if units:
                raster.set_band_unit(1, f"{units}/year" if mode == "trend" else units)
                if mode == "extremes":
                    raster.set_band_unit(3, units)
            raster.update_tags(first_month=_month(first), last_month=_month(last),
                               minimum_observations=str(minimum), minimum_usable_months=str(required),
                               source_band=str(band), tie_rule="earliest" if mode == "extremes" else "n/a")
            total = ((grid.width + 255) // 256) * ((grid.height + 255) // 256)
            for block, (_, window) in enumerate(raster.block_windows(1), 1):
                check()
                shape = (int(window.height), int(window.width))
                if mode == "extremes":
                    data = _extreme_values(sources, window, minimum, shape, check)
                else:
                    data = _moments(sources, window, minimum, required, shape, first, mode, check)
                raster.write(data, window=window)
                if progress:
                    progress(block, total, mode)
            check()  # A cancelled last block must not publish a completed raster.
    return dict(operation=mode, files=len(products), first_month=_month(first), last_month=_month(last),
                jobs=[dict(state="completed", output=str(output))])


def _moments(sources, window, minimum, required, shape, first, mode, check):
    # Numerically stable online, paired Welford updates. Equal weight per usable month.
    count = np.zeros(shape, dtype=np.uint16)
    mean_y = np.zeros(shape)
    local_moment = np.zeros(shape)
    mean_t = np.zeros(shape) if mode == "trend" else None
    moment_t = np.zeros(shape) if mode == "trend" else None
    for date, source in sources:
        check()
        y, ok = _read(source, window, minimum, date)
        count[ok] += 1
        n = count[ok]
        dy = y[ok] - mean_y[ok]
        mean_y[ok] += dy / n
        if mode == "trend":
            t = date - first
            dt = t - mean_t[ok]
            mean_t[ok] += dt / n
            moment_t[ok] += dt * (t - mean_t[ok])
            local_moment[ok] += dt * (y[ok] - mean_y[ok])
        else:
            local_moment[ok] += dy * (y[ok] - mean_y[ok])
    stat = np.full(shape, np.nan)
    if mode == "trend":
        ok = (count >= required) & (moment_t > 0)
        stat[ok] = local_moment[ok] / moment_t[ok] * 12.0
    else:
        ok = count >= required
        stat[ok] = np.sqrt(np.maximum(local_moment[ok], 0) / (count[ok] - 1))
    return np.stack((stat, count))


def _extreme_values(sources, window, minimum, shape, check):
    maximum, max_month, minimum_value, min_month = (np.full(shape, np.nan) for _ in range(4))
    for date, source in sources:
        check()
        values, ok = _read(source, window, minimum, date)
        calendar = 100 * (date // 12) + date % 12 + 1
        above = ok & (np.isnan(maximum) | (values > maximum))
        below = ok & (np.isnan(minimum_value) | (values < minimum_value))
        maximum[above], max_month[above] = values[above], calendar
        minimum_value[below], min_month[below] = values[below], calendar
    return np.stack((maximum, max_month, minimum_value, min_month))


def trend(folder, destination, *, band=1, minimum=2, recursive=True, stopped=lambda: False, progress=None):
    """Annualized ordinary least squares slope over calendar months; minimum three."""
    return _run("trend", folder, destination, band=band, minimum=minimum, recursive=recursive,
                stopped=stopped, progress=progress)


def variability(folder, destination, *, band=1, minimum=2, recursive=True, stopped=lambda: False, progress=None):
    """Sample standard deviation of monthly means; minimum two."""
    return _run("variability", folder, destination, band=band, minimum=minimum, recursive=recursive,
                stopped=stopped, progress=progress)


def extremes(folder, destination, *, band=1, minimum=2, recursive=True, stopped=lambda: False, progress=None):
    """Min/max value and date as YYYYMM; earliest wins if tied."""
    return _run("extremes", folder, destination, band=band, minimum=minimum, recursive=recursive,
                stopped=stopped, progress=progress)
