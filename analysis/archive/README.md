# Archived notebooks

Earlier notebooks, kept for reference. They are not maintained and are not part of the documentation site.

| Notebook | Replaced by |
|---|---|
| `sf6_observations.ipynb`, `sf6_model.ipynb` | `analysis/sf6_comparison.ipynb`, which draws the observed SF₆ and the modelled dye in one figure |
| `bgc_analysis.ipynb` | `analysis/bgc_analysis_fast.ipynb`, which makes the same figures from the model records at the observation dates only |

They were written to run from `analysis/`: they import `roms_regrid.py` from the folder they sit in, and the SF₆ notebooks read `../data/20241119_combined_data.xlsx`. To rerun one, copy it back to `analysis/`.
