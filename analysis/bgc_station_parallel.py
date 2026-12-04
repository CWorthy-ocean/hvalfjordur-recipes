"""Model values at the HV stations for bgc_analysis_fast.ipynb, from only the records it uses.

The notebook compares the model with samples taken at a few stations on about 20
dates. Regridding every record of the year on the whole grid and then picking those
columns is most of the notebook's run time. This module does the same regridding, with
roms-tools' `ROMSOutput.regrid`, for the needed records only:

- `scan` reads the time stamps of all output files (no fields);
- `nearest_times` picks, for each sampling date, the record nearest in time, exactly as
  `Dataset.sel(time=dates, method="nearest")` does on the whole time axis;
- `station_columns` regrids those records, one output file per worker process, and
  returns the columns at the grid points nearest to the stations.

The worker functions must live in a module, not in the notebook: the worker processes
are started fresh ("spawn") and import this file.
"""

import multiprocessing
import os
import sys
import time
from collections import namedtuple
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager

import numpy as np
import pandas as pd
import xarray as xr
from roms_tools import Grid, ROMSOutput

# One model record per dask chunk, whole fields in space
RECORD_CHUNKS = {"time": 1, "s_rho": -1, "eta_rho": -1, "xi_rho": -1, "xi_u": -1, "eta_v": -1}

# Each worker is one process on one core: stop the numerical libraries from starting
# their own threads on top of that.
WORKER_ENVIRONMENT = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMBA_NUM_THREADS": "1",
}

SCAN_BATCH = 20  # files per task when reading time stamps

# The time axis of a set of output files: `times` is sorted and holds each time stamp once;
# record i is record `record_index[i]` of `files[file_index[i]]`.
Records = namedtuple("Records", ["files", "times", "file_index", "record_index"])

_GRID = None  # the roms-tools grid of a worker process, set by _init_worker


# ==========================================================================================
# Worker processes
# ==========================================================================================
def load_grid(grid_path):
    """The roms-tools grid; the method that reads it from a file was renamed between versions."""
    reader = getattr(Grid, "from_file", None) or Grid._from_file
    return reader(grid_path)


def _init_worker(grid_path):
    """Set up one worker process: its own grid object, and no dask threads."""
    global _GRID
    import dask

    dask.config.set(scheduler="synchronous")
    _GRID = load_grid(grid_path)


def _open(path):
    """One output file as a roms-tools ROMSOutput, lazily, one record per chunk where supported."""
    try:
        return ROMSOutput(grid=_GRID, path=[path], use_dask=True, chunks=RECORD_CHUNKS)
    except TypeError:  # a roms-tools version without the chunks argument
        return ROMSOutput(grid=_GRID, path=[path], use_dask=True)


def _record_times(paths):
    """Time stamps of the records of each file in `paths`, as roms-tools decodes them."""
    return [_open(path).ds["time"].values.astype("datetime64[ns]") for path in paths]


def _station_columns(path, record_index, var_names, depth_levels, lats, lons):
    """Regrid the given records of one file and keep the columns nearest to the stations."""
    roms_output = _open(path)
    roms_output.ds = roms_output.ds.isel(time=list(record_index))
    regridded = roms_output.regrid(depth_levels=depth_levels, var_names=list(var_names))
    regridded = regridded[list(var_names)]
    columns = [
        regridded.sel(lat=lat, method="nearest").sel(lon=lon, method="nearest") for lat, lon in zip(lats, lons)
    ]
    result = xr.concat(columns, dim="location")
    # one record in memory at a time
    records = [result.isel(time=[i]).compute() for i in range(result.sizes["time"])]
    return xr.concat(records, dim="time")


@contextmanager
def _pool(grid_path, n_processes, fresh_process_per_task):
    """A pool of worker processes that each hold the grid."""
    saved = {name: os.environ.get(name) for name in WORKER_ENVIRONMENT}
    os.environ.update(WORKER_ENVIRONMENT)  # inherited by the workers
    # A fresh process per task, so memory does not build up (needs Python 3.11 or later)
    fresh = {"max_tasks_per_child": 1} if fresh_process_per_task and sys.version_info >= (3, 11) else {}
    pool = ProcessPoolExecutor(
        max_workers=n_processes,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_init_worker,
        initargs=(str(grid_path),),
        **fresh,
    )
    try:
        yield pool
    except BrokenProcessPool as error:
        pool.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError(
            "A worker process died, most likely because the node ran out of memory. "
            "Lower n_workers and run the cell again."
        ) from error
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        pool.shutdown()
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


# ==========================================================================================
# Called from the notebook
# ==========================================================================================
def scan(files, grid_path, n_workers):
    """Read the time stamps of all `files` and return their joint time axis (a `Records`).

    The files are joined in the order given. A time stamp found in two files (consecutive
    output files share a record) is kept once, from the earlier file; the axis is sorted.
    """
    files = list(files)
    if not files:
        raise FileNotFoundError("No output files to scan")
    batches = [files[i : i + SCAN_BATCH] for i in range(0, len(files), SCAN_BATCH)]
    start = time.time()
    with _pool(grid_path, max(1, min(int(n_workers), len(batches))), fresh_process_per_task=False) as pool:
        per_file = [times for batch in pool.map(_record_times, batches) for times in batch]

    all_times = np.concatenate(per_file)
    file_index = np.repeat(np.arange(len(files)), [len(times) for times in per_file])
    record_index = np.concatenate([np.arange(len(times)) for times in per_file])
    times, first = np.unique(all_times, return_index=True)  # sorted; first occurrence of each
    print(
        f"  {len(files)} files, {len(all_times)} records ({len(times)} time stamps), "
        f"{times[0].astype('datetime64[s]')} to {times[-1].astype('datetime64[s]')}; "
        f"scanned in {time.time() - start:.0f} s"
    )
    return Records(files, times, file_index[first], record_index[first])


def nearest_times(records, dates):
    """Time stamp of the record nearest to each of `dates` (same choice as `.sel(method="nearest")`)."""
    position = pd.DatetimeIndex(records.times).get_indexer(pd.DatetimeIndex(dates), method="nearest")
    return records.times[position]


def station_columns(records, times, var_names, depth_levels, lats, lons, grid_path, n_workers):
    """Regridded `var_names` at the stations, for the records with the time stamps `times`.

    Every value of `times` must be a time stamp of `records`. Returns a dataset with the
    dimensions (location, time, depth), time sorted and holding each time stamp once. The
    station values are those of the regridded grid point nearest to each (lat, lon).
    """
    times = np.unique(np.asarray(times, dtype="datetime64[ns]"))
    position = np.searchsorted(records.times, times)
    position = np.minimum(position, len(records.times) - 1)
    if not (records.times[position] == times).all():
        raise ValueError("Some of the requested time stamps are not in the output files")

    by_file = {}
    for p in position:
        by_file.setdefault(int(records.file_index[p]), []).append(int(records.record_index[p]))
    start = time.time()
    n_processes = max(1, min(int(n_workers), len(by_file)))
    print(f"  {', '.join(var_names)}: {len(times)} records in {len(by_file)} files on {n_processes} worker processes")
    with _pool(grid_path, n_processes, fresh_process_per_task=True) as pool:
        futures = [
            pool.submit(
                _station_columns,
                records.files[i],
                sorted(index),
                list(var_names),
                depth_levels,
                [float(lat) for lat in lats],
                [float(lon) for lon in lons],
            )
            for i, index in by_file.items()
        ]
        parts = [future.result() for future in futures]

    ds = xr.concat(parts, dim="time", data_vars="minimal", coords="minimal", compat="override").sortby("time")
    if not (ds["time"].values.astype("datetime64[ns]") == times).all():
        raise RuntimeError("The records read do not have the requested time stamps")
    print(f"  done after {(time.time() - start) / 60:.1f} min")
    return ds
