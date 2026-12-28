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

    PSCHISM_BIN=$(find "$BUILD_DIR/bin" -name "pschism*" -type f | head -1)
    if [ -z "$PSCHISM_BIN" ]; then
        echo "ERROR: pschism binary not found in $BUILD_DIR/bin/"
        exit 1
    fi
    mkdir -p "$PREFIX/bin"
    cp -v "$PSCHISM_BIN" "$PREFIX/bin/pschism"
    chmod +x "$PREFIX/bin/pschism"

    cp -v "$BUILD_DIR/bin/combine_hotstart7" "$PREFIX/bin/"
    chmod +x "$PREFIX/bin/combine_hotstart7"

    echo "=== 2. Building combine_sink_source ==="
    COMBINE_SRC="$SRC_DIR/src/Utility/Pre-Processing/NWM/NWM_coupling/combine_sink_source.F90"
    if [ -f "$COMBINE_SRC" ]; then
        mpiifx -O2 -cpp -o "$PREFIX/bin/combine_sink_source" "$COMBINE_SRC"
        chmod +x "$PREFIX/bin/combine_sink_source"
    fi

    echo "=== 3. Building metis_prep ==="
    METIS_PREP_SRC="$SRC_DIR/src/Utility/Grid_Scripts/metis_prep.f90"
    if [ -f "$METIS_PREP_SRC" ]; then
        mpiifx -O2 -mcmodel=medium -o "$PREFIX/bin/metis_prep" "$METIS_PREP_SRC"
        chmod +x "$PREFIX/bin/metis_prep"
    fi

    echo "=== 4. Building gpmetis (METIS 5.1.0) ==="
    METIS_DIR="$SRC_DIR/src/metis-5.1.0"
    if [ -d "$METIS_DIR" ]; then
        cd "$METIS_DIR"
        make config prefix="$PREFIX" cc=mpiicx
        make -j"$NPROC"
        make install
        cd "$ROOT_DIR"
    fi

    echo "SCHISM build & install complete!"
'
