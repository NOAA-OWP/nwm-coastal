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
  coastal-calibration run \
  "$sfincs_config_file" \
  --stop-after sfincs_data_catalog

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

