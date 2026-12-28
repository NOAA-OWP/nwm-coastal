#!/bin/bash

#SBATCH -n 4
#SBATCH --time=1:00:00

#SBATCH --job-name=nwm_coastal_downloading_final

#SBATCH --account=ohd
#SBATCH --error=nwm_coastal_downloading_final_error.log
#SBATCH --output=nwm_coastal_downloading_final_output.log
#SBATCH --mem=100G
#SBATCH -p u1-service

echo -n "Begin time: "
date

# Pathway to the nwm-coastal root directory
nwm_coastal_dir=/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal

# Pathway to Ursa HPC environmental scripts for loading cluster libraries
HPC_ENV_SCRIPT="/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal-hpc_env.sh"

# Pathway to the SCHISM config yaml script
schism_config_file=/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/schism_subset/Pacific.yaml

# Pathway to the SFINCS config yaml script 
sfincs_config_file=/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/sfincs_subset/Sfincs_Pacific.yaml

# Move to the project root directory
cd "$nwm_coastal_dir"


# SCHISM download workflow
pixi run --frozen -e hpc run-hpc "$HPC_ENV_SCRIPT" \
  coastal-calibration run \
  "$schism_config_file" \
  --stop-after schism_obs

# SFINCS download workflow
pixi run --frozen -e hpc run-hpc "$HPC_ENV_SCRIPT" \
