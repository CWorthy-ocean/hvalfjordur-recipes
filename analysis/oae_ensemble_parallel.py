"""Parallel processing of the OAE members' ROMS output, for OAE_ensemble.ipynb and
OAE_ensemble_perlmutter.ipynb.

The CDR metrics, the regridded CDR fields and the ensemble extrema all need full 3-D
fields at every model record (about 60 MB per field and record on the Iceland3 grid).
Done through one lazy dataset per member, that work runs on a single reader and passes
over the data several times. Here it is split by output file instead:

- every output file is one task, run in its own worker process (`n_workers` at a time,
  each needing about 4 GB of memory on the Iceland3 grid);
- a task opens its file with roms-tools, with one model record per dask chunk, and
  computes record by record, so a worker holds one record in memory at a time;
- a task returns only what the notebook keeps (sums, extrema, 2-D fields), and the
  notebook process joins the files along time, keeping each time stamp once;
- with `save_dir`, the result of every file is saved as soon as it is done and reused by
  the next run, so a session that ends early loses only the files that were in progress.

The numbers come from the same roms-tools code as before: `ROMSOutput.regrid` for the
regridding and `compute_cdr_metrics` for the CDR metrics.

The worker functions must live in a module, not in the notebook: the worker processes
are started fresh ("spawn") and import this file.
"""

import hashlib
import inspect
import json
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager

import numpy as np
import xarray as xr
from roms_tools import Grid, ROMSOutput
from roms_tools.analysis.cdr_analysis import compute_cdr_metrics

# One model record per dask chunk, whole fields in space. The roms-tools default splits
# every field into 50 x 50 x 50 blocks, about 200 small reads per field and record.
RECORD_CHUNKS = {"time": 1, "s_rho": -1, "eta_rho": -1, "xi_rho": -1, "xi_u": -1, "eta_v": -1}

# Each worker is one process on one core: stop the numerical libraries from starting
# their own threads on top of that.
WORKER_ENVIRONMENT = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMBA_NUM_THREADS": "1",
}

SPACE_3D = ["s_rho", "eta_rho", "xi_rho"]
SPACE_2D = ["eta_rho", "xi_rho"]
# All rho points but the outermost row and column on each side (the boundary points)
INTERIOR = {"eta_rho": slice(1, -1), "xi_rho": slice(1, -1)}

# Part of the name of the folder the per-file results are saved in (`save_dir` of map_files).
# Raise it when a worker function changes what it returns, so older saved results are not reused.
SAVED_RESULTS_VERSION = 1

_GRID = None  # the roms-tools grid of a worker process, set by _init_worker


# ==========================================================================================
# Worker processes
# ==========================================================================================
def _init_worker(grid_path):
    """Set up one worker process: its own grid object, and no dask threads."""
    global _GRID
    import dask

    dask.config.set(scheduler="synchronous")
    _GRID = read_grid(grid_path)


def read_grid(grid_path):
    """The roms-tools grid in a grid file, with whichever name this roms-tools has for the reader."""
    reader = getattr(Grid, "from_file", None) or Grid._from_file
    return reader(grid_path)


@contextmanager
def _worker_environment():
    """Set the environment the worker processes inherit, and restore it afterwards."""
    saved = {name: os.environ.get(name) for name in WORKER_ENVIRONMENT}
    os.environ.update(WORKER_ENVIRONMENT)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@contextmanager
def _worker_pool(n_processes, grid_path):
    """A pool of worker processes; stopped at once if the work in the `with` block fails."""
    with _worker_environment():
        pool = ProcessPoolExecutor(
            max_workers=n_processes,
            mp_context=multiprocessing.get_context("spawn"),
            max_tasks_per_child=1,  # a fresh process per file, so memory does not build up
            initializer=_init_worker,
            initargs=(str(grid_path),),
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


def map_files(task, files_by_member, grid_path, n_workers, save_dir=None, **task_kwargs):
    """Run `task(path, **task_kwargs)` on every file, `n_workers` files at a time.

    files_by_member: {member: [output files]}. All files of all members are queued at
    once, so the workers stay busy across members. Yields (member, dataset) in the order
    of `files_by_member`, where dataset is the member's results joined along time.

    save_dir: folder to save the result of every file in, as soon as it is done. A later
    call with the same task, settings and output files reads those results and runs only
    the files that are missing, so work that was interrupted carries on where it stopped.
    """
    if save_dir is not None:
        yield from _map_files_saved(task, files_by_member, grid_path, n_workers, save_dir, task_kwargs)
        return

    n_files = sum(len(files) for files in files_by_member.values())
    n_processes = max(1, min(int(n_workers), n_files))
    start = time.time()
    print(f"  {task.__name__}: {n_files} files on {n_processes} worker processes")

    with _worker_pool(n_processes, grid_path) as pool:
        futures = {
            member: [pool.submit(task, path, **task_kwargs) for path in files]
            for member, files in files_by_member.items()
        }
        for member, member_futures in futures.items():
            parts = [future.result() for future in member_futures]
            member_futures.clear()  # let go of the per-file results once they are joined
            print(f"  {member}: {len(parts)} files done after {(time.time() - start) / 60:.1f} min")
            yield member, combine_records(parts)


def _map_files_saved(task, files_by_member, grid_path, n_workers, save_dir, task_kwargs):
    """`map_files` with the result of every file saved in `save_dir` and reused if it is there."""
    settings = json.dumps(task_kwargs, sort_keys=True, default=lambda value: np.asarray(value).tolist())
    key = hashlib.sha1(f"{SAVED_RESULTS_VERSION} {settings}".encode()).hexdigest()[:8]
    folder = os.path.join(save_dir, f"{task.__name__}_{key}")
    saved = {
        member: [os.path.join(folder, member, os.path.basename(path)) for path in files]
        for member, files in files_by_member.items()
    }
    todo = [
        (path, target)
        for member, files in files_by_member.items()
        for path, target in zip(files, saved[member])
        if not _is_saved(path, target)
    ]
    n_files = sum(len(files) for files in files_by_member.values())
    n_done = n_files - len(todo)
    start = time.time()
    print(f"  {task.__name__}: {n_files} files, {n_done} of them done earlier (results in {folder})")

    if todo:
        n_processes = max(1, min(int(n_workers), len(todo)))
        print(f"  {len(todo)} files on {n_processes} worker processes")
        with _worker_pool(n_processes, grid_path) as pool:
            futures = [pool.submit(_save_result, task, path, target, task_kwargs) for path, target in todo]
            for future in as_completed(futures):
                target = future.result()
                n_done += 1
                minutes = (time.time() - start) / 60
                print(f"    {n_done} of {n_files} done after {minutes:.1f} min: {os.path.relpath(target, folder)}")

    for member, targets in saved.items():
        yield member, combine_records([_load_saved(target) for target in targets])


def _file_stamp(path):
    """Size and modification time of a file: a saved result is reused only while they are unchanged."""
    status = os.stat(path)
    return f"{status.st_size} bytes, modified {status.st_mtime_ns}"


def _is_saved(path, target):
    """Whether `target` holds the result of the output file `path` as it is now."""
    if not os.path.exists(target):
        return False
    try:
        with xr.open_dataset(target) as ds:
            return ds.attrs.get("output_file_stamp") == _file_stamp(path)
    except Exception:  # not a readable file: run the task again
        return False


def _save_result(task, path, target, task_kwargs):
    """Run `task` on one output file in a worker process and save its result as `target`."""
    result = task(path, **task_kwargs)
    result.attrs["output_file_stamp"] = _file_stamp(path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    encoding = {
        name: {"zlib": True, "complevel": 1}
        for name, variable in result.data_vars.items()
        if variable.ndim >= 3 and variable.dtype.kind == "f"
    }
    part = f"{target}.{os.getpid()}.part"  # written under another name first: `target` is always whole
    result.to_netcdf(part, encoding=encoding)
    os.replace(part, target)
    return target


def _load_saved(target):
    """A saved per-file result, in memory, as the task returned it."""
    ds = xr.load_dataset(target)
    del ds.attrs["output_file_stamp"]
    return ds.drop_encoding()


def combine_records(parts):
    """Join per-file results along time, sorted, with each time stamp once.

    Consecutive output files share one record, so the shared record is kept once.
    """
    ds = xr.concat(parts, dim="time", data_vars="minimal", coords="minimal", compat="override")
    _, index = np.unique(ds["time"].values, return_index=True)
    return ds.isel(time=index)


def _open(path):
    """One output file as a roms-tools ROMSOutput, lazily, one record per chunk.

    roms-tools before 4.0 has no `chunks` argument and chooses the chunks itself.
    """
    if "chunks" in inspect.signature(ROMSOutput).parameters:
        return ROMSOutput(grid=_GRID, path=[path], use_dask=True, chunks=RECORD_CHUNKS)
    return ROMSOutput(grid=_GRID, path=[path], use_dask=True)


def _compute_by_record(ds):
    """Compute a lazy dataset one model record at a time, so one record is in memory."""
    records = [ds.isel(time=[i]).compute() for i in range(ds.sizes["time"])]
    return xr.concat(records, dim="time")


# ==========================================================================================
# CDR metrics (section 3)
# ==========================================================================================
def cdr_sums(path):
    """Domain sums that the roms-tools CDR metrics are built from, for one cdr file.

    The sums are the ones in roms-tools' `compute_cdr_metrics`, formed the same way:
    the difference of the two fields first, then the sum over the domain. The two
    area-weighted sums are returned twice, over the whole domain and over the interior
    points only, because roms-tools versions differ in which of the two they use
    (see `cdr_metrics_from_sums`).
    """
    ds = _open(path).ds
    area = 1 / (_GRID.ds["pm"] * _GRID.ds["pn"])  # m2
    flux = (ds["FG_CO2"] - ds["FG_ALT_CO2"]) * area  # air-sea CO2 flux anomaly
    dic = (ds["hDIC"] - ds["hDIC_ALT_CO2"]) * area  # DIC inventory anomaly

    sums = xr.Dataset(
        {
            # alkalinity added by the release, per unit time
            "source": (ds["ALK_source"] - ds["DIC_source"]).sum(SPACE_3D),
            "flux": flux.sum(SPACE_2D),
            "flux_interior": flux.isel(INTERIOR).sum(SPACE_2D),
            "dic": dic.sum(SPACE_3D),
            "dic_interior": dic.isel(INTERIOR).sum(SPACE_3D),
            # the checks roms-tools makes on the release: ALK_source >= 0, DIC_source <= 0
            "alk_source_ok": (ds["ALK_source"] >= 0).all(SPACE_3D),
            "dic_source_ok": (ds["DIC_source"] <= 0).all(SPACE_3D),
            "avg_begin_time": ds["avg_begin_time"],
            "avg_end_time": ds["avg_end_time"],
        }
    )
    sums = _compute_by_record(sums)
    sums.attrs = {
        "flux_units": ds["FG_CO2"].attrs.get("units", ""),
        "dic_units": ds["hDIC"].attrs.get("units", ""),
    }
    return sums


def cdr_metrics_from_sums(sums):
    """roms-tools CDR metrics from the per-record domain sums of `cdr_sums`.

    roms-tools' `compute_cdr_metrics` sums fields over the domain. Here the domain sums
    are handed to it as the fields of a small stand-in domain of unit cell area, so the
    cumulative sums, the efficiencies and the conversion to tonnes of CO2 are its own.

    The stand-in domain is 3 x 3 cells. Its centre cell holds the sum over the interior
    points, and one edge cell holds the sum over the outermost row and column on each
    side (the boundary points). roms-tools 5.1.1 integrates the flux and DIC anomalies
    over the whole domain; later versions leave the boundary points out. Either way it
    gets the same number from the stand-in domain as from the full fields. The result is
    checked against the sums, so a roms-tools that integrates differently again stops
    here instead of returning wrong numbers.
    """
    if not bool(sums["alk_source_ok"].all()):
        raise ValueError("'ALK_source' contains negative values, which violates release constraints.")
    if not bool(sums["dic_source_ok"].all()):
        raise ValueError("'DIC_source' contains positive values, which violates release constraints.")

    n_time = sums.sizes["time"]

    def stand_in(dims, centre, edge=None, units=None):
        values = np.zeros((n_time,) + (1,) * (len(dims) - 3) + (3, 3))
        values[..., 1, 1] = np.asarray(centre, dtype=float).reshape((n_time,) + (1,) * (len(dims) - 3))
        if edge is not None:
            values[..., 0, 0] = np.asarray(edge, dtype=float).reshape((n_time,) + (1,) * (len(dims) - 3))
        return (dims, values, {"units": units} if units else {})

    dims_3d = ("time", "s_rho", "eta_rho", "xi_rho")
    dims_2d = ("time", "eta_rho", "xi_rho")
    stand_in_domain = xr.Dataset(
        {
            "avg_begin_time": sums["avg_begin_time"],
            "avg_end_time": sums["avg_end_time"],
            "ALK_source": stand_in(dims_3d, sums["source"]),
            "DIC_source": stand_in(dims_3d, np.zeros(n_time)),
            "FG_CO2": stand_in(
                dims_2d, sums["flux_interior"], sums["flux"] - sums["flux_interior"], sums.attrs.get("flux_units")
            ),
            "FG_ALT_CO2": stand_in(dims_2d, np.zeros(n_time)),
            "hDIC": stand_in(
                dims_3d, sums["dic_interior"], sums["dic"] - sums["dic_interior"], sums.attrs.get("dic_units")
            ),
            "hDIC_ALT_CO2": stand_in(dims_3d, np.zeros(n_time)),
        },
        coords={"time": sums["time"]},
    )
    unit_area = xr.Dataset({name: (("eta_rho", "xi_rho"), np.ones((3, 3))) for name in ("pm", "pn")})
    ds_cdr = compute_cdr_metrics(stand_in_domain, unit_area)
    ds_cdr.attrs["integration_domain"] = _integration_domain(ds_cdr, sums)
    return ds_cdr


def _integration_domain(ds_cdr, sums):
    """Which points roms-tools integrated the DIC anomaly over, found from its result.

    The efficiency from the DIC difference times the cumulative source is the integrated
    DIC anomaly. It must equal one of the two sums of `cdr_sums`.
    """
    window = sums["avg_end_time"] - sums["avg_begin_time"]
    cumulative_source = (sums["source"] * window).cumsum("time")
    released = (cumulative_source > 0).values
    if not released.any():
        return "not determined (no release in these records)"
    dic_used = (ds_cdr["cdr_efficiency_from_DIC_difference"] * cumulative_source).values[released]
    candidates = {
        "interior points (boundary points left out)": sums["dic_interior"].values[released],
        "whole domain": sums["dic"].values[released],
    }
    for name, expected in candidates.items():
        scale = max(np.abs(expected).max(), np.finfo(float).tiny)
        if np.allclose(dic_used, expected, rtol=1e-9, atol=1e-12 * scale):
            return name
    raise RuntimeError(
        "roms-tools' compute_cdr_metrics did not return the DIC anomaly summed over the whole "
        "domain or over its interior points, so the CDR metrics cannot be built from per-file sums "
        "with this roms-tools version. oae_ensemble_parallel.cdr_metrics_from_sums needs updating."
    )


def cdr_metrics(files_by_member, grid_path, n_workers):
    """Yield (member, roms-tools CDR metrics dataset) for every member."""
    for member, sums in map_files(cdr_sums, files_by_member, grid_path, n_workers):
        yield member, cdr_metrics_from_sums(sums)


# ==========================================================================================
# Regridded CDR fields (section 4)
# ==========================================================================================
def cdr_flux_fields(path, depth_levels):
    """Air-sea CO2 fluxes and column DIC inventories of one cdr file, regridded to lat/lon."""
    roms_output = _open(path)
    ds = roms_output.ds
    ds["hDIC_sum"] = ds["hDIC"].sum("s_rho", skipna=True)
    ds["hDIC_ALT_CO2_sum"] = ds["hDIC_ALT_CO2"].sum("s_rho", skipna=True)
    roms_output.ds = ds

    regridded = roms_output.regrid(
        depth_levels=depth_levels,
        var_names=["hDIC_sum", "hDIC_ALT_CO2_sum", "FG_CO2", "FG_ALT_CO2"],
    )
    return _compute_by_record(regridded)


# ==========================================================================================
# Ensemble extrema and near-surface fields (section 6)
# ==========================================================================================
def _at_field_depths(field, field_depths):
    """`field` at 1 m, or at every depth of `field_depths` along a `depth` dimension."""
    if field_depths is None:
        return field.sel(depth=1, method="nearest")
    wanted = np.asarray(field_depths, dtype=float)
    picked = field.sel(depth=wanted, method="nearest")
    if not np.allclose(picked["depth"].values, wanted):
        raise ValueError(
            f"field_depths {wanted.tolist()} must all be among the regridding depths {field['depth'].values.tolist()}"
        )
    return picked.assign_coords(depth=wanted)


def bgc_extrema_and_fields(path, depth_levels, field_depths=None):
    """ALK and DIC anomalies of one bgc file: domain maxima and the fields at fixed depths.

    The fields are returned at 1 m. With `field_depths` (m, each one of `depth_levels`)
    they are returned at those depths instead, along a `depth` dimension.

    The anomaly is formed on the model grid and then regridded. Regridding is linear, so
    this equals the difference of the two regridded fields, at half the regridding work.

    `DIC_anom_at_max_ALK` is the DIC anomaly in the cell (depth, lat, lon) that holds the
    largest ALK anomaly of the record, i.e. the cell `max_ALK_anom` is taken from.
    """
    roms_output = _open(path)
    ds = roms_output.ds
    ds["ALK_anom"] = ds["ALK"] - ds["ALK_ALT_CO2"]  # mmol m-3
    ds["DIC_anom"] = ds["DIC"] - ds["DIC_ALT_CO2"]  # mmol m-3
    roms_output.ds = ds

    regridded = roms_output.regrid(depth_levels=depth_levels, var_names=["ALK_anom", "DIC_anom"])
    regridded = regridded[["ALK_anom", "DIC_anom"]]
    volume = ["depth", "lat", "lon"]

    def extrema_and_fields(record):
        """The saved quantities of one record, which is in memory."""
        alk_anom, dic_anom = record["ALK_anom"], record["DIC_anom"]
        at_max_alk = alk_anom.argmax(volume)  # indices of the cell with the largest ALK anomaly
        return xr.Dataset(
            {
                "max_ALK_anom": alk_anom.max(volume),
                "max_ALK_surface_anom": alk_anom.isel(depth=0, drop=True).max(["lat", "lon"]),
                "max_DIC_anom": dic_anom.max(volume),
                # reset_coords: drop the depth, lat and lon of that cell, which change in time
                "DIC_anom_at_max_ALK": dic_anom.isel(at_max_alk).reset_coords(drop=True),
                "ALK_anom": _at_field_depths(alk_anom, field_depths),
                "DIC_anom": _at_field_depths(dic_anom, field_depths),
            }
        )

    # One record in memory at a time, as in _compute_by_record
    records = [extrema_and_fields(regridded.isel(time=[i]).compute()) for i in range(regridded.sizes["time"])]
    result = xr.concat(records, dim="time")
    return result.drop_vars("depth", errors="ignore") if field_depths is None else result


def dia_extrema_and_fields(path, depth_levels, field_depths=None):
    """pH and the surface pCO2 anomaly of one bgc_dia file: domain extrema and fields.

    pH is returned at 1 m, or with `field_depths` at those depths along a `depth` dimension.
    """
    roms_output = _open(path)
    ds = roms_output.ds
    ds["pCO2SURF_anom"] = ds["pCO2SURF"] - ds["pCO2SURF_ALT_CO2"]
    roms_output.ds = ds

    regridded = roms_output.regrid(depth_levels=depth_levels, var_names=["pH_3D", "pCO2SURF_anom"])
    ph, pco2_anom = regridded["pH_3D"], regridded["pCO2SURF_anom"]
    result = xr.Dataset(
        {
            "min_pCO2SURF_anom": pco2_anom.min(["lat", "lon"]),
            "max_pH": ph.max(["depth", "lat", "lon"]),
            "pCO2SURF_anom": pco2_anom,
            "pH": _at_field_depths(ph, field_depths),
        }
    )
    result = _compute_by_record(result)
    return result.drop_vars("depth", errors="ignore") if field_depths is None else result
