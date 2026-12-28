from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xarray as xr
import yaml

from coastal_calibration.data.coops_api import COOPSAPIClient, query_coops_byids
from coastal_calibration.plotting import plot_station_comparison


def _load_config_paths_and_sim(yaml_path: Path) -> tuple[Path, datetime, float]:
    """Extract work_dir, start_date, and duration_hours from a coastal-calibration YAML."""
    try:
        from coastal_calibration.config import CoastalCalibConfig

        cfg = CoastalCalibConfig.from_yaml(yaml_path)
        return (
            Path(cfg.paths.work_dir),
            cfg.simulation.start_date,
            float(cfg.simulation.duration_hours),
        )
    except Exception:
        with yaml_path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        work_dir = Path(raw["paths"]["work_dir"])
        start_val = raw["simulation"]["start_date"]
        start_dt = (
            start_val
            if isinstance(start_val, datetime)
            else datetime.fromisoformat(str(start_val))
        )
        duration_hours = float(raw["simulation"]["duration_hours"])
        return work_dir, start_dt, duration_hours

