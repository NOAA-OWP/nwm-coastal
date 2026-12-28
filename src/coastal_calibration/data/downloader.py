"""Async data downloader for coastal model calibration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterator

import pandas as pd
from tiny_retriever import download

import subprocess
import xarray as xr

from coastal_calibration.config.schema import (
    BoundarySource,
    CoastalDomain,
    MeteoSource,
    PathConfig,
)
from coastal_calibration.logging import logger
from coastal_calibration.utils import to_naive_utc, utc_now
import requests
import numpy as np
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

def _hour_range(start: datetime, end: datetime) -> range:
    """Return a range of integer offsets for hours in ``[start, end)``."""
    return range(int((end - start).total_seconds()) // 3600)


HydroSource = Literal["nwm", "ngen"]
# Coastal boundary source label. ``harmonic`` means "predicted locally
# from a tidal atlas" (no remote download needed); ``stofs`` / ``glofs``
# are downloaded from NOAA. ``tpxo`` is accepted as the deprecated
# upstream alias for ``harmonic`` and normalized at the schema boundary.
CoastalSource = Literal["stofs", "harmonic", "glofs"]
Domain = Literal["conus", "hawaii", "prvi", "atlgulf", "pacific", "alaska"]
GLOFSModel = Literal["leofs", "loofs", "lsofs", "lmhofs"]

# Operational regional GRIB2 domain identifiers
STOFS_DOMAIN_GRIB_MAP: dict[str, str] = {
    "atlgulf": "conus.east",
    "atlantic": "conus.east",
    "conus.east": "conus.east",
    "pacific": "conus.west",
    "west": "conus.west",
    "conus.west": "conus.west",
    "hawaii": "hawaii",
    "prvi": "puertori",
    "puertori": "puertori",
    "puertorico": "puertori",
}

# Regional domain bounding boxes (lon_min, lon_max, lat_min, lat_max) in [-180, 180]
# Subsets the ~8.5M global ADCIRC nodes down to the regional area in hindcast mode
DOMAIN_BBOX: dict[str, tuple[float, float, float, float]] = {
    "atlgulf": (-100.0, -50.0, 5.0, 50.0),
    "pacific": (-135.0, -110.0, 20.0, 60.0),
    "hawaii": (-165.0, -150.0, 15.0, 26.0),
    "prvi": (-70.0, -60.0, 15.0, 22.0),
}

@dataclass
class DateRange:
    """Date range for a data source."""

    start: datetime
    end: datetime | None
    description: str

    def validate(self, start: datetime, end: datetime) -> str | None:
        """Validate that the requested period falls within the available range."""
        # Normalize to naive UTC so comparisons against the naive class
        # attributes are well-defined and DST-stable.
        start = to_naive_utc(start)
        end = to_naive_utc(end)
        end_str = self.end.strftime("%Y-%m-%d") if self.end else "present"
        if start < self.start:
            return (
                f"{self.description} data is available from "
                f"{self.start.strftime('%Y-%m-%d')} to {end_str}. "
                f"Requested start date {start.strftime('%Y-%m-%d')} is before "
                f"the earliest available date."
            )
        if self.end is not None and end > self.end:
            return (
                f"{self.description} data is available from "
                f"{self.start.strftime('%Y-%m-%d')} to {end_str}. "
                f"Requested end date {end.strftime('%Y-%m-%d')} is after "
                f"the latest available date."
            )
        # For operational sources (end=None means "present"), check that dates aren't in the future
        if self.end is None:
            today = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
            if start > today:
                return (
                    f"{self.description} data is available from "
                    f"{self.start.strftime('%Y-%m-%d')} to present. "
                    f"Requested start date {start.strftime('%Y-%m-%d')} is in the future."
                )
        return None


DATA_SOURCE_DATE_RANGES: dict[str, dict[str, DateRange]] = {
    "nwm_retro": {
        "conus": DateRange(
            start=datetime(1979, 2, 1),
            end=datetime(2023, 1, 31),
            description="NWM Retrospective 3.0 (CONUS)",
        ),
        "alaska": DateRange(
            start=datetime(1981, 1, 1),
            end=datetime(2019, 12, 31),
            description="NWM Retrospective 3.0 (Alaska)",
        ),
        "hawaii": DateRange(
            start=datetime(1994, 1, 2),
            end=datetime(2013, 12, 31),
            description="NWM Retrospective 3.0 (Hawaii)",
        ),
        "prvi": DateRange(
            start=datetime(2008, 1, 1),
            end=datetime(2023, 6, 30),
            description="NWM Retrospective 3.0 (PR)",
        ),
    },
    "nwm_ana": {
        "conus": DateRange(
            start=datetime(2018, 10, 1),
            end=None,
            description="NWM Analysis and Assimilation (CONUS)",
        ),
        "alaska": DateRange(
            start=datetime(2023, 10, 1),
            end=None,
            description="NWM Analysis and Assimilation (ALASKA)",
        ),
        "hawaii": DateRange(
            start=datetime(2021, 4, 21),
            end=None,
            description="NWM Analysis and Assimilation (HAWAII)",
        ),
        "prvi": DateRange(
            start=datetime(2023, 10, 1),
            end=None,
            description="NWM Analysis and Assimilation (PUERTORICO)",
        ),
    },
    "stofs": {
        "_default": DateRange(
            start=datetime(2020, 12, 30),
            end=None,
            description="STOFS (operational)",
        ),
    },
    "glofs": {
        "_default": DateRange(
            start=datetime(2005, 9, 30),
            end=None,
            description="GLOFS (Great Lakes)",
        ),
    },
}

# Domains that share CONUS data
_CONUS_DOMAINS = {"conus", "atlgulf", "pacific"}


def get_date_range(source: str, domain: str = "conus") -> DateRange | None:
    """Get the date range for a data source and domain.

    Parameters
    ----------
    source : str
        Data source name (e.g., ``nwm_retro``, ``nwm_ana``).
    domain : str
        Model domain (e.g., ``conus``, ``hawaii``, ``prvi``).
        Defaults to ``conus``.

    Returns
    -------
    DateRange or None
        The date range if found, otherwise None.
    """
    source_ranges = DATA_SOURCE_DATE_RANGES.get(source)
    if source_ranges is None:
        return None
    lookup = "conus" if domain in _CONUS_DOMAINS else domain
    return source_ranges.get(lookup) or source_ranges.get("_default")


def get_overlapping_range(
    meteo_source: str,
    coastal_source: str,
    domain: str,
) -> DateRange | None:
    """Get the overlapping date range between a meteo and coastal source.

    Parameters
    ----------
    meteo_source : str
        Meteorological data source (e.g., ``nwm_retro``, ``nwm_ana``).
    coastal_source : str
        Coastal boundary source (e.g., ``stofs``, ``harmonic``).
    domain : str
        Model domain (e.g., ``conus``, ``hawaii``, ``prvi``).

    Returns
    -------
    DateRange or None
        The overlapping range, or None if sources don't overlap or
        aren't found.
    """
    meteo_range = get_date_range(meteo_source, domain)
    if meteo_range is None:
        return None

    if coastal_source == "harmonic":
        return meteo_range

    coastal_range = get_date_range(coastal_source, domain)
    if coastal_range is None:
        return None

    overlap_start = max(meteo_range.start, coastal_range.start)
    overlap_end_meteo = meteo_range.end
    overlap_end_coastal = coastal_range.end

    if overlap_end_meteo is None and overlap_end_coastal is None:
        overlap_end = None
    elif overlap_end_meteo is None:
        overlap_end = overlap_end_coastal
    elif overlap_end_coastal is None:
        overlap_end = overlap_end_meteo
    else:
        overlap_end = min(overlap_end_meteo, overlap_end_coastal)

    if overlap_end is not None and overlap_start >= overlap_end:
        return None

    return DateRange(
        start=overlap_start,
        end=overlap_end,
        description=f"{meteo_range.description} + {coastal_range.description}",
    )


def get_default_sources(
    domain: CoastalDomain,
) -> tuple[MeteoSource, BoundarySource, datetime]:
    """Get default meteo source, boundary source, and start date for a domain.

    Picks source combinations that have overlapping date ranges,
    preferring ``nwm_retro`` + ``stofs`` when available, falling back
    to ``nwm_ana`` + ``stofs``.

    Parameters
    ----------
    domain : CoastalDomain
        Model domain: ``"prvi"``, ``"hawaii"``, ``"atlgulf"``,
        ``"pacific"``, or ``"alaska"``.

    Returns
    -------
    tuple of (MeteoSource, BoundarySource, datetime)
        ``(meteo_source, boundary_source, suggested_start_date)``.

    Raises
    ------
    ValueError
        If no valid source combination exists for the domain.
    """
    # Preferred combinations in priority order.
    # PRVI uses nwm_ana first because SCHISM currently fails with nwm_retro.
    if domain == "prvi":
        combos: list[tuple[MeteoSource, BoundarySource]] = [
            ("nwm_ana", "stofs"),
            ("nwm_ana", "harmonic"),
            ("nwm_retro", "stofs"),
            ("nwm_retro", "harmonic"),
        ]
    else:
        combos: list[tuple[MeteoSource, BoundarySource]] = [
            ("nwm_retro", "stofs"),
            ("nwm_ana", "stofs"),
            ("nwm_retro", "harmonic"),
            ("nwm_ana", "harmonic"),
        ]

    for meteo, coastal in combos:
        overlap = get_overlapping_range(meteo, coastal, domain)
        if overlap is not None:
            # Pick a start date near the beginning of the overlap
            return meteo, coastal, overlap.start
    msg = f"No valid meteo + boundary source combination found for domain '{domain}'"
    raise ValueError(msg)


@dataclass
class DownloadResult:
    """Result of a single download operation."""

    source: str
    total_files: int = 0
    successful: int = 0
    failed: int = 0
    file_paths: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        status = "OK" if not self.errors else "ERRORS"
        lines = [f"  {self.source}: {self.successful}/{self.total_files} files [{status}]"]
        lines.extend(f"    - {err}" for err in self.errors)
        return "\n".join(lines)


@dataclass
class DownloadResults:
    """Results of all download operations."""

    meteo: DownloadResult
    hydro: DownloadResult
    coastal: DownloadResult

    @property
    def has_errors(self) -> bool:
        """Return True if any download result contains errors."""
        return any(r.errors for r in self)

    def __iter__(self) -> Iterator[DownloadResult]:
        """Iterate over all download results."""
        return iter([self.meteo, self.hydro, self.coastal])

    def __str__(self) -> str:
        status = "ERRORS" if self.has_errors else "OK"
        lines: list[str] = [f"DownloadResults: {status}"]
        lines.extend(str(result) for result in self)
        return "\n".join(lines)


# Domain mappings for URL builders
_DOMAIN_MAP_RETRO = {
    "conus": "CONUS",
    "atlgulf": "CONUS",
    "pacific": "CONUS",
    "hawaii": "Hawaii",
    "prvi": "PR",
    "alaska": "Alaska",
}

_DOMAIN_MAP_ANA = {
    "conus": ("", "conus"),
    "atlgulf": ("", "conus"),
    "pacific": ("", "conus"),
    "hawaii": ("_hawaii", "hawaii"),
    "prvi": ("_puertorico", "puertorico"),
    "alaska": ("_alaska", "alaska"),
}

_GLOFS_MODEL_DIRS = {
    "leofs": "lake-erie-operational-forecast-system-leofs",
    "loofs": "lower-ohio-operational-forecast-system-loofs",
    "lsofs": "lake-st-clair-operational-forecast-system-lsofs",
    "lmhofs": "lake-michigan-huron-operational-forecast-system-lmhofs",
}

def _is_valid_netcdf(path: Path) -> bool:
    """Return True if *path* exists, is non-empty, and opens cleanly as NetCDF."""
    if not path.exists() or path.stat().st_size == 0:
        return False
    if path.suffix in {".nc", ".LDASIN_DOMAIN1", ".CHRTOUT_DOMAIN1"}:
        import netCDF4

        try:
            with netCDF4.Dataset(path, mode="r"):
                return True
        except Exception:
            return False
    return True

def _build_nwm_retro_forcing_urls(
    start: datetime,
    end: datetime,
    output_dir: Path,
    domain: str,
) -> tuple[list[str], list[Path]]:
    """Build URLs for NWM Retrospective forcing (LDASIN) files."""
    base_url = "https://noaa-nwm-retrospective-3-0-pds.s3.amazonaws.com"
    domain_str = _DOMAIN_MAP_RETRO.get(domain, "CONUS")

    urls: list[str] = []
    paths: list[Path] = []
    out_dir = output_dir / PathConfig.METEO_SUBDIR / "nwm_retro"

    for h in _hour_range(start, end):
        dt = start + timedelta(hours=h)
        year = dt.strftime("%Y")
        local_stamp = dt.strftime("%Y%m%d%H")
        remote_stamp = local_stamp + "00" if domain_str == "CONUS" else local_stamp

        url = f"{base_url}/{domain_str}/netcdf/FORCING/{year}/{remote_stamp}.LDASIN_DOMAIN1"
        urls.append(url)
        paths.append(out_dir / f"{local_stamp}.LDASIN_DOMAIN1")

    return urls, paths


def _build_nwm_ana_forcing_urls(
    start: datetime,
    end: datetime,
    output_dir: Path,
    domain: str,
) -> tuple[list[str], list[Path]]:
    """Build URLs for NWM Analysis forcing files from GCS.

    Files are saved locally as ``YYYYMMDDHH.LDASIN_DOMAIN1`` (using the
    *simulation* timestamp ``dt``, not the lagged fetch timestamp) so that:

    1. Multi-day simulations do not overwrite files from different dates
       (the remote filename only contains the hour, not the date).
    2. The ``pre_forcing`` stage can create symlinks with the same
       convention used by ``nwm_retro``, simplifying downstream code.
    """
    base_url = "https://storage.googleapis.com/national-water-model"
    suffix, name = _DOMAIN_MAP_ANA.get(domain, ("", "conus"))

    urls: list[str] = []
    paths: list[Path] = []
    out_dir = output_dir / PathConfig.METEO_SUBDIR / "nwm_ana"

    for h in _hour_range(start, end):
        dt = start + timedelta(hours=h)
        # NWM Ana has 2-hour lag
        fetch_dt = dt + timedelta(hours=2)
        date_str = fetch_dt.strftime("%Y%m%d")
        hour_str = f"{fetch_dt.hour:02d}"

        remote_name = f"nwm.t{hour_str}z.analysis_assim.forcing.tm02.{name}.nc"
        url = f"{base_url}/nwm.{date_str}/forcing_analysis_assim{suffix}/{remote_name}"
        urls.append(url)
        # Save with simulation-hour timestamp to avoid overwrites across days.
        local_name = f"{dt.strftime('%Y%m%d%H')}.LDASIN_DOMAIN1"
        paths.append(out_dir / local_name)

    return urls, paths


def _build_nwm_ana_streamflow_urls(
    start: datetime,
    end: datetime,
    output_dir: Path,
    domain: str,
) -> tuple[list[str], list[Path]]:
    """Build URLs for NWM Analysis streamflow (channel_rt) files from GCS."""
    base_url = "https://storage.googleapis.com/national-water-model"
    suffix, name = _DOMAIN_MAP_ANA.get(domain, ("", "conus"))

    urls: list[str] = []
    paths: list[Path] = []
    out_dir = output_dir / PathConfig.HYDRO_SUBDIR / "nwm" / name

    for h in _hour_range(start, end):
        dt = start + timedelta(hours=h)
        fetch_dt = dt + timedelta(hours=2)
        date_str = fetch_dt.strftime("%Y%m%d")
        hour_str = f"{fetch_dt.hour:02d}"

        if domain == "hawaii":
            # Hawaii sub-hourly naming changed on 2021-04-21:
            #   Before: tm00, tm01, tm02 (3 hourly files)
            #   After:  tm0000..tm0245 (12 fifteen-minute files)
            _hawaii_name_change = datetime(2021, 4, 21)
            if dt < _hawaii_name_change:
                url = (
                    f"{base_url}/nwm.{date_str}/"
                    f"analysis_assim_hawaii/"
                    f"nwm.t{hour_str}z.analysis_assim.channel_rt.tm02.hawaii.nc"
                )
                urls.append(url)
                paths.append(out_dir / f"{dt.strftime('%Y%m%d%H')}00.CHRTOUT_DOMAIN1")
            else:
                for quarter in range(4):
                    minutes = quarter * 15
                    tm_h = 2 - (1 if minutes > 0 else 0)
                    tm_m = (60 - minutes) % 60
                    tm_offset = f"tm{tm_h:02d}{tm_m:02d}"
                    url = (
                        f"{base_url}/nwm.{date_str}/"
                        f"analysis_assim_hawaii/"
                        f"nwm.t{hour_str}z.analysis_assim.channel_rt.{tm_offset}.hawaii.nc"
                    )
                    urls.append(url)
                    paths.append(
                        out_dir / f"{dt.strftime('%Y%m%d%H')}{minutes:02d}.CHRTOUT_DOMAIN1"
                    )
        else:
            url = (
                f"{base_url}/nwm.{date_str}/"
                f"analysis_assim{suffix}/"
                f"nwm.t{hour_str}z.analysis_assim.channel_rt.tm02.{name}.nc"
            )
            urls.append(url)
            paths.append(out_dir / f"{dt.strftime('%Y%m%d%H')}00.CHRTOUT_DOMAIN1")

    return urls, paths

def get_stofs_hindcast_cycles(start: datetime, end: datetime) -> list[tuple[datetime, list[int]]]:
    """Calculate the 6-hourly cycles and forecast hours (f000..f005) needed to cover [start, end].

    Each 6-hourly cycle covers hours 0 to 5. The final cycle covers up to the end duration.
    """
    start_cycle_dt = start.replace(minute=0, second=0, microsecond=0)
    # Align to previous 6-hour cycle (00, 06, 12, 18)
    cycle_hour = (start_cycle_dt.hour // 6) * 6
    current_cycle = start_cycle_dt.replace(hour=cycle_hour)

    cycles = []
    while current_cycle < end:
        next_cycle = current_cycle + timedelta(hours=6)
        # Determine which forecast hours from this cycle are needed
        f_hours = []
        for fh in range(6):
            valid_dt = current_cycle + timedelta(hours=fh)
            if start <= valid_dt <= end:
                f_hours.append(fh)
        if f_hours:
            cycles.append((current_cycle, f_hours))
        current_cycle = next_cycle

    return cycles

def download_stofs(
    start: datetime,
    end: datetime,
    output_dir: Path,
    timeout: int = 300,
    raise_on_error: bool = True,
    coastal_domain: str = "atlgulf",
    mode: str = "forecast",
) -> DownloadResult:
    """Download and assemble continuous STOFS/ESTOFS water level boundary forcing.

    Parameters
    ----------
    start : datetime
        Hindcast evaluation start time (UTC).
    end : datetime
        Hindcast evaluation end time (UTC).
    output_dir : Path
        Base output directory for processed files and cache.
    timeout : int, optional
        HTTP request timeout in seconds, by default 300.
    raise_on_error : bool, optional
        Whether to raise an exception on extraction failure, by default True.
    coastal_domain : str, optional
        Regional domain ('atlgulf', 'pacific', 'hawaii', 'prvi'), by default 'atlgulf'.
    mode : {'forecast', 'hindcast'}, optional
        'forecast': Stitched operational GRIB2 cycles with NetCDF gap fallback.
        'hindcast': Direct extraction from global fields NetCDF with true nowcast lookback.

    Returns
    -------
    DownloadResult
        Object containing file paths, success/failure counts, and error messages.
    """
    import requests

    mode_clean = mode.lower().strip()

    if mode_clean == "hindcast":
        logger.info(
            "[stofs] Running in 'hindcast' mode: using global fields NetCDF files with true nowcast."
        )
        return _assemble_stofs_from_fields_nc(
            start=start,
            end=end,
            output_dir=output_dir,
            timeout=timeout,
            raise_on_error=raise_on_error,
            coastal_domain=coastal_domain,
        )
    elif mode_clean == "forecast":
        logger.info(
            "[stofs] Running in 'forecast' mode: using operational GRIB2 files with fallback."
        )
        return _download_and_assemble_stofs_grib(
            start=start,
            end=end,
            output_dir=output_dir,
            timeout=timeout,
            raise_on_error=raise_on_error,
            coastal_domain=coastal_domain,
        )
    else:
        raise ValueError(
            f"Invalid STOFS mode '{mode}'. Supported options are 'forecast' or 'hindcast'."
        )


def download_coastal_data(
    dataset: str,
    start: datetime,
    end: datetime,
    output_dir: Path,
    coastal_domain: str = "atlgulf",
    mode: str = "forecast",
    **kwargs: Any,
) -> DownloadResult:
    """Unified entry point for coastal forcing downloads."""
    dataset_lower = dataset.lower().strip()

    if dataset_lower in ("stofs", "estofs", "stofs_2d_glo"):
        return download_stofs(
            start=start,
            end=end,
            output_dir=output_dir,
            coastal_domain=coastal_domain,
            mode=mode,
            timeout=kwargs.get("timeout", 300),
            raise_on_error=kwargs.get("raise_on_error", True),
        )

    raise ValueError(f"Unsupported coastal dataset: {dataset}")

def _get_fields_nc_file(
    date_dt: datetime,
    cycle_hour: int,
    cache_dir: Path,
    timeout: int = 300,
) -> Path:
    """Download and cache the global fields NetCDF file for a specific cycle."""
    name_change_date = datetime(2023, 1, 8)
    product = "estofs" if date_dt < name_change_date else "stofs_2d_glo"
    date_str = date_dt.strftime("%Y%m%d")
    cycle_str = f"t{cycle_hour:02d}z"

    base_url = "https://noaa-gestofs-pds.s3.amazonaws.com"
    candidate_names = [
        f"{product}.{cycle_str}.fields.cwl.nc",
        f"{product}.{cycle_str}.fields.htp.nc",
    ]

    cache_dir.mkdir(parents=True, exist_ok=True)

    for cand in candidate_names:
        cached_path = cache_dir / f"{date_str}_{cand}"
        if cached_path.exists() and cached_path.stat().st_size > 100 * 1024 * 1024:
            return cached_path

    for cand in candidate_names:
        url = f"{base_url}/{product}.{date_str}/{cand}"
        target_cache = cache_dir / f"{date_str}_{cand}"
        tmp_target = target_cache.with_suffix(".tmp")
        tmp_target.unlink(missing_ok=True)

        logger.info("[stofs fields] Fetching global fields file: %s", url)
        try:
            with requests.get(url, stream=True, timeout=timeout) as resp:
                if resp.status_code == 200:
                    with open(tmp_target, "wb") as f:
                        for chunk in resp.iter_content(chunk_size=16 * 1024 * 1024):
                            if chunk:
                                f.write(chunk)
                    tmp_target.replace(target_cache)
                    logger.info("[stofs fields] Successfully cached: %s", target_cache.name)
                    return target_cache
        except Exception as exc:
            logger.warning("[stofs fields] Failed downloading %s: %s", url, exc)
            tmp_target.unlink(missing_ok=True)

    raise FileNotFoundError(f"Could not find valid global fields NetCDF on S3 for {date_str} {cycle_str}")

def _download_single_fields_cycle(
    c_date: datetime,
    c_hour: int,
    cache_dir: Path,
    timeout: int = 600,
) -> tuple[tuple[datetime, int], Path]:
    """Worker task: fetch and cache a single global fields cycle."""
    path = _get_fields_nc_file(c_date, c_hour, cache_dir, timeout=timeout)
    return (c_date, c_hour), path

def _assemble_stofs_from_fields_nc(
    start: datetime,
    end: datetime,
    output_dir: Path,
    timeout: int = 600,
    raise_on_error: bool = True,
    coastal_domain: str = "atlgulf",
    max_workers: int = 4,
) -> DownloadResult:
    """Mode 1: Parallel download of global fields NetCDF files followed by domain extraction."""
    domain_key = coastal_domain.lower().strip()
    result = DownloadResult(source=f"coastal/stofs/{domain_key}_hindcast")

    out_name = f"stofs.{domain_key}.{start.strftime('%Y%m%d%H')}_to_{end.strftime('%Y%m%d%H')}.hindcast.cwl.nc"
    final_out_dir = output_dir / "coastal" / "stofs" / start.strftime("%Y%m%d")
    assembled_file = final_out_dir / out_name

    if assembled_file.exists() and assembled_file.stat().st_size > 0:
        try:
            with xr.open_dataset(assembled_file) as existing_ds:
                if "waterlevel" in existing_ds and existing_ds.sizes.get("time", 0) > 0:
                    logger.info(
                        "[stofs] Assembled hindcast file already exists, skipping download/assembly: %s",
                        assembled_file,
                    )
                    result.successful = existing_ds.sizes["time"]
                    result.file_paths = [assembled_file]
                    return result
        except Exception as exc:
            logger.warning(
                "[stofs] Existing file %s is unreadable/incomplete (%s); re-assembling...",
                assembled_file,
                exc,
            )

    # Shared cache across domain directories
    if (output_dir.parent / ".fields_cache").exists():
        cache_dir = output_dir.parent / ".fields_cache"
    else:
        cache_dir = output_dir / "coastal" / "stofs" / ".fields_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    # 1. Determine all unique 6-hourly cycles covering [start, end + 6h]
    cycles_to_load: set[tuple[datetime, int]] = set()
    cur = start
    while cur <= end + timedelta(hours=6):
        cycle_h = (cur.hour // 6) * 6
        cycle_date = datetime(cur.year, cur.month, cur.day)
        cycles_to_load.add((cycle_date, cycle_h))
        cur += timedelta(hours=6)

    sorted_cycles = sorted(list(cycles_to_load))
    cycle_files: dict[tuple[datetime, int], Path] = {}

    # 2. Parallel download phase
    logger.info(
        "[stofs parallel] Downloading %d global cycle files using %d threads...",
        len(sorted_cycles),
        min(max_workers, len(sorted_cycles)),
    )

    with ThreadPoolExecutor(max_workers=min(max_workers, len(sorted_cycles))) as executor:
        future_map = {
            executor.submit(_download_single_fields_cycle, c_date, c_h, cache_dir, timeout): (c_date, c_h)
            for c_date, c_h in sorted_cycles
        }
        for future in as_completed(future_map):
            cycle_key = future_map[future]
            try:
                _, file_path = future.result()
                cycle_files[cycle_key] = file_path
                logger.info("[stofs parallel] Ready: %s (cycle %02dZ)", cycle_key[0].strftime("%Y-%m-%d"), cycle_key[1])
            except Exception as exc:
                err_msg = f"Failed to acquire cycle {cycle_key}: {exc}"
                logger.error("[stofs parallel] %s", err_msg)
                result.failed += 1
                result.errors.append(err_msg)
                if raise_on_error:
                    raise

    if result.failed > 0:
        return result

    # 3. Spatial subsetting and timeline assembly
    cycle_datasets: list[xr.Dataset] = []
    bbox = DOMAIN_BBOX.get(domain_key)
    subset_indices: np.ndarray | None = None
    sub_x: np.ndarray | None = None
    sub_y: np.ndarray | None = None
    last_n_nodes: int | None = None
    ref_x: np.ndarray | None = None
    ref_y: np.ndarray | None = None
    t_min = np.datetime64(start)
    t_max = np.datetime64(end)

    try:
        logger.info("[stofs assembly] Beginning spatial extraction for %d cycles...", len(sorted_cycles))

        for c_date, c_hour in sorted_cycles:
            fields_nc = cycle_files[(c_date, c_hour)]
            logger.info("[stofs assembly] Processing cycle %s t%02dz...", c_date.strftime("%Y-%m-%d"), c_hour)

            with xr.open_dataset(fields_nc,drop_variables=["nvel", "nvell", "nbdv", "nbvv", "ibtype", "ibtypee", "neta", "nope"]) as ds:
                var_name = (
                    "zeta"
                    if "zeta" in ds
                    else ("water_level" if "water_level" in ds else list(ds.data_vars.keys())[0])
                )
                x_coord = "x" if "x" in ds.coords else "longitude"
                y_coord = "y" if "y" in ds.coords else "latitude"

                #  Recompute node mask on first cycle OR if global mesh node count changes
                #    (e.g., ESTOFS -> STOFS-2D-Global transition on 2023-01-08)
                n_nodes = ds.sizes["node"]
                if bbox is not None and (subset_indices is None or last_n_nodes != n_nodes):
                    logger.info(
                        "[stofs assembly] Computing spatial bbox node mask for domain '%s' (n_nodes=%d)...",
                        domain_key,
                        n_nodes,
                    )
                    lons = ds[x_coord].values
                    lons = np.where(lons > 180.0, lons - 360.0, lons)
                    lats = ds[y_coord].values

                    lon_min, lon_max, lat_min, lat_max = bbox
                    node_mask = (
                        (lons >= lon_min)
                        & (lons <= lon_max)
                        & (lats >= lat_min)
                        & (lats <= lat_max)
                    )
                    subset_indices = np.where(node_mask)[0]
                    sub_x = lons[subset_indices]
                    sub_y = lats[subset_indices]
                    last_n_nodes = n_nodes

                    # Lock the first cycle's node coordinates as the common target mesh
                    if ref_x is None:
                        ref_x = sub_x.copy()
                        ref_y = sub_y.copy()

                    logger.info("[stofs assembly] Clipped global mesh from %d to %d nodes.", len(lons), len(subset_indices))

                # 2. Slice TIME first to read only the hours needed from this file
                cycle_init = np.datetime64(c_date + timedelta(hours=c_hour))
                cycle_t_start = max(t_min, cycle_init - np.timedelta64(6, "h"))
                cycle_t_end = min(t_max, cycle_init + np.timedelta64(6, "h"))

                ds_time = ds[[var_name]].sel(time=slice(cycle_t_start, cycle_t_end))
                if len(ds_time["time"]) == 0:
                    continue

                # 1. Compute node mask once from the first cycle (grid is static)
                if subset_indices is None and bbox is not None:
                    logger.info("[stofs assembly] Computing spatial bbox node mask for domain '%s'...", domain_key)
                    lons = ds[x_coord].values
                    lons = np.where(lons > 180.0, lons - 360.0, lons)
                    lats = ds[y_coord].values

                    lon_min, lon_max, lat_min, lat_max = bbox
                    node_mask = (
                        (lons >= lon_min)
                        & (lons <= lon_max)
                        & (lats >= lat_min)
                        & (lats <= lat_max)
                    )
                    subset_indices = np.where(node_mask)[0]
                    sub_x = lons[subset_indices]
                    sub_y = lats[subset_indices]
                    logger.info("[stofs assembly] Clipped global mesh from %d to %d nodes.", len(lons), len(subset_indices))

                # 2. Slice TIME first to read only the hours needed from this file (~6 steps instead of 186)
                # Cycle valid range: from cycle time - 5 hours to cycle time + 6 hours
                cycle_init = np.datetime64(c_date + timedelta(hours=c_hour))
                cycle_t_start = max(t_min, cycle_init - np.timedelta64(6, "h"))
                cycle_t_end = min(t_max, cycle_init + np.timedelta64(6, "h"))

                ds_time = ds[[var_name]].sel(time=slice(cycle_t_start, cycle_t_end))

                # Skip file if no overlapping hours with evaluation window
                if len(ds_time["time"]) == 0:
                    continue

                # Load contiguous node span in one sequential read, then subset in RAM
                if subset_indices is not None:
                    idx_start = int(subset_indices[0])
                    idx_stop = int(subset_indices[-1]) + 1
                    rel_indices = subset_indices - idx_start
                    ds_slab = ds_time.isel(node=slice(idx_start, idx_stop)).load()
                    ds_sub = ds_slab.isel(node=rel_indices)

                    # Regrid onto ref_x/ref_y whenever node count or coordinates differ (259,170 vs 1,231,791)
                    if ref_x is not None and (len(sub_x) != len(ref_x) or not np.array_equal(sub_x, ref_x)):
                        from scipy.spatial import cKDTree

                        vals = ds_sub[var_name].values  # shape: (time, node)
                        wet_mask = ~np.all(np.isnan(vals), axis=0)
                        tree = cKDTree(np.column_stack([sub_x[wet_mask], sub_y[wet_mask]]))
                        _, nn_idx = tree.query(np.column_stack([ref_x, ref_y]), k=1)
                        mapped_vals = vals[:, wet_mask][:, nn_idx]

                        ds_sub = xr.Dataset(
                            {"waterlevel": (("time", "node"), mapped_vals)},
                            coords={
                                "time": ds_sub["time"].values,
                                "x": ("node", ref_x),
                                "y": ("node", ref_y),
                            },
                        )
                    else:
                        ds_sub = ds_sub.assign_coords(x=("node", sub_x), y=("node", sub_y)).rename({var_name: "waterlevel"})
                else:
                    ds_sub = ds_time.load().rename({var_name: "waterlevel"})

                cycle_datasets.append(ds_sub)

        logger.info("[stofs assembly] Concatenating %d extracted cycle slices...", len(cycle_datasets))
        merged_ds = xr.concat(cycle_datasets, dim="time")
        merged_ds = merged_ds.sortby("time")

        # Deduplicate overlapping boundary hours
        _, unique_idx = np.unique(merged_ds["time"].values, return_index=True)
        merged_ds = merged_ds.isel(time=np.sort(unique_idx))

        # Final clip strictly to [start, end]
        final_ds = merged_ds.sel(time=slice(t_min, t_max))

        final_ds.attrs = {
            "title": f"STOFS Continuous True Hindcast ({domain_key})",
            "source_mode": "true_hindcast_fields_nc",
            "Conventions": "CF-1.8",
        }
        final_ds["x"].attrs = {"units": "degrees_east", "long_name": "longitude"}
        final_ds["y"].attrs = {"units": "degrees_north", "long_name": "latitude"}
        final_ds["waterlevel"].attrs = {
            "units": "m",
            "long_name": "Water surface elevation above geoid",
            "_FillValue": 9.999e20,
        }

        for v in list(final_ds.variables):
            final_ds[v].encoding.pop("_FillValue", None)
            final_ds[v].encoding.pop("missing_value", None)

        out_name = f"stofs.{domain_key}.{start.strftime('%Y%m%d%H')}_to_{end.strftime('%Y%m%d%H')}.hindcast.cwl.nc"
        final_out_dir = output_dir / "coastal" / "stofs" / start.strftime("%Y%m%d")
        final_out_dir.mkdir(parents=True, exist_ok=True)
        assembled_file = final_out_dir / out_name

        logger.info("[stofs assembly] Writing final dataset to %s...", assembled_file)
        final_ds.to_netcdf(assembled_file)
        logger.info("[stofs] Successfully assembled hindcast: %s", assembled_file)

        result.successful = len(final_ds["time"])
        result.file_paths = [assembled_file]
        return result

    except Exception as exc:
        logger.error("[stofs assembly] Failed during extraction/assembly: %s", exc)
        result.failed += 1
        result.errors.append(str(exc))
        if raise_on_error:
            raise
        return result

# ==============================================================================
# MODE 2: Operational GRIB2 Ingestion with NetCDF Gap Fallback
# ==============================================================================

def _build_stofs_hindcast_plan(
    start: datetime,
    end: datetime,
    output_dir: Path,
    coastal_domain: str = "atlgulf",
) -> tuple[list[tuple[str, str, Path, int]], Path]:
    """Build the target list of hourly operational GRIB2 files."""
    base_url = "https://noaa-gestofs-pds.s3.amazonaws.com"
    name_change_date = datetime(2023, 1, 8)
    domain_token = STOFS_DOMAIN_GRIB_MAP.get(coastal_domain.lower().strip(), "conus.east")

    items: list[tuple[str, str, Path, int]] = []
    current_dt = start
    while current_dt <= end:
        product = "estofs" if current_dt < name_change_date else "stofs_2d_glo"
        date_str = current_dt.strftime("%Y%m%d")

        cycle_hour = (current_dt.hour // 6) * 6
        fh = current_dt.hour - cycle_hour
        cycle_str = f"t{cycle_hour:02d}z"

        filename = f"{product}.{cycle_str}.{domain_token}.f{fh:03d}.grib2"
        primary_url = f"{base_url}/{product}.{date_str}/{filename}"
        fallback_url = primary_url

        local_dir = output_dir / "coastal" / "stofs" / f"{product}.{date_str}"
        local_dir.mkdir(parents=True, exist_ok=True)
        local_path = local_dir / filename

        items.append((primary_url, fallback_url, local_path, fh))
        current_dt += timedelta(hours=1)

    assembled_target = (
        output_dir
        / "coastal"
        / "stofs"
        / f"{product}.{start.strftime('%Y%m%d')}"
        / f"{product}.t{(start.hour // 6) * 6:02d}z.{domain_token}.hindcast.cwl.nc"
    )
    return items, assembled_target


def _extract_slice_from_fields_nc(
    target_nc_path: Path,
    source_url_p: str,
    fh: int,
    timeout: int = 180,
) -> bool:
    """Extract a single hourly slice from global fields NetCDF by explicit UTC timestamp matching."""
    try:
        url_parts = source_url_p.split("/")
        filename = url_parts[-1]
        date_folder = url_parts[-2]
        product = filename.split(".")[0]
        cycle = filename.split(".")[1]

        cache_dir = target_nc_path.parent / ".fields_cache"
        cycle_h = int(cycle.replace("t", "").replace("z", ""))
        date_digits = date_folder.split(".")[-1]
        c_date = datetime.strptime(date_digits, "%Y%m%d")

        cached_file = _get_fields_nc_file(c_date, cycle_h, cache_dir, timeout=timeout)
        target_valid_dt = np.datetime64(c_date + timedelta(hours=cycle_h + fh), "ns")

        with xr.open_dataset(cached_file) as ds:
            var_name = (
                "zeta"
                if "zeta" in ds
                else ("water_level" if "water_level" in ds else list(ds.data_vars.keys())[0])
            )
            times = ds["time"].values
            time_diffs = np.abs(times - target_valid_dt)
            best_idx = int(np.argmin(time_diffs))

            if time_diffs[best_idx] > np.timedelta64(30, "m"):
                logger.error(
                    "[stofs fallback] Timestamp %s not found in %s",
                    str(target_valid_dt),
                    cached_file.name,
                )
                return False

            ds_slice = ds.isel(time=slice(best_idx, best_idx + 1))[[var_name]]
            ds_slice = ds_slice.assign_coords(time=[target_valid_dt])
            ds_slice = ds_slice.rename({var_name: "ELEV_surface"})

            if "x" in ds_slice.coords and "longitude" not in ds_slice.coords:
                ds_slice = ds_slice.rename({"x": "longitude", "y": "latitude"})

            for v in list(ds_slice.variables):
                ds_slice[v].encoding.pop("_FillValue", None)
                ds_slice[v].encoding.pop("missing_value", None)

            target_nc_path.parent.mkdir(parents=True, exist_ok=True)
            ds_slice.to_netcdf(target_nc_path)
            return True
    except Exception as e:
        logger.error("[stofs fallback] Slice extraction error: %s", e)
        return False


def assemble_stofs_hindcast_nc(
    slice_paths: list[Path],
    output_nc: Path,
    start_time: datetime,
    end_time: datetime,
    manifest: list[dict[str, Any]] | None = None,
) -> Path:
    """Stitch GRIB2 and NetCDF fallback slices, reprojecting fallback slices via cKDTree."""
    if not slice_paths:
        raise ValueError("No STOFS slices provided for assembly.")

    output_nc.parent.mkdir(parents=True, exist_ok=True)
    temp_nc_dir = output_nc.parent / "tmp_slices"
    temp_nc_dir.mkdir(parents=True, exist_ok=True)

    nc_slices: list[Path] = []
    grib_match_patterns = [
        "ELEV:surface:anl",
        "ELEV:surface:1 hour fcst",
        "ELEV:surface:2 hour fcst",
        "ELEV:surface:3 hour fcst",
        "ELEV:surface:4 hour fcst",
        "ELEV:surface:5 hour fcst",
    ]
    wgrib2 = os.environ.get("WGRIB2", "wgrib2")

    try:
        for slice_file in sorted(slice_paths):
            if slice_file.suffix.lower() == ".nc":
                dest_nc = temp_nc_dir / slice_file.name
                if not dest_nc.exists():
                    shutil.copyfile(slice_file, dest_nc)
                nc_slices.append(dest_nc)
                continue

            fh_part = slice_file.stem.split(".f")[-1] if ".f" in slice_file.stem else "0"
            fh = int(fh_part) if fh_part.isdigit() else 0
            pattern = grib_match_patterns[fh] if fh < len(grib_match_patterns) else "ELEV:surface:"

            slice_nc = temp_nc_dir / f"{slice_file.stem}.nc"
            cmd = f'{wgrib2} -match "({pattern})" "{slice_file}" -netcdf "{slice_nc}"'
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
            if res.returncode == 0 and slice_nc.exists() and slice_nc.stat().st_size > 0:
                nc_slices.append(slice_nc)

        ref_x = None
        ref_y = None
        target_node_count = None
        for p in sorted(nc_slices):
            with xr.open_dataset(p) as ds_check:
                if "latitude" in ds_check.coords or "latitude" in ds_check.dims or "y" in ds_check.dims:
                    lon_k = "longitude" if "longitude" in ds_check else "x"
                    lat_k = "latitude" if "latitude" in ds_check else "y"
                    lons = ds_check[lon_k].values
                    lats = ds_check[lat_k].values
                    lons = np.where(lons > 180.0, lons - 360.0, lons)
                    ref_x = lons.ravel() if lons.ndim > 1 else np.tile(lons, len(lats))
                    ref_y = lats.ravel() if lats.ndim > 1 else np.repeat(lats, len(lons))
                    target_node_count = len(ref_x)
                    break

        tree = None
        nearest_indices = None
        standardized_slices: list[xr.Dataset] = []

        for p in sorted(nc_slices):
            with xr.open_dataset(p) as s_ds:
                elev_k = (
                    "ELEV_surface"
                    if "ELEV_surface" in s_ds
                    else ("waterlevel" if "waterlevel" in s_ds else list(s_ds.data_vars.keys())[0])
                )
                elev_arr = s_ds[elev_k]
                t_val = s_ds["time"].values

                lon_k = "longitude" if "longitude" in s_ds else ("x" if "x" in s_ds else None)
                lat_k = "latitude" if "latitude" in s_ds else ("y" if "y" in s_ds else None)
                s_lons = s_ds[lon_k].values if lon_k else None
                s_lats = s_ds[lat_k].values if lat_k else None
                if s_lons is not None:
                    s_lons = np.where(s_lons > 180.0, s_lons - 360.0, s_lons)

                is_2d = len(elev_arr.dims) == 3
                if is_2d:
                    elev_val = elev_arr.values.reshape(len(t_val), -1)
                    cur_x = s_lons.ravel() if s_lons.ndim > 1 else np.tile(s_lons, len(s_lats))
                    cur_y = s_lats.ravel() if s_lats.ndim > 1 else np.repeat(s_lats, len(s_lons))
                else:
                    elev_val = elev_arr.values
                    if elev_val.ndim == 1:
                        elev_val = elev_val.reshape(1, -1)
                    cur_x = s_lons.ravel()
                    cur_y = s_lats.ravel()

                if target_node_count is not None and len(cur_x) != target_node_count:
                    if tree is None:
                        lon_min, lon_max = ref_x.min() - 0.5, ref_x.max() + 0.5
                        lat_min, lat_max = ref_y.min() - 0.5, ref_y.max() + 0.5
                        in_bbox = (
                            (cur_x >= lon_min)
                            & (cur_x <= lon_max)
                            & (cur_y >= lat_min)
                            & (cur_y <= lat_max)
                        )
                        bbox_indices = np.where(in_bbox)[0]
                        if len(bbox_indices) == 0:
                            bbox_indices = np.arange(len(cur_x))

                        tree = cKDTree(np.column_stack((cur_x[bbox_indices], cur_y[bbox_indices])))
                        _, local_nearest = tree.query(np.column_stack((ref_x, ref_y)), workers=4)
                        nearest_indices = bbox_indices[local_nearest]

                    elev_val = elev_val[:, nearest_indices]
                    cur_x = ref_x
                    cur_y = ref_y

                if ref_x is None:
                    ref_x = cur_x
                    ref_y = cur_y
                    target_node_count = len(ref_x)

                ds_slice = xr.Dataset(
                    data_vars={"waterlevel": (("time", "node"), elev_val)},
                    coords={"time": t_val, "x": ("node", cur_x), "y": ("node", cur_y)},
                )
                standardized_slices.append(ds_slice)

        ds = xr.concat(standardized_slices, dim="time")
        ds = ds.sortby("time")

        _, unique_indices = np.unique(ds["time"].values, return_index=True)
        if len(unique_indices) < len(ds["time"]):
            ds = ds.isel(time=np.sort(unique_indices))

        t_start = np.datetime64(start_time)
        t_end = np.datetime64(end_time)
        ds = ds.sel(time=slice(t_start, t_end))

        ds.attrs = {
            "title": "Continuous STOFS/ESTOFS Reconstructed Forecast Hindcast",
            "is_hindcast_assembled": 1,
            "Conventions": "CF-1.8",
        }
        ds["x"].attrs = {"units": "degrees_east", "long_name": "longitude"}
        ds["y"].attrs = {"units": "degrees_north", "long_name": "latitude"}
        ds["waterlevel"].attrs = {
            "units": "m",
            "long_name": "Water surface elevation above geoid",
            "_FillValue": 9.999e20,
        }

        if manifest:
            fallback_count = sum(1 for m in manifest if m.get("source") == "NETCDF_FALLBACK")
            grib_count = sum(1 for m in manifest if m.get("source") == "OPERATIONAL_GRIB2")
            ds.attrs["source_summary"] = f"GRIB2: {grib_count} slices, NetCDF Fallback: {fallback_count} slices"
            ds.attrs["slice_manifest_json"] = json.dumps(manifest)

        for v in list(ds.variables):
            ds[v].encoding.pop("_FillValue", None)
            ds[v].encoding.pop("missing_value", None)

        ds.to_netcdf(output_nc)
        return output_nc
    finally:
        shutil.rmtree(temp_nc_dir, ignore_errors=True)


def _download_and_assemble_stofs_grib(
    start: datetime,
    end: datetime,
    output_dir: Path,
    timeout: int = 180,
    raise_on_error: bool = True,
    chunk_size: int = 1024 * 1024,
    coastal_domain: str = "atlgulf",
) -> DownloadResult:
    """Mode 2: Stitched operational GRIB2 slices with fallback on missing data."""
    items, assembled_target = _build_stofs_hindcast_plan(
        start=start,
        end=end,
        output_dir=output_dir,
        coastal_domain=coastal_domain,
    )
    result = DownloadResult(source=f"coastal/stofs/{coastal_domain}", total_files=len(items))

    if assembled_target.exists() and assembled_target.stat().st_size > 0:
        try:
            with xr.open_dataset(assembled_target) as existing_ds:
                if "waterlevel" in existing_ds and existing_ds.sizes.get("time", 0) > 0:
                    logger.info(
                        "[stofs] Assembled forecast file already exists, skipping download/assembly: %s",
                        assembled_target,
                    )
                    result.successful = existing_ds.sizes["time"]
                    result.file_paths = [assembled_target]
                    return result
        except Exception as exc:
            logger.warning(
                "[stofs] Existing file %s is unreadable/incomplete (%s); re-downloading...",
                assembled_target,
                exc,
            )

    successful_slices: list[tuple[Path, int]] = []
    slice_manifest: list[dict[str, str | int]] = []

    for url_p, url_f, local_path, fh in items:
        nc_pre_extracted = local_path.with_suffix(".nc")
        if nc_pre_extracted.exists() and nc_pre_extracted.stat().st_size > 0:
            successful_slices.append((nc_pre_extracted, fh))
            result.successful += 1
            slice_manifest.append(
                {"forecast_hour": fh, "source": "NETCDF_FALLBACK", "file": nc_pre_extracted.name}
            )
            continue

        if local_path.exists() and local_path.stat().st_size > 0:
            successful_slices.append((local_path, fh))
            result.successful += 1
            slice_manifest.append(
                {"forecast_hour": fh, "source": "OPERATIONAL_GRIB2", "file": local_path.name}
            )
            continue

        tmp_path = local_path.with_suffix(".tmp")
        tmp_path.unlink(missing_ok=True)
        downloaded = False

        for url in [url_p, url_f]:
            try:
                download([url], [tmp_path], timeout=timeout, raise_status=True, chunk_size=chunk_size)
                if tmp_path.exists() and tmp_path.stat().st_size > 0:
                    tmp_path.replace(local_path)
                    successful_slices.append((local_path, fh))
                    result.successful += 1
                    downloaded = True
                    slice_manifest.append(
                        {"forecast_hour": fh, "source": "OPERATIONAL_GRIB2", "file": local_path.name}
                    )
                    break
            except Exception:
                tmp_path.unlink(missing_ok=True)

        if not downloaded:
            logger.warning("[stofs] GRIB2 missing for %s. Triggering fallback...", url_p)
            target_fallback_nc = local_path.with_suffix(".nc")
            if _extract_slice_from_fields_nc(target_fallback_nc, url_p, fh, timeout=timeout):
                successful_slices.append((target_fallback_nc, fh))
                result.successful += 1
                downloaded = True
                slice_manifest.append(
                    {"forecast_hour": fh, "source": "NETCDF_FALLBACK", "file": target_fallback_nc.name}
                )

        if not downloaded:
            result.failed += 1
            err_msg = f"Failed to acquire STOFS slice from GRIB2 or NetCDF fallback: {url_p}"
            result.errors.append(err_msg)
            if raise_on_error:
                raise RuntimeError(err_msg)

    if result.failed > 0:
        return result

    final_nc = assemble_stofs_hindcast_nc(
        slice_paths=[p for p, _ in successful_slices],
        output_nc=assembled_target,
        start_time=start,
        end_time=end,
        manifest=slice_manifest,
    )
    result.file_paths = [final_nc]
    return result

def get_stofs_product_name(dt: datetime) -> str:
    """Return 'estofs' for dates before 2023-01-08, else 'stofs_2d_glo'."""
    name_change_date = datetime(2023, 1, 8)
    return "estofs" if dt < name_change_date else "stofs_2d_glo"

def get_stofs_path(
    start: datetime,
    output_dir: Path | str,
    end: datetime | None = None,
    coastal_domain: str = "atlgulf",
    mode: str = "forecast",
) -> Path:
    """Get the local path for an assembled STOFS/ESTOFS hindcast NetCDF file.

    Parameters
    ----------
    start : datetime
        Simulation start date and time.
    output_dir : Path or str
        Base download directory (e.g. paths.download_dir).
    end : datetime, optional
        Simulation end date and time (used for hindcast mode naming).
    coastal_domain : str, optional
        Domain key ('atlgulf', 'pacific', 'hawaii', 'prvi'), by default 'atlgulf'.
    mode : {'forecast', 'hindcast'}, optional
        Implementation mode, by default 'forecast'.

    Returns
    -------
    Path
        Path to the assembled STOFS NetCDF file.
    """
    out_path = Path(output_dir).expanduser().resolve()
    date_str = start.strftime("%Y%m%d")
    product = get_stofs_product_name(start)
    domain_key = coastal_domain.lower().strip()

    # Base candidate search directories
    candidate_dirs = [
        out_path / "coastal" / "stofs" / date_str,
        out_path / "coastal" / "stofs" / f"{product}.{date_str}",
        out_path / "coastal" / "stofs",
        out_path,
    ]

    # 1. Search for already assembled files on disk
    for d in candidate_dirs:
        if not d.exists():
            continue
        # Look for domain-specific assembled hindcast first
        matches = sorted(list(d.glob(f"*{domain_key}*hindcast*.nc")))
        if not matches:
            # Look for any assembled hindcast for this date
            matches = sorted(list(d.glob(f"*{date_str}*hindcast*.nc")))
        if not matches:
            # General fallback match
            matches = sorted(list(d.glob("*hindcast*.nc")))

        if matches:
            # Pick the largest/most recently modified assembled file
            matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return matches[0]

    # 2. If not yet created on disk, construct the expected path
    if mode.lower() == "hindcast" and end is not None:
        filename = (
            f"stofs.{domain_key}."
            f"{start.strftime('%Y%m%d%H')}_to_{end.strftime('%Y%m%d%H')}."
            f"hindcast.cwl.nc"
        )
        return out_path / "coastal" / "stofs" / date_str / filename
    else:
        domain_token = STOFS_DOMAIN_GRIB_MAP.get(domain_key, "conus.east")
        cycle_hour = (start.hour // 6) * 6
        filename = f"{product}.t{cycle_hour:02d}z.{domain_token}.hindcast.cwl.nc"
        return out_path / "coastal" / "stofs" / f"{product}.{date_str}" / filename

def _build_glofs_urls(
    start: datetime,
    end: datetime,
    output_dir: Path,
    model: str,
) -> tuple[list[str], list[Path]]:
    """Build URLs for GLOFS water level files."""
    base_url = (
        "https://www.ncei.noaa.gov/data/"
        "operational-nowcast-and-forecast-hydrodynamic-model-systems-co-ops/access"
    )
    model_dir = _GLOFS_MODEL_DIRS.get(model, _GLOFS_MODEL_DIRS["leofs"])

    urls: list[str] = []
    paths: list[Path] = []
    out_dir = output_dir / PathConfig.COASTAL_SUBDIR / "glofs"

    for h in _hour_range(start, end):
        dt = start + timedelta(hours=h)
        date_str = dt.strftime("%Y%m%d")
        year = dt.strftime("%Y")
        month = dt.strftime("%m")

        cycle_hour = (dt.hour // 6) * 6
        cycle = f"t{cycle_hour:02d}z"
        suffix = f"n{dt.hour % 6:03d}"

        filename = f"{model}.{cycle}.{date_str}.fields.{suffix}.nc"
        url = f"{base_url}/{model_dir}/{year}/{month}/{filename}"
        urls.append(url)
        paths.append(out_dir / filename)

    return urls, paths


def _execute_download(
    urls: list[str],
    file_paths: list[Path],
    source_name: str,
    timeout: int,
    raise_on_error: bool,
    max_retries: int = 3,
) -> DownloadResult:
    """Download *urls* to *file_paths* atomically via ``.tmp`` rename.

    Each download writes to ``<path>.tmp`` first and is renamed onto the
    final path only after the byte stream completes successfully. A
    crash, network drop, or kill -9 mid-download leaves only ``.tmp``
    debris that the next call cleans up — the canonical ``file_paths``
    are never partial.

    Files that already exist at the final path with non-zero size are
    skipped without contacting the remote. The atomic rename above
    guarantees that a present final file is fully written, so a stat()
    check is sufficient to treat it as cached. This keeps re-runs cheap
    on shared filesystems where every HTTP HEAD costs a NAT round-trip.
    """
    if not urls:
        return DownloadResult(source=source_name)

    result = DownloadResult(
        source=source_name,
        total_files=len(urls),
        file_paths=list(file_paths),
    )

    pending: list[tuple[str, Path]] = []
    for url, final_path in zip(urls, file_paths, strict=True):
        if _is_valid_netcdf(final_path):
            result.successful += 1
        else:
            final_path.unlink(missing_ok=True)
            pending.append((url, final_path))

    if not pending:
        return result

    chunk_size = 8 * 1024 * 1024
    for attempt in range(1, max_retries + 1):
        if not pending:
            break

        pending_urls = [u for u, _ in pending]
        pending_finals = [p for _, p in pending]
        tmp_paths = [p.with_suffix(p.suffix + ".tmp") for p in pending_finals]

        for tmp_path in tmp_paths:
            tmp_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.unlink(missing_ok=True)

        try:
            download(
                pending_urls,
                tmp_paths,
                timeout=timeout,
                raise_status=False,
                chunk_size=chunk_size,
            )
        except Exception as e:
            if attempt == max_retries:
                result.errors.append(str(e))

        still_pending: list[tuple[str, Path]] = []
        for url, tmp_path, final_path in zip(pending_urls, tmp_paths, pending_finals, strict=True):
            if _is_valid_netcdf(tmp_path):
                tmp_path.replace(final_path)
                result.successful += 1
            else:
                tmp_path.unlink(missing_ok=True)
                still_pending.append((url, final_path))

        if still_pending and attempt < max_retries:
            logger.warning(
                "%s: %d file(s) incomplete/corrupt on attempt %d/%d; retrying...",
                source_name,
                len(still_pending),
                attempt,
                max_retries,
            )
        pending = still_pending

    for url, _ in pending:
        result.failed += 1
        result.errors.append(f"Failed to download valid file after {max_retries} attempts: {url}")

    if result.errors and raise_on_error:
        raise RuntimeError("\n".join(result.errors))

    return result


def validate_date_ranges(
    start_time: datetime,
    end_time: datetime,
    meteo_source: str,
    coastal_source: str,
    domain: str,
) -> list[str]:
    """Validate that requested dates are within available ranges."""
    errors: list[str] = []

    meteo_range = get_date_range(meteo_source, domain)
    if meteo_range:
        error = meteo_range.validate(start_time, end_time)
        if error:
            errors.append(error)

    if coastal_source != "harmonic":
        coastal_range = get_date_range(coastal_source, domain)
        if coastal_range:
            error = coastal_range.validate(start_time, end_time)
            if error:
                errors.append(error)

    return errors


def _log_summary(results: DownloadResults) -> None:
    """Log download summary."""
    total_files = 0
    total_success = 0
    total_failed = 0

    for result in results:
        status = "OK" if not result.errors else "ERRORS"
        logger.info(
            "  %s: %d/%d [%s]",
            result.source,
            result.successful,
            result.total_files,
            status,
        )
        total_files += result.total_files
        total_success += result.successful
        total_failed += result.failed

        for error in result.errors:
            logger.error("    %s", error)

    logger.info(
        "  Total: %d/%d (failed: %d)",
        total_success,
        total_files,
        total_failed,
    )


def download_data(
    start_time: datetime | str,
    end_time: datetime | str,
    output_dir: Path | str,
    domain: Domain,
    *,
    meteo_source: MeteoSource = "nwm_retro",
    hydro_source: HydroSource = "nwm",
    coastal_source: CoastalSource = "stofs",
    stofs_implementation: StofsImplementation = "forecast",
    glofs_model: GLOFSModel = "leofs",
    tidal_atlas_path: Path | str | None = None,
    timeout: int = 600,
    raise_on_error: bool = False,
) -> DownloadResults:
    """Download meteorological, hydrological, and coastal data.

    Parameters
    ----------
    start_time : str or datatime.datetime
        Start of simulation period (datetime or ISO format string).
    end_time : str or datatime.datetime
        End of simulation period (datetime or ISO format string).
    output_dir : str or pathlib.Path
        Root directory for downloaded data.
    domain : {"conus", "hawaii", "prvi", "atlgulf", "pacific"}
        Model domain: ``conus``, ``hawaii``, ``prvi``, ``atlgulf``,
        or ``pacific``.
    meteo_source : {"nwm_retro", "nwm_ana"}, optional
        Meteorological data source: ``nwm_retro`` or ``nwm_ana``.
        Defaults to ``nwm_retro``.
    hydro_source : {"nwm", "ngen"}, optional
        Hydrology data source: ``nwm`` or ``ngen``.
        Defaults to ``nwm``.
    coastal_source : {"harmonic", "stofs", "glofs"}, optional
        Coastal water level source: ``harmonic`` (predict locally from
        a tidal atlas), ``stofs``, or ``glofs``. Defaults to ``stofs``.
    stofs_implementation : {"forecast", "hindcast"}, optional
        STOFS ingestion mode when ``coastal_source == "stofs"``:
        ``forecast`` stitches operational GRIB2 cycles with NetCDF gap
        fallbacks; ``hindcast`` extracts directly from NOAA global unstructured
        mesh fields NetCDF files (fields.cwl.nc / fields.htp.nc) to capture
        analyzed nowcast lookback steps. Defaults to ``"forecast"``.
    glofs_model : {"leofs", "loofs", "lsofs", "lmhofs"}, optional
        GLOFS model (only used if ``coastal_source`` is ``glofs``):
        ``leofs``, ``loofs``, ``lsofs``, or ``lmhofs``.
        Defaults to ``leofs``.
    tidal_atlas_path : str or pathlib.Path, optional
        Local path to the tidal atlas directory. Required when
        ``coastal_source == "harmonic"``; the atlas cannot be
        downloaded. Defaults to ``None``.
    timeout : int, optional
        Download timeout in seconds, defaults to 600.
    raise_on_error : bool, optional
        Whether to raise exceptions on download failures.
        Defaults to ``False``.

    Returns
    -------
    DownloadResults
        Results for each data source (meteo, hydro, coastal).

    Examples
    --------
    >>> results = download_data(
    ...     "2021-06-11",
    ...     "2021-06-12",
    ...     "./data/downloads",
    ...     "pacific",
    ...     meteo_source="nwm_retro",
    ...     coastal_source="stofs",
    ...     stofs_implementation="hindcast",
    ... )
    """
    start = to_naive_utc(pd.to_datetime(start_time).to_pydatetime())
    end = to_naive_utc(pd.to_datetime(end_time).to_pydatetime())
    out_dir = Path(output_dir)
    atlas_path = Path(tidal_atlas_path) if tidal_atlas_path else None

    errors = validate_date_ranges(start, end, meteo_source, coastal_source, domain)
    if errors:
        raise ValueError("Date range validation failed:\n" + "\n".join(f"  - {e}" for e in errors))

    if meteo_source == "nwm_retro":
        urls, paths = _build_nwm_retro_forcing_urls(start, end, out_dir, domain)
    else:
        urls, paths = _build_nwm_ana_forcing_urls(start, end, out_dir, domain)
    meteo_result = _execute_download(urls, paths, f"meteo/{meteo_source}", timeout, raise_on_error)

    if hydro_source == "ngen":
        hydro_result = DownloadResult(
            source=f"hydro/{hydro_source}",
            errors=["NGEN hydrology source not yet supported"],
        )
    elif meteo_source == "nwm_retro":
        # nwm_retro streamflow is read directly from the S3 Zarr store
        # at runtime — no file download needed.
        hydro_result = DownloadResult(source=f"hydro/{hydro_source}")
    else:
        urls, paths = _build_nwm_ana_streamflow_urls(start, end, out_dir, domain)
        hydro_result = _execute_download(
            urls, paths, f"hydro/{hydro_source}", timeout, raise_on_error
        )

    if coastal_source == "harmonic":
        if atlas_path is None:
            coastal_result = DownloadResult(
                source="coastal/harmonic",
                total_files=1,
                failed=1,
                errors=["Tidal atlas requires local installation. Set tidal_atlas_path."],
            )
        elif not atlas_path.exists():
            coastal_result = DownloadResult(
                source="coastal/harmonic",
                total_files=1,
                failed=1,
                errors=[f"Tidal atlas not found: {atlas_path}"],
            )
        else:
            coastal_result = DownloadResult(
                source="coastal/harmonic",
                total_files=1,
                successful=1,
                file_paths=[atlas_path],
            )
    elif coastal_source == "stofs":
        # STOFS fields file is ~12 GB -- give it a generous timeout.
        stofs_timeout = max(timeout, 3600)
        coastal_result = download_stofs(
            start=start,
            end=end,
            output_dir=out_dir,
            timeout=stofs_timeout,
            raise_on_error=raise_on_error,
            coastal_domain=domain,
            mode=stofs_implementation,
        )
    else:
        urls, paths = _build_glofs_urls(start, end, out_dir, glofs_model)
        coastal_result = _execute_download(urls, paths, "coastal/glofs", timeout, raise_on_error)

    results = DownloadResults(meteo=meteo_result, hydro=hydro_result, coastal=coastal_result)
    _log_summary(results)
    return results
