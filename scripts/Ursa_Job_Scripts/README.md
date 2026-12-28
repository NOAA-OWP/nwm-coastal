# Ursa Job Scripts

Slurm `sbatch` submission scripts for running `nwm-coastal` workflows on NOAA Ursa (`--account=ohd`). All workflow scripts invoke the frozen `hpc` Pixi environment via `pixi run --frozen -e hpc run-hpc "$HPC_ENV_SCRIPT" ...`, except the post-processing Python jobs which run directly under `pixi run --frozen -e hpc python`.

## Job Script Reference

| Script | Partition / Resources | Walltime | Workflow Stage / Command |
| :--- | :--- | :--- | :--- |
| `sbatch_nwm_coastal_data_download.sh` | `u1-service`, `4` tasks, `100G` | `1:00:00` | Downloads SCHISM inputs (`--stop-after schism_obs`) and SFINCS catalog (`--stop-after sfincs_data_catalog`). |
| `sbatch_nwm_coastal_schism_preprocessing.sh` | Default compute, `15` tasks, `--exclusive` | `2:00:00` | Syncs Slurm node/task counts into YAML via `sed` and runs SCHISM preprocessing (`--start-from schism_forcing_prep --stop-after schism_discharge`). |
| `sbatch_nwm_coastal_schism_run.sh` | Default compute, `8` nodes × `192` tasks/node, `--exclusive`, `--mem=0` | `4:00:00` | Sources `$HPC_ENV_SCRIPT`, sets `ulimit -s unlimited`, prepends `$I_MPI_ROOT/bin` to `PATH`, exports `I_MPI_HYDRA_BOOTSTRAP=slurm` and `I_MPI_FABRICS=shm:ofi`, syncs node/task counts into YAML, and runs `--start-from schism_prep`. |
| `sbatch_nwm_coastal_sfincs_preprocessing.sh` | Default compute, `1` task, `16` CPUs/task | `2:00:00` | Runs SFINCS preprocessing (`--start-from sfincs_init --stop-after sfincs_write`). |
| `sbatch_nwm_coastal_sfincs_run.sh` | Default compute, `1` node × `1` task × `192` CPUs/task, `--exclusive` | `5:00:00` | Sets `ulimit -s unlimited` and OpenMP/Intel runtime tuning (`KMP_STACKSIZE=256M`, `OMP_STACKSIZE=256M`, `OMP_PLACES=cores`, `OMP_PROC_BIND=close`, `OMP_MAX_ACTIVE_LEVELS=1`, `KMP_BLOCKTIME=0`, `MALLOC_ARENA_MAX=4`, `HDF5_USE_FILE_LOCKING=FALSE`), then runs `--start-from sfincs_run`. |
| `sbatch_flood_depth_map.sh` | `u1-service`, `1` task, `50G` | `1:00:00` | Runs `scripts/generate_flood_depth_map.py` to produce `flood_depth_max.tif` and `flood_depth_max.png` in the SFINCS model directory. |
| `sbatch_twl_skill_assessment.sh` | `u1-service`, `1` task, `50G` | `1:00:00` | Runs `scripts/twl_skill_assessment.py` with optional `--plot-start`, `--plot-end`, and `--event-label` flags. |

## Usage

Before submitting, update the paths at the top of the relevant script (`nwm_coastal_dir`, `HPC_ENV_SCRIPT`, YAML config paths, and optional output/DEM/window variables):

```bash
sbatch scripts/Ursa_Job_Scripts/<script_name>.sh
```

Monitor logs in the submission directory using the `--output` and `--error` filenames defined in each script's `#SBATCH` headers.

## Notes on SCHISM & SFINCS Runtime Settings

* **Dynamic Slurm YAML Sync:** Both SCHISM scripts read `SLURM_JOB_NUM_NODES` and `SLURM_NTASKS_PER_NODE` and update `nodes:` and `ntasks_per_node:` in the target YAML config before launching.
* **Intel MPI & Memory (`sbatch_nwm_coastal_schism_run.sh`):** Uses `--mem=0` to prevent per-CPU Slurm cgroup OOM kills and places `${I_MPI_ROOT}/bin` ahead of `.pixi/envs/hpc/bin` so Intel oneAPI MPI launches multi-node `pschism` jobs via Slurm Hydra bootstrap.
* **OpenMP Stack (`sbatch_nwm_coastal_sfincs_run.sh`):** Sets `ulimit -s unlimited` along with `KMP_STACKSIZE=256M` and `OMP_STACKSIZE=256M` to prevent stack overflow (`forrtl 174`) across 96–192 worker threads.


