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

# Title of twl skill assessment plots (Optional argument)
EVENT_LABEL="Pacific Mid-Latitude Cyclone"

# Export environmental variables
export SCHISM_CONFIG SFINCS_CONFIG SKILL_OUTPUT_DIR PLOT_START PLOT_END EVENT_LABEL

echo "SCHISM Config : $SCHISM_CONFIG"
echo "SFINCS Config : $SFINCS_CONFIG"
echo "Output Dir    : $SKILL_OUTPUT_DIR"
echo "Plot Start    : ${PLOT_START:-<default>}"
echo "Plot End      : ${PLOT_END:-<default>}"
echo "Event Label   : ${EVENT_LABEL:-<default>}"

# Build optional flags only when set
EXTRA_ARGS=()
[[ -n "$PLOT_START" ]]  && EXTRA_ARGS+=(--plot-start "$PLOT_START")
[[ -n "$PLOT_END" ]]    && EXTRA_ARGS+=(--plot-end "$PLOT_END")
[[ -n "$EVENT_LABEL" ]] && EXTRA_ARGS+=(--event-label "$EVENT_LABEL")

# Run the twl skill assessment post-processing script
pixi run --frozen -e hpc python /scratch3/NCEPDEV/ohd/Jason.Ducker/nwm-coastal/scripts/twl_skill_assessment.py \
  --schism-config "$SCHISM_CONFIG" \
  --sfincs-config "$SFINCS_CONFIG" \
  --skill-assessment-output-dir "$SKILL_OUTPUT_DIR" \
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

