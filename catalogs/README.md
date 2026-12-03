# Observation catalogs

These [intake](https://intake.readthedocs.io) catalogs describe the SEANOE Hvalfjörður observations that `analysis/model_skill_metrics.ipynb` compares with the model. [ocean-metrics](https://github.com/CWorthy-ocean/ocean-metrics) finds this folder by itself from any notebook in the repository. They were built with ocean-metrics 0.1.1 (`ocean_metrics.build`).

Each catalog records where its data lives, how to read it (columns, time axis, quality flags) and what it holds (standard names, units, how depth is measured). The data files are downloaded on first use and cached locally.

Blocks that repeat across entries, such as the units, standard names, QC flags and shared reading steps, are written once and referenced with YAML anchors and aliases (`&id007` … `*id007`). A YAML reader expands them, so each entry still loads with its full definition.

| Catalog | SEANOE dataset | File read | Entries | Used in the skill table for |
|---|---|---|---|---|
| `seanoe_discrete_samples.yaml` | Discrete water samples, [10.17882/110401](https://doi.org/10.17882/110401) | [`133793.csv`](https://www.seanoe.org/data/00992/110401/data/133793.csv) | one per station, HV1–HV12 | temperature, salinity, alkalinity, DIC, silicate, phosphate, ammonium, nitrate + nitrite |
| `seanoe_discrete_o2.yaml` | Discrete water samples, [10.17882/110401](https://doi.org/10.17882/110401) | [`133793.csv`](https://www.seanoe.org/data/00992/110401/data/133793.csv) | one per station, HV1–HV12 | oxygen (bottle O₂) |
| `seanoe_ctd_profiles_timeSeriesProfiles.yaml` | CTD casts, [10.17882/110439](https://doi.org/10.17882/110439) | **a local copy on Anvil, for now** (see below) | one per station, HV1–HV12 | temperature, salinity |
| `seanoe_ctd_mooring.yaml` | Moorings, [10.17882/113246](https://doi.org/10.17882/113246) | [`127701.zip`](https://www.seanoe.org/data/01021/113246/data/127701.zip) | one per instrument deployment | temperature, salinity |
| `seanoe_adcp_mooring.yaml` | Moorings, [10.17882/113246](https://doi.org/10.17882/113246) | [`127702.zip`](https://www.seanoe.org/data/01021/113246/data/127702.zip) | velocity and temperature, one entry each per deployment | eastward and northward velocity; temperature |

## Choices built into the catalogs

- **Bottles and CTD casts** are instantaneous samples at fixed stations (*timeSeriesProfile*). Their depths are measured below the moving sea surface. SEANOE's WOCE bottle flags (2 good, 3 questionable, 4 bad, 6 replicate, 9 missing) are applied; the CTD casts keep only flag 2.
- **Oxygen.** `seanoe_discrete_samples` keeps the CTD-sensor O₂ recorded at the bottle depths, which reads about 0.5 mL/L below the bottle values on the same water. `seanoe_discrete_o2` keeps the bottle (lab-measured) O₂ instead, and the skill table uses only that. Its entries are named `bottle_o2_<station>`.
- **Nitrate.** The samples report nitrate + nitrite together, and the column is declared as such.
- **Moored CTDs** keep the provider's quality-controlled series (`_qc` columns). Each instrument is fixed relative to mean sea level, at its record's median pressure.
- **ADCPs** keep the quality-controlled velocities and temperature. The velocities are depth × time, with bin depths from a fixed datum near mean sea level. The single temperature sensor is a separate entry, `adcp_mooring_<name>_temperature`.

## The CTD casts: temporary local copy

SEANOE has replaced the CTD-cast spreadsheet (`124334.xlsx`) with a CSV file (`133792.csv`). In most rows of that CSV the decimal point is misplaced: a latitude of 64.2638 appears as 642.638, and a salinity of 34.4795 as 344.795. Until a corrected file is published, `seanoe_ctd_profiles_timeSeriesProfiles.yaml` reads a copy of the original spreadsheet, downloaded from SEANOE on 2026-04-27 by `data/obs_data_staging.ipynb`. It is at `/anvil/projects/x-ees250129/x-uheede/C-Star-in-Hvalfjordur/data/raw/seanoe_hvalfjordur/2026-04-27/seanoe_110439/ctd_profiles_qc.xlsx`, so this one catalog only works on Anvil for now. Reading the spreadsheet needs `openpyxl`.

## Model catalogs

`analysis/model_skill_metrics.ipynb` also writes the model catalogs here (`iceland2.yaml`, `iceland2_velocity_10min.yaml` and their `.sources.json` records). They hold absolute paths to the model output and are not tracked by git.
