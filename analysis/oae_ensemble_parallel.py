"""Parallel processing of the OAE members' ROMS output, for OAE_ensemble.ipynb.

The CDR metrics, the regridded CDR fields and the ensemble extrema all need full 3-D
fields at every model record (about 60 MB per field and record on the Iceland3 grid).
Done through one lazy dataset per member, that work runs on a single reader and passes
over the data several times. Here it is split by output file instead:

- every output file is one task, run in its own worker process (`n_workers` at a time,
  each needing about 4 GB of memory on the Iceland3 grid);
- a task opens its file with roms-tools, with one model record per dask chunk, and
  computes record by record, so a worker holds one record in memory at a time;
- a task returns only what the notebook keeps (sums, extrema, 2-D fields), and the
  notebook process joins the files along time, keeping each time stamp once.

The numbers come from the same roms-tools code as before: `ROMSOutput.regrid` for the
regridding and `compute_cdr_metrics` for the CDR metrics.

The worker functions must live in a module, not in the notebook: the worker processes
are started fresh ("spawn") and import this file.
"""

import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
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

_GRID = None  # the roms-tools grid of a worker process, set by _init_worker


# ==========================================================================================
# Worker processes
# ==========================================================================================
def _init_worker(grid_path):
    """Set up one worker process: its own grid object, and no dask threads."""
    global _GRID
    import dask

    dask.config.set(scheduler="synchronous")
    _GRID = Grid._from_file(grid_path)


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


def map_files(task, files_by_member, grid_path, n_workers, **task_kwargs):
    """Run `task(path, **task_kwargs)` on every file, `n_workers` files at a time.

    files_by_member: {member: [output files]}. All files of all members are queued at
    once, so the workers stay busy across members. Yields (member, dataset) in the order
    of `files_by_member`, where dataset is the member's results joined along time.
    """
    n_files = sum(len(files) for files in files_by_member.values())
    n_processes = max(1, min(int(n_workers), n_files))
    start = time.time()
    print(f"  {task.__name__}: {n_files} files on {n_processes} worker processes")

    with _worker_environment():
        pool = ProcessPoolExecutor(
            max_workers=n_processes,
            mp_context=multiprocessing.get_context("spawn"),
            max_tasks_per_child=1,  # a fresh process per file, so memory does not build up
            initializer=_init_worker,
            initargs=(str(grid_path),),
        )
        try:
            futures = {
                member: [pool.submit(task, path, **task_kwargs) for path in files]
                for member, files in files_by_member.items()
            }
            for member, member_futures in futures.items():
                parts = [future.result() for future in member_futures]
                member_futures.clear()  # let go of the per-file results once they are joined
                print(f"  {member}: {len(parts)} files done after {(time.time() - start) / 60:.1f} min")
                yield member, combine_records(parts)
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


def combine_records(parts):
    """Join per-file results along time, sorted, with each time stamp once.

    Consecutive output files share one record, so the shared record is kept once.
    """
    ds = xr.concat(parts, dim="time", data_vars="minimal", coords="minimal", compat="override")
    _, index = np.unique(ds["time"].values, return_index=True)
    return ds.isel(time=index)


def _open(path):
    """One output file as a roms-tools ROMSOutput, lazily, one record per chunk."""
    return ROMSOutput(grid=_GRID, path=[path], use_dask=True, chunks=RECORD_CHUNKS)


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
    the difference of the two fields first, then the sum over the domain.
    """
    ds = _open(path).ds
    area = 1 / (_GRID.ds["pm"] * _GRID.ds["pn"])  # m2

    sums = xr.Dataset(
        {
            # alkalinity added by the release, per unit time
            "source": (ds["ALK_source"] - ds["DIC_source"]).sum(SPACE_3D),
            # air-sea CO2 flux anomaly, integrated over the domain
            "flux": ((ds["FG_CO2"] - ds["FG_ALT_CO2"]) * area).sum(SPACE_2D),
            # DIC inventory anomaly of the domain
            "dic": ((ds["hDIC"] - ds["hDIC_ALT_CO2"]) * area).sum(SPACE_3D),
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
    are handed to it as the fields of a one-cell domain of unit area, so the cumulative
    sums, the efficiencies and the conversion to tonnes of CO2 are its own.
    """
    if not bool(sums["alk_source_ok"].all()):
        raise ValueError("'ALK_source' contains negative values, which violates release constraints.")
    if not bool(sums["dic_source_ok"].all()):
        raise ValueError("'DIC_source' contains positive values, which violates release constraints.")

    def one_cell(values, dims, units=None):
        values = np.asarray(values, dtype=float)
        shape = (values.size,) + (1,) * (len(dims) - 1)
        attrs = {"units": units} if units else {}
        return (dims, values.reshape(shape), attrs)

    dims_3d = ("time", "s_rho", "eta_rho", "xi_rho")
    dims_2d = ("time", "eta_rho", "xi_rho")
    zeros = np.zeros(sums.sizes["time"])
    one_cell_domain = xr.Dataset(
        {
            "avg_begin_time": sums["avg_begin_time"],
            "avg_end_time": sums["avg_end_time"],
            "ALK_source": one_cell(sums["source"], dims_3d),
            "DIC_source": one_cell(zeros, dims_3d),
            "FG_CO2": one_cell(sums["flux"], dims_2d, sums.attrs.get("flux_units")),
            "FG_ALT_CO2": one_cell(zeros, dims_2d),
            "hDIC": one_cell(sums["dic"], dims_3d, sums.attrs.get("dic_units")),
            "hDIC_ALT_CO2": one_cell(zeros, dims_3d),
        },
        coords={"time": sums["time"]},
    )
    unit_area = xr.Dataset({name: (("eta_rho", "xi_rho"), np.ones((1, 1))) for name in ("pm", "pn")})
    return compute_cdr_metrics(one_cell_domain, unit_area)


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
# Ensemble extrema and 1 m fields (section 6)
# ==========================================================================================
def bgc_extrema_and_fields(path, depth_levels):
    """ALK and DIC anomalies of one bgc file: domain maxima and the fields at 1 m.

    The anomaly is formed on the model grid and then regridded. Regridding is linear, so
    this equals the difference of the two regridded fields, at half the regridding work.
    """
    roms_output = _open(path)
    ds = roms_output.ds
    ds["ALK_anom"] = ds["ALK"] - ds["ALK_ALT_CO2"]  # mmol m-3
    ds["DIC_anom"] = ds["DIC"] - ds["DIC_ALT_CO2"]  # mmol m-3
    roms_output.ds = ds

    regridded = roms_output.regrid(depth_levels=depth_levels, var_names=["ALK_anom", "DIC_anom"])
    alk_anom, dic_anom = regridded["ALK_anom"], regridded["DIC_anom"]
    volume = ["depth", "lat", "lon"]
    result = xr.Dataset(
        {
            "max_ALK_anom": alk_anom.max(volume),
            "max_ALK_surface_anom": alk_anom.isel(depth=0).max(["lat", "lon"]),
            "max_DIC_anom": dic_anom.max(volume),
            "ALK_anom": alk_anom.sel(depth=1, method="nearest"),
            "DIC_anom": dic_anom.sel(depth=1, method="nearest"),
        }
    )
    return _compute_by_record(result).drop_vars("depth", errors="ignore")


def dia_extrema_and_fields(path, depth_levels):
    """pH and the surface pCO2 anomaly of one bgc_dia file: domain extrema and fields."""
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
            "pH": ph.sel(depth=1, method="nearest"),
        }
    )
    return _compute_by_record(result).drop_vars("depth", errors="ignore")
