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
