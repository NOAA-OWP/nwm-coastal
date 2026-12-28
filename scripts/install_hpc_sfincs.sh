#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HPC_ENV_SCRIPT="${1:-$SCRIPT_DIR/nwm-coastal-hpc_env.sh}"

pixi run --frozen -e hpc run-hpc "$HPC_ENV_SCRIPT" bash -c '
    set -euo pipefail

    ROOT_DIR="$(pwd)"
    PREFIX="$CONDA_PREFIX"
    SRC_DIR="$ROOT_DIR/coastal_models/sfincs/repo/SFINCS/source"

    echo "=== Building SFINCS from $SRC_DIR ==="
    cd "$SRC_DIR"

    # Clean any stale build artifacts
    make distclean 2>/dev/null || true

    # Run autogen.sh (or autoreconf if preferred)
    if [ -f "./autogen.sh" ]; then
        ./autogen.sh
    else
        autoreconf -vif
    fi

    # Configure with Intel oneAPI compilers & Spack NetCDF paths
    # Intel Fortran (ifx/mpiifx) uses -qopenmp rather than -fopenmp
    CC=mpiicx \
    FC=mpiifx \
    FCFLAGS="-qopenmp -O3 -I$NETCDF_FORTRAN_ROOT/include -I$NETCDF_C_ROOT/include" \
    FFLAGS="-qopenmp -O3 -I$NETCDF_FORTRAN_ROOT/include -I$NETCDF_C_ROOT/include" \
    LDFLAGS="-L$NETCDF_FORTRAN_ROOT/lib -L$NETCDF_C_ROOT/lib -Wl,-rpath,$NETCDF_FORTRAN_ROOT/lib -Wl,-rpath,$NETCDF_C_ROOT/lib" \
    ./configure --prefix="$PREFIX" --disable-shared --disable-openacc

    # SFINCS Fortran module dependencies require sequential make (-j1)
    make -j1
    make install

    cd "$ROOT_DIR"
    echo "SFINCS build & install complete!"
'

