#!/usr/bin/env bash
set -e

SCRIPT="$1"
shift
source "$SCRIPT"

# 1. Resolve active Pixi environment prefix
if [ -z "${CONDA_PREFIX:-}" ]; then
    if command -v python >/dev/null 2>&1; then
        export CONDA_PREFIX="$(dirname "$(dirname "$(command -v python)")")"
    else
        export CONDA_PREFIX="$(pwd)/.pixi/envs/hpc"
    fi
fi

# 2. Clean out any leftover Conda OpenMPI HDF5, NetCDF, or MPI shared objects
rm -f "$CONDA_PREFIX"/lib/libhdf5* \
      "$CONDA_PREFIX"/lib/libnetcdf* \
      "$CONDA_PREFIX"/lib/libpnetcdf* \
      "$CONDA_PREFIX"/lib/libmpi* \
      "$CONDA_PREFIX"/lib/libopen-pal* \
      "$CONDA_PREFIX"/lib/libopen-rte* \
      "$CONDA_PREFIX"/lib/libmca* \
      "$CONDA_PREFIX"/lib/liboshmem* 2>/dev/null || true

# 3. Dynamic Linker hierarchy (Pixi C++ runtime + Intel MPI + Spack NetCDF + Conda + ESMF)
export FULL_LD_PATH="$CONDA_PREFIX/lib:$I_MPI_ROOT/lib:$I_MPI_ROOT/lib/release:${NETCDF_C_ROOT:-}/lib:${NETCDF_FORTRAN_ROOT:-}/lib:${ESMF_DIR:-}:$LD_LIBRARY_PATH"
export LD_LIBRARY_PATH="$FULL_LD_PATH"
export LD_PRELOAD="$CONDA_PREFIX/lib/libstdc++.so.6:$I_MPI_ROOT/lib/libmpi.so"

# 4. Build mpi4py against cluster Intel MPI
if ! python -c "import mpi4py" >/dev/null 2>&1 || [ ! -f "$CONDA_PREFIX/.intel_mpi_configured_v5" ]; then
    echo "[pixi:hpc] Compiling mpi4py against cluster Intel MPI..."
    CFLAGS="-I$I_MPI_ROOT/include" \
    LDFLAGS="-L$I_MPI_ROOT/lib -L$I_MPI_ROOT/lib/release -Wl,-rpath,$I_MPI_ROOT/lib" \
    MPICC=mpiicx python -m pip install --no-binary=mpi4py --force-reinstall --no-build-isolation --no-cache-dir mpi4py
    touch "$CONDA_PREFIX/.intel_mpi_configured_v5"
fi

