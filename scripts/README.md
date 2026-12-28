# Scripts

Utility scripts for building and bootstrapping the `nwm-coastal` HPC environment on NOAA Ursa, compiling coastal models (SCHISM and SFINCS), cleaning documentation notebooks, and generating post-processing diagnostics.

## HPC Environment & Model Build Scripts

| Script | Purpose | Usage |
| :--- | :--- | :--- |
| `nwm-coastal-hpc_env.sh` | Loads Ursa cluster modules (`intel-oneapi-compilers/2025.2.1`, `intel-oneapi-mpi/2021.16.1`, `netcdf-fortran`, `cmake`, `wgrib2/3.1.3_wmo`) and exports compiler wrappers (`mpiifx`, `mpiicx`, `mpicxx`), `ESMF`/`ESMPY`, `NetCDF`, and library paths. | Sourced by `bootstrap_hpc_env.sh` or `pixi run -e hpc run-hpc scripts/nwm-coastal-hpc_env.sh ...` |
| `bootstrap_hpc_env.sh` | Wrapper invoked with an HPC env script and target command. Removes conflicting Conda MPI/HDF5/NetCDF shared libraries, configures `LD_LIBRARY_PATH` and `LD_PRELOAD`, compiles `mpi4py`, `netCDF4`, and custom cluster `esmpy` bindings against Intel MPI and Spack NetCDF/HDF5 (with version-check patch), discovers Slurm PMI (`libpmi2.so`/`libpmix.so`), sets `I_MPI_FABRICS`, and runs `exec "$@"`. | `./scripts/bootstrap_hpc_env.sh scripts/nwm-coastal-hpc_env.sh <command>` |
| `install_hpc_schism.sh` | Compiles and installs SCHISM (`pschism`, `combine_hotstart7`) via CMake with Intel oneAPI compilers (`mpiifx`, `mpiicx`, `mpiicpx`) and Spack NetCDF, plus `combine_sink_source`, `metis_prep`, and `gpmetis` (METIS 5.1.0) into `$CONDA_PREFIX/bin`. | `./scripts/install_hpc_schism.sh [hpc_env_script]` |
| `install_hpc_sfincs.sh` | Builds and installs SFINCS from `coastal_models/sfincs/repo/SFINCS/source` using Autotools (`autogen.sh` / `autoreconf`), Intel oneAPI (`mpiifx`, `mpiicx`) with `-qopenmp -O3`, and Spack NetCDF (`--disable-shared --disable-openacc`, sequential `make -j1`). | `./scripts/install_hpc_sfincs.sh [hpc_env_script]` |
| `find_compatible_sdk.sh` | macOS helper that probes installed CommandLineTools SDKs newest-first and exports `SDKROOT` / `CONDA_BUILD_SYSROOT` to the first SDK compatible with the active linker. No-op on non-Darwin systems. | `source scripts/find_compatible_sdk.sh` |

## Analysis & Post-Processing Scripts

### `generate_flood_depth_map.py`
Generates a SFINCS maximum flood depth GeoTIFF (`floodmap_hmax.tif`) and a 300 DPI topobathy DEM + hillshade PNG snapshot. By default it masks offshore water (`DEM < 0`) to highlight overland inundation depths; pass `--include-ocean` to display offshore depth.

```bash
pixi run --frozen -e hpc python scripts/generate_flood_depth_map.py \
  --sfincs-config <path/to/sfincs.yaml> \
  [--model-root <dir>] \
  [--dem-path <file.tif>] \
  [--output-tif <file.tif>] \
  [--output-png <file.png>] \
  [--hmin 0.05] \
  [--vmax 3.5] \
  [--include-ocean] \
  [--title "..."] \
  [--plot-only]
```
### `twl_skill_assessment.py`
Compares SCHISM (`obs_water_level.parquet`) and SFINCS (`sfincs_his.nc` `point_zs`, falling back to `obs_water_level.parquet`) total water levels against NOAA CO-OPS observations converted to MSL. Computes RMSE, MAE, Bias, Peak Error, Peak Lag, Pearson R, NSE, and KGE for each common 7-digit CO-OPS station and domain mean, exporting comparison figures, `twl_skill_summary.csv`, `twl_skill_summary.md`, and a styled `twl_skill_table.png`.

```bash
pixi run --frozen -e hpc python scripts/twl_skill_assessment.py \
  --schism-config <path/to/schism.yaml> \
  --sfincs-config <path/to/sfincs.yaml> \
  --skill-assessment-output-dir <output_dir> \
  [--plot-start "YYYY-MM-DD HH:MM"] \
  [--plot-end "YYYY-MM-DD HH:MM"] \
  [--event-label "..."]
```

## Maintenance Scripts

### `clean_notebooks.py`
Strips ANSI escape codes and absolute repository paths from Jupyter notebook cell `text` and `traceback` outputs. Defaults to `docs/examples/notebooks/*.ipynb` when no arguments are passed.

```bash
python scripts/clean_notebooks.py [notebook1.ipynb ...]
```

## Subdirectories

* [`Ursa_Job_Scripts/`](Ursa_Job_Scripts/README.md): Slurm `sbatch` submission scripts for running data download, preprocessing, model execution, and post-processing workflows on NOAA Ursa.


