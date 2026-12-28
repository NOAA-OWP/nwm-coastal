#!/usr/bin/env bash

# Ursa environment installation

module load intel-oneapi-compilers/2025.2.1
module load intel-oneapi-mpi/2021.16.1
module load netcdf-fortran
module load cmake
module load wgrib2/3.1.3_wmo

export WGRIB2=$(which wgrib2 2>/dev/null || echo "wgrib2")

export FC=mpiifx
export MPIFC=mpiifx
export CXX=mpicxx
export MPICXX=mpicxx
export CC=mpiicx
export MPICC=mpiicx

export ESMF_DIR=/scratch3/NCEPDEV/ohd/Jason.Ducker/esmf/lib/libO/Linux.intel.64.intelmpi.default
export ESMFMKFILE="${ESMF_DIR}/esmf.mk"
export ESMF_ROOT="${ESMF_DIR}"

export ESMPY_DIR=/scratch3/NCEPDEV/ohd/Jason.Ducker/esmf/src/addon/esmpy

export NETCDF="${NETCDF_FORTRAN_ROOT}"
export NETCDF_DIR="${NETCDF_FORTRAN_ROOT}"
export NetCDF_ROOT="${NETCDF_FORTRAN_ROOT}"
export NETCDF_INCDIR="${NETCDF_FORTRAN_ROOT}/include"
export NETCDF_LIBDIR="${NETCDF_FORTRAN_ROOT}/lib"

export CMAKE_PREFIX_PATH="${NETCDF_FORTRAN_ROOT}:${NETCDF_C_ROOT}:${ESMF_ROOT:-}:${CMAKE_PREFIX_PATH:-}"
export PATH="${NETCDF_FORTRAN_ROOT}/bin:${NETCDF_C_ROOT}/bin:${PATH}"
export LD_LIBRARY_PATH="${NETCDF_FORTRAN_ROOT}/lib:${NETCDF_C_ROOT}/lib:${ESMF_ROOT:-}/lib:${LD_LIBRARY_PATH:-}"
export CPATH="${NETCDF_FORTRAN_ROOT}/include:${NETCDF_C_ROOT}/include:${ESMF_ROOT:-}/include:${CPATH:-}"
export LIBRARY_PATH="${NETCDF_FORTRAN_ROOT}/lib:${NETCDF_C_ROOT}/lib:${ESMF_ROOT:-}/lib:${LIBRARY_PATH:-}"
