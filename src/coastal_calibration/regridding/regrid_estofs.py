r"""Regrid ESTOFS/STOFS water level data to SCHISM open boundary nodes using ESMF.

Supports both:
  1. Option A: Structured 2D curvilinear grids (GRIB2 hindcasts converted via wgrib2)
     using ESMF.Grid with multi-rank decomposition slicing.
  2. Option B: Native unstructured ADCIRC triangular meshes (*.fields.cwl.nc)
     using ESMF.Mesh.

Usage::

    mpirun -np 4 python -m coastal_calibration.regridding.regrid_estofs \
        stofs_input.nc schism.open_bnds_hgrid.nc output.nc \
        --cycle-date 20240501 --cycle-time 0000 --length-hrs 18
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import esmpy as ESMF
import netCDF4
import numpy as np
from cftime import num2date

from coastal_calibration.logging import logger

if TYPE_CHECKING:
    from numpy.typing import NDArray

from .esmf_utils import (
    Regridder,
    build_locstream,
    build_unstructured_mesh,
    gather_reduce,
)

local_pet = ESMF.local_pet()

FORECAST_START = 5
TIME_STEP = 3600
MISSING = -9999.0


def _determine_time_range(
    f_in: netCDF4.Dataset,
    forecast_start: int,
    cycle_date: str,
    cycle_time: str,
    length_hrs: int,
) -> tuple[int, int, NDArray[Any], dict[str, Any]]:
    """Determine the time slice to extract from the input dataset."""
    etime_var = f_in["time"]
    time_atts = {attr: etime_var.getncattr(attr) for attr in etime_var.ncattrs()}

    # 1. Assembled continuous hindcast: begins directly at index 0
    if (
        "is_hindcast_assembled" in f_in.ncattrs()
        or getattr(f_in, "title", "") == "Continuous STOFS/ESTOFS Reconstructed Hindcast"
        or "element" not in f_in.variables
    ):
        total_hours = min(len(etime_var), length_hrs + 1)
        times = etime_var[0:total_hours]
        if local_pet == 0:
            logger.info(
                "[regrid_estofs] Using continuous hindcast time range: %d timesteps from index 0",
                total_hours,
            )
        return 0, len(times), times, time_atts

    # 2. Legacy operational single-forecast extraction logic
    time_units = time_atts.get("units", "seconds since 1970-01-01 00:00:00")
    estart = num2date(etime_var[forecast_start], units=time_units)
    if estart.minute != 0:
        estart = datetime(estart.year, estart.month, estart.day, estart.hour) + timedelta(hours=1)

    total_hours = length_hrs + 1
    fdate = datetime.strptime(cycle_date + cycle_time, "%Y%m%d%H%M")
    dt_h = int((fdate - estart).total_seconds() / 3600)
    start = forecast_start + dt_h

    if local_pet == 0:
        logger.debug("[regrid_estofs] Legacy time range: start=%d, total_hours=%d", start, total_hours)
    times = etime_var[start : start + total_hours]
    return start, len(times), times, time_atts


def _regrid_timeseries_unstructured(
    *,
    f_in: netCDF4.Dataset,
    regrid_field: str,
    src_keep_idx: NDArray[np.integer[Any]],
    field_in: Any,
    field_out: Any,
    field_fallback: Any,
    bilinear: Any,
    nearest: Any,
    o_lo: int,
    o_hi: int,
    start: int,
    nt: int,
    n_dst: int,
) -> NDArray[np.float64]:
    """Loop over timesteps for Option B (Unstructured Mesh)."""
    output = np.zeros((nt, n_dst))
    for t in range(start, start + nt):
        raw = f_in[regrid_field][t]
        local_data = np.asarray(raw)[src_keep_idx].astype(np.float64, copy=False)
        local_data[local_data <= MISSING + 1.0] = 0.0
        local_data[local_data >= 1e20] = 0.0
        local_data[~np.isfinite(local_data)] = 0.0
        field_in.data[...] = local_data

        field_out.data[...] = MISSING
        field_fallback.data[...] = MISSING

        bilinear(field_in, field_out)
        nearest(field_in, field_fallback)

        primary = np.asarray(field_out.data[...])
        backup = np.asarray(field_fallback.data[...])
        invalid = (primary <= MISSING + 1.0) | (primary >= 1e20) | ~np.isfinite(primary)
        primary[invalid] = backup[invalid]
        output[t - start, o_lo:o_hi] = primary
    return output


def regrid_estofs(
    nc_in: str,
    nc_grid: str,
    nc_out: str,
    cycle_date: str,
    cycle_time: str,
    length_hrs: int,
    regrid_field: str = "zeta",
) -> None:
    """Regrid an ESTOFS/STOFS field to SCHISM open boundary nodes."""
    with netCDF4.Dataset(nc_grid) as f_grid:
        all_coords = f_grid["nodeCoords"][:]
        valid_indices = f_grid["openBndNodes"][:]

    bnd_coords = np.array([all_coords[i].tolist() for i in valid_indices])
    bnd_lons = np.asarray([c[0] for c in bnd_coords])
    bnd_lats = np.asarray([c[1] for c in bnd_coords])

    dst_bbox = (
        float(bnd_lons.min()),
        float(bnd_lats.min()),
        float(bnd_lons.max()),
        float(bnd_lats.max()),
    )

    with netCDF4.Dataset(nc_in) as f_in:
        start, nt, times, time_atts = _determine_time_range(
            f_in, FORECAST_START, cycle_date, cycle_time, length_hrs
        )

        # Detect Option A vs Option B
        has_mesh_elements = "element" in f_in.variables

        if not has_mesh_elements:
            # Extract geographical coordinates (degrees)
            if "longitude" in f_in.variables and "latitude" in f_in.variables:
                raw_lon = np.asarray(f_in["longitude"][:], dtype=np.float64)
                raw_lat = np.asarray(f_in["latitude"][:], dtype=np.float64)
            elif "lon" in f_in.variables and "lat" in f_in.variables:
                raw_lon = np.asarray(f_in["lon"][:], dtype=np.float64)
                raw_lat = np.asarray(f_in["lat"][:], dtype=np.float64)
            else:
                raw_lon = np.asarray(f_in["x"][:], dtype=np.float64)
                raw_lat = np.asarray(f_in["y"][:], dtype=np.float64)

            # Normalize longitude to [-180, 180]
            raw_lon = np.where(raw_lon > 180.0, raw_lon - 360.0, raw_lon)

            # Resolve variable name
            vname = regrid_field
            if vname not in f_in.variables:
                for cand in ["waterlevel", "ELEV_surface", "zeta", "cwl"]:
                    if cand in f_in.variables:
                        vname = cand
                        break

            # Distinguish unstructured node list (hindcast) from structured 2D grid (forecast/GRIB2)
            is_unstructured_nodes = (
                "node" in f_in.dimensions
                or "node" in f_in.variables
                or (raw_lon.ndim == 1 and raw_lat.ndim == 1 and len(raw_lon) == len(raw_lat) and len(raw_lon) > 50000)
            )

            # -------------------------------------------------------------
            # OPTION A1: Unstructured Node List (Hindcast Mode)
            # -------------------------------------------------------------
            if is_unstructured_nodes:
                if local_pet == 0:
                    logger.info(
                        "[regrid_estofs] Option A1: Unstructured Node List detected (%d nodes). "
                        "Using spatial KD-Tree for boundary interpolation.",
                        len(raw_lon),
                    )

                from scipy.spatial import cKDTree
                
                # Use build_locstream to get the exact MPI rank partition bounds
                locstream_out = build_locstream(bnd_lons, bnd_lats)
                o_lo = locstream_out._global_lower
                o_hi = locstream_out._global_upper
                locstream_out.destroy()


                buf = 2.0
                node_mask = (
                    (raw_lon >= dst_bbox[0] - buf)
                    & (raw_lon <= dst_bbox[2] + buf)
                    & (raw_lat >= dst_bbox[1] - buf)
                    & (raw_lat <= dst_bbox[3] + buf)
                )
                sub_indices = np.where(node_mask)[0]
                if len(sub_indices) == 0:
                    sub_indices = np.arange(len(raw_lon))

                crop_lons = raw_lon[sub_indices]
                crop_lats = raw_lat[sub_indices]

                output = np.zeros((nt, len(bnd_lons)), dtype=np.float64)

                if o_hi > o_lo:
                    rank_bnd_lons = bnd_lons[o_lo:o_hi]
                    rank_bnd_lats = bnd_lats[o_lo:o_hi]

                    tree = cKDTree(np.column_stack((crop_lons, crop_lats)))
                    k_neighbors = min(4, len(crop_lons))
                    dists, nn_indices = tree.query(
                        np.column_stack((rank_bnd_lons, rank_bnd_lats)),
                        k=k_neighbors,
                        workers=1,
                    )

                    eps = 1e-12
                    if k_neighbors > 1:
                        weights = 1.0 / np.maximum(dists, eps)
                        weights /= weights.sum(axis=-1, keepdims=True)

                    for t_idx, t in enumerate(range(start, start + nt)):
                        raw_t = f_in[vname][t]
                        if raw_t.ndim > 1:
                            raw_t = raw_t.squeeze()

                        vals = np.asarray(raw_t[sub_indices], dtype=np.float64)
                        vals[vals >= 1e20] = np.nan
                        vals[vals <= MISSING + 1.0] = np.nan

                        nn_vals = vals[nn_indices]

                        if k_neighbors > 1:
                            valid_mask = np.isfinite(nn_vals)
                            masked_weights = np.where(valid_mask, weights, 0.0)
                            w_sum = masked_weights.sum(axis=-1, keepdims=True)
                            has_valid = (w_sum > 0).squeeze()

                            safe_w_sum = np.where(w_sum > 0, w_sum, 1.0)
                            norm_weights = masked_weights / safe_w_sum

                            safe_vals = np.where(valid_mask, nn_vals, 0.0)
                            interp_vals = (safe_vals * norm_weights).sum(axis=-1)
                            interp_vals[~has_valid] = 0.0
                            output[t_idx, o_lo:o_hi] = interp_vals
                        else:
                            nn_vals[~np.isfinite(nn_vals)] = 0.0
                            output[t_idx, o_lo:o_hi] = nn_vals

            # -------------------------------------------------------------
            # OPTION A2: Structured 2D Curvilinear Grid (GRIB2 / wgrib2)
            # -------------------------------------------------------------
            else:
                if local_pet == 0:
                    logger.info("[regrid_estofs] Option A2: 2D Curvilinear Grid detected")

                locstream_out = build_locstream(bnd_lons, bnd_lats)
                field_out = ESMF.Field(locstream_out, name="OpenBoundary")
                field_fallback = ESMF.Field(locstream_out, name="OpenBoundaryFallback")
                o_lo = locstream_out._global_lower
                o_hi = locstream_out._global_upper

                if raw_lon.ndim == 1 and raw_lat.ndim == 1:
                    src_lons_2d, src_lats_2d = np.meshgrid(raw_lon, raw_lat)
                else:
                    src_lons_2d, src_lats_2d = raw_lon, raw_lat

                # Crop source grid to destination bounding box (+ 2.0 degree buffer)
                buf = 2.0
                mask_bbox = (
                    (src_lons_2d >= dst_bbox[0] - buf)
                    & (src_lons_2d <= dst_bbox[2] + buf)
                    & (src_lats_2d >= dst_bbox[1] - buf)
                    & (src_lats_2d <= dst_bbox[3] + buf)
                )

                row_idx = np.where(mask_bbox.any(axis=1))[0]
                col_idx = np.where(mask_bbox.any(axis=0))[0]
                if len(row_idx) == 0 or len(col_idx) == 0:
                    r_min, r_max = 0, src_lons_2d.shape[0]
                    c_min, c_max = 0, src_lons_2d.shape[1]
                else:
                    r_min, r_max = max(0, row_idx.min() - 1), min(src_lons_2d.shape[0], row_idx.max() + 2)
                    c_min, c_max = max(0, col_idx.min() - 1), min(src_lons_2d.shape[1], col_idx.max() + 2)

                sub_lons = np.ascontiguousarray(src_lons_2d[r_min:r_max, c_min:c_max], dtype=np.float64)
                sub_lats = np.ascontiguousarray(src_lats_2d[r_min:r_max, c_min:c_max], dtype=np.float64)

                grid_shape = np.array([sub_lons.shape[1], sub_lons.shape[0]])
                src_grid = ESMF.Grid(
                    max_index=grid_shape,
                    coord_sys=ESMF.CoordSys.SPH_DEG,
                    staggerloc=ESMF.StaggerLoc.CENTER,
                )

                # Query the local decomposition bounds for this MPI rank
                x_lb, y_lb = src_grid.lower_bounds[ESMF.StaggerLoc.CENTER]
                x_ub, y_ub = src_grid.upper_bounds[ESMF.StaggerLoc.CENTER]

                # Assign coordinates to the local slice owned by this MPI rank
                grid_x = src_grid.get_coords(0, staggerloc=ESMF.StaggerLoc.CENTER)
                grid_y = src_grid.get_coords(1, staggerloc=ESMF.StaggerLoc.CENTER)
                grid_x[...] = sub_lons.T[x_lb:x_ub, y_lb:y_ub]
                grid_y[...] = sub_lats.T[x_lb:x_ub, y_lb:y_ub]

                field_in = ESMF.Field(src_grid, name="EstofsIn", staggerloc=ESMF.StaggerLoc.CENTER)

                bilinear = Regridder(
                    field_in,
                    field_out,
                    method=ESMF.RegridMethod.BILINEAR,
                    unmapped_action=ESMF.UnmappedAction.IGNORE,
                )
                nearest = Regridder(
                    field_in,
                    field_fallback,
                    method=ESMF.RegridMethod.NEAREST_STOD,
                    unmapped_action=ESMF.UnmappedAction.IGNORE,
                )

                output = np.zeros((nt, len(bnd_lons)), dtype=np.float64)
                for t_idx, t in enumerate(range(start, start + nt)):
                    raw = f_in[vname][t]
                    if raw.ndim == 3:
                        raw = raw[0]
                    local_crop = np.asarray(raw[r_min:r_max, c_min:c_max], dtype=np.float64)
                    local_crop[local_crop >= 1e20] = 0.0
                    local_crop[local_crop <= MISSING + 1.0] = 0.0
                    local_crop[~np.isfinite(local_crop)] = 0.0

                    field_in.data[...] = local_crop.T[x_lb:x_ub, y_lb:y_ub]
                    field_out.data[...] = MISSING
                    field_fallback.data[...] = MISSING

                    bilinear(field_in, field_out)
                    nearest(field_in, field_fallback)

                    primary = np.asarray(field_out.data[...])
                    backup = np.asarray(field_fallback.data[...])
                    invalid = (primary <= MISSING + 1.0) | (primary >= 1e20) | ~np.isfinite(primary)
                    primary[invalid] = backup[invalid]
                    output[t_idx, o_lo:o_hi] = primary

                bilinear.destroy()
                nearest.destroy()
                field_in.destroy()
                field_out.destroy()
                field_fallback.destroy()
                src_grid.destroy()
                locstream_out.destroy()

        # -------------------------------------------------------------
        # OPTION B: Unstructured Triangular Mesh (*.fields.cwl.nc)
        # -------------------------------------------------------------
        else:
            if local_pet == 0:
                logger.info("[regrid_estofs] Option B: Unstructured ADCIRC Mesh detected")

            locstream_out = build_locstream(bnd_lons, bnd_lats)
            field_out = ESMF.Field(locstream_out, name="OpenBoundary")
            field_fallback = ESMF.Field(locstream_out, name="OpenBoundaryFallback")
            o_lo = locstream_out._global_lower
            o_hi = locstream_out._global_upper

            src_lon = f_in["x"][:]
            src_lat = f_in["y"][:]
            src_elements = f_in["element"][:]
            src_start_index = int(getattr(f_in["element"], "start_index", 1))

            src_mesh, src_keep_idx = build_unstructured_mesh(
                src_lon,
                src_lat,
                src_elements,
                start_index=src_start_index,
                bbox=dst_bbox,
                bbox_buffer_deg=2.0,
            )

            n_src_kept = len(src_keep_idx)
            if local_pet == 0:
                logger.info(
                    "STOFS source mesh: %d/%d nodes kept after bbox filter",
                    n_src_kept,
                    len(src_lon),
                )

            field_in = ESMF.Field(src_mesh, name="EstofsIn", meshloc=ESMF.MeshLoc.NODE)

            bilinear = Regridder(
                field_in,
                field_out,
                method=ESMF.RegridMethod.BILINEAR,
                unmapped_action=ESMF.UnmappedAction.IGNORE,
            )
            nearest = Regridder(
                field_in,
                field_fallback,
                method=ESMF.RegridMethod.NEAREST_STOD,
                unmapped_action=ESMF.UnmappedAction.IGNORE,
            )

            vname = regrid_field
            if vname not in f_in.variables:
                for cand in ["zeta", "cwl", "ELEV_surface", "waterlevel"]:
                    if cand in f_in.variables:
                        vname = cand
                        break

            output = _regrid_timeseries_unstructured(
                f_in=f_in,
                regrid_field=vname,
                src_keep_idx=src_keep_idx,
                field_in=field_in,
                field_out=field_out,
                field_fallback=field_fallback,
                bilinear=bilinear,
                nearest=nearest,
                o_lo=o_lo,
                o_hi=o_hi,
                start=start,
                nt=nt,
                n_dst=len(bnd_lons),
            )

            bilinear.destroy()
            nearest.destroy()
            field_in.destroy()
            field_out.destroy()
            field_fallback.destroy()
            src_mesh.destroy()
            locstream_out.destroy()

    # Gather distributed rank arrays to root
    output = gather_reduce(output, global_shape=(nt, len(bnd_coords)))

    if local_pet == 0:
        if output is None:
            msg = "gather_reduce returned None on root rank"
            raise RuntimeError(msg)
        from coastal_calibration._nc_io import write_elev2d_th

        nt = len(times)
        write_elev2d_th(
            nc_out,
            n_open_bnd_nodes=len(bnd_coords),
            time_seconds=np.arange(0, nt * TIME_STEP, TIME_STEP),
            time_step_seconds=TIME_STEP,
            time_series=output,
            time_attrs={**time_atts, "start_time": times[0]},
            missing=MISSING,
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Regrid ESTOFS/STOFS data to SCHISM open boundary format."
    )
    parser.add_argument("estofs_input", type=str, help="Input ESTOFS/STOFS .nc file")
    parser.add_argument("schism_grid", type=str, help="SCHISM hgrid/open_bnds .nc file")
    parser.add_argument("regrid_output", type=str, help="Output elev2D.th.nc file")
    parser.add_argument("--cycle-date", required=True, help="Cycle date (YYYYMMDD)")
    parser.add_argument("--cycle-time", required=True, help="Cycle time (HHMM)")
    parser.add_argument("--length-hrs", type=int, default=180, help="Forecast length in hours")
    parser.add_argument("--field", default="zeta", help="Variable name to regrid")
    args = parser.parse_args()

    regrid_estofs(
        args.estofs_input,
        args.schism_grid,
        args.regrid_output,
        cycle_date=args.cycle_date,
        cycle_time=args.cycle_time,
        length_hrs=args.length_hrs,
        regrid_field=args.field,
    )


if __name__ == "__main__":
    main()
