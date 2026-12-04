"""Check coordinate metadata at the xESMF constructor boundary, without ESMF."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
from roms_regrid import roms_regrid, roms_regrid_u, roms_regrid_v


@pytest.mark.parametrize(
    "function,dims,shape",
    [
        (roms_regrid, ("eta_rho", "xi_rho"), (4, 6)),
        (roms_regrid_u, ("eta_rho", "xi_u"), (4, 5)),
        (roms_regrid_v, ("eta_v", "xi_rho"), (3, 6)),
    ],
)
def test_target_coordinate_units(monkeypatch, function, dims, shape):
    lon, lat = np.meshgrid(np.linspace(-22, -21, 6), np.linspace(64, 65, 4))
    grid = xr.Dataset(
        {"lon_rho": (("eta_rho", "xi_rho"), lon),
         "lat_rho": (("eta_rho", "xi_rho"), lat)},
        coords={"eta_rho": np.arange(4), "xi_rho": np.arange(6)},
    )
    data = xr.DataArray(
        np.ones(shape), dims=dims,
        coords={dim: np.arange(n, dtype=float) for dim, n in zip(dims, shape)},
    )
    captured = []

    def regridder(source, target, method):
        captured.append(target.copy(deep=True))
        return lambda field: field

    monkeypatch.setitem(sys.modules, "xesmf", SimpleNamespace(Regridder=regridder))
    function(grid, data)
    assert len(captured) == 1
    target = captured[0]
    assert target.lon.dims == ("lon",)
    assert target.lat.dims == ("lat",)
    assert target.lon.attrs["units"] == "degrees_east"
    assert target.lat.attrs["units"] == "degrees_north"
