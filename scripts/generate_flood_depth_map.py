from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import reproject
import yaml

from coastal_calibration.sfincs.floodmap import create_flood_depth_map


def _resolve_floodmap_inputs(
    yaml_path: Path,
    model_root_override: Path | None = None,
    dem_path_override: Path | None = None,
    require_dem: bool = True,
) -> tuple[Path, Path | None]:
    """Resolve (model_root, dem_path) from a SFINCS YAML config with optional CLI overrides."""
    work_dir: Path | None = None
    dem_path: Path | None = None

    try:
        from coastal_calibration.config import CoastalCalibConfig

        cfg = CoastalCalibConfig.from_yaml(yaml_path)
        work_dir = Path(cfg.paths.work_dir)
        raw_dem = getattr(cfg.model_config, "floodmap_dem", None)
        if raw_dem is not None:
            dem_path = Path(raw_dem)
    except Exception:
        with yaml_path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        if "paths" in raw and "work_dir" in raw["paths"]:
            work_dir = Path(raw["paths"]["work_dir"])
        raw_dem = raw.get("model_config", {}).get("floodmap_dem")
        if raw_dem is not None:
            dem_path = Path(raw_dem)

    if model_root_override is not None:
        model_root = model_root_override
    elif work_dir is not None:
        candidate = work_dir / "sfincs_model"
        model_root = candidate if candidate.exists() else work_dir
    else:
        raise ValueError(
            f"Could not resolve paths.work_dir from {yaml_path}; pass --model-root explicitly."
        )

    if dem_path_override is not None:
        dem_path = dem_path_override

    if not model_root.exists():
        raise FileNotFoundError(f"SFINCS model_root does not exist: {model_root}")

    if dem_path is None or not dem_path.exists():
        if require_dem:
            if dem_path is None:
                raise ValueError(
                    f"model_config.floodmap_dem is not set in {yaml_path}; pass --dem-path explicitly."
                )
            raise FileNotFoundError(f"Floodmap DEM does not exist: {dem_path}")
        return model_root.resolve(), None

    return model_root.resolve(), dem_path.resolve()


def _read_flood_and_aligned_dem(
    floodmap_tif: Path,
    dem_path: Path | None,
    max_dim: int = 2400,
) -> tuple[np.ndarray, np.ndarray | None, list[float], str]:
    """Read floodmap at preview resolution and reproject only the matching DEM window onto it."""
    with rasterio.open(floodmap_tif) as src:
        scale = min(1.0, max_dim / max(src.width, src.height))
        out_h = max(1, int(round(src.height * scale)))
        out_w = max(1, int(round(src.width * scale)))

        hmax = src.read(
            1,
            out_shape=(out_h, out_w),
            resampling=Resampling.nearest,
        ).astype(np.float32)

        # Mask declared nodata AND any sentinel fill values (e.g., 9999 / -9999)
        if src.nodata is not None:
            hmax = np.where(np.isclose(hmax, src.nodata), np.nan, hmax)
        hmax = np.where((hmax < -50.0) | (hmax > 100.0), np.nan, hmax)

        dst_transform = src.transform * src.transform.scale(
            src.width / out_w, src.height / out_h
        )
        dst_crs = src.crs
        b = src.bounds
        extent = [b.left, b.right, b.bottom, b.top]
        crs_str = dst_crs.to_string() if dst_crs else "Projected CRS"

    dem_aligned: np.ndarray | None = None
    if dem_path is not None and dem_path.exists():
        dem_aligned = np.full((out_h, out_w), np.nan, dtype=np.float32)
        with rasterio.open(dem_path) as dem_src:
            reproject(
                source=rasterio.band(dem_src, 1),
                destination=dem_aligned,
                src_transform=dem_src.transform,
                src_crs=dem_src.crs,
                src_nodata=dem_src.nodata,
                dst_transform=dst_transform,
                dst_crs=dst_crs,
                dst_nodata=np.nan,
                resampling=Resampling.bilinear,
            )
        dem_aligned = np.where(
            (dem_aligned < -11000.0) | (dem_aligned > 9000.0), np.nan, dem_aligned
        )

    return hmax, dem_aligned, extent, crs_str


def render_floodmap_png(
    floodmap_tif: Path,
    png_path: Path,
    dem_path: Path | None = None,
    *,
    hmin: float = 0.05,
    vmax: float = 3.5,
    overland_only: bool = True,
    title: str | None = None,
    dpi: int = 300,
    max_dim: int = 2400,
) -> Path:
    """Render a topobathy DEM + inundation depth PNG snapshot."""
    hmax, dem, extent, crs_str = _read_flood_and_aligned_dem(
        floodmap_tif, dem_path, max_dim=max_dim
    )

    fig, ax = plt.subplots(figsize=(12, 8.5), dpi=dpi)
    ax.set_facecolor("#D9E2EC")

    if dem is not None:
        # 1. Topobathy base layer showing channels, bays, barrier islands, and levees
        dem_norm = mcolors.TwoSlopeNorm(vmin=-15.0, vcenter=0.0, vmax=12.0)
        dem_cmap = plt.get_cmap("gist_earth")
        ax.imshow(
            dem,
            extent=extent,
            origin="upper",
            cmap=dem_cmap,
            norm=dem_norm,
            interpolation="bilinear",
            zorder=1,
        )

        # 2. Subtle hillshade overlay to crisp up levees, ridges, and channel banks
        dy, dx = np.gradient(np.nan_to_num(dem, nan=0.0))
        slope = np.pi / 2.0 - np.arctan(np.hypot(dx, dy) * 0.25)
        aspect = np.arctan2(-dx, dy)
        shade = np.sin(np.pi / 4.0) * np.sin(slope) + np.cos(np.pi / 4.0) * np.cos(
            slope
        ) * np.cos((315.0 * np.pi / 180.0 - np.pi / 2.0) - aspect)
        ax.imshow(
            np.clip((shade + 1.0) / 2.0, 0.0, 1.0),
            extent=extent,
            origin="upper",
            cmap="gray",
            alpha=0.22,
            interpolation="bilinear",
            zorder=2,
        )

        # Mask permanent open water (DEM < 0) if overland_only=True so channels remain visible
        if overland_only:
            wet_mask = ~np.isfinite(hmax) | (hmax < hmin) | (dem < 0.0)
        else:
            wet_mask = ~np.isfinite(hmax) | (hmax < hmin)
    else:
        wet_mask = ~np.isfinite(hmax) | (hmax < hmin)

    wet = np.ma.masked_where(wet_mask, hmax)

    flood_cmap = plt.get_cmap("turbo").copy()
    norm = mcolors.Normalize(vmin=hmin, vmax=vmax)

    im = ax.imshow(
        wet,
        extent=extent,
        origin="upper",
        cmap=flood_cmap,
        norm=norm,
        alpha=0.82,
        interpolation="nearest",
        zorder=3,
    )

    cbar = fig.colorbar(im, ax=ax, fraction=0.032, pad=0.02, extend="max")
    label = (
        "Overland Maximum Inundation Depth (m, DEM ≥ 0)"
        if (dem is not None and overland_only)
        else "Maximum Water Depth (m)"
    )
    cbar.set_label(label, fontsize=11, fontweight="bold")
    cbar.ax.tick_params(labelsize=10)

    # Tight zoom to valid flood/model extent rather than empty padding
    valid_y, valid_x = np.where(np.isfinite(hmax))
    if valid_y.size > 0 and valid_x.size > 0:
        dx_px = (extent[1] - extent[0]) / hmax.shape[1]
        dy_px = (extent[3] - extent[2]) / hmax.shape[0]
        x0 = extent[0] + max(0, valid_x.min() - 20) * dx_px
        x1 = extent[0] + min(hmax.shape[1], valid_x.max() + 20) * dx_px
        y1 = extent[3] - max(0, valid_y.min() - 20) * dy_px
        y0 = extent[3] - min(hmax.shape[0], valid_y.max() + 20) * dy_px
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
    else:
        ax.set_xlim(extent[0], extent[1])
        ax.set_ylim(extent[2], extent[3])

    ax.set_aspect("equal")
    ax.set_xlabel(f"Easting ({crs_str}, m)", fontsize=10)
    ax.set_ylabel(f"Northing ({crs_str}, m)", fontsize=10)
    ax.tick_params(labelsize=9)
    ax.grid(True, linestyle="--", linewidth=0.4, alpha=0.4, color="0.25", zorder=4)

    if title is None:
        run_label = floodmap_tif.parent.parent.name or floodmap_tif.stem
        title = f"SFINCS Maximum Inundation Depth — {run_label}"
    ax.set_title(title, fontsize=13, fontweight="bold", pad=10)

    png_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(png_path, dpi=dpi)
    plt.close(fig)
    return png_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate a SFINCS flood depth GeoTIFF and topobathy PNG snapshot."
    )
    parser.add_argument("--sfincs-config", type=Path, required=True)
    parser.add_argument("--model-root", type=Path, default=None)
    parser.add_argument("--dem-path", type=Path, default=None)
    parser.add_argument("--output-tif", type=Path, default=None)
    parser.add_argument("--output-png", type=Path, default=None)
    parser.add_argument("--hmin", type=float, default=0.05)
    parser.add_argument(
        "--vmax",
        type=float,
        default=3.5,
        help="Upper flood colorbar limit in m (default: 3.5).",
    )
    parser.add_argument(
        "--include-ocean",
        action="store_true",
        help="Also color offshore water depth (DEM < 0).",
    )
    parser.add_argument("--title", type=str, default=None)
    parser.add_argument("--plot-only", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    model_root, dem_path = _resolve_floodmap_inputs(
        args.sfincs_config,
        model_root_override=args.model_root,
        dem_path_override=args.dem_path,
        require_dem=not args.plot_only,
    )

    tif_path = (
        args.output_tif.resolve()
        if args.output_tif is not None
        else (model_root / "floodmap_hmax.tif")
    )
    png_path = (
        args.output_png.resolve()
        if args.output_png is not None
        else tif_path.with_suffix(".png")
    )

    if not args.plot_only:
        assert dem_path is not None
        tif_path = Path(
            create_flood_depth_map(
                model_root=str(model_root),
                dem_path=str(dem_path),
                output_path=str(tif_path),
                hmin=args.hmin,
            )
        )
        print(f"Flood depth GeoTIFF written to: {tif_path}")
    elif not tif_path.exists():
        raise FileNotFoundError(
            f"--plot-only specified, but GeoTIFF not found: {tif_path}"
        )

    rendered_png = render_floodmap_png(
        floodmap_tif=tif_path,
        png_path=png_path,
        dem_path=dem_path,
        hmin=args.hmin,
        vmax=args.vmax,
        overland_only=not args.include_ocean,
        title=args.title,
    )
    print(f"Flood depth PNG snapshot written to: {rendered_png}")


if __name__ == "__main__":
    main()
