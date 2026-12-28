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
NODES=${SLURM_JOB_NUM_NODES:-1}
NTASKS_PER_NODE=${SLURM_NTASKS_PER_NODE:-${SLURM_CPUS_ON_NODE:-128}}

echo "Slurm Allocation -> Nodes: $NODES | Tasks per node: $NTASKS_PER_NODE"

# Synchronize nodes and ntasks_per_node in Ida_schism.yaml
sed -i -E "s/^([[:space:]]*nodes:).*/\1 ${NODES}/" "$config_file"
sed -i -E "s/^([[:space:]]*ntasks_per_node:).*/\1 ${NTASKS_PER_NODE}/" "$config_file"

# Move to the project root directory
cd "$nwm_coastal_dir"


# SCHISM model execution workflow
pixi run --frozen -e hpc run-hpc "$HPC_ENV_SCRIPT" \
  coastal-calibration run \
  "$config_file" \
  --start-from schism_prep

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

