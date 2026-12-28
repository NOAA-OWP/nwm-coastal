#!/bin/bash

#SBATCH -n 1
#SBATCH --time=1:00:00

#SBATCH --job-name=twl_skill_assessment

#SBATCH --account=ohd
#SBATCH --error=twl_skill_assessment_error.log
#SBATCH --output=twl_skill_assessment_output.log
#SBATCH --mem=50G
#SBATCH -p u1-service

echo -n "Begin time: "
date

# Pathway to the nwm-coastal root directory
nwm_coastal_dir=/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal

# Pathway to Ursa HPC environmental scripts for loading cluster libraries
HPC_ENV_SCRIPT="/scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal-hpc_env.sh"

# Move to the project root directory
cd "$nwm_coastal_dir"

# SCHISM config yaml pathway
SCHISM_CONFIG="/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/schism_subset/Pacific.yaml"

# SFINCS config yaml pathway
SFINCS_CONFIG="/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/sfincs_subset/create_sfincs_Pacific.yaml"

# Output directory pathway for skill assessment statistics and plots
SKILL_OUTPUT_DIR="/scratch4/NCEPDEV/ohd/NGWPC_Coastal_Calibration/coastal_data/Pacific_MidLatitude_Cyclone_Event/twl_skill_assessment"

# Start time of twl skill assessment (Optional argument)
PLOT_START="2023-01-01 00:00"

# End time of twl skill assessment (Optional argument)
PLOT_END="2023-01-10 00:00"

