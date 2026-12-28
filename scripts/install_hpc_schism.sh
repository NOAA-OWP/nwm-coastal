#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HPC_ENV_SCRIPT="${1:-$SCRIPT_DIR/nwm-coastal-hpc_env.sh}"

pixi run --frozen -e hpc run-hpc "$HPC_ENV_SCRIPT" bash -c '
    set -euo pipefail

    ROOT_DIR="$(pwd)"
    PREFIX="$CONDA_PREFIX"
    SRC_DIR="$ROOT_DIR/coastal_models/schism/repo/schism"
    BUILD_DIR="$ROOT_DIR/coastal_models/schism/_build_hpc"
    NPROC=$(nproc 2>/dev/null || echo 8)

    echo "=== 1. Building SCHISM (pschism + combine_hotstart7) ==="
    mkdir -p "$BUILD_DIR"

    cmake -S "$SRC_DIR/src" -B "$BUILD_DIR" \
        -DCMAKE_INSTALL_PREFIX="$PREFIX" \
        -DCMAKE_Fortran_COMPILER=mpiifx \
        -DCMAKE_C_COMPILER=mpiicx \
        -DCMAKE_CXX_COMPILER=mpiicpx \
        -DCMAKE_BUILD_TYPE=Release \
	-DCMAKE_Fortran_FLAGS="-O2 -no-ansi-alias" \
	-DCMAKE_Fortran_FLAGS_RELEASE="-O2 -no-ansi-alias" \
        -DNO_PARMETIS=ON \
        -DTVD_LIM=VL \
        -DBLD_STANDALONE=ON \
        -DBUILD_TOOLS=ON \
        -DOLDIO=OFF \
        -DNetCDF_FORTRAN_DIR="$NETCDF_FORTRAN_ROOT" \
        -DNetCDF_C_DIR="$NETCDF_C_ROOT"

    echo "Compiling pschism..."
    cmake --build "$BUILD_DIR" --target pschism -j"$NPROC"

    echo "Compiling combine_hotstart7..."
    cmake --build "$BUILD_DIR" --target combine_hotstart7 -j"$NPROC"

