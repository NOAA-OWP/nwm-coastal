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

# Export environmental variables
export SFINCS_CONFIG MODEL_DIR DEM OUTPUT_TIF OUTPUT_PNG TITLE


echo "SFINCS Config : $SFINCS_CONFIG"
echo "SFINCS Model Dir     : $SFINCS_MODEL_DIR"
echo "SFINCS DEM           : $SFINCS_DEM"
echo "Output TIF    : $OUTPUT_TIF"
echo "Output PNG    : $OUTPUT_PNG"

EXTRA_ARGS=()
[[ -n "$SFINCS_MODEL_DIR" ]] && EXTRA_ARGS+=(--model-root "$SFINCS_MODEL_DIR")
[[ -n "$SFINCS_DEM" ]]       && EXTRA_ARGS+=(--dem-path "$SFINCS_DEM")
[[ -n "$TITLE" ]]     && EXTRA_ARGS+=(--title "$TITLE")

# Run the flood depth map post-processing script
pixi run --frozen -e hpc python /scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal/scripts/generate_flood_depth_map.py \
  --sfincs-config "$SFINCS_CONFIG" \
  --output-tif "$OUTPUT_TIF" \
  --output-png "$OUTPUT_PNG" \
  "${EXTRA_ARGS[@]}"

exit 0





##### Options below explained.
## -N, --nodes=<minnodes[-maxnodes]>
##     Request that a minimum of minnodes nodes be allocated to this job.
##     Number of nodes on which to run (uppercase).
## -n, --ntasks=<number>
##     Total number of tasks to run (lowercase).
## -c, --cpus-per-task=<ncpus>
##     Request that ncpus be allocated per process. Number of cpus per task.
## --cores-per-socket=<cores>
##     Restrict  node  selection to nodes with at least the specified
##     number of cores per socket.
## --sockets-per-node=<sockets>
##     Restrict  node selection to nodes with at least the specified
##     number of sockets.
## -t, --time=<time>
##     Set a limit on the total run time of the job or job step.
##     Format: "minutes", "minutes:seconds", "hours:minutes:seconds"
## --mail-type=<types>
##     Send email notification of <types> for job state changes.
## -e, --error=<mode>
##     Specify how stderr is to be redirected. File for batch script's
##     standard error (default same as the stdout).
## -o, --output=<mode>
##     Specify the mode for stdout redirection. File for batch script's
##     standard output (default name is slum-$jobid.out).
## -J, --job-name=<jobname>
##     Specify  a  name for the job.
## -A, --account=<account_name>
##     Charge resources used by this job to specified account.  The account is an arbitrary string.
##     The account name may be changed after job submission using the scontrol command.
##     Account to charge the job, e.g., coastal, ohd.
## -p, --partition=<partition_names>
##     Request a specific partition for the resource allocation.
##     Queue to submit job, e.g., batch, debug.
## --exclusive
##     Run job exclusively, i.e., do not share nodes with other jobs.
#####

