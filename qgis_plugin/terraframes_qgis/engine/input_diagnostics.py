"""Read-only input audits for a stack of GeoTIFF source scenes."""

from collections import Counter, defaultdict
import csv
import hashlib
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import rasterio
from rasterio.warp import transform_bounds

from .grid_processing import Grid, require_affine, source_window
from .inventory import Cancelled, paths_in
from .scene_core import capture_date


_REPORT = {
    "grid_audit": "grid-audit.csv",
    "duplicate_audit": "duplicate-audit.csv",
    "metadata_audit": "band-metadata-audit.csv",
    "calendar_audit": "acquisition-calendar.csv",
}
_READ_ERRORS = (OSError, ValueError, ArithmeticError, rasterio.errors.RasterioError)
_CHUNK = 1024 * 1024


def _check(stopped):
    if stopped():
        raise Cancelled("Input audit cancelled.")


def _prepare(folder, destination, operation, recursive, stopped):
    _check(stopped)
    folder, destination = Path(folder).resolve(), Path(destination).resolve()
    if not folder.is_dir():
        raise ValueError("Select an existing GeoTIFF input folder.")
    if folder == destination or folder.is_relative_to(destination):
        raise ValueError("Output must not be the input folder or its ancestor.")
    output = destination / _REPORT[operation]
    if output.exists():
        raise FileExistsError(output)
    paths = paths_in(folder, recursive, exclude=destination)
    if not paths:
        raise ValueError("No GeoTIFF files were found.")
    return paths, output


def _csv_cell(value):
    # Quote user-supplied text that a spreadsheet could interpret as a formula.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _commit_csv(output, fields, rows, stopped):
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="",
                                dir=output.parent, suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                _check(stopped)
                writer.writerow({field: _csv_cell(row.get(field, "")) for field in fields})
        _check(stopped)
        # Match the inventory writer: hard-link atomically without overwrite on
        # POSIX; Windows rename fails if a destination already exists.
        if os.name == "nt":
            temp.rename(output)
        else:
            os.link(temp, output)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _report(operation, output, rows, **extra):
    return dict(operation=operation, files=len(rows), report_path=str(output),
                jobs=[dict(source=row["path"], state=row["state"], error=row.get("error", ""))
                      for row in rows], **extra)


def _audit_rows(paths, stopped, progress, read):
    rows = []
    for i, path in enumerate(paths, 1):
        _check(stopped)
        row = dict(path=str(path), state="completed")
        try:
            row.update(read(path))
        except _READ_ERRORS as exc:
            row.update(state="failed", error=str(exc))
        rows.append(row)
        if progress:
            progress(i, len(paths), path.name)
    _check(stopped)
    return rows


def _reference_fraction(bounds, reference):
    left, bottom, right, top = reference
    a, b, c, d = bounds
    area = (right - left) * (top - bottom)
    if area <= 0 or not all(math.isfinite(v) for v in bounds):
        return None
    return min(1.0, max(0, min(right, c) - max(left, a))
               * max(0, min(top, d) - max(bottom, b)) / area)


def grid_audit(folder, destination, *, band=1, minimum=2, recursive=True,
               stopped=lambda: False, progress=None, reference=None):
    """Predict the exact/grid crop/warp path used by the alignment engine."""
    paths, output = _prepare(folder, destination, "grid_audit", recursive, stopped)
    if reference is None:
        raise ValueError("Select a valid reference GeoTIFF.")
    reference = Path(reference).resolve()
    if reference.is_relative_to(output.parent):
        raise ValueError("Reference must not be inside the output folder.")
    with rasterio.open(reference) as src:
        require_affine(src)
        grid = Grid(src.crs, src.transform, src.width, src.height)
        ref_bounds = src.bounds

    def read(path):
        with rasterio.open(path) as src:
            require_affine(src)
            window = source_window(src, grid)
            route = "warp"
            if window is not None:
                route = ("exact" if (int(window.row_off), int(window.col_off),
                                      src.width, src.height) ==
                         (0, 0, grid.width, grid.height) else "crop")
            bounds = src.bounds
            note = ""
            try:
                if src.crs != grid.crs:
                    bounds = transform_bounds(src.crs, grid.crs, *bounds)
                fraction = _reference_fraction(bounds, ref_bounds)
            except _READ_ERRORS as exc:
                fraction, note = None, str(exc)
            return dict(reference=str(reference), alignment_route=route, crs=str(src.crs),
                        width=src.width, height=src.height,
                        reference_bbox_overlap_fraction=fraction,
                        direct_window_col=None if window is None else int(window.col_off),
                        direct_window_row=None if window is None else int(window.row_off),
                        overlap_note=note)

    rows = _audit_rows(paths, stopped, progress, read)
    _commit_csv(output, ["path", "state", "reference", "alignment_route", "crs", "width", "height",
                        "reference_bbox_overlap_fraction", "direct_window_col", "direct_window_row",
                        "overlap_note", "error"], rows, stopped)
    counts = Counter(r["alignment_route"] for r in rows if r["state"] == "completed")
    return _report("grid_audit", output, rows, routes=dict(counts))


def _identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _sha256(path, original_stat, stopped):
    hash_ = hashlib.sha256()
    with path.open("rb") as stream:
        if _identity(os.fstat(stream.fileno())) != _identity(original_stat):
            raise ValueError("Input changed after size sampling.")
        while True:
            _check(stopped)
            data = stream.read(_CHUNK)
            if not data:
                break
            hash_.update(data)
        if _identity(os.fstat(stream.fileno())) != _identity(original_stat):
            raise ValueError("Input changed while hashing.")
    if _identity(path.stat()) != _identity(original_stat):
        raise ValueError("Input was replaced while hashing.")
    return hash_.hexdigest()


def duplicate_audit(folder, destination, *, band=1, minimum=2, recursive=True,
                    stopped=lambda: False, progress=None, reference=None):
    """Find byte-identical primary TIFFs via size bucketing and streaming SHA-256."""
    paths, output = _prepare(folder, destination, "duplicate_audit", recursive, stopped)
    stats, sizes = {}, Counter()
    for path in paths:
        _check(stopped)
        try:
            entry = path.stat()
        except OSError as exc:
            stats[path] = exc
        else:
            stats[path] = entry
            sizes[entry.st_size] += 1

    def read(path):
        stat = stats[path]
        if isinstance(stat, OSError):
            raise stat
        if _identity(stat) != _identity(path.stat()):
            raise ValueError("Input changed during size sampling.")
        digest = _sha256(path, stat, stopped) if sizes[stat.st_size] > 1 else ""
        return dict(bytes=stat.st_size, sha256=digest)

    rows = _audit_rows(paths, stopped, progress, read)
    groups = defaultdict(list)
    for row in rows:
        if row.get("sha256"):
            groups[(row["bytes"], row["sha256"])].append(row)
    group_sizes = [group for group in groups.values() if len(group) > 1]
    for group in group_sizes:
        original = group[0]
        for row in group:
            row.update(duplicate_group_size=len(group), group_representative=original["path"],
                       is_representative=(row is original))
    _commit_csv(output, ["path", "state", "bytes", "sha256", "duplicate_group_size",
                        "group_representative", "is_representative", "error"], rows, stopped)
    return _report("duplicate_audit", output, rows, duplicate_groups=len(group_sizes),
                   duplicate_files=sum(len(group) - 1 for group in group_sizes))


def metadata_audit(folder, destination, *, band=1, minimum=2, recursive=True,
                   stopped=lambda: False, progress=None, reference=None):
    """Compare per-band radiometric declarations to the modal metadata signature."""
    paths, output = _prepare(folder, destination, "metadata_audit", recursive, stopped)
    if band < 1:
        raise ValueError("Source band must be positive.")
    fields = ("dtype", "unit", "scale", "offset", "nodata", "mask_flags")

    def read(path):
        with rasterio.open(path) as src:
            if band > src.count:
                raise ValueError(f"Band {band} not present (file has {src.count} bands).")
            i = band - 1
            scale, offset, nodata = src.scales[i], src.offsets[i], src.nodatavals[i]
            if not math.isfinite(scale) or not math.isfinite(offset):
                raise ValueError(f"Band {band} has a non-finite scale or offset.")
            return dict(band=band, dtype=src.dtypes[i], unit=(src.units[i] or "").strip(),
                        scale=scale, offset=offset, nodata="unset" if nodata is None else str(nodata),
                        mask_flags="|".join(sorted(flag.name for flag in src.mask_flag_enums[i])))

    rows = _audit_rows(paths, stopped, progress, read)
    signatures = Counter(tuple(row[k] for k in fields) for row in rows if row["state"] == "completed")
    # Counter preserves file order in ties; record ties instead of implying consensus.
    ranking = signatures.most_common()
    modal, modal_files = ranking[0] if ranking else ((), 0)
    tied = sum(n == modal_files for _, n in ranking)
    for row in rows:
        if row["state"] == "completed":
            row.update(mismatch_fields="|".join(k for k, expected in zip(fields, modal)
                                                if row[k] != expected),
                       modal_signature_files=modal_files, modal_tie=(tied > 1),
                       **{f"modal_{k}": v for k, v in zip(fields, modal)})
    _commit_csv(output, ["path", "state", "band", *fields, *(f"modal_{k}" for k in fields),
                         "modal_signature_files", "modal_tie", "mismatch_fields", "error"], rows, stopped)
    return _report("metadata_audit", output, rows, modal_signature_files=modal_files, modal_tie=(tied > 1),
                   mismatch_files=sum(bool(r.get("mismatch_fields")) for r in rows))


def calendar_audit(folder, destination, *, band=1, minimum=2, recursive=True,
                   stopped=lambda: False, progress=None, reference=None):
    """Inventory calendar-day evidence and distinguish scene counts from observed days."""
    paths, output = _prepare(folder, destination, "calendar_audit", recursive, stopped)

    def read(path):
        with rasterio.open(path) as src:
            date, origin = capture_date(path, src.tags())
        return dict(date=date, date_source={"影像标签": "tag", "文件名": "filename"}.get(origin, ""),
                    status="dated" if date else "undated")

    rows = _audit_rows(paths, stopped, progress, read)
    date_counts = Counter(r["date"] for r in rows if r.get("date"))
    records = [dict(record_type="scene", **r, files_on_date=date_counts.get(r.get("date"), ""))
               for r in rows]
    months = defaultdict(Counter)
    for date, count in sorted(date_counts.items()):
        months[date[:7]][date] = count
        if count > 1:
            records.append(dict(record_type="date", date=date, files_on_date=count,
                                status="multiple_files_same_date"))
    missing = []
    if months:
        def month_index(name):
            return int(name[:4]) * 12 + int(name[5:7]) - 1
        for i in range(month_index(min(months)), month_index(max(months)) + 1):
            month = f"{i // 12:04d}-{i % 12 + 1:02d}"
            days = months.get(month, {})
            if not days:
                missing.append(month)
            records.append(dict(record_type="month", month=month,
                                status="available" if days else "missing_observation_dates",
                                files_in_month=sum(days.values()), observed_days=len(days)))
    _commit_csv(output, ["record_type", "path", "state", "status", "date", "date_source",
                        "files_on_date", "month", "files_in_month", "observed_days", "error"],
                records, stopped)
    return _report("calendar_audit", output, rows, missing_months=missing,
                   repeated_dates=sum(count > 1 for count in date_counts.values()),
                   observed_days=len(date_counts),
                   omitted=[dict(source=r["path"], reason="unrecognized_date")
                            for r in rows if r.get("status") == "undated"])
