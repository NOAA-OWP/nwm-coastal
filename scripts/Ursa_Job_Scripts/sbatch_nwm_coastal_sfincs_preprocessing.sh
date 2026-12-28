#!/bin/bash

#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --time=2:00:00

#SBATCH --job-name=nwm_coastal_sfincs_preprocessing

#SBATCH --account=ohd
#SBATCH --error=nwm_coastal_sfincs_preprocessing_error.log
#SBATCH --output=nwm_coastal_sfincs_preprocessing_output.log

echo -n "Begin time: "
date

# Pathway to the nwm-coastal root directory
nwm_coastal_dir=/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal

# Pathway to Ursa HPC environmental scripts for loading cluster libraries
HPC_ENV_SCRIPT="/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal-hpc_env.sh"

# SFINCS config yaml file pathway
config_file=/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/sfincs_subset/Pacific.yaml

# Move to the project root directory
cd "$nwm_coastal_dir"


# SFINCS preprocessing workflow execution
pixi run --frozen -e hpc run-hpc "$HPC_ENV_SCRIPT" \
  coastal-calibration run \
  "$config_file" \
  --start-from sfincs_init --stop-after sfincs_write


exit 0




