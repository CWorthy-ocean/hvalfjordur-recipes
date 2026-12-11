#!/usr/bin/env python
"""Correct ALK and DIC in Iceland2 boundary (child_bry) and restart (rst) files.

Background
----------
The Iceland2 run was initialised and forced with GLODAPv2 ALK and DIC whose
gravimetric units (umol/kg) were never converted to the volumetric units ROMS
expects (mmol/m^3), and whose DIC is normalised to the year 2002.

Correction applied
------------------
    ALK_new = ALK_old * rho / 1000
    DIC_new = (DIC_old + f * Cant_2002) * rho / 1000

where
    rho        fixed seawater density, kg/m^3 (default 1027)
    Cant_2002  GLODAPv2.2016b anthropogenic carbon (umol/kg), interpolated in
               longitude, latitude and depth onto each model point
    f          growth of the atmospheric CO2 excess over preindustrial between
               2002 and 2023, (xCO2_2023 - xCO2_2002)/(xCO2_2002 - xCO2_PI)
               (default 0.51)

DIC_old is numerically in umol/kg (that is the bug), so Cant is added in
umol/kg first and the sum is then converted to mmol/m^3.

The same correction is applied to the ALT_CO2 copies (DIC_ALT_CO2,
ALK_ALT_CO2) unless --no-alt is given.

Files are never modified in place: each input is copied to --outdir and the
copy is edited, which keeps the netCDF format (CDF-5) and every other variable
byte-identical. A global attribute `alk_dic_correction` is written to the copy
and the script refuses to correct a file that already carries it.

The file type is detected automatically:
    boundary file  has `bry_time` and variables like DIC_south, ALK_west
    restart file   has 4-D DIC(time, s_rho, eta_rho, xi_rho)

The --grid file must be the grid the data live on: the Iceland3 grid for the
child_bry files, the Iceland2 grid for the Iceland2 restart files. The script
checks the horizontal dimensions and stops if they do not match.

Example
-------
    python correct_alk_dic.py \
        --grid /path/Iceland3_256procs_grid.nc \
        --cant /path/GLODAPv2.2016b.Cant.nc \
        --outdir /path/Iceland2_bryfiles_corrected \
        --workers 8 /path/Iceland2_bryfiles/child_bry.2024*.nc
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed

import netCDF4
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import distance_transform_edt

DIC_VARS = ("DIC", "DIC_ALT_CO2")
ALK_VARS = ("ALK", "ALK_ALT_CO2")
SIDES = ("south", "north", "west", "east")
ATTR = "alk_dic_correction"


# --------------------------------------------------------------------------
# Grid and vertical coordinate
# --------------------------------------------------------------------------
def stretching(n, theta_s, theta_b):
    """UCLA-ROMS sigma and Cs at rho levels (bottom to top)."""
    k = np.arange(1, n + 1)
    sigma = (k - n - 0.5) / n
    if theta_s > 0:
        csur = (1.0 - np.cosh(theta_s * sigma)) / (np.cosh(theta_s) - 1.0)
    else:
        csur = -(sigma**2)
    if theta_b > 0:
        cs = (np.exp(theta_b * csur) - 1.0) / (1.0 - np.exp(-theta_b))
    else:
        cs = csur
    return sigma, cs


def read_grid(path, n_levels, theta_s=None, theta_b=None, hc=None):
    """Return lon, lat, h on rho points plus sigma_r, Cs_r and hc."""
    with netCDF4.Dataset(path) as g:
        g.set_auto_mask(False)
        lon = np.asarray(g["lon_rho"][:], dtype="f8")
        lat = np.asarray(g["lat_rho"][:], dtype="f8")
        h = np.asarray(g["h"][:], dtype="f8")
        attrs = {k: g.getncattr(k) for k in g.ncattrs()}
        hc = float(hc if hc is not None else attrs.get("hc", np.nan))
        ts = theta_s if theta_s is not None else attrs.get("theta_s")
        tb = theta_b if theta_b is not None else attrs.get("theta_b")
        have_file_levels = (
            theta_s is None
            and theta_b is None
            and "sigma_r" in g.variables
            and "Cs_r" in g.variables
            and g["sigma_r"].shape[0] == n_levels
        )
        if have_file_levels:
            sigma = np.asarray(g["sigma_r"][:], dtype="f8")
            cs = np.asarray(g["Cs_r"][:], dtype="f8")
        else:
            if ts is None or tb is None:
                raise SystemExit(
                    f"{path}: no sigma_r/Cs_r with {n_levels} levels and no "
                    "theta_s/theta_b attributes; pass --theta-s --theta-b --hc"
                )
            sigma, cs = stretching(n_levels, float(ts), float(tb))
    if not np.isfinite(hc):
        raise SystemExit(f"{path}: no `hc` attribute; pass --hc")
    return lon, lat, h, sigma, cs, hc


def depth_of_levels(h, sigma, cs, hc):
    """Positive-down depth (m) of rho levels for zeta = 0. Shape (N, ...)."""
    h = np.asarray(h, dtype="f8")
    shape = (-1,) + (1,) * h.ndim
    z0 = (hc * sigma.reshape(shape) + h[None] * cs.reshape(shape)) / (hc + h[None])
    return -(h[None] * z0)


# --------------------------------------------------------------------------
# GLODAP Cant
# --------------------------------------------------------------------------
class CantField:
    """GLODAP Cant on a regional box, land-filled, with a 3-D interpolator."""

    def __init__(self, path, lon, lat, pad=4.0):
        with netCDF4.Dataset(path) as c:
            c.set_auto_mask(False)
            glon = np.asarray(c["lon"][:], dtype="f8")
            glat = np.asarray(c["lat"][:], dtype="f8")
            gdep = np.asarray(c["Depth"][:], dtype="f8")
            var = c["Cant"]
            fill = getattr(var, "_FillValue", -999.0)
            self.lon0 = float(glon.min()) - 0.5  # western edge of the product
            tlon = self.wrap(lon)
            j = np.where((glat >= lat.min() - pad) & (glat <= lat.max() + pad))[0]
            i = np.where((glon >= tlon.min() - pad) & (glon <= tlon.max() + pad))[0]
            if j.size < 2 or i.size < 2:
                raise SystemExit("Cant file does not cover the model domain")
            if tlon.max() - tlon.min() > 180:
                raise SystemExit("domain straddles the Cant longitude seam")
            cant = np.asarray(
                var[:, j[0] : j[-1] + 1, i[0] : i[-1] + 1], dtype="f8"
            )
        cant[(cant == fill) | (cant < -900) | ~np.isfinite(cant)] = np.nan

        # Fill land / missing cells: nearest valid cell on the same level,
        # then (for levels with no data in the box) the level above.
        for k in range(cant.shape[0]):
            lev = cant[k]
            bad = np.isnan(lev)
            if bad.all():
                if k == 0:
                    raise SystemExit("no valid Cant in the surface level")
                cant[k] = cant[k - 1]
            elif bad.any():
                idx = distance_transform_edt(
                    bad, return_distances=False, return_indices=True
                )
                cant[k] = lev[tuple(idx)]
        np.clip(cant, 0.0, None, out=cant)  # Cant cannot be negative

        self.depth = gdep
        self.lat = glat[j[0] : j[-1] + 1]
        self.lon = glon[i[0] : i[-1] + 1]
        self._interp = RegularGridInterpolator(
            (self.depth, self.lat, self.lon), cant, method="linear"
        )

    def wrap(self, lon):
        return (np.asarray(lon, dtype="f8") - self.lon0) % 360.0 + self.lon0

    def at(self, depth, lat, lon):
        """Interpolate to points; depth is (N, ...), lat/lon are (...)."""
        d = np.clip(depth, self.depth[0], self.depth[-1])
        la = np.broadcast_to(np.clip(lat, self.lat[0], self.lat[-1]), d.shape)
        lo = np.broadcast_to(
            np.clip(self.wrap(lon), self.lon[0], self.lon[-1]), d.shape
        )
        pts = np.stack([d.ravel(), la.ravel(), lo.ravel()], axis=-1)
        return self._interp(pts).reshape(d.shape)


# --------------------------------------------------------------------------
# Correction
# --------------------------------------------------------------------------
def corrected(old, cant, f, rho, fill):
    """Apply the correction, leaving exact zeros (land) and fill values alone."""
    add = 0.0 if cant is None else f * cant
    new = (old + add) * (rho / 1000.0)
    keep = (old == 0.0) | ~np.isfinite(old)
    if fill is not None:
        keep |= old == fill
    return np.where(keep, old, new)


def side_slice(side):
    return {
        "south": (0, slice(None)),
        "north": (-1, slice(None)),
        "west": (slice(None), 0),
        "east": (slice(None), -1),
    }[side]


def stats(a):
    a = a[np.isfinite(a) & (a != 0.0)]
    return float(a.mean()) if a.size else float("nan")


def process(src, opts):
    """Copy `src` to the output directory and correct the copy."""
    name = os.path.basename(src)
    dst = os.path.join(opts.outdir, name)
    tmp = dst + ".tmp"
    if os.path.abspath(src) == os.path.abspath(dst):
        raise RuntimeError("output would overwrite the input")
    if os.path.exists(dst) and not opts.overwrite:
        return name, "skipped (output exists; use --overwrite)", None

    with netCDF4.Dataset(src) as ds:
        if ATTR in ds.ncattrs():
            raise RuntimeError("input is already corrected (has the marker attribute)")
        is_bry = "bry_time" in ds.variables
        n = ds.dimensions["s_rho"].size
        ny = ds.dimensions["eta_rho"].size
        nx = ds.dimensions["xi_rho"].size

    lon, lat, h, sigma, cs, hc = read_grid(
        opts.grid, n, opts.theta_s, opts.theta_b, opts.hc
    )
    if lon.shape != (ny, nx):
        raise RuntimeError(
            f"grid is {lon.shape} but the file is ({ny}, {nx}); wrong --grid?"
        )
    cantfield = CantField(opts.cant, lon, lat)
    dic_vars = DIC_VARS[:1] if opts.no_alt else DIC_VARS
    alk_vars = ALK_VARS[:1] if opts.no_alt else ALK_VARS

    shutil.copyfile(src, tmp)
    summary = {}
    try:
        with netCDF4.Dataset(tmp, "r+") as ds:
            ds.set_auto_maskandscale(False)

            def fix(varname, cant):
                var = ds[varname]
                fill = getattr(var, "_FillValue", None)
                for t in range(var.shape[0]):  # one time record at a time
                    old = np.asarray(var[t], dtype="f8")
                    new = corrected(old, cant, opts.f, opts.rho, fill)
                    var[t] = new
                    if t == 0:
                        summary[varname] = (stats(old), stats(new))

            if is_bry:
                done = 0
                for side in SIDES:
                    present = [
                        v for v in dic_vars + alk_vars if f"{v}_{side}" in ds.variables
                    ]
                    if not present:
                        continue
                    sl = side_slice(side)
                    cant = cantfield.at(
                        depth_of_levels(h[sl], sigma, cs, hc), lat[sl], lon[sl]
                    )
                    for v in present:
                        fix(f"{v}_{side}", cant if v in dic_vars else None)
                        done += 1
                if not done:
                    raise RuntimeError("no DIC/ALK boundary variables found")
                summary["Cant"] = (float(cant.min()), float(cant.max()))
            else:
                if "DIC" not in ds.variables or "ALK" not in ds.variables:
                    raise RuntimeError("no DIC/ALK variables found")
                cant = cantfield.at(depth_of_levels(h, sigma, cs, hc), lat, lon)
                for v in dic_vars + alk_vars:
                    if v in ds.variables:
                        fix(v, cant if v in dic_vars else None)
                summary["Cant"] = (float(cant.min()), float(cant.max()))

            ds.setncattr(
                ATTR,
                f"ALK*{opts.rho}/1000; DIC=(DIC+{opts.f}*Cant_2002)*{opts.rho}/1000; "
                f"Cant from {os.path.basename(opts.cant)}; "
                f"ALT_CO2 copies {'not ' if opts.no_alt else ''}corrected",
            )
        os.replace(tmp, dst)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return name, "ok", summary


def _run(args):
    src, opts = args
    try:
        return process(src, opts)
    except Exception as err:  # report and carry on with the other files
        return os.path.basename(src), f"FAILED: {err}", traceback.format_exc()


def main(argv=None):
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("files", nargs="+", help="child_bry or rst netCDF files")
    p.add_argument("--grid", required=True, help="ROMS grid the files live on")
    p.add_argument("--cant", required=True, help="GLODAPv2.2016b.Cant.nc")
    p.add_argument("--outdir", required=True, help="directory for corrected copies")
    p.add_argument("--f", type=float, default=0.51, help="Cant scaling (default 0.51)")
    p.add_argument("--rho", type=float, default=1027.0, help="density kg/m^3")
    p.add_argument("--no-alt", action="store_true", help="leave *_ALT_CO2 untouched")
    p.add_argument("--workers", type=int, default=4, help="files in parallel")
    p.add_argument("--overwrite", action="store_true", help="redo existing outputs")
    p.add_argument("--theta-s", type=float, default=None)
    p.add_argument("--theta-b", type=float, default=None)
    p.add_argument("--hc", type=float, default=None)
    opts = p.parse_args(argv)

    os.makedirs(opts.outdir, exist_ok=True)
    jobs = [(f, opts) for f in sorted(opts.files)]
    failed = 0
    with ProcessPoolExecutor(max_workers=max(1, opts.workers)) as pool:
        for fut in as_completed([pool.submit(_run, j) for j in jobs]):
            name, status, info = fut.result()
            if status == "ok":
                parts = [
                    f"{k} {a:.1f}->{b:.1f}" for k, (a, b) in info.items() if k != "Cant"
                ]
                lo, hi = info["Cant"]
                print(f"{name}: ok | Cant {lo:.1f}..{hi:.1f} | " + "; ".join(parts))
            elif status.startswith("FAILED"):
                failed += 1
                print(f"{name}: {status}", file=sys.stderr)
            else:
                print(f"{name}: {status}")
            sys.stdout.flush()
    if failed:
        print(f"{failed} file(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
