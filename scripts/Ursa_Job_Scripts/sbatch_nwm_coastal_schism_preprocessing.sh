#!/bin/bash

#SBATCH -n 15
#SBATCH --time=2:00:00

#SBATCH --job-name=nwm_coastal_schism_preprocessing

#SBATCH --account=ohd
#SBATCH --error=nwm_coastal_schism_preprocessing_error.log
#SBATCH --output=nwm_coastal_schism_preprocessing_output.log
#SBATCH --exclusive

echo -n "Begin time: "
date

# Pathway to the nwm-coastal root directory
nwm_coastal_dir=/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal

# Pathway to Ursa HPC environmental scripts for loading cluster libraries
HPC_ENV_SCRIPT="/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal-hpc_env.sh"


# SCHISM config yaml pathway
config_file=/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/schism_subset/Pacific.yaml


# Resolve node and task counts directly from Slurm allocation
NODES=${SLURM_JOB_NUM_NODES:-1}
TOTAL_TASKS=${SLURM_NTASKS:-${SLURM_CPUS_ON_NODE:-15}}
NTASKS_PER_NODE=${SLURM_NTASKS_PER_NODE:-$(( TOTAL_TASKS / NODES ))}

echo "Slurm Allocation -> Nodes: $NODES | Tasks per node: $NTASKS_PER_NODE"

# Synchronize nodes and ntasks_per_node in target config
sed -i -E "s/^([[:space:]]*nodes:).*/\1 ${NODES}/" "$config_file"
sed -i -E "s/^([[:space:]]*ntasks_per_node:).*/\1 ${NTASKS_PER_NODE}/" "$config_file"

# Move to the project root directory
cd "$nwm_coastal_dir"

