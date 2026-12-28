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
