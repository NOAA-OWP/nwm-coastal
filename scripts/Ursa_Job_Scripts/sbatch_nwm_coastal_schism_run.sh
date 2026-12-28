#!/bin/bash

#SBATCH --nodes=8
#SBATCH --ntasks-per-node=192
#SBATCH --time=4:00:00

#SBATCH --job-name=nwm_coastal_schism_run

#SBATCH --account=ohd
#SBATCH --error=nwm_coastal_schism_spinup_run_error.log
#SBATCH --output=nwm_coastal_schism_spinup_run_output.log
#SBATCH --exclusive
#SBATCH --mem=0

echo -n "Begin time: "
date

# Pathway to the nwm-coastal root directory
nwm_coastal_dir=/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal

# Pathway to Ursa HPC environmental scripts for loading cluster libraries
HPC_ENV_SCRIPT="/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal-hpc_env.sh"

# SCHISM config yaml pathway
config_file=/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Benchmark/benchmark.yaml

# Load the HPC modules for runtime
source $HPC_ENV_SCRIPT

# Set stack size to be unlimited
ulimit -s unlimited

# Force Intel oneAPI MPI binaries ahead of .pixi/envs/hpc/bin
export PATH="${I_MPI_ROOT}/bin:${PATH}"

# Enable Slurm bootstrap and OFI fabric for multi-node Intel MPI runs
export I_MPI_HYDRA_BOOTSTRAP=slurm
export I_MPI_FABRICS=shm:ofi

# Resolve node and task counts directly from Slurm allocation
