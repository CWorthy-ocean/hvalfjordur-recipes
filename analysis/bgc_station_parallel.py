"""Model values at the HV stations for bgc_analysis_fast.ipynb, from only the records it uses.

The notebook compares the model with samples taken at a few stations on about 20
dates. Regridding every record of the year on the whole grid and then picking those
columns is most of the notebook's run time. This module does the same regridding, with
roms-tools' `ROMSOutput.regrid`, for the needed records only:

- `scan` reads the time stamps of all output files (no fields);
- `nearest_times` picks, for each sampling date, the record nearest in time, exactly as
  `Dataset.sel(time=dates, method="nearest")` does on the whole time axis;
- `station_columns` regrids those records and returns the columns at the grid points
  nearest to the stations.

`station_columns` reads only the few model cells around each station. The regridded value
at a point depends on nothing else: the lateral step is a weighted mean of the cells
around the point, the vertical step works column by column. So the result is the same as
regridding the whole domain and picking the columns, at a small fraction of the reading
and computing. `whole_domain=True` does it the long way (one output file per worker
process), and `check_one_record` compares the two.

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


def _open(path, grid=None):
    """One output file as a roms-tools ROMSOutput, lazily, one record per chunk where supported."""
    grid = _GRID if grid is None else grid
    try:
        return ROMSOutput(grid=grid, path=[path], use_dask=True, chunks=RECORD_CHUNKS)
    except TypeError:  # a roms-tools version without the chunks argument
        return ROMSOutput(grid=grid, path=[path], use_dask=True)


def _record_times(paths):
    """Time stamps of the records of each file in `paths`, as roms-tools decodes them."""
    return [_open(path).ds["time"].values.astype("datetime64[ns]") for path in paths]


def _station_columns(path, record_index, var_names, depth_levels, lats, lons):
    """Regrid the given records of one file on the whole domain; keep the columns nearest to the stations."""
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


# ==========================================================================================
# Regridding at the stations only (in the calling process)
# ==========================================================================================
INTERIOR = {"eta_rho": slice(1, -1), "xi_rho": slice(1, -1)}  # `ROMSOutput.regrid` drops the boundary cells
BLOCK_MARGIN = 1  # model cells read on each side of the cell that holds a station's point


def _near(values, points):
    """The entries of the sorted array `values` nearest to `points` (at least two, for the regridder)."""
    index = np.unique(pd.Index(values).get_indexer(np.asarray(points, dtype="float64"), method="nearest"))
    if len(index) == 1:
        neighbour = index[0] + 1 if index[0] + 1 < len(values) else index[0] - 1
        index = np.sort(np.append(index, neighbour))
    return np.asarray(values)[index]


class _StationRegrid:
    """`ROMSOutput.regrid` for the points of its lat-lon grid nearest to the stations.

    The lateral weights are those of roms-tools' own regridder, built for the rows and
    columns of the regular grid that hold those points; the vertical step is roms-tools'
    `VerticalRegrid`. Model fields are read only in a small block of cells around each
    point. The rest of the field handed to the regridder is NaN, so a value that needed a
    cell outside the blocks would come out as NaN, not as a wrong number.
    """

    def __init__(self, grid, sample_path, depth_levels, lats, lons):
        from roms_tools.analysis import roms_output as regrid_module
        from roms_tools.regrid import LateralRegridFromROMS, VerticalRegrid

        self.VerticalRegrid = VerticalRegrid
        self.lats, self.lons = list(lats), list(lons)

        # The regular grid `ROMSOutput.regrid` uses by default, cut down to the stations
        lat, lon = grid.ds["lat_rho"], grid.ds["lon_rho"]
        if grid.straddle:
            lon = xr.where(lon > 180, lon - 360, lon)
        resolution = regrid_module.infer_nominal_horizontal_resolution(grid.ds)
        all_lons = regrid_module.generate_coordinate_range(float(lon.min()), float(lon.max()), resolution)
        all_lats = regrid_module.generate_coordinate_range(float(lat.min()), float(lat.max()), resolution)
        target = {
            "lon": xr.DataArray(_near(all_lons, self.lons), dims=["lon"], attrs={"units": "°E"}),
            "lat": xr.DataArray(_near(all_lats, self.lats), dims=["lat"], attrs={"units": "°N"}),
        }

        source = xr.Dataset(coords={"lat": grid.ds["lat_rho"], "lon": grid.ds["lon_rho"]}).isel(INTERIOR)
        self.shape = (source.sizes["eta_rho"], source.sizes["xi_rho"])
        self.lateral = LateralRegridFromROMS(source, target)
        self.mask = np.asarray(grid.ds["mask_rho"].isel(INTERIOR).values, dtype=bool)

        # Depth of the model layers and of the sea floor at the points (the same for every record)
        roms_output = _open(sample_path, grid)
        roms_output._get_depth_coordinates(depth_type="layer", locations=["rho"])
        layer_depth = roms_output.ds_depth_coords["layer_depth_rho"].isel(INTERIOR)
        if "time" in layer_depth.dims:
            raise NotImplementedError("layer depths that follow the sea surface height")
        self.layer_depth = self.lateral.apply(layer_depth).compute()
        self.h = self.lateral.apply(grid.ds["h"].isel(INTERIOR)).compute()
        self.depth_levels = xr.DataArray(
            np.asarray(depth_levels, dtype=np.float32), dims=["depth"], attrs={"long_name": "Depth", "units": "m"}
        )

        # Which model cells each point is interpolated from: regrid the cell indices
        j, i = np.meshgrid(*(np.arange(size, dtype="float64") for size in self.shape), indexing="ij")
        at_points = [
            self._stations(self.lateral.apply(xr.DataArray(index, dims=["eta_rho", "xi_rho"]))).values
            for index in (j, i)
        ]
        self.blocks = []
        for j_point, i_point in zip(*at_points):
            if np.isnan(j_point) or np.isnan(i_point):
                continue  # outside the model domain: stays NaN
            j0 = max(int(np.floor(j_point)) - BLOCK_MARGIN, 0)
            i0 = max(int(np.floor(i_point)) - BLOCK_MARGIN, 0)
            j1 = min(int(np.floor(j_point)) + 2 + BLOCK_MARGIN, self.shape[0])
            i1 = min(int(np.floor(i_point)) + 2 + BLOCK_MARGIN, self.shape[1])
            self.blocks.append((j0, j1, i0, i1))
        self.buffers = {}

        # The blocks must hold every cell a point is interpolated from
        probe = np.full(self.shape, np.nan)
        for j0, j1, i0, i1 in self.blocks:
            probe[j0:j1, i0:i1] = 1.0
        probe = self._stations(self.lateral.apply(xr.DataArray(probe, dims=["eta_rho", "xi_rho"]))).values
        if not (np.isnan(probe) == np.isnan(at_points[0])).all():
            raise RuntimeError("the blocks of cells around the stations miss cells the regridding needs")

    def _stations(self, regridded):
        """The points nearest to the stations, along a new dimension `location`."""
        columns = [
            regridded.sel(lat=lat, method="nearest").sel(lon=lon, method="nearest")
            for lat, lon in zip(self.lats, self.lons)
        ]
        return xr.concat(columns, dim="location")

    def _lateral(self, variable, record):
        """One record of one model variable at the rows and columns of the stations."""
        vertical = [dim for dim in variable.dims if dim not in ("time", "eta_rho", "xi_rho")]
        if not {"eta_rho", "xi_rho"} <= set(variable.dims) or len(vertical) > 1:
            raise NotImplementedError(f"{variable.name} with the dimensions {variable.dims}")
        variable = variable.isel(time=record).transpose(*vertical, "eta_rho", "xi_rho")
        shape = tuple(variable.sizes[dim] for dim in vertical) + self.shape
        key = (shape, variable.dtype.str)
        if key not in self.buffers:
            self.buffers[key] = np.full(shape, np.nan, dtype=variable.dtype)
        buffer = self.buffers[key]  # NaN outside the blocks; the blocks are overwritten for every record
        for j0, j1, i0, i1 in self.blocks:
            # + 1: the file holds the boundary cells, the regridder's source grid does not
            block = variable.isel(eta_rho=slice(j0 + 1, j1 + 1), xi_rho=slice(i0 + 1, i1 + 1)).values
            buffer[..., j0:j1, i0:i1] = np.where(self.mask[j0:j1, i0:i1], block, np.nan)  # land is NaN
        return self.lateral.apply(xr.DataArray(buffer, dims=[*vertical, "eta_rho", "xi_rho"], attrs=variable.attrs))

    def columns(self, raw, record, var_names):
        """Record `record` of the open output file `raw`, regridded, at the stations: (location, depth)."""
        ds = xr.Dataset({name: self._lateral(raw[name], record) for name in var_names})
        if "s_rho" in ds.dims:
            vertical_regrid = self.VerticalRegrid(ds, source_dim="s_rho")
            for name in var_names:
                if "s_rho" in ds[name].dims:
                    attrs = ds[name].attrs
                    regridded = vertical_regrid.apply(
                        ds[name],
                        source_depth_coords=self.layer_depth,
                        target_depth_coords=self.depth_levels,
                        mask_edges=False,
                    )
                    ds[name] = regridded.where(regridded.depth < self.h)
                    ds[name].attrs = attrs
            ds = ds.assign_coords({"depth": self.depth_levels})
        return self._stations(ds[list(var_names)])


def _station_columns_only(records, by_file, var_names, depth_levels, lats, lons, grid_path, start):
    """`station_columns` from the cells around the stations; None when this roms-tools cannot do it."""
    grid = load_grid(grid_path)
    try:
        regrid = _StationRegrid(grid, records.files[next(iter(by_file))], depth_levels, lats, lons)
    except Exception as error:  # e.g. a roms-tools version that is put together differently
        print(f"  cannot regrid at the stations only ({type(error).__name__}: {error}); regridding the whole domain")
        return None
    print(f"  set up after {time.time() - start:.0f} s", flush=True)

    parts = []
    for n, (i, index) in enumerate(by_file.items(), start=1):
        # opened as roms-tools opens it, without dask: only the cells asked for are read
        with xr.open_dataset(records.files[i], decode_times=False, decode_timedelta=False, chunks=None) as raw:
            for record in sorted(index):
                columns = regrid.columns(raw, record, var_names)
                parts.append(columns.expand_dims(time=[_time_of(records, i, record)]))
        if n % 5 == 0 or n == len(by_file):
            print(f"  {n} of {len(by_file)} files after {time.time() - start:.0f} s", flush=True)
    return parts


def _time_of(records, file, record):
    """Time stamp of record `record` of file number `file`."""
    return records.times[(records.file_index == file) & (records.record_index == record)][0]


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


def station_columns(
    records, times, var_names, depth_levels, lats, lons, grid_path, n_workers=1, whole_domain=False
):
    """Regridded `var_names` at the stations, for the records with the time stamps `times`.

    Every value of `times` must be a time stamp of `records`. Returns a dataset with the
    dimensions (location, time, depth), time sorted and holding each time stamp once. The
    station values are those of the regridded grid point nearest to each (lat, lon).

    Only the model cells around the stations are read and regridded, in this process.
    `whole_domain=True` regrids the whole domain instead, one output file per worker
    process on `n_workers` processes: the same values, but minutes per file.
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
    var_names = list(var_names)
    lats, lons = [float(lat) for lat in lats], [float(lon) for lon in lons]
    print(f"  {', '.join(var_names)}: {len(times)} records in {len(by_file)} files", flush=True)
    parts = None
    if not whole_domain:
        parts = _station_columns_only(records, by_file, var_names, depth_levels, lats, lons, grid_path, start)
    if parts is None:
        n_processes = max(1, min(int(n_workers), len(by_file)))
        print(f"  the whole domain, on {n_processes} worker processes", flush=True)
        with _pool(grid_path, n_processes, fresh_process_per_task=True) as pool:
            futures = [
                pool.submit(_station_columns, records.files[i], sorted(index), var_names, depth_levels, lats, lons)
                for i, index in by_file.items()
            ]
            parts = [future.result() for future in futures]

    ds = xr.concat(parts, dim="time", data_vars="minimal", coords="minimal", compat="override").sortby("time")
    ds = ds.transpose("location", "time", ...)
    if not (ds["time"].values.astype("datetime64[ns]") == times).all():
        raise RuntimeError("The records read do not have the requested time stamps")
    print(f"  done after {(time.time() - start) / 60:.1f} min")
    return ds


def check_one_record(records, when, var_names, depth_levels, lats, lons, grid_path):
    """Compare the two ways of `station_columns` for the record with the time stamp `when`.

    Regridding the whole domain takes minutes; this is a check to run once, e.g. after a
    roms-tools update. Prints the largest difference of every variable.
    """
    arguments = (records, [when], var_names, depth_levels, lats, lons, grid_path)
    stations_only = station_columns(*arguments)
    whole = station_columns(*arguments, n_workers=1, whole_domain=True)
    for name in var_names:
        a, b = stations_only[name].values, whole[name].transpose(*stations_only[name].dims).values
        same_gaps = (np.isnan(a) == np.isnan(b)).all()
        difference = np.nanmax(np.abs(a - b)) if np.isfinite(a - b).any() else 0.0
        print(f"  {name}: largest difference {difference:.3g}, missing values {'agree' if same_gaps else 'DIFFER'}")
