#!/bin/bash

#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=192
#SBATCH --time=5:00:00

#SBATCH --job-name=nwm_coastal_sfincs_run

#SBATCH --account=ohd
#SBATCH --error=nwm_coastal_sfincs_AtlGulf_run_error.log
#SBATCH --output=nwm_coastal_sfincs_AtlGulf_run_output.log

#SBATCH --exclusive

echo -n "Begin time: "
date

# Pathway to the nwm-coastal root directory
nwm_coastal_dir=/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal

# Pathway to Ursa HPC environmental scripts for loading cluster libraries
HPC_ENV_SCRIPT="/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal-hpc_env.sh"

# SFINCS config yaml pathway
config_file=/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/AtlGulf_Hurricane_Ida/sfincs_subset/Atlantic.yaml

# Move to the project root directory
cd "$nwm_coastal_dir"

# Prevent stack overflow SIGSEGV (forrtl 174) across 96–192 worker threads
ulimit -s unlimited
export KMP_STACKSIZE=256M
export OMP_STACKSIZE=256M
export OMP_NUM_THREADS=${SLURM_CPUS_PER_TASK:-192}
export OMP_PLACES=cores
export OMP_PROC_BIND=close
export OMP_MAX_ACTIVE_LEVELS=1
export KMP_BLOCKTIME=0
export MALLOC_ARENA_MAX=4
