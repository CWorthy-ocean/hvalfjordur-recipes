# hvalfjordur-recipes

Companion repository to the manuscript on modelling ocean alkalinity enhancement (OAE) in Hvalfjörður, Iceland. It holds the recipes to set up and run the nested ROMS-MARBL simulations with [C-Star](https://github.com/CWorthy-ocean/C-Star), and the notebooks behind the model evaluation and the OAE analysis.

It replaces [C-Star-in-Hvalfjordur](https://github.com/CWorthy-Ocean/C-Star-in-Hvalfjordur), which set the model up with the earlier roms-tools notebooks.

## Layout

```
setup/      per-domain forge blueprints, workplans and inputs prepared outside forge (Iceland0–3)
data/       observed data: staging notebook, field data files; raw/ and staged/ are not tracked
analysis/   model–observation comparison and OAE analysis notebooks, and the roms_regrid.py and
            oae_ensemble_parallel.py helpers
docs/       introduction page of the documentation site
catalogs/   intake catalogs of the SEANOE observations, read by ocean-metrics (model catalogs are built here too, not tracked)
images/     photographs and logos used by the documentation site
archive/    files from the old layout, kept locally and not tracked (see archive/README.md)
```

## Workflow

1. **Set up and run the model.** See [setup/README.md](setup/README.md) for the nesting chain (Iceland0 2.5 km → Iceland1 750 m → Iceland2 200 m → Iceland3 50 m), what each domain folder contains, and the order of operations.
2. **Stage the observations.** [data/obs_data_staging.ipynb](data/obs_data_staging.ipynb) downloads the SEANOE Hvalfjörður datasets into `data/raw/` and unpacks them into `data/staged/`. `analysis/model_skill_metrics.ipynb` reads the observations through the intake catalogs in `catalogs/`; [catalogs/README.md](catalogs/README.md) lists their sources.
3. **Analyze.** The notebooks in [analysis/](analysis/):

| Notebook | Content |
|---|---|
| `site_description.ipynb`, `grid_overview.ipynb`, `wind_conditions.ipynb` | Site, nested grids, wind and tidal conditions |
| `wind_conditions_perlmutter.ipynb` | `wind_conditions.ipynb` with the paths of Perlmutter |
| `model_skill_metrics.ipynb` | Skill metrics table (R², RMSE, seasonal bias) of Iceland2 vs. all SEANOE observations, with [ocean-metrics](https://github.com/CWorthy-ocean/ocean-metrics) |
| `ssh_comparison.ipynb`, `velocity_analysis.ipynb` | Sea level and currents vs. tide gauge and ADCP |
| `velocity_analysis_perlmutter.ipynb` | `velocity_analysis.ipynb` with the paths of Perlmutter |
| `ctd_comparison.ipynb`, `bgc_analysis.ipynb`, `pCO2_bias_calculation.ipynb` | Hydrography, carbonate system and nutrients vs. CTD, bottle and mooring data |
| `bgc_analysis_fast.ipynb` | Same figures as `bgc_analysis.ipynb`, reading only the model records at the observation dates (with `bgc_station_parallel.py`); set up for the `Iceland2_glodap_woa` output on Perlmutter |
| `sf6_observations.ipynb`, `sf6_model.ipynb` | SF₆ tracer release: observations and modelled dye |
| `sf6_comparison.ipynb` | Observed SF₆ and modelled dye along the fjord in one figure: two panels, the same without a limit on the SF₆ axis, and both in one panel |
| `model_solution.ipynb` | Currents in the Iceland3 solution (July 2024 run, `iceland3-jul2024`) |
| `model_solution_perlmutter.ipynb` | `model_solution.ipynb` with the paths of Perlmutter |
| `mixed_layer_depth.ipynb` → `OAE_ensemble.ipynb` → `oae_analysis.ipynb` | OAE ensemble (CDR1–6): mixed-layer depth, pre-processing into intermediate files, figures |
| `OAE_ensemble_perlmutter.ipynb` | `OAE_ensemble.ipynb` with the paths of Perlmutter (`/global/cfs/cdirs/m4632/uheede/`) |
| `oae_analysis_perlmutter.ipynb` | `oae_analysis.ipynb` reading the intermediate files from Perlmutter (`/global/cfs/cdirs/m4632/uheede/`) |
| `mixed_layer_depth_perlmutter.ipynb` | `mixed_layer_depth.ipynb` with the paths of Perlmutter, and the same calculation and figures for the earlier simulation `Iceland3_MARBL_2024` |
| `alk_near_release_perlmutter.ipynb` | Added alkalinity in the upper 10 m within 2 km of the release site: the earlier runs (`Iceland3_MARBL_2024_CDR{n}`) against the r2 runs, on Perlmutter |
| `ctd_comparison_perlmutter.ipynb` | Copy of `ctd_comparison.ipynb` with the paths of Perlmutter, for the `Iceland2_glodap_woa` output (`/global/cfs/cdirs/m4632/uheede/Iceland2_glodap_woa`) |
| `detectability_limits.ipynb` | Detectability limits of the OAE signal |

The notebooks run on Anvil and read model output and intermediate files from absolute paths there; adapt the paths in each notebook's configuration cell to run them elsewhere.

`model_skill_metrics.ipynb` needs [ocean-metrics](https://ocean-metrics.readthedocs.io): `conda install -c conda-forge ocean-metrics`, or `pip install "ocean-metrics[all]" openpyxl` (openpyxl reads the CTD-cast spreadsheet).

## Documentation site

The notebooks are published as a [MyST / Jupyter Book](https://mystmd.org) site; `myst.yml` defines the table of contents.

1. Create a Python environment and install the documentation requirements: `pip install -r requirements.txt`
2. Build the site with `jupyter-book build --html`, or preview it locally with `jupyter-book start`.

`.github/workflows/deploy.yml` builds the site and deploys it to GitHub Pages on every push to `main`.

## Status

Work in progress towards resubmission:
- The setup folder is a draft; several workplans and helper scripts are still to be added (see [setup/README.md](setup/README.md)).
- The reorganized OAE notebooks have not yet been re-run on the Anvil output.
