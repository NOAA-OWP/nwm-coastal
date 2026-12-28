#!/bin/bash

#SBATCH -n 1
#SBATCH --time=1:00:00

#SBATCH --job-name=flood_depth_map

#SBATCH --account=ohd
#SBATCH --error=flood_depth_map_error.log
#SBATCH --output=flood_depth_map_output.log
#SBATCH --mem=50G
#SBATCH -p u1-service

echo -n "Begin time: "
date

# Pathway to the nwm-coastal root directory
nwm_coastal_dir=/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal

# Pathway to Ursa HPC environmental scripts for loading cluster libraries
HPC_ENV_SCRIPT="/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal-hpc_env.sh"

# SFINCS config yaml file 
SFINCS_CONFIG="/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/sfincs_subset/create_sfincs_Pacific.yaml"

# Output pathway (Optional argument)
SFINCS_MODEL_DIR="/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/sfincs_subset/Pacific/sfincs_model"

#SFINCS DEM Input pathway (Optional argument)
SFINCS_DEM="/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/AGU_GID_DEMs/SF_Bay_Delta_10m_MSL.tif"

# Title of flood map plot (Optional argument)
TITLE="Pacific Mid-Latitude Cyclone - Max Flood Depth"

# Automatically derive output path inside MODEL_DIR
OUTPUT_TIF="${SFINCS_MODEL_DIR}/flood_depth_max.tif"
OUTPUT_PNG="${SFINCS_MODEL_DIR}/flood_depth_max.png"

## Move to the project root directory
cd "$nwm_coastal_dir"
