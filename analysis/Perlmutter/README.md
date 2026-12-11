# Perlmutter copies

Copies of the analysis notebooks with the paths of Perlmutter (`/global/cfs/cdirs/m4632/uheede/`). Each opens with a list of what it differs in from the notebook of the same name in `analysis/`.

| Notebook | Differs from the `analysis/` notebook in |
|---|---|
| `wind_conditions_perlmutter.ipynb`, `velocity_analysis_perlmutter.ipynb`, `model_solution_perlmutter.ipynb` | the paths only |
| `ctd_comparison_perlmutter.ipynb` | the paths; reads the `Iceland2_glodap_woa` output |
| `mixed_layer_depth_perlmutter.ipynb` | the paths; adds the same calculation and figures for the earlier simulation, `Iceland3_MARBL_2024` |
| `OAE_ensemble_perlmutter.ipynb` | the paths; also writes the 0–96 h mean fields at 2 m; `overwrite = False` |
| `oae_analysis_perlmutter.ipynb` | the paths; draws the pH, ALK and DIC maps at 2 m by default |
| `alk_near_release_perlmutter.ipynb` | no `analysis/` counterpart: added alkalinity near the release site in the earlier runs and the r2 runs |

Run them from this folder. The helper modules (`roms_regrid.py`, `oae_ensemble_parallel.py`) stay in `analysis/`; the two notebooks that use them add that folder to the import path. `oae_analysis_perlmutter.ipynb` saves its figures here.
