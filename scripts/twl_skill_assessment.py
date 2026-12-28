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


def _parse_utc_timestamp(ts_str: str) -> pd.Timestamp:
    """Parse an ISO-8601 or 'YYYY-MM-DD HH:MM' string into a tz-naive UTC Timestamp."""
    ts = pd.Timestamp(ts_str)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts


def _normalize_index_utc_naive(df: pd.DataFrame) -> pd.DataFrame:
    """Ensure DataFrame DatetimeIndex is sorted and tz-naive UTC for consistent slicing."""
    df = df.copy()
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    df.index = idx
    return df.sort_index()


def _load_sfincs_series(sfincs_run_dir: Path) -> pd.DataFrame:
    """Read depth-snapped water surface elevation (point_zs) from sfincs_his.nc.

    Falls back to obs_water_level.parquet only if sfincs_his.nc is absent.
    """
    his_candidates = [
        sfincs_run_dir / "sfincs_model" / "sfincs_his.nc",
        sfincs_run_dir / "sfincs_his.nc",
    ]
    his_path = next((p for p in his_candidates if p.exists()), None)
    if his_path is not None:
        with xr.open_dataset(his_path) as his_ds:
            if "point_zs" not in his_ds:
                raise KeyError(
                    f"'point_zs' not found in {his_path}; vars={list(his_ds.data_vars)}"
                )
            raw_names = his_ds["station_name"].values
            cols = [
                (n.decode("utf-8") if isinstance(n, bytes) else str(n))
                .strip()
                .removeprefix("noaa_")
                for n in raw_names
            ]
            df = pd.DataFrame(
                his_ds["point_zs"].values,
                index=pd.to_datetime(his_ds["time"].values),
                columns=cols,
            )
        return _normalize_index_utc_naive(df)

    parquet_candidates = [
        sfincs_run_dir / "sfincs_model" / "obs_water_level.parquet",
        sfincs_run_dir / "obs_water_level.parquet",
    ]
    parquet_path = next((p for p in parquet_candidates if p.exists()), None)
    if parquet_path is None:
        raise FileNotFoundError(
            f"Missing SFINCS history or obs parquet in: {his_candidates + parquet_candidates}"
        )
    return _normalize_index_utc_naive(pd.read_parquet(parquet_path))


def _align_series_to_obs(
    model_series: pd.Series, obs_times: pd.DatetimeIndex
) -> np.ndarray:
    """Interpolate a model water-level series onto the NOAA CO-OPS observation timestamps."""
    s = model_series.dropna()
    if s.empty:
        return np.full(len(obs_times), np.nan, dtype=float)
    # Remove duplicate timestamps if present before reindexing/interpolating
    s = s[~s.index.duplicated(keep="first")]
    union_idx = s.index.union(obs_times).sort_values()
    aligned = s.reindex(union_idx).interpolate(method="time", limit_area="inside")
    return aligned.reindex(obs_times).to_numpy(dtype=float)


def compute_twl_metrics(
    obs: np.ndarray | pd.Series,
    sim: np.ndarray | pd.Series,
    time_index: pd.DatetimeIndex | None = None,
) -> dict[str, float]:
    """Compute standard coastal TWL skill metrics between observed and simulated series."""
    obs_arr = np.asarray(obs, dtype=float)
    sim_arr = np.asarray(sim, dtype=float)

    valid = np.isfinite(obs_arr) & np.isfinite(sim_arr)
    obs_v = obs_arr[valid]
    sim_v = sim_arr[valid]

    if obs_v.size < 3:
        return {
            "N": int(obs_v.size),
            "RMSE (m)": np.nan,
            "MAE (m)": np.nan,
            "Bias (m)": np.nan,
            "Peak Error (m)": np.nan,
            "Peak Lag (hr)": np.nan,
            "R": np.nan,
            "NSE": np.nan,
            "KGE": np.nan,
        }

    diff = sim_v - obs_v
    rmse = float(np.sqrt(np.mean(diff**2)))
    mae = float(np.mean(np.abs(diff)))
    bias = float(np.mean(diff))

    obs_peak_idx = int(np.argmax(obs_v))
    sim_peak_idx = int(np.argmax(sim_v))
    peak_err = float(sim_v[sim_peak_idx] - obs_v[obs_peak_idx])

    if time_index is not None:
        valid_times = pd.DatetimeIndex(time_index)[valid]
        peak_lag_hr = float(
            (valid_times[sim_peak_idx] - valid_times[obs_peak_idx]).total_seconds()
            / 3600.0
        )
    else:
        peak_lag_hr = np.nan

    r = (
        float(np.corrcoef(obs_v, sim_v)[0, 1])
        if np.std(obs_v) > 0 and np.std(sim_v) > 0
        else np.nan
    )
    denom = float(np.sum((obs_v - np.mean(obs_v)) ** 2))
    nse = float(1.0 - np.sum(diff**2) / denom) if denom > 0 else np.nan

    alpha = float(np.std(sim_v) / np.std(obs_v)) if np.std(obs_v) > 0 else np.nan
    beta = float(np.mean(sim_v) / np.mean(obs_v)) if np.mean(obs_v) != 0 else np.nan
    kge = (
        float(
            1.0 - np.sqrt((r - 1.0) ** 2 + (alpha - 1.0) ** 2 + (beta - 1.0) ** 2)
        )
        if np.isfinite(r) and np.isfinite(alpha) and np.isfinite(beta)
        else np.nan
    )

    return {
        "N": int(obs_v.size),
        "RMSE (m)": rmse,
        "MAE (m)": mae,
        "Bias (m)": bias,
        "Peak Error (m)": peak_err,
        "Peak Lag (hr)": peak_lag_hr,
        "R": r,
        "NSE": nse,
        "KGE": kge,
    }


def render_skill_table_figure(
    df: pd.DataFrame,
    out_path: Path,
    title: str = "Total Water Level Skill Comparison: SCHISM vs. SFINCS",
    dpi: int = 300,
) -> None:
    """Render a clean, poster-ready NOAA/OWP-styled comparison table PNG."""
    display_cols = [
        "Station ID",
        "Station Name",
        "Model",
        "RMSE (m)",
        "Bias (m)",
        "Peak Error (m)",
        "Peak Lag (hr)",
        "R",
        "NSE",
        "KGE",
    ]
    disp = df[display_cols].copy()

    def _fmt(val: float, signed: bool = False) -> str:
        if not np.isfinite(val):
            return "—"
        return f"{val:+.2f}" if signed else f"{val:.2f}"

    for col in ["RMSE (m)", "Bias (m)", "Peak Error (m)", "Peak Lag (hr)", "R", "NSE", "KGE"]:
        is_signed = col in {"Bias (m)", "Peak Error (m)", "Peak Lag (hr)"}
        disp[col] = disp[col].map(lambda v, s=is_signed: _fmt(float(v), signed=s))

    n_rows = len(disp)
    fig_h = max(2.4, 0.42 * (n_rows + 2.2))
    fig, ax = plt.subplots(figsize=(10.5, fig_h), dpi=dpi)
    ax.axis("off")
    fig.patch.set_facecolor("#FFFFFF")

    ax.set_title(
        title,
        fontsize=11.5,
        fontweight="bold",
        color="#003087",
        pad=10,
        loc="left",
    )

    table = ax.table(
        cellText=disp.values,
        colLabels=disp.columns,
        loc="center",
        cellLoc="center",
        colWidths=[0.10, 0.22, 0.09, 0.085, 0.085, 0.11, 0.10, 0.07, 0.07, 0.07],
    )
    table.auto_set_font_size(False)
    table.set_fontsize(8.3)
    table.scale(1.0, 1.45)

    for (row_idx, col_idx), cell in table.get_celld().items():
        cell.set_edgecolor("#CBD5E1")
        cell.set_linewidth(0.8)
        if row_idx == 0:
            cell.set_facecolor("#003087")
            cell.get_text().set_color("#FFFFFF")
            cell.get_text().set_weight("bold")
        else:
            is_summary = disp.iloc[row_idx - 1]["Station ID"] == "ALL"
            model_val = disp.iloc[row_idx - 1]["Model"]
            if is_summary:
                cell.set_facecolor("#DBEAFE" if model_val == "SCHISM" else "#CCFBF1")
                cell.get_text().set_weight("bold")
                cell.get_text().set_color("#0F172A")
            else:
                cell.set_facecolor("#F8FAFC" if row_idx % 2 == 1 else "#FFFFFF")
                cell.get_text().set_color("#1E293B")
            if col_idx == 2:
                cell.get_text().set_weight("bold")
                cell.get_text().set_color(
                    "#0369A1" if model_val == "SCHISM" else "#0F766E"
                )

    fig.tight_layout(pad=0.3)
    fig.savefig(out_path, dpi=dpi, bbox_inches="tight")
    plt.close(fig)


def build_skill_comparison_table(
    station_records: list[dict],
    out_dir: Path,
    event_label: str = "Total Water Level Skill Comparison: SCHISM vs. SFINCS",
    dpi: int = 300,
) -> pd.DataFrame:
    """Build and export comparative skill metrics (CSV, Markdown, and 300 DPI PNG)."""
    rows = []
    for rec in station_records:
        t_idx = rec.get("time")
        for model_key, model_label in [("schism", "SCHISM"), ("sfincs", "SFINCS")]:
            if model_key not in rec or rec[model_key] is None:
                continue
            m = compute_twl_metrics(rec["obs"], rec[model_key], time_index=t_idx)
            rows.append(
                {
                    "Station ID": str(rec["station_id"]),
                    "Station Name": str(rec.get("station_name", rec["station_id"])),
                    "Model": model_label,
                    **m,
                }
            )

    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError(
            "No valid SCHISM/SFINCS station records provided to build skill table."
        )

    metric_cols = [
        "RMSE (m)",
        "MAE (m)",
        "Bias (m)",
        "Peak Error (m)",
        "Peak Lag (hr)",
        "R",
        "NSE",
        "KGE",
    ]
    summary_rows = []
    for model_label in ["SCHISM", "SFINCS"]:
        sub = df[df["Model"] == model_label]
        if sub.empty:
            continue
        mean_vals = {col: float(sub[col].mean(skipna=True)) for col in metric_cols}
        summary_rows.append(
            {
                "Station ID": "ALL",
                "Station Name": "Domain Mean",
                "Model": model_label,
                "N": int(sub["N"].sum()),
                **mean_vals,
            }
        )
    df_full = pd.concat([df, pd.DataFrame(summary_rows)], ignore_index=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "twl_skill_summary.csv"
    md_path = out_dir / "twl_skill_summary.md"
    png_path = out_dir / "twl_skill_table.png"

    df_full.to_csv(csv_path, index=False, float_format="%.3f")
    headers = list(df_full.columns)
    md_lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for _, r in df_full.iterrows():
        cells = [
            f"{val:.3f}" if isinstance(val, float) and np.isfinite(val) else str(val)
            for val in r
        ]
        md_lines.append("| " + " | ".join(cells) + " |")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    render_skill_table_figure(df_full, png_path, title=event_label, dpi=dpi)

    print(f"Saved skill table CSV -> {csv_path}")
    print(f"Saved skill table MD  -> {md_path}")
    print(f"Saved skill table PNG -> {png_path}")
    return df_full


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot NOAA CO-OPS observations vs. SCHISM and SFINCS outputs."
    )
    parser.add_argument(
        "--schism-config",
        type=Path,
        required=True,
        help="Path to the SCHISM YAML configuration file (e.g., Ida_schism.yaml).",
    )
    parser.add_argument(
        "--sfincs-config",
        type=Path,
        required=True,
        help="Path to the SFINCS YAML configuration file (e.g., Ida_sfincs.yaml).",
    )
    parser.add_argument(
        "--skill-assessment-output-dir",
        type=Path,
        required=True,
        help="Directory where skill assessment comparison figures and tables will be saved.",
    )
    parser.add_argument(
        "--plot-start",
        type=str,
        default=None,
        help=(
            "Start of event window to plot in UTC (e.g., '2021-08-28 00:00' or "
            "'2021-08-28T00:00:00'). Defaults to simulation start_date (includes spin-up)."
        ),
    )
    parser.add_argument(
        "--plot-end",
        type=str,
        default=None,
        help=(
            "End of event window to plot in UTC (e.g., '2021-09-01 00:00' or "
            "'2021-09-01T00:00:00'). Defaults to simulation start_date + duration_hours."
        ),
    )
    parser.add_argument(
        "--event-label",
        type=str,
        default=None,
        help="Optional title label for the skill summary table figure.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    schism_run_dir, sim_start_dt, duration_hours = _load_config_paths_and_sim(
        args.schism_config
    )
    sfincs_run_dir, _, _ = _load_config_paths_and_sim(args.sfincs_config)
    skill_assessment_output_dir = args.skill_assessment_output_dir.resolve()

    sim_start_ts = _parse_utc_timestamp(sim_start_dt.isoformat())
    sim_end_ts = sim_start_ts + pd.Timedelta(hours=duration_hours)

    plot_start_ts = (
        _parse_utc_timestamp(args.plot_start) if args.plot_start else sim_start_ts
    )
    plot_end_ts = (
        _parse_utc_timestamp(args.plot_end) if args.plot_end else sim_end_ts
    )

    if plot_start_ts >= plot_end_ts:
        raise ValueError(
            f"--plot-start ({plot_start_ts}) must be earlier than --plot-end ({plot_end_ts})."
        )
    print(f"Event plot window (UTC): {plot_start_ts} -> {plot_end_ts}")

    schism_obs_parquet = schism_run_dir / "obs_water_level.parquet"
    if not schism_obs_parquet.exists():
        raise FileNotFoundError(f"Missing SCHISM obs parquet: {schism_obs_parquet}")

    schism_series = _normalize_index_utc_naive(pd.read_parquet(schism_obs_parquet))
    sfincs_series = _load_sfincs_series(sfincs_run_dir)
    print(f"SCHISM obs columns: {list(schism_series.columns)}")
    print(f"SFINCS obs columns: {list(sfincs_series.columns)}")

    # Slice both model output series to the requested event window (excluding spin-up).
    schism_series = schism_series.loc[plot_start_ts:plot_end_ts]
    sfincs_series = sfincs_series.loc[plot_start_ts:plot_end_ts]

    if schism_series.empty:
        raise RuntimeError(
            f"SCHISM output has no rows in [{plot_start_ts}, {plot_end_ts}]."
        )
    if sfincs_series.empty:
        raise RuntimeError(
            f"SFINCS output has no rows in [{plot_start_ts}, {plot_end_ts}]."
        )

    # Keep only the CO-OPS station IDs (numeric 7-digit codes).
    common_stations = sorted(set(schism_series.columns) & set(sfincs_series.columns))
    station_ids = [s for s in common_stations if s.isdigit() and len(s) == 7]
    if not station_ids:
        raise RuntimeError(
            "No NOAA CO-OPS station appears in both runs' outputs. "
            "Check that `add_noaa_gages` (SFINCS) and `include_noaa_gages` (SCHISM) "
            "both selected at least one gauge in the domain."
        )
    print(f"Comparison stations: {station_ids}")

    # Query CO-OPS observations strictly for the requested event window and convert to MSL.
    begin_date = plot_start_ts.strftime("%Y%m%d %H:%M")
    end_date = plot_end_ts.strftime("%Y%m%d %H:%M")

    obs_ds = query_coops_byids(
        station_ids,
        begin_date,
        end_date,
        product="water_level",
        datum="MLLW",
        units="metric",
        time_zone="gmt",
    )

    datums = COOPSAPIClient().get_datums(station_ids)
    datum_map = {d.station_id: d for d in datums}
    for sid in station_ids:
        d = datum_map.get(sid)
        if d is None:
            continue
        msl = d.get_datum_value("MSL")
        mllw = d.get_datum_value("MLLW")
        if msl is None or mllw is None:
            continue
        offset = msl - mllw
        if d.units == "feet":
            offset *= 0.3048
        obs_ds.water_level.loc[{"station": sid}] -= offset
    obs_ds.attrs["datum"] = "MSL"

    # Build (times, elevation[n_t, n_stations]) tuples in the column order of station_ids.
    schism_pair = (
        schism_series.index.to_numpy(),
        schism_series[station_ids].to_numpy(),
    )
    sfincs_pair = (
        sfincs_series.index.to_numpy(),
        sfincs_series[station_ids].to_numpy(),
    )

    skill_assessment_output_dir.mkdir(parents=True, exist_ok=True)
    combined_paths = plot_station_comparison(
        {"SCHISM": schism_pair, "SFINCS": sfincs_pair},
        station_ids,
        skill_assessment_output_dir,
        obs_ds=obs_ds,
    )
    print(
        f"Wrote {len(combined_paths)} comparison figure(s) to {skill_assessment_output_dir}"
    )

    # Align model outputs onto NOAA CO-OPS observation timestamps and build skill summary table.
    obs_time_coord = "time" if "time" in obs_ds.coords else "t"
    obs_times = pd.DatetimeIndex(pd.to_datetime(obs_ds[obs_time_coord].values))
    if obs_times.tz is not None:
        obs_times = obs_times.tz_convert("UTC").tz_localize(None)

    station_records = []
    for sid in station_ids:
        obs_vals = np.asarray(obs_ds["water_level"].sel(station=sid).to_numpy(), dtype=float)
        schism_aligned = _align_series_to_obs(schism_series[sid], obs_times)
        sfincs_aligned = _align_series_to_obs(sfincs_series[sid], obs_times)

        d_info = datum_map.get(sid)
        st_name = (
            getattr(d_info, "station_name", None)
            or getattr(d_info, "name", None)
            or f"Station {sid}"
        )
        station_records.append(
            {
                "station_id": sid,
                "station_name": st_name,
                "time": obs_times,
                "obs": obs_vals,
                "schism": schism_aligned,
                "sfincs": sfincs_aligned,
            }
        )

    event_title = args.event_label or (
        f"TWL Skill Comparison ({args.schism_config.stem}): SCHISM vs. SFINCS"
    )
    skill_df = build_skill_comparison_table(
        station_records,
        out_dir=skill_assessment_output_dir,
        event_label=event_title,
    )
    print("\n--- TWL Skill Summary ---")
    print(skill_df.to_string(index=False, float_format=lambda x: f"{x:.3f}"))


if __name__ == "__main__":
    main()
