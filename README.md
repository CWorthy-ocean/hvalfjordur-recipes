# hvalfjordur-recipes

Companion repository to the manuscript on modelling ocean alkalinity enhancement (OAE) in Hvalfjörður, Iceland. It holds the recipes to set up and run the nested ROMS-MARBL simulations with [C-Star](https://github.com/CWorthy-ocean/C-Star), and the notebooks behind the model evaluation and the OAE analysis.

It replaces [C-Star-in-Hvalfjordur](https://github.com/CWorthy-Ocean/C-Star-in-Hvalfjordur), which set the model up with the earlier roms-tools notebooks.

## Layout

```
setup/      per-domain forge blueprints, workplans and inputs prepared outside forge (Iceland0–3)
data/       observed data: staging notebook, field data files; raw/ and staged/ are not tracked
analysis/   model–observation comparison and OAE analysis notebooks, and the roms_regrid.py,
            oae_ensemble_parallel.py and bgc_station_parallel.py helpers
  Perlmutter/   copies of the notebooks with the paths of Perlmutter
  archive/      earlier SF₆ and BGC notebooks, kept for reference
docs/       introduction page of the documentation site
catalogs/   intake catalogs of the SEANOE observations, read by ocean-metrics (model catalogs are built here too, not tracked)
images/     photographs and logos used by the documentation site
archive/    files from the old layout, kept locally and not tracked (not the same as analysis/archive/)
```

## Workflow

1. **Set up and run the model.** See [setup/README.md](setup/README.md) for the nesting chain (Iceland0 2.5 km → Iceland1 750 m → Iceland2 200 m → Iceland3 50 m), what each domain folder contains, and the order of operations.
2. **Stage the observations.** [data/obs_data_staging.ipynb](data/obs_data_staging.ipynb) downloads the SEANOE Hvalfjörður datasets into `data/raw/` and unpacks them into `data/staged/`. `analysis/model_skill_metrics.ipynb` reads the observations through the intake catalogs in `catalogs/`; [catalogs/README.md](catalogs/README.md) lists their sources.
3. **Analyze.** The notebooks in [analysis/](analysis/):

| Notebook | Content |
|---|---|
| `site_description.ipynb`, `grid_overview.ipynb`, `wind_conditions.ipynb` | Site, nested grids, wind and tidal conditions |
| `model_skill_metrics.ipynb` | Skill metrics table (R², RMSE, seasonal bias) of Iceland2 vs. all SEANOE observations, with [ocean-metrics](https://github.com/CWorthy-ocean/ocean-metrics) |
| `ssh_comparison.ipynb`, `velocity_analysis.ipynb` | Sea level and currents vs. tide gauge and ADCP |
| `ctd_comparison.ipynb`, `bgc_analysis_fast.ipynb`, `pCO2_bias_calculation.ipynb` | Hydrography, carbonate system and nutrients vs. CTD, bottle and mooring data. `bgc_analysis_fast.ipynb` reads only the model records at the observation dates (with `bgc_station_parallel.py`) and is set up for the `Iceland2_glodap_woa` output on Perlmutter |
| `sf6_comparison.ipynb` | Observed SF₆ and modelled dye along the fjord in one figure: two panels, the same without a limit on the SF₆ axis, and both in one panel |
| `model_solution.ipynb` | Currents in the Iceland3 solution (July 2024 run, `iceland3-jul2024`) |
| `mixed_layer_depth.ipynb` → `OAE_ensemble.ipynb` → `oae_analysis.ipynb` | OAE ensemble (CDR1–6): mixed-layer depth, pre-processing into intermediate files, figures |
| `detectability_limits.ipynb` | Detectability limits of the OAE signal |

The notebooks run on Anvil and read model output and intermediate files from absolute paths there; adapt the paths in each notebook's configuration cell to run them elsewhere.

**Perlmutter copies.** [analysis/Perlmutter/](analysis/Perlmutter/) holds copies of eight notebooks with the paths of Perlmutter (`/global/cfs/cdirs/m4632/uheede/`); see the README there for what each differs in.

**Archived notebooks.** [analysis/archive/](analysis/archive/) holds `sf6_observations.ipynb`, `sf6_model.ipynb` (replaced by `sf6_comparison.ipynb`) and `bgc_analysis.ipynb` (replaced by `bgc_analysis_fast.ipynb`). They are kept for reference and are not part of the documentation site.

`model_skill_metrics.ipynb` needs [ocean-metrics](https://ocean-metrics.readthedocs.io): `conda install -c conda-forge ocean-metrics`, or `pip install "ocean-metrics[all]" openpyxl` (openpyxl reads the CTD-cast spreadsheet).

## Documentation site

The notebooks are published as a [MyST / Jupyter Book](https://mystmd.org) site; `myst.yml` defines the table of contents.

1. Create a Python environment and install the documentation requirements: `pip install -r requirements.txt`
2. Build the site with `jupyter-book build --html`, or preview it locally with `jupyter-book start`.

`.github/workflows/deploy.yml` builds the site and deploys it to GitHub Pages on every push to `main`.

## License and citation

The code and notebooks are released under the [Apache License 2.0](LICENSE). To cite this repository, use the entry in [CITATION.cff](CITATION.cff) (on GitHub: "Cite this repository" in the sidebar).

The repository is archived on Zenodo:

- Release `Manuscript_submission_1_v2`, the version that accompanies the revised manuscript: [10.5281/zenodo.25101383](https://doi.org/10.5281/zenodo.25101383)
- All versions (always resolves to the latest release): [10.5281/zenodo.25101284](https://doi.org/10.5281/zenodo.25101284)

## Status

Work in progress towards resubmission:
- The setup folder is a draft; several workplans and helper scripts are still to be added (see [setup/README.md](setup/README.md)).
