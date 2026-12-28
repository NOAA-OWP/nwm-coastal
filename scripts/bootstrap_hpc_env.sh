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

# 5. Build netCDF4 against Spack NetCDF using mpi4py includes for Cython parallel support
if ! python -c "import netCDF4" >/dev/null 2>&1 || [ ! -f "$CONDA_PREFIX/.netcdf4_configured_v3" ]; then
    echo "[pixi:hpc] Installing netCDF4 Python bindings against Spack NetCDF and cluster MPI..."
    SPACK_HDF5=$(dirname "$(dirname "$(find /apps/spack-2024-12/linux-rocky9-x86_64/oneapi-2025.2.1/ -name "libhdf5.so" 2>/dev/null | head -n 1)")")
    MPI4PY_INC=$(python -c "import mpi4py; print(mpi4py.get_include())")

    PATH="$NETCDF_C_ROOT/bin:$PATH" \
    NETCDF4_DIR="$NETCDF_C_ROOT" \
    HDF5_DIR="$SPACK_HDF5" \
    CFLAGS="-I$MPI4PY_INC -I$I_MPI_ROOT/include" \
    LDFLAGS="-L$I_MPI_ROOT/lib -L$I_MPI_ROOT/lib/release -Wl,-rpath,$I_MPI_ROOT/lib" \
    python -m pip install --no-binary=netCDF4 --force-reinstall --no-build-isolation --no-cache-dir netCDF4

    touch "$CONDA_PREFIX/.netcdf4_configured_v3"
fi

# 6. Build/Install custom cluster ESMF Python bindings and patch version guard
if ! python -c "import esmpy" >/dev/null 2>&1 || [ ! -f "$CONDA_PREFIX/.esmpy_configured_v10" ]; then
    echo "[pixi:hpc] Installing custom cluster ESMF Python bindings from ${ESMPY_DIR:-}..."
    if [ -d "${ESMPY_DIR:-}" ]; then
        (cd "$ESMPY_DIR" && ESMFMKFILE="$ESMFMKFILE" python -m pip install --no-deps --no-build-isolation --force-reinstall --no-cache-dir .)
        python -c '
import site, pathlib
for sp in site.getsitepackages():
    f = pathlib.Path(sp) / "esmpy" / "interface" / "loadESMF_helpers.py"
    if f.exists():
        txt = f.read_text()
        if "def _check_version(esmfversion, esmpyversion):\n    return" not in txt:
            txt = txt.replace("def _check_version(esmfversion, esmpyversion):", "def _check_version(esmfversion, esmpyversion):\n    return")
            f.write_text(txt)
'
        touch "$CONDA_PREFIX/.esmpy_configured_v10"
    else
        echo "[pixi:hpc] ERROR: ESMPY_DIR is not set or not found!"
        exit 1
    fi
fi

# 7. Slurm PMI discovery (only active inside Slurm jobs)
if [ -n "${SLURM_JOB_ID:-}" ]; then
    for pmi in /usr/lib64/slurm/libpmi2.so /usr/lib64/libpmi2.so /usr/lib64/pmix/lib/libpmix.so; do
        if [ -f "$pmi" ]; then
            export I_MPI_PMI_LIBRARY="$pmi"
            break
        fi
    done
fi

export I_MPI_FABRICS="${I_MPI_FABRICS:-shm:ofi}"

# 8. Execute target command
exec "$@"
