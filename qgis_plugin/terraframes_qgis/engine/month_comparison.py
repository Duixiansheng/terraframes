"""Support-aware paired comparisons of TerraFrames monthly mean/count products."""
from contextlib import contextmanager, ExitStack
import csv
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np
import rasterio

from .coverage import PRODUCT
from .inventory import Cancelled


_MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
_BASELINE_EPSILON = 1e-12
_TILE = 256


def _check(stopped):
    if stopped():
        raise Cancelled("Month comparison cancelled.")


def _products(folder, destination, band, minimum, recursive, stopped):
    folder, destination = Path(folder).resolve(), Path(destination).resolve()
    if not folder.is_dir():
        raise ValueError("Select a folder containing TerraFrames monthly composites.")
    if destination == folder or folder.is_relative_to(destination):
        raise ValueError("Output must not be the input folder or its ancestor.")
    if band < 1 or minimum < 1:
        raise ValueError("Source band and minimum observations must be positive.")
    result = {}
    for path in sorted(folder.rglob("*") if recursive else folder.iterdir()):
        _check(stopped)
        match = PRODUCT.fullmatch(path.name)
        if not match or int(match[3]) != band or not path.is_file() or path.resolve().is_relative_to(destination):
            continue
        if int(match[1]) == 0:
            raise ValueError(f"Invalid month in {path.name}")
        month = f"{match[1]}-{match[2]}"
        if month in result:
            raise ValueError(f"Duplicate monthly composite for {month}; remove the ambiguity.")
        result[month] = path
    if not result:
        raise ValueError(f"No TerraFrames monthly composites found for source band {band}.")
    return destination, result


@contextmanager
def _stage(destination, name, stopped):
    final = destination / name
    if final.exists():
        raise FileExistsError(f"{name} already exists. Select a new output folder.")
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".terraframes-comparison-", dir=destination) as working:
        staged = Path(working) / name
        staged.mkdir()
        yield staged, final
        _check(stopped)
        if final.exists():
            raise FileExistsError(f"{name} already exists.")
        staged.rename(final)


def _schema(src):
    if src.driver != "GTiff" or src.count != 2 or src.descriptions != ("mean", "valid_observations") or src.crs is None:
        raise ValueError(f"{Path(src.name).name} is not a georeferenced TerraFrames mean/count composite.")
    if tuple(src.scales) != (1, 1) or tuple(src.offsets) != (0, 0):
        raise ValueError(f"{Path(src.name).name} unexpectedly applies a scale or offset.")
    if any(np.issubdtype(np.dtype(dtype), np.complexfloating) for dtype in src.dtypes):
        raise ValueError(f"{Path(src.name).name} contains complex values.")
    return src.width, src.height, src.crs, src.transform, src.units[0] or ""


def _read(src, window, minimum):
    means, counts = src.read((1, 2), window=window, masked=True, out_dtype="float64")
    valid_counts = ~np.ma.getmaskarray(counts)
    values = counts.data
    if np.any(valid_counts & (~np.isfinite(values) | (values < 0) | (values != np.floor(values)))):
        raise ValueError(f"Invalid observation counts in {Path(src.name).name}.")
    valid = valid_counts & (values >= minimum) & ~np.ma.getmaskarray(means) & np.isfinite(means.data)
    return means.data, valid


def _pair(src_a, src_b, path, *, month_a, month_b, minimum, band, percent, stopped, tick, expected_grid=None):
    grid = _schema(src_a)
    if _schema(src_b) != grid or (expected_grid is not None and expected_grid != grid):
        raise ValueError("Grid or mean-band units differ; rerun the composites on one reference grid with matching units.")
    width, height, crs, transform, unit = grid
    support = result_count = near_zero = nonfinite = 0
    scaled_sum = 0.
    with rasterio.open(path, "w", driver="GTiff", width=width, height=height,
                       crs=crs, transform=transform, count=1, dtype="float64", nodata=np.nan,
                       tiled=True, blockxsize=_TILE, blockysize=_TILE, compress="deflate", BIGTIFF="IF_SAFER") as dst:
        dst.set_band_description(1, "relative_change_percent" if percent else "absolute_difference")
        if percent or unit:
            dst.set_band_unit(1, "%" if percent else unit)
        dst.update_tags(reference_month=month_a, target_month=month_b, source_band=band,
                        minimum_observations=minimum, baseline_abs_epsilon=_BASELINE_EPSILON if percent else "not_applicable",
                        formula="100 * (target - reference) / abs(reference)" if percent else "target - reference")
        for _, window in dst.block_windows(1):
            _check(stopped)
            a, a_ok = _read(src_a, window, minimum)
            b, b_ok = _read(src_b, window, minimum)
            paired = a_ok & b_ok
            support += int(np.count_nonzero(paired))
            if percent:
                insignificant = paired & (np.abs(a) <= _BASELINE_EPSILON)
                near_zero += int(np.count_nonzero(insignificant))
                paired &= ~insignificant
            change = np.full(a.shape, np.nan, dtype="float64")
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                np.subtract(b, a, out=change, where=paired)
                if percent:
                    np.divide(change, np.abs(a), out=change, where=paired)
                    np.multiply(change, 100, out=change, where=paired)
            finite = np.isfinite(change) & paired
            nonfinite += int(np.count_nonzero(paired & ~finite))
            result_count += int(np.count_nonzero(finite))
            if finite.any():
                scaled_sum += float(np.sum(change[finite] / (width * height)))
            change[~finite] = np.nan
            dst.write(change, 1, window=window)
            tick()
    average = scaled_sum / (result_count / (width * height)) if result_count else None
    return grid, {
        "paired_supported_pixels": support, "comparison_pixels": result_count,
        "excluded_baseline_pixels": near_zero, "excluded_overflow_pixels": nonfinite,
        "grid_pixels": width * height, "paired_mean_difference": average if average is None or math.isfinite(average) else None,
    }


def _selected(folder, destination, *, band, minimum, recursive, stopped, progress, month_a, month_b, percent):
    destination, products = _products(folder, destination, band, minimum, recursive, stopped)
    if not all(isinstance(v, str) and _MONTH.fullmatch(v) and not v.startswith("0000-") for v in (month_a, month_b)):
        raise ValueError("Enter the reference and target months as YYYY-MM.")
    if month_a >= month_b:
        raise ValueError("The reference month must be earlier than the target month.")
    for month in (month_a, month_b):
        if month not in products:
            raise ValueError(f"No composite found for {month} and source band {band}.")
    operation = "percent_change" if percent else "absolute_change"
    output = f"{month_a}_to_{month_b}_band-{band}.tif"
    with _stage(destination, operation.replace("_", "-"), stopped) as (stage, final):
        with rasterio.open(products[month_a]) as a, rasterio.open(products[month_b]) as b:
            total = ((a.width + _TILE - 1) // _TILE) * ((a.height + _TILE - 1) // _TILE)
            done = 0

            def tick():
                nonlocal done
                done += 1
                if progress:
                    progress(done, total, f"{month_a} → {month_b}")

            _, stats = _pair(a, b, stage / output, month_a=month_a, month_b=month_b,
                             minimum=minimum, band=band, percent=percent, stopped=stopped, tick=tick)
    return dict(operation=operation, files=2, **stats,
                jobs=[dict(state="completed", output=str(final / output), **stats)])


def absolute_change(folder, destination, *, band=1, minimum=2, recursive=True,
                    stopped=lambda: False, progress=None, month_a="", month_b="", year=0):
    """Map target minus reference for pixels supported in both selected months."""
    return _selected(folder, destination, band=band, minimum=minimum, recursive=recursive,
                     stopped=stopped, progress=progress, month_a=month_a, month_b=month_b, percent=False)


def percent_change(folder, destination, *, band=1, minimum=2, recursive=True,
                   stopped=lambda: False, progress=None, month_a="", month_b="", year=0):
    """Map change relative to baseline magnitude; absolute baseline <= 1e-12 is NoData."""
    return _selected(folder, destination, band=band, minimum=minimum, recursive=recursive,
                     stopped=stopped, progress=progress, month_a=month_a, month_b=month_b, percent=True)


def yearly_compare(folder, destination, *, band=1, minimum=2, recursive=True,
                   stopped=lambda: False, progress=None, month_a="", month_b="", year=0):
    """Export a twelve-month ledger and absolute difference maps for same-month pairs."""
    destination, products = _products(folder, destination, band, minimum, recursive, stopped)
    year = int(year) or max(int(month[:4]) for month in products)
    if not 2 <= year <= 9999:
        raise ValueError("Target year must be between 0002 and 9999.")
    comparison = [(f"{year - 1:04d}-{m:02d}", f"{year:04d}-{m:02d}") for m in range(1, 13)]
    available_pairs = [(a, b) for a, b in comparison if a in products and b in products]
    if not any(b in products for _, b in comparison):
        raise ValueError(f"No composites found for target year {year:04d}.")
    ledger = "same-calendar-month-ledger.csv"
    rows, jobs, previous_grid, omitted = [], [], None, []
    with _stage(destination, f"yearly-compare-{year:04d}-band-{band}", stopped) as (stage, final):
        done = 0
        for a, b in comparison:
            _check(stopped)
            row = dict(reference_month=a, target_month=b)
            if a not in products or b not in products:
                row["status"] = ("missing_both" if a not in products and b not in products
                                 else "missing_reference" if a not in products else "missing_target")
                omitted.append(dict(month=b, reason=row["status"]))
            else:
                name = f"{a}_to_{b}.tif"
                with ExitStack() as exits:
                    src_a = exits.enter_context(rasterio.open(products[a]))
                    src_b = exits.enter_context(rasterio.open(products[b]))
                    work = ((src_a.width + _TILE - 1) // _TILE) * ((src_a.height + _TILE - 1) // _TILE)
                    total = len(available_pairs) * work

                    def tick():
                        nonlocal done
                        done += 1
                        if progress:
                            progress(done, total, b)

                    previous_grid, stats = _pair(src_a, src_b, stage / name, month_a=a, month_b=b,
                                                 minimum=minimum, band=band, percent=False, stopped=stopped,
                                                 tick=tick, expected_grid=previous_grid)
                row.update(stats, status="paired" if stats["comparison_pixels"] else "no_paired_valid_pixels")
                jobs.append(dict(state="completed", month=b, output=str(final / name), **stats))
            rows.append(row)
        with (stage / ledger).open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=(
                "reference_month", "target_month", "status", "paired_supported_pixels", "comparison_pixels",
                "excluded_baseline_pixels", "excluded_overflow_pixels", "grid_pixels", "paired_mean_difference"))
            writer.writeheader()
            writer.writerows(rows)
    return dict(operation="yearly_compare", files=sum((a in products) + (b in products) for a, b in comparison),
                year=year, omitted=omitted, ledger=str(final / ledger), jobs=jobs)
