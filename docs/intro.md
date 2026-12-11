# Introduction

This book serves two purposes.

- **A guide to reproducing the work.** Follow it if you wish to rebuild the Hvalfjörður model domains and repeat the analysis of their output. It holds the recipes to set up and run the nested Regional Ocean Modeling System (ROMS-MARBL) configuration with [C-Star](https://github.com/CWorthy-ocean/C-Star), the notebooks that compare the model with field observations, and the analysis of the ocean alkalinity enhancement (OAE) experiments.
- **A companion to the manuscript** on modelling OAE in Hvalfjörður, Iceland. The figures and tables of the manuscript's model evaluation and OAE analysis come from the notebooks collected here, which also record the steps the manuscript only summarizes.

% A figure of a photograph of some mountains, followed by a caption
:::{figure} ../images/20240718_THRAINN_534860.jpg
:label: fig:fjord

A photograph of Hvalfjörður, Iceland. July 2024
:::

## How to use this book

To reproduce the work, follow the sections in the order they appear:

1. **Model setup.** Build the four nested domains and run them, from Iceland0 down to Iceland3. [](../setup/README.md) gives the order of operations, the files for each experiment, and the files that are still to be added.
2. **Observations.** Download and stage the SEANOE field datasets.
3. **Site and grids, model–observation comparison, model solution.** Describe the site and evaluate the simulations against the observations.
4. **Ocean alkalinity enhancement.** Run the OAE ensemble and analyze it; the notebooks of that section run in a fixed order.

If you are reading alongside the manuscript, the sections below list every notebook with what it computes, so you can go straight to the one behind a given result.

The notebooks read model output and intermediate files from absolute paths on Anvil; `analysis/Perlmutter/` holds copies with the paths of Perlmutter. To run a notebook elsewhere, change the paths in its configuration cell. The model output and the forcing files are not stored in the repository.

## Model setup

The configuration uses four nested grids to resolve the transition from the open North Atlantic to the fjord-scale dynamics of Hvalfjörður:

| Domain | Region | Horizontal resolution |
|---|---|---|
| Iceland0 | North Atlantic around Iceland | 2.5 km |
| Iceland1 | Southwest Iceland | 750 m |
| Iceland2 | Icelandic shelf and the approaches to Hvalfjörður | 200 m |
| Iceland3 | Hvalfjörður | 50 m |

Each domain is described by a C-Star **forge blueprint**, and its runs by one or more **workplans** (`setup/Iceland{n}/`); see [](../setup/README.md) for the full list and the order of operations. A few inputs are prepared outside forge:

- **`Iceland2_river_forcing.ipynb`**: builds the custom river forcing file for Iceland2.
- **`passive_tracer_setup.ipynb`**: adds a passive dye tracer to an Iceland2 run and prepares consistent initial and boundary conditions for the tracer experiment, the model analogue of the SF₆ release.
- **`CDR_forcing_creation.ipynb`**: builds the alkalinity-release (CDR) forcing for the Iceland3 OAE ensemble members CDR1–6.

## Observations

- **`obs_data_staging.ipynb`**: downloads the SEANOE Hvalfjörður datasets (CTD profiles, discrete samples, mooring CTD and ADCP data) into `data/raw/` and unpacks them into `data/staged/`.
- **`catalogs/`** (not a notebook): the five intake catalogs through which [ocean-metrics](https://github.com/CWorthy-ocean/ocean-metrics) reads the SEANOE observations for `model_skill_metrics.ipynb`: discrete samples, bottle O₂, CTD casts, moored CTDs and ADCPs. `catalogs/README.md` lists their sources and the choices built into them.

## Site and grids

- **`site_description.ipynb`**: site-description plots for Hvalfjörður: bathymetry, regional setting, local forcing (wind roses, sea-level anomalies), and the locations of the CTD casts and moorings used for model validation.
- **`grid_overview.ipynb`**: maps the outlines of the four nested grids.
- **`wind_conditions.ipynb`**: wind forcing and sea-surface-height variability during the July and November windows of the Iceland3 simulation, including tidal-range statistics, to characterize the conditions of the release windows.

## Model–observation comparison

- **`model_skill_metrics.ipynb`**: a table of skill metrics (R², RMSE, and bias by season) for the Iceland2 run against all the SEANOE observations, at the surface and over the full column. It covers temperature, salinity, alkalinity, DIC, nutrients, oxygen and ADCP velocities, and is computed with [ocean-metrics](https://github.com/CWorthy-ocean/ocean-metrics).
- **`ssh_comparison.ipynb`**: compares Grundartangi tide-gauge sea level with the modelled sea-surface height.
- **`velocity_analysis.ipynb`**: compares observed currents (ADCP) with the 10-minute velocities of the Iceland2 10-minute velocity run (`iceland2_10min_velocity_fixgrid`): time series, current roses, spectra of tidal and subtidal variability, and vertical profiles.
- **`ctd_comparison.ipynb`**: compares the SEANOE CTD profiles and HAFRO station time series in Hvalfjörður with the Iceland2 solution: temperature and salinity profiles, sections and monthly evolution, chlorophyll and oxygen.
- **`bgc_analysis_fast.ipynb`**: compares observed (SEANOE discrete samples) and modelled dissolved inorganic carbon, alkalinity, nutrients and oxygen at the HV stations along Hvalfjörður. It regrids only the model records nearest to the observation dates, and only at the stations.
- **`pCO2_bias_calculation.ipynb`**: quantifies the surface pCO₂ bias that follows from mean-state errors in the model.
- **`sf6_comparison.ipynb`**: draws the observed SF₆ and the modelled dye against longitude in one figure, as two panels (with and without a limit on the SF₆ axis) and as one panel with the observations as lines over the model as filled areas, each with the median longitudes of the survey days.

### Skill metrics table with ocean-metrics

`model_skill_metrics.ipynb` puts the agreement between the Iceland2 simulation and all the SEANOE observations into one table: R², RMSE, and bias by season, at the surface (0–5 m) and over the full column (0–65 m), for temperature, salinity, alkalinity, DIC, nutrients, oxygen and the ADCP velocities.

The table is computed with [ocean-metrics](https://github.com/CWorthy-ocean/ocean-metrics) ([documentation](https://ocean-metrics.readthedocs.io)), a Python package for comparing ocean models with observations. It reads the model output and the observations through [intake](https://intake.readthedocs.io) catalogs, matches the model to each observation in space and time, and computes the metrics. Units, depth conventions, quality flags and time windows are handled by the package.

To produce the table:

1. **Install ocean-metrics** in the environment the notebook runs in: `conda install -c conda-forge ocean-metrics`, or `pip install "ocean-metrics[all]" openpyxl` (openpyxl reads the CTD-cast spreadsheet).
2. **Set the paths** in the notebook's first code cell. They point at the model output on Anvil: the daily restart files of the Iceland2 run `iceland2_glodap_woa` (temperature, salinity and the BGC tracers), the 10-minute averages of the run `iceland2_10min_velocity_fixgrid` (for the ADCP comparison), and the grid file of each.
3. **Run the notebook from top to bottom.** It does three things:
   - `om.build.ensure_catalog` writes a catalog of the model output to `catalogs/` and an index of the files to `refs/`. If the output has changed since the last run, the catalog is rebuilt.
   - `om.compare` matches the model with every observation source for each variable, depth range and season. The first run reads the model output and stores the matches in `cache/`; later runs reuse them and take minutes.
   - `om.table` pools the matches and prints the table.
4. **Export the table** if you need it elsewhere: `tbl.save("skill.tex")` writes LaTeX, and `.md`, `.html` and `.csv` work the same way.

The observation catalogs are in `catalogs/`, and `catalogs/README.md` lists their sources and the choices built into them. The observations download on first use, except the CTD casts, which are read from a local copy on Anvil for now. The model catalogs, `refs/` and `cache/` hold absolute paths and are not tracked by git.

## Model solution

- **`model_solution.ipynb`**: currents in the Iceland3 solution in Hvalfjörður (July 2024 run, `iceland3-jul2024`): time-mean velocities on depth levels with the tides filtered out, as maps and sections.

## Ocean alkalinity enhancement

The six ensemble members release alkalinity in July (CDR1–3) or November (CDR4–6) 2024. Run the notebooks in this order:

- **`mixed_layer_depth.ipynb`**: the seasonal mixed-layer depth following Stevens (2010), used to compute the fraction of added alkalinity in the mixed layer.
- **`OAE_ensemble.ipynb`**: turns the ROMS output of the ensemble into the intermediate files (inventories, CDR metrics, extrema, mean fields, snapshots) that the analysis plots.
- **`oae_analysis.ipynb`**: the OAE figures: added alkalinity and its mixed-layer fraction, surface fields and extrema, sensitivity to the carbonate background, cumulative CO₂ uptake and CDR efficiency, and release snapshots.
- **`detectability_limits.ipynb`**: detectability limits for the OAE signal, from the variability of mooring pH, alkalinity and DIC at station HV10, and moored pCO₂.

## Perlmutter copies

`analysis/Perlmutter/` holds copies of the notebooks above with the paths of Perlmutter (`/global/cfs/cdirs/m4632/uheede/`). They are not part of this book.

- **`wind_conditions_perlmutter.ipynb`**, **`velocity_analysis_perlmutter.ipynb`**, **`model_solution_perlmutter.ipynb`**: the notebooks of the same name with the paths of Perlmutter; the rest is the same.
- **`ctd_comparison_perlmutter.ipynb`**: `ctd_comparison.ipynb` with the paths of Perlmutter, for the `Iceland2_glodap_woa` output.
- **`mixed_layer_depth_perlmutter.ipynb`**: `mixed_layer_depth.ipynb` with the paths of Perlmutter, followed by the same calculation and figures for the earlier simulation, `Iceland3_MARBL_2024`.
- **`OAE_ensemble_perlmutter.ipynb`**: `OAE_ensemble.ipynb` with the paths of Perlmutter.
- **`oae_analysis_perlmutter.ipynb`**: `oae_analysis.ipynb` reading the intermediate files from Perlmutter.
- **`alk_near_release_perlmutter.ipynb`**: compares the added alkalinity in the upper 10 m within 2 km of the release site between the earlier runs (`Iceland3_MARBL_2024_CDR{n}`) and the r2 runs.

## Archived notebooks

`analysis/archive/` holds earlier notebooks, kept for reference and not part of this book:

- **`sf6_observations.ipynb`** and **`sf6_model.ipynb`**: the SF₆ observations and the modelled dye in separate notebooks; `sf6_comparison.ipynb` replaces them.
- **`bgc_analysis.ipynb`**: the BGC comparison that regrids every model record of the year; `bgc_analysis_fast.ipynb` replaces it.
